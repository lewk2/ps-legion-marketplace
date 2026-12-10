# The one builder of every ssh call to a worker: fixed options, the effective config check, plain-word operands.

import os
import re
import shutil
import subprocess
import sys
import time
from dataclasses import dataclass
from typing import Literal

from legion.core._run import hidden_creation_flags
from legion.core._settings_models import NAME_PATTERN

Failure = Literal["host key not trusted", "cannot connect", "legion not found", "ssh failed"]

CONNECT_SECONDS = 15
CONFIG_SECONDS = 15
# Everything after the alias is one of these words; all other data travels on stdin.
WORD = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]*")
_WORKER = re.compile(NAME_PATTERN)
# What `ssh -G` may print for each setting once Legion's own options are applied; a setting that is absent is fine.
# The fixed options override these in the config, so only a value they cannot override is refused.
_ACCEPTED = {
    "forwardagent": ("no",),
    "forwardx11": ("no",),
    "controlmaster": ("false",),
    "controlpath": ("none",),
    "permitlocalcommand": ("no",),
    "remotecommand": ("none",),
    "updatehostkeys": ("false",),
}
# Nothing overrides these, so any value is refused. Forwardings are cleared by ClearAllForwardings.
_REFUSED_WHEN_SET = ("setenv", "sendenv", "localcommand", "localforward", "remoteforward", "dynamicforward")
_NAMES = {
    "setenv": "SetEnv",
    "sendenv": "SendEnv",
    "localcommand": "LocalCommand",
    "localforward": "LocalForward",
    "remoteforward": "RemoteForward",
    "dynamicforward": "DynamicForward",
    "forwardagent": "ForwardAgent",
    "forwardx11": "ForwardX11",
    "controlmaster": "ControlMaster",
    "controlpath": "ControlPath",
    "permitlocalcommand": "PermitLocalCommand",
    "remotecommand": "RemoteCommand",
    "updatehostkeys": "UpdateHostKeys",
}
_FIXED_OPTIONS = (
    "BatchMode=yes",
    "StrictHostKeyChecking=yes",
    "UpdateHostKeys=no",
    "ForwardAgent=no",
    "ForwardX11=no",
    "ClearAllForwardings=yes",
    "GSSAPIDelegateCredentials=no",
    "ControlMaster=no",
    "ControlPath=none",
    "PermitLocalCommand=no",
    "RemoteCommand=none",
    "RequestTTY={}",
    f"ConnectTimeout={CONNECT_SECONDS}",
    "ServerAliveInterval=15",
    "ServerAliveCountMax=4",
)
_CONNECTION_FAILED = 255
_MISSING_PROGRAM = ("not found", "not recognized")
_DEADLINE = "worker {worker} did not answer before the SSH deadline."


def _options(terminal: str) -> list[str]:
    return [item for option in _FIXED_OPTIONS for item in ("-o", option.format(terminal))]


class WorkerError(Exception):
    pass


@dataclass(frozen=True)
class Call:
    command: list[str]
    environment: dict[str, str]


@dataclass(frozen=True)
class Reply:
    code: int
    out: bytes
    # Set when ssh or the worker's shell failed before a Legion verb answered; `out` is then not a verb reply.
    failure: Failure | None


def environment() -> dict[str, str]:
    names = ["PATH", "HOME", "SSH_AUTH_SOCK"]
    if sys.platform == "win32":
        names += ["USERPROFILE", "SYSTEMROOT"]
    return {name: os.environ[name] for name in names if name in os.environ}


def _program(env: dict[str, str]) -> str:
    # On Windows only the OpenSSH `ssh.exe`; a batch file would run through cmd.exe.
    program = shutil.which("ssh.exe" if sys.platform == "win32" else "ssh", path=env.get("PATH"))
    if program is None:
        raise WorkerError("ssh is not installed; install the OpenSSH client first.")
    return program


def _checked_worker(worker: str) -> str:
    if not _WORKER.fullmatch(worker):
        raise WorkerError(f"worker '{worker}' is not a valid worker name.")
    return worker


def classify(code: int, stderr: bytes) -> Failure | None:
    # The text is read for its class and dropped; the caller never sees it.
    text = stderr.decode("utf-8", errors="replace").lower()
    if code == _CONNECTION_FAILED:
        return "host key not trusted" if "host key verification failed" in text or "identification has changed" in text else "cannot connect"
    if code != 0 and "legion" in text and any(phrase in text for phrase in _MISSING_PROGRAM):
        return "legion not found"
    return None


def _run_process(call: Call, worker: str, *, timeout: float, deadline: float | None, stdin: bytes | None = None) -> subprocess.CompletedProcess[bytes]:
    deadline_limits_wait = False
    if deadline is not None:
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            raise WorkerError(_DEADLINE.format(worker=worker))
        if remaining <= timeout:
            timeout = remaining
            deadline_limits_wait = True
    try:
        return subprocess.run(
            call.command,
            stdin=subprocess.DEVNULL if stdin is None else None,
            input=stdin,
            capture_output=True,
            env=call.environment,
            timeout=timeout,
            creationflags=hidden_creation_flags(),
            check=False,
        )
    except subprocess.TimeoutExpired:
        if deadline_limits_wait:
            raise WorkerError(_DEADLINE.format(worker=worker)) from None
        raise


def check_config(worker: str, *, deadline: float | None = None) -> None:
    # `ssh -G` reads the effective config locally and never connects. It gets Legion's own options, so overrides are reflected.
    _checked_worker(worker)
    env = environment()
    try:
        command = [_program(env), "-G", "-T", *_options("no"), "--", worker]
        result = _run_process(Call(command, env), worker, timeout=CONFIG_SECONDS, deadline=deadline)
    except (OSError, subprocess.TimeoutExpired):
        raise WorkerError(f"worker {worker}: ssh failed to read your SSH config.") from None
    if result.returncode:
        raise WorkerError(f"worker {worker}: ssh failed to read your SSH config.")
    settings: dict[str, list[str]] = {}
    for line in result.stdout.decode("utf-8", errors="replace").splitlines():
        key, _, value = line.partition(" ")
        settings.setdefault(key.lower(), []).append(value.strip().lower())
    refused = [key for key in _REFUSED_WHEN_SET if key in settings]
    refused += [key for key, accepted in _ACCEPTED.items() if any(value not in accepted for value in settings.get(key, []))]
    if refused:
        # Only the setting's name is printed, never its value.
        raise WorkerError(f"worker {worker}: your SSH config sets {_NAMES[refused[0]]} for this host; remove it for Host {worker}.")


def connect(worker: str, verb: str, *operands: str, interactive: bool = False, deadline: float | None = None) -> Call:
    # The check and the word pattern run before ssh starts; an interactive call is the same line with a terminal.
    _checked_worker(worker)
    words = [verb, *operands]
    for word in words:
        if not WORD.fullmatch(word):
            raise WorkerError(f"worker {worker}: refused to send an operand that is not a plain word.")
    check_config(worker, deadline=deadline)
    env = environment()
    terminal = "force" if interactive else "no"
    options = ["-t" if interactive else "-T", *_options(terminal)]
    return Call([_program(env), *options, "--", worker, "legion", "_remote", *words], env)


def run(worker: str, verb: str, *operands: str, stdin: bytes = b"", timeout: float, deadline: float | None = None) -> Reply:
    call = connect(worker, verb, *operands, deadline=deadline)
    try:
        result = _run_process(call, worker, timeout=timeout, deadline=deadline, stdin=stdin)
    except (OSError, subprocess.TimeoutExpired):
        return Reply(_CONNECTION_FAILED, b"", "ssh failed")
    return Reply(result.returncode, result.stdout, classify(result.returncode, result.stderr))
