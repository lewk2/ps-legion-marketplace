# Start an overseer or member in its own account's config folder and track the run.

import json
import os
import signal
import subprocess
import sys
import threading
from collections.abc import Callable, Mapping
from contextlib import nullcontext, suppress
from dataclasses import dataclass
from itertools import takewhile
from pathlib import Path
from typing import IO, Optional
from uuid import uuid4

import psutil

from legion.core import _process, _settings_io, _stop_event
from legion.core._home import full_path
from legion.core._launch_record import LAUNCH_ID, launch_path, publish_launch
from legion.core._line_stream import LineStream
from legion.core._run import (
    _cmd_line,
    is_member,
)
from legion.core._settings_models import Agent
from legion.core._session_id import reported_session_id, valid_session_id
from legion.core._skill_limits import OutputReader, load_output_stream
from legion.services.accounts._account_command import account_command
from legion.services.accounts._launchers import LauncherError
from legion.services.foundry._az import AzAccessToken, check_token
from legion.services.foundry.copilot import write_provider


# True when this process is in the terminal's foreground group: a Ctrl+C typed there reached the account's program too.
def _foreground() -> bool:
    if sys.platform == "win32":
        return False
    try:
        with open("/dev/tty", "rb") as terminal:
            return os.tcgetpgrp(terminal.fileno()) == os.getpgrp()
    except OSError:
        return False


READER_SECONDS = 5
UPDATE_STOP = "legion: stopped for an update; continue from the handoff afterwards"


@dataclass(frozen=True)
class LaunchResult:
    code: int
    session_id: str | None
    stop_reason: str | None


# Copies what the account's program prints to ours unchanged, and keeps the first session id it printed.
def _copy(stream: IO[bytes], sink: IO[bytes], session: list[str], stdout_reader: OutputReader | None) -> None:
    if stdout_reader is not None:
        LineStream(stream, lambda line: stdout_reader.read((line,), sink)).copy(final=True)
        return
    for line in stream:
        sink.write(line)
        sink.flush()
        if not session and (session_id := reported_session_id(line.decode("utf-8", errors="replace"))):
            session.append(session_id)


# The stop event ends the account's process tree by pid.
def _end_child(child: psutil.Process | None, reason: str) -> None:
    print(reason, file=sys.stderr, flush=True)
    if child is not None:
        try:
            _process.end_tree(child)
        except psutil.Error as error:
            print(f"legion: could not stop the account process tree: {error}", file=sys.stderr, flush=True)


# On POSIX a SIGINT or SIGTERM sent to legion's own process is passed on.
def _wait(child: "subprocess.Popen[bytes]") -> int:
    def forward(number: int, _frame: object) -> None:
        if number == signal.SIGINT and _foreground():
            return
        with suppress(ProcessLookupError):
            child.send_signal(number)

    names = [signal.SIGINT, signal.SIGTERM] if sys.platform != "win32" else []
    previous = {number: signal.signal(number, forward) for number in names}
    try:
        while True:
            try:
                code = child.wait()
                # A tool killed by a signal gives -signal; a shell reports 128 + signal.
                return 128 - code if code < 0 else code
            except KeyboardInterrupt:
                if sys.platform != "win32":
                    raise
    finally:
        for number, handler in previous.items():
            signal.signal(number, handler)


def _launch_settings(tool: str, arguments: list[str], child_env: dict[str, str], home: Path, *, overseer: bool, member: bool, launch_id: str) -> tuple[list[str], Path | None]:
    child_env.pop(LAUNCH_ID, None)
    mode = arguments[0].partition("=")[0] if arguments else ""
    interactive_modes = {
        "claude": ("--resume", "-r", "--continue", "-c"),
        "codex": ("resume", "--"),
        "copilot": ("--resume", "--continue", "-i", "--interactive"),
    }[tool]
    noninteractive = {"--help", "-h", "--version", "-V"}
    noninteractive.update(("app-server", "mcp-server", "exec", "review") if tool == "codex" else ("--print", "-p"))
    options = takewhile(lambda word: word != "--", arguments)
    if member or not (overseer or not mode or mode in interactive_modes) or noninteractive.intersection(options):
        return arguments, None
    child_env[LAUNCH_ID] = launch_id or uuid4().hex
    if tool == "codex":
        # The app server may have been started by a different client.
        child_env["LEGION_HOME"] = str(full_path(home))
        # The shell policy does not apply to MCP. The per-launch config takes precedence over the plugin declaration.
        overrides = {
            **{f"shell_environment_policy.set.{name}": child_env[name] for name in (LAUNCH_ID, "LEGION_HOME")},
            "mcp_servers.legion.command": "legion",
            "mcp_servers.legion.args": ["mcp"],
            **{f"mcp_servers.legion.env.{name}": child_env[name] for name in (LAUNCH_ID, "LEGION_HOME")},
        }
        settings = [word for key, value in overrides.items() for word in ("-c", f"{key}={json.dumps(value, ensure_ascii=False)}")]
        arguments = [*settings, *arguments]
    return arguments, launch_path(home, child_env[LAUNCH_ID])


def _finish_session(child: "subprocess.Popen[bytes]", stdout_reader: OutputReader | None, *, private: bool) -> tuple[int, str | None]:
    session: list[str] = []
    readers: list[threading.Thread] = []
    for stream, sink in ((child.stdout, sys.stdout), (child.stderr, sys.stderr)):
        if stream is not None:
            reader = threading.Thread(target=_copy, args=(stream, sink.buffer, session, stdout_reader if sink is sys.stdout else None), daemon=True)
            reader.start()
            readers.append(reader)
    code = _wait(child)
    for reader in readers:
        reader.join(READER_SECONDS)
    session_id = session[0] if session else None
    if stdout_reader:
        if stdout_reader.result:
            result = stdout_reader.result
            sys.stdout.buffer.write((result if result.endswith("\n") else result + "\n").encode("utf-8"))
            sys.stdout.buffer.flush()
        reported = stdout_reader.session_id
        session_id = reported if reported and (not private or valid_session_id(reported)) else None
    if session_id:
        print(f"legion: session id {session_id}", file=sys.stderr, flush=True)
    return code, session_id


# Runs the account in this terminal and returns its exit code; Ctrl+C goes to the account's program, not to legion.
# While it runs, this process is registered for the stop event. When the program prints a session id, it is repeated
# on stderr at the end, so the overseer can record it and resume the session later.
def run_account(
    account: str,
    arguments: list[str],
    home: Path,
    *,
    cwd: Optional[Path] = None,
    environment: Optional[Mapping[str, str]] = None,
    guardian: str = "",
    launch_id: str = "",
    channels: Mapping[str, Path] | None = None,
    before_start: Callable[[dict[str, str]], None] | None = None,
) -> int:
    result = run_account_result(account, arguments, home, cwd=cwd, environment=environment, launch_id=launch_id, guardian=guardian, channels=channels, before_start=before_start)
    return 0 if result.stop_reason else result.code


def run_account_result(
    account: str | Agent,
    arguments: list[str],
    home: Path,
    *,
    cwd: Path | None = None,
    environment: Mapping[str, str] | None = None,
    launch_id: str = "",
    token_check: Callable[[], AzAccessToken] = check_token,
    guardian: str = "",
    channels: Mapping[str, Path] | None = None,
    before_start: Callable[[dict[str, str]], None] | None = None,
) -> LaunchResult:
    agent = account if isinstance(account, Agent) else next((item for item in _settings_io.load(home).agents if item.id == account), None)
    if agent is None:
        raise LauncherError(f"unknown account '{account}'")
    command = account_command(agent, home, channels=channels, token_check=token_check)
    child_env = command.environment(environment)
    member = is_member(child_env)
    arguments, launch = _launch_settings(agent.tool, arguments, child_env, home, overseer=bool(guardian), member=member, launch_id=launch_id)
    registration = (agent.tool, agent.id, "member") if member else (agent.tool, agent.id)
    reader = load_output_stream(agent.tool) if member else None
    stdout_reader = reader.for_arguments(arguments) if reader else None
    path = command.provider_file[0] if command.provider_file else None
    ready = threading.Event()
    identity: psutil.Process | None = None
    stop_lock = threading.Lock()
    stop_reason: str | None = None
    launch_id = launch.stem if launch is not None else launch_id

    def stop() -> None:
        nonlocal stop_reason
        with stop_lock:
            if stop_reason is not None:
                return
            stop_reason = UPDATE_STOP
        _end_child(identity, stop_reason)

    def stop_after_start() -> None:
        ready.wait()
        stop()

    def stop_before_start() -> bool:
        if _stop_event.stop_raised(home, pid=os.getpid()):
            stop()
            return True
        return False

    tracking = nullcontext() if guardian else _stop_event.registered(home, account=registration, launch_id="" if member else launch_id)
    try:
        with tracking, _stop_event.watching(home, stop_after_start, wait_for_stop=True):
            try:
                if command.provider_file:
                    write_provider(*command.provider_file)
                if command.notice:
                    print(command.notice, flush=True)
                words = command.words(arguments)
                batch = sys.platform == "win32" and command.program.suffix.lower() in (".cmd", ".bat")
                line = _cmd_line(words) if batch else words
                stdout = None if sys.stdout.isatty() and stdout_reader is None else subprocess.PIPE
                stderr = None if sys.stderr.isatty() and not (member and agent.provider is None) else subprocess.PIPE
                if launch is not None and not guardian:
                    publish_launch(launch, agent.tool, agent.id, guardian="", repo=cwd, channel="")
                if stop_before_start():
                    return LaunchResult(0, None, stop_reason)
                if before_start is not None:
                    before_start(child_env)
                if stop_before_start():
                    return LaunchResult(0, None, stop_reason)
                child = subprocess.Popen(line, cwd=cwd, env=child_env, stdout=stdout, stderr=stderr)
                with suppress(psutil.Error, OSError):
                    identity = psutil.Process(child.pid)
            finally:
                ready.set()
            code, session_id = _finish_session(child, stdout_reader, private=child_env.get("LEGION_PRIVATE_CHECKOUT") == "1")
        return LaunchResult(code, session_id, stop_reason)
    finally:
        if launch is not None and not guardian:
            launch.unlink(missing_ok=True)
        if path is not None:
            path.unlink(missing_ok=True)
