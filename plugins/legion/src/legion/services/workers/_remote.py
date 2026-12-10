# The worker side of the SSH exchange. Its replies travel on stdout, separate from SSH diagnostics.

import json
import os
import re
import stat
import subprocess
import sys
import tempfile
import time
from collections.abc import Callable, Iterator, Sequence
from contextlib import contextmanager
from functools import partial
from pathlib import Path
from typing import Literal
from uuid import uuid4

from legion.core import (
    _exchange_archive,
    _home,
    _lifetime,
    _settings_io,
)
from legion.core._attachment_inbox import INBOX
from legion.core._run import _native_command, launch_environment
from legion.core._settings_models import NAME_PATTERN, Agent, placement
from legion.services.accounts import _accounts, _launchers, _remove
from legion.services.accounts._account_command import AccountCommand
from legion.services.limits.limit_probes import PROBE_SECONDS, probe_account_environment
from legion.services.limits.limit_probes._shared import probe_words
from legion.services.runs._entry import (
    RunContext,
    RunRefusalError,
    run_entry,
    supervise,
)
from legion.services.runs._named_run import Launch, MemberCommand
from legion.services.workers import UNENROLLED

_OS = {"win32": "windows", "linux": "linux", "darwin": "macos"}
_HEX_ID = r"[0-9a-f]{32}"
_PROTOCOL = r"[0-9]{1,9}"
_PATTERNS = {
    "identity": _HEX_ID,
    "token": _HEX_ID,
    "account": NAME_PATTERN,
    "tool": r"claude|codex",
    "commit": r"[0-9a-f]{40}|[0-9a-f]{64}",
}
_ACCOUNT_VERBS = {"account", "account-add", "account-remove", "signin", "probe"}
_OPERANDS = dict(_exchange_archive.VERBS)


class RemoteRefusalError(Exception):
    pass


def _checked_path(home: Path, path: Path) -> Path:
    if not _home.owner_path_safe(path, home):
        raise RemoteRefusalError("worker run path contains a link")
    return path


def _identity_file(root: Path, home: Path) -> Path:
    return _checked_path(home, root / "identity")


def _read_identity(path: Path) -> str | None:
    try:
        if not stat.S_ISREG(path.lstat().st_mode):
            raise RemoteRefusalError("worker identity file is invalid")
        with path.open("rb") as source:
            value = source.read(34)
    except FileNotFoundError:
        return None
    if not re.fullmatch(rb"[0-9a-f]{32}\n", value):
        raise RemoteRefusalError("worker identity file is invalid")
    return value[:32].decode("ascii")


def _enroll(path: Path) -> str:
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    identity = uuid4().hex
    try:
        descriptor = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    except FileExistsError:
        existing = _read_identity(path)
        if existing is None:
            raise RemoteRefusalError("worker identity file is invalid") from None
        return existing
    with os.fdopen(descriptor, "w", encoding="ascii", newline="\n") as stream:
        stream.write(f"{identity}\n")
    return identity


def worker_account(home: Path, account: str) -> tuple[Literal["absent", "incomplete", "ok", "mismatch"], Agent | None]:
    if not _home.owner_path_safe(_home.settings_path(home), home):
        raise RemoteRefusalError("worker settings path contains a link")
    agent = next((entry for entry in _settings_io.load_or_empty(home).agents if entry.id == account), None)
    if agent is None:
        return "absent", None
    if agent.tool not in ("claude", "codex") or placement(agent) != "local" or agent.provider or agent.command:
        return "mismatch", agent
    wanted = home / ".legion" / "agents" / account
    configured = _home.home_path(agent.config_dir, home)
    if not _home.owner_path_safe(wanted, home) or not _home.same_path(_home.resolve_directory(configured), _home.resolve_directory(wanted)):
        return "mismatch", agent
    if wanted.is_dir():
        return "ok", agent
    return ("mismatch" if os.path.lexists(wanted) else "incomplete"), agent


def _account(home: Path, verb: str, account: str, requested_tool: str | None) -> int:
    state, agent = worker_account(home, account)
    if verb == "account":
        if state == "absent":
            wanted = home / ".legion" / "agents" / account
            if account == "legion" or _launchers.find_command(account) is not None or not _home.owner_path_safe(wanted, home) or os.path.lexists(wanted):
                state = "mismatch"
        elif state in ("ok", "incomplete") and agent is not None:
            _launchers.target(agent, _accounts.get_tool(agent.tool), home)
        print(json.dumps({"state": "absent" if state == "incomplete" else state, "tool": agent.tool if agent else None}))
        return 0
    if verb == "account-add" and requested_tool is not None and state == "absent":
        _accounts.add_subscription(home, account, requested_tool)
        print("added")
        return 0
    if verb == "account-remove" and state == "absent":
        print(f"skip: account remove {account} (already done)")
        return 0
    if state == "mismatch" or agent is None or (requested_tool is not None and requested_tool != agent.tool):
        raise RemoteRefusalError("account is not a stock worker account in its own folder")
    if verb == "account-add":
        if state == "incomplete":
            _accounts.finish_worker_subscription(home, agent)
            print("added")
        else:
            print(f"skip: account {account} (already done)")
        return 0
    if verb == "account-remove":
        _remove.remove(home, account)
        print("removed")
    elif state != "ok":
        raise RemoteRefusalError("account is not a stock worker account in its own folder")
    else:
        tool = _accounts.get_tool(agent.tool)
        target = _launchers.target(agent, tool, home)
        program, prefix = _launchers.command_prefix(target)
        folder = _home.resolve_directory(_home.home_path(agent.config_dir, home))
        account_command = AccountCommand(program, prefix, {tool.config_env: str(folder)})
        if verb == "signin":
            return 0 if subprocess.run(_native_command(str(program), prefix), env=account_command.environment(), check=False).returncode == 0 else 1
        deadline = time.monotonic() + PROBE_SECONDS
        executable, *arguments = probe_words(tool.id, account_command, deadline)
        command = _native_command(executable, arguments)
        try:
            with tempfile.TemporaryDirectory(prefix="legion-limits-") as scratch:
                cwd = Path(scratch)
                environment = probe_account_environment(account_command, tool.config_env, cwd)
                with _lifetime.own(command, cwd=cwd, env=environment, stdin=0, stdout=1) as owned:
                    return 0 if _lifetime.wait_bounded(owned, timeout=max(0, deadline - time.monotonic())) == 0 else 1
        except subprocess.TimeoutExpired:
            raise RemoteRefusalError("worker probe timed out") from None
    return 0


def _environment(home: Path) -> dict[str, str]:
    parent = launch_environment()
    names = ("PATH", "SYSTEMROOT", "TEMP", "TMP", "PATHEXT", "COMSPEC", "APPDATA", "LOCALAPPDATA") if sys.platform == "win32" else ("PATH",)
    env = {name: parent[name] for name in names if name in parent}
    env["HOME"] = str(home)
    if sys.platform == "win32":
        env["USERPROFILE"] = str(home)
    return env


def _supervisor_command(home: Path, token: str, account: str) -> tuple[list[str], dict[str, str]]:
    state, _ = worker_account(home, account)
    if state != "ok":
        raise RemoteRefusalError("account is not a stock worker account in its own folder")
    return [sys.executable, "-I", "-m", "legion.services.workers._remote", str(home), token, account], _environment(home)


def _prepare(home: Path, run: Path, agent: Agent, launch: Launch) -> MemberCommand:
    try:
        tool = _accounts.get_tool(agent.tool)
        program, prefix = _launchers.command_prefix(_launchers.target(agent, tool, home))
        command = _native_command(str(program), [*prefix, *launch.args])
    except (_accounts.AccountError, _launchers.LauncherError) as error:
        raise ValueError("could not prepare the worker member") from error
    env = _environment(home) | {
        "TZ": "UTC",
        "LEGION_ROLE": "member",
        "LEGION_TASK": str(run / _exchange_archive.INPUT_BRIEF),
        "LEGION_PRIVATE_CHECKOUT": "1",
        tool.config_env: str(_home.resolve_directory(_home.home_path(agent.config_dir, home))),
    }
    inbox = run / INBOX
    if inbox.is_dir() and _home.owner_path_safe(inbox, run):
        env["LEGION_INBOX"] = str(inbox)
    return MemberCommand(tool.id, command, env)


@contextmanager
def _member_scope(home: Path, directory: Path, account: str) -> Iterator[Callable[[Launch], MemberCommand]]:
    try:
        account_state, verified = worker_account(home, account)
    except (_settings_io.SettingsError, RemoteRefusalError, OSError, ValueError):
        verified = None
        account_state = "mismatch"
    if account_state != "ok" or verified is None:
        raise RunRefusalError("account is not a stock worker account in its own folder")
    yield partial(_prepare, home, directory, verified)


def _context(home: Path) -> RunContext:
    return RunContext(_home.run_folder(home) / "remote", home, partial(_supervisor_command, home), partial(_member_scope, home))


def main(argv: Sequence[str], *, home: Path | None = None) -> int:
    try:
        if len(argv) < 2 or not re.fullmatch(_PROTOCOL, argv[1]):
            raise RemoteRefusalError("invalid worker verb or operands")
        protocol = int(argv[1])
        if protocol != _exchange_archive.EXCHANGE_PROTOCOL:
            raise RemoteRefusalError(f"exchange protocol {protocol} expected, worker speaks {_exchange_archive.EXCHANGE_PROTOCOL}; update Legion on the side that is older.")
        verb = argv[0]
        fields = _OPERANDS.get(verb)
        if fields is None or len(argv) != len(fields) + 1 or any(not re.fullmatch(_PATTERNS[field], value) for field, value in zip(fields[1:], argv[2:], strict=True)):
            raise RemoteRefusalError("invalid worker verb or operands")
        operands = dict(zip(fields[1:], argv[2:], strict=True))
        if _lifetime.administrator():
            raise RemoteRefusalError("Legion does not run as an administrator on a worker; use a dedicated login.")
        if sys.platform not in _OS:
            raise RemoteRefusalError("this worker operating system is not supported")
        home = _home.full_path(_home.legion_home(home))
        context = _context(home)
        identity_file = _identity_file(context.base, home)
        if verb == "hello":
            print(json.dumps({"protocol": protocol, "os": _OS[sys.platform], "root": str(context.base), "identity": _read_identity(identity_file)}))
        elif verb == "enroll":
            print(_enroll(identity_file))
        else:
            identity = _read_identity(identity_file)
            expected = UNENROLLED if verb == "account" and identity is None else identity
            if operands["identity"] != expected:
                raise RemoteRefusalError("worker identity does not match")
            if verb in _ACCOUNT_VERBS:
                return _account(home, verb, operands["account"], operands.get("tool"))
            run_entry(context, verb, operands["token"], tuple(argv[4:]), sys.stdin.buffer, sys.stdout.buffer)
            sys.stdout.buffer.flush()
        return 0
    except (RemoteRefusalError, RunRefusalError) as error:
        print(error)
    except _launchers.StockProgramMissingError as error:
        print(f"the {error.tool} program is not installed on this worker")
    except (_accounts.AccountError, _launchers.LauncherError, _settings_io.SettingsError, OSError, ValueError):
        print("could not complete the worker request")
    return 2


if __name__ == "__main__":
    supervise(_context(Path(sys.argv[1])), sys.argv[2], sys.argv[3])
