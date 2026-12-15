# Standard placement: the named run on this host, in a private folder under the Legion home.

import subprocess
import sys
import tempfile
from collections.abc import Callable, Iterator
from contextlib import ExitStack, contextmanager
from dataclasses import dataclass
from functools import partial
from io import BytesIO
from pathlib import Path
from typing import IO, Literal

from legion.core import _exchange_archive, _home, _settings_io
from legion.core._attachment_inbox import INBOX
from legion.core._run import _native_command, hidden_creation_flags, launch_environment
from legion.core._settings_models import Agent, worker_only_tools
from legion.services.accounts._account_command import account_command
from legion.services.accounts._accounts import get_tool
from legion.services.accounts._launchers import LauncherError
from legion.services.dispatch._admit import member_environment, selected_account
from legion.services.dispatch._exchange import CollectError, local_run_base
from legion.services.foundry._az import AzAccessToken, check_token
from legion.services.foundry.copilot import write_provider
from legion.services.limits.limit_probes import Measurement, probe
from legion.services.runs._entry import (
    RunContext,
    RunRefusalError,
    run_entry,
    supervise,
)
from legion.services.runs._named_run import Launch, MemberCommand, require_session


@dataclass(frozen=True)
class LocalRun:
    home: Path
    token: str
    resume_session: str | None = None

    owes_cleanup_from_probe = False
    cleanup_label = "local cleanup"
    poll_seconds = 1
    location = "this host"
    worker_identity = None

    def _send(self, verb: str, *operands: str, source: IO[bytes] | None = None, target: IO[bytes] | None = None) -> bytes:
        reply = BytesIO()
        try:
            run_entry(_context(self.home), verb, self.token, operands, BytesIO() if source is None else source, reply if target is None else target)
        except RunRefusalError as error:
            raise CollectError(str(error)) from None
        except OSError as error:
            raise CollectError(f"local run: {error.strerror or error}") from None
        return reply.getvalue()

    def prepare(self, agent: Agent, repo: Path, worktree: Path) -> None:
        self._require_resume_session(agent)
        if agent.tool not in worker_only_tools():
            return
        try:
            command = account_command(agent, self.home)
            words = command.words([*get_tool(agent.tool).signin_args, "--status"])
            with tempfile.TemporaryDirectory(prefix="legion-login-") as folder:
                status = subprocess.run(
                    _native_command(words[0], words[1:]),
                    cwd=folder,
                    env=command.environment(),
                    stdin=subprocess.DEVNULL,
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL,
                    timeout=5,
                    creationflags=hidden_creation_flags(),
                    check=False,
                ).returncode
        except (LauncherError, OSError, ValueError, subprocess.TimeoutExpired):
            status = None
        if status == 1:
            raise RunRefusalError(f"{agent.id} is signed out. Run legion account signin {agent.id}")
        if status != 0:
            raise RunRefusalError(f"{agent.id} login status unknown")

    def _require_resume_session(self, agent: Agent) -> None:
        if self.resume_session is None:
            return
        account_home = _home.resolve_directory(_home.home_path(agent.config_dir, self.home))
        require_session(account_home, agent.id, get_tool(agent.tool), self.resume_session)

    def probe(self, agent: Agent, cwd: Path, deadline: float) -> Measurement:
        with tempfile.TemporaryDirectory(prefix="legion-limits-") as folder:
            return probe(agent.tool, account_command(agent, self.home), Path(folder), deadline)

    def stage(self, home: Path, commit: str, archive: IO[bytes]) -> None:
        self._send("stage", commit, source=archive)

    def start(self, agent: Agent) -> None:
        self._require_resume_session(agent)
        self._send("start", agent.id)

    def state(self, *, deadline: float | None = None) -> str:
        return self._send("state").decode("ascii").removesuffix("\n")

    def stop(self) -> Literal["sealed", "unknown"]:
        return "sealed" if self._send("stop") == b"sealed\n" else "unknown"

    def result(self, archive: IO[bytes]) -> None:
        self._send("result", target=archive)

    def discard(self) -> None:
        self._send("discard")

    def progress(self) -> str:
        return self._send("progress").decode("utf-8")


class FoundrySignInError(Exception):
    pass


def foundry_token() -> AzAccessToken:
    try:
        return check_token(login=False, timeout=30)
    except (ValueError, OSError):
        raise FoundrySignInError("foundry sign-in needed: run az login, then dispatch again") from None


@contextmanager
def _member_scope(home: Path, directory: Path, account: str) -> Iterator[Callable[[Launch], MemberCommand]]:
    try:
        agent = selected_account(home, account)
    except _settings_io.SettingsError:
        agent = None
    if agent is None:
        raise RunRefusalError(f"account {account} is not set up")

    with ExitStack() as scope:

        def prepare(launch: Launch) -> MemberCommand:
            inbox = directory / INBOX
            try:
                command = account_command(agent, home, token_check=foundry_token)
                environment = command.environment(member_environment(directory / _exchange_archive.INPUT_BRIEF, inbox if inbox.is_dir() and _home.owner_path_safe(inbox, directory) else None))
            except (LauncherError, FoundrySignInError) as error:
                raise ValueError("could not prepare the member") from error
            environment["LEGION_PRIVATE_CHECKOUT"] = "1"
            if command.provider_file:
                path, content = command.provider_file
                write_provider(path, content)
                scope.callback(path.unlink, missing_ok=True)
            words = command.words(launch.args)
            return MemberCommand(agent.tool, _native_command(words[0], words[1:]), environment, eligible=agent.provider is None, zone=None)

        yield prepare


def _context(home: Path) -> RunContext:
    def supervisor_command(token: str, principal: str) -> tuple[list[str], dict[str, str]]:
        command = [sys.executable, "-I", "-m", "legion.services.dispatch._local_run", str(home), "supervise", token, principal]
        return command, launch_environment()

    return RunContext(local_run_base(home), home, supervisor_command, partial(_member_scope, home))


if __name__ == "__main__":
    _, home, verb, token, principal = sys.argv
    if verb != "supervise":
        raise SystemExit("invalid local supervisor command")
    supervise(_context(Path(home)), token, principal)
