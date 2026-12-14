# The one builder of every ssh call to a worker: fixed options, the effective config check, plain-word operands.

import os
import base64
import re
import shutil
import subprocess
import sys
import time
from collections.abc import Callable
from dataclasses import dataclass
from io import BytesIO
from typing import Literal

from legion.core._exchange_archive import EXCHANGE_TOOLS
from legion.core._run import TransferLimitError, hidden_creation_flags, receive_bytes
from legion.core._settings_models import NAME_PATTERN, WorkerSystem

Failure = Literal["host key not trusted", "cannot connect", "connection timeout", "legion not found", "ssh failed", "ssh timeout", "bootstrap timeout"]

CONNECT_SECONDS = 15
CONFIG_SECONDS = 15
_PROBE_SECONDS = 30  # Give OpenSSH time to report its own connection timeout first.
BOOTSTRAP_LIMIT = 1024 * 1024
# Everything after the alias is one of these words; all other data travels on stdin.
WORD = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]*")
_WORKER = re.compile(NAME_PATTERN)
# Refuse these if they remain in the effective config after applying the fixed options.
_REFUSED_WHEN_SET = ("setenv", "localcommand", "localforward", "remoteforward", "dynamicforward")
_NAMES = {
    "setenv": "SetEnv",
    "sendenv": "SendEnv",
    "localcommand": "LocalCommand",
    "localforward": "LocalForward",
    "remoteforward": "RemoteForward",
    "dynamicforward": "DynamicForward",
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
_CONNECTION_TIMEOUT = re.compile(r"connection timed out|connect to host .+: operation timed out|connection to .+ port [0-9]+ timed out")
_MISSING_PROGRAM = ("not found", "not recognized", "no such file or directory")
_DEADLINE = "worker {worker} did not answer before the SSH deadline."
_NETWORK = "Check network reachability, the firewall and the worker's SSH service."
_PROGRAM: dict[WorkerSystem, str] = {"windows": r".local\bin\legion.exe", "linux": ".local/bin/legion", "macos": ".local/bin/legion"}
_POSIX_PROBE = r"""printf 'legion-os %s\n' "$(uname -s)"; git --version"""
_POSIX_MARKERS: dict[bytes, WorkerSystem] = {b"legion-os Linux": "linux", b"legion-os Darwin": "macos"}
_WINDOWS_PROBE = rf"""
Write-Output 'legion-os Windows'
if (Test-Path -LiteralPath '{_PROGRAM["windows"]}' -PathType Leaf -ErrorAction Stop) {{
    Write-Output 'legion-launcher present'
}} else {{
    Write-Output 'legion-launcher absent'
}}
"""
_POWERSHELL = ("powershell.exe", "-NoProfile", "-NonInteractive", "-EncodedCommand")
_ENCODED_WINDOWS_PROBE = base64.b64encode(_WINDOWS_PROBE.encode("utf-16-le")).decode("ascii")
_GIT_MARKER = re.compile(rb"git version ([0-9]{1,9}(?:\.[0-9]{1,9}){1,4}(?:\.windows\.[0-9]{1,9})?)(?: \(Apple Git-[0-9.]+\))?")
_SYSTEM_MARKER = re.compile(rb"legion-os [!-~]{1,64}")
_PROBE_NOISE = "worker {w}: this login prints text on every SSH connection, which breaks file transfer; silence its shell startup files for non-interactive sessions, then run this again."
# The remote shell sees only this constant command. Read the whole frame before
# creating a script block, so a broken SSH connection cannot run a prefix.
_LOADER = r"""
$ErrorActionPreference = 'Stop'
[Console]::InputEncoding = [Text.Encoding]::UTF8
$header = [Console]::ReadLine()
if ($header -cnotmatch '\A([0-9a-f]{32}) (enroll|verify) (-|claude(?:,codex)?(?:,copilot)?|codex(?:,copilot)?|copilot) (release|main)\z') { exit 1 }
$parameters = @{Identity=$Matches[1]; Intent=$Matches[2]; Ref=$Matches[4]}
if ($Matches[3] -ne '-') { $parameters.Tool = $Matches[3].Split(',') }
$script = [Text.StringBuilder]::new()
while ($null -ne ($line = [Console]::ReadLine())) {
    if ($line -ceq 'legion-payload end') {
        if ($null -ne [Console]::ReadLine()) { exit 1 }
        try {
            & ([ScriptBlock]::Create($script.ToString())) @parameters
            exit 0
        } catch [System.Management.Automation.PSSecurityException] {
            [Console]::WriteLine('legion-step policy refused')
            exit 1
        } catch { exit 1 }
    }
    [void]$script.Append($line + "`n")
}
exit 1
"""
_ENCODED_LOADER = base64.b64encode(_LOADER.encode("utf-16-le")).decode("ascii")
FAILURES = {
    "host key not trusted": "worker {w}: the host key is not trusted; check it yourself with ssh {w}, then run this again.",
    "cannot connect": "worker {w}: cannot connect over ssh; check Host {w} in your SSH config and that ssh {w} connects without a prompt.",
    "connection timeout": "worker {w}: SSH connection timed out. " + _NETWORK,
    "legion not found": "worker {w}: Legion was not found at its worker path; run legion remote deploy {w}.",
    "ssh failed": "worker {w}: ssh failed; check Host {w} in your SSH config.",
    "ssh timeout": "worker {w}: The worker did not answer in time.",
    "bootstrap timeout": "worker {w}: Worker preparation timed out.",
}


def setup_failure(worker: str, step: str, failure: Failure) -> str:
    if failure == "ssh failed":
        return f"worker {worker}: SSH failed while {step}."
    if failure == "connection timeout":
        return f"worker {worker}: SSH connection timed out while {step}. {_NETWORK}"
    if failure == "ssh timeout":
        return f"worker {worker}: The worker did not answer in time while {step}. Run the same command again."
    return FAILURES[failure].format(w=worker)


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
    policy_blocked: bool = False


@dataclass(frozen=True)
class SystemProbe:
    system: WorkerSystem
    git_version: str | None = None
    launcher_present: bool | None = None


def require_system(worker: str, system: WorkerSystem | None) -> WorkerSystem:
    if system is None:
        raise WorkerError(f"worker {worker} was set up before deploy; run legion remote deploy {worker} once.")
    return system


def environment() -> dict[str, str]:
    names = ["PATH", "HOME", "SSH_AUTH_SOCK"]
    if sys.platform == "win32":
        names += ["USERPROFILE", "SYSTEMROOT", "PROGRAMDATA"]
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


def classify(code: int, stderr: bytes, *, system: WorkerSystem | None = None) -> Failure | None:
    # The text is read for its class and dropped; the caller never sees it.
    text = stderr.decode("utf-8", errors="replace").lower()
    if code == _CONNECTION_FAILED:
        if "host key verification failed" in text or "identification has changed" in text:
            return "host key not trusted"
        if _CONNECTION_TIMEOUT.search(text):
            return "connection timeout"
        return "cannot connect"
    if code == 127 and system in ("linux", "macos"):
        return "legion not found"
    if code != 0 and (text.strip() == "the system cannot find the path specified." or ("legion" in text and any(phrase in text for phrase in _MISSING_PROGRAM))):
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
    refused = set()
    for line in result.stdout.decode("utf-8", errors="replace").splitlines():
        key, _, value = line.partition(" ")
        key = key.lower()
        # The stock locale patterns match nothing in the environment Legion gives SSH.
        if key in _REFUSED_WHEN_SET or (key == "sendenv" and set(value.split()) - {"LANG", "LC_*"}):
            refused.add(key)
    for key in (*_REFUSED_WHEN_SET, "sendenv"):
        if key in refused:
            # Only the setting's name is printed.
            raise WorkerError(f"worker {worker}: your SSH config sets {_NAMES[key]} for this host; check the host and system SSH config and remove the setting.")


def connect(worker: str, system: WorkerSystem | None, verb: str, *operands: str, interactive: bool = False, deadline: float | None = None) -> Call:
    # The check and the word pattern run before ssh starts; an interactive call is the same line with a terminal.
    _checked_worker(worker)
    program = _PROGRAM[require_system(worker, system)]
    words = [verb, *operands]
    for word in words:
        if not WORD.fullmatch(word):
            raise WorkerError(f"worker {worker}: refused to send an operand that is not a plain word.")
    check_config(worker, deadline=deadline)
    return _call(worker, program, "_remote", *words, interactive=interactive)


def _call(worker: str, *words: str, interactive: bool = False) -> Call:
    env = environment()
    terminal = "force" if interactive else "no"
    options = ["-t" if interactive else "-T", *_options(terminal)]
    return Call([_program(env), *options, "--", worker, *words], env)


def run(worker: str, system: WorkerSystem | None, verb: str, *operands: str, stdin: bytes = b"", timeout: float, deadline: float | None = None) -> Reply:
    call = connect(worker, system, verb, *operands, deadline=deadline)
    return _run(call, worker, stdin=stdin, timeout=timeout, deadline=deadline, system=system)


def _run(call: Call, worker: str, *, stdin: bytes = b"", timeout: float, deadline: float | None = None, system: WorkerSystem | None = None) -> Reply:
    try:
        result = _run_process(call, worker, timeout=timeout, deadline=deadline, stdin=stdin)
    except subprocess.TimeoutExpired:
        return Reply(_CONNECTION_FAILED, b"", "ssh timeout")
    except OSError:
        return Reply(_CONNECTION_FAILED, b"", "ssh failed")
    return _reply(result.returncode, result.stdout, result.stderr, system)


def _reply(code: int, out: bytes, stderr: bytes, system: WorkerSystem | None = None) -> Reply:
    policy_blocked = any(marker in stderr.lower() for marker in (b"pssecurityexception", b"blocked by group policy", b"methodinvocationnotsupportedinconstrainedlanguage"))
    return Reply(code, out, classify(code, stderr, system=system), policy_blocked)


def send_bootstrap(worker: str, system: WorkerSystem, script: str, identity: str, intent: str, tools: list[str], ref: str, *, progress: Callable[[bytes], None] | None = None) -> Reply:
    if not re.fullmatch(r"[0-9a-f]{32}", identity) or intent not in ("enroll", "verify") or ref not in ("release", "main") or set(tools).difference(EXCHANGE_TOOLS):
        raise WorkerError(f"worker {worker}: refused to send an operand that is not a plain word.")
    check_config(worker)
    tools = sorted(set(tools))
    if system == "windows":
        command = [*_POWERSHELL, _ENCODED_LOADER]
        payload = f"{identity} {intent} {','.join(tools) or '-'} {ref}\n{script.rstrip(chr(10))}\nlegion-payload end\n"
    else:
        command = ["sh", "-s", "--", "--identity", identity, "--intent", intent]
        for tool in tools:
            command.extend(["--tool", tool])
        if ref == "main":
            command.append("--main")
        payload = script
    call = _call(worker, *command)
    output = BytesIO()
    try:
        code, stderr = receive_bytes(
            call.command,
            call.environment,
            output,
            limit=BOOTSTRAP_LIMIT,
            timeout=1800,
            label="worker preparation",
            stdin=payload.encode("utf-8"),
            progress=progress,
        )
    except subprocess.TimeoutExpired:
        return Reply(_CONNECTION_FAILED, b"", "bootstrap timeout")
    except (TransferLimitError, OSError):
        return Reply(_CONNECTION_FAILED, b"", "ssh failed")
    return _reply(code, output.getvalue(), stderr)


def probe(worker: str) -> SystemProbe:
    check_config(worker)
    reply = _run(_call(worker, _POSIX_PROBE), worker, timeout=_PROBE_SECONDS)
    if reply.code == _CONNECTION_FAILED:
        raise WorkerError(setup_failure(worker, "checking the worker operating system", reply.failure or "ssh failed"))
    lines = reply.out.splitlines()
    if any(not _SYSTEM_MARKER.fullmatch(line) and not _GIT_MARKER.fullmatch(line) for line in lines):
        raise WorkerError(_PROBE_NOISE.format(w=worker))
    git = next((match[1].decode("ascii") for line in lines if (match := _GIT_MARKER.fullmatch(line))), None)
    for line in lines:
        if (system := _POSIX_MARKERS.get(line)) is not None:
            return SystemProbe(system, git)
    reply = _run(_call(worker, *_POWERSHELL, _ENCODED_WINDOWS_PROBE), worker, timeout=_PROBE_SECONDS)
    if reply.code == _CONNECTION_FAILED:
        raise WorkerError(setup_failure(worker, "checking the worker operating system", reply.failure or "ssh failed"))
    lines = reply.out.splitlines()
    if reply.code == 0 and len(lines) == 2 and lines[0] == b"legion-os Windows" and lines[1] in (b"legion-launcher present", b"legion-launcher absent"):
        return SystemProbe("windows", git, launcher_present=lines[1] == b"legion-launcher present")
    if any(lines):
        raise WorkerError(_PROBE_NOISE.format(w=worker))
    raise WorkerError(f"worker {worker}: Legion supports Windows, Linux and macOS workers with the default SSH shell; this one answered as neither.")
