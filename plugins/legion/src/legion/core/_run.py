# Run commands with stdin closed, with live output or captured output and a timeout.

import ctypes
import os
import re
import shlex
import signal
import subprocess
import sys
import sysconfig
import time
from collections.abc import Callable, Mapping, Sequence
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager, suppress
from contextvars import ContextVar
from ctypes import wintypes
from pathlib import Path, PurePath, PurePosixPath
from threading import Event, Thread, Timer
from typing import IO, Iterator, Optional

from pydantic import BaseModel, ConfigDict

from legion.core._home import resolve_directory, same_path
from legion.core._settings_models import ToolDescriptor
from legion.core._validate import identity_controls

# After a timeout kill, how long to wait for the pipes to close; a process that left the tree can hold them.
DRAIN_SECONDS = 5
GUEST_CONFIG_ROOT = PurePosixPath("/opt/legion")
GUEST_BIN = "/usr/local/bin"
GUEST_UID = 1000


class CommandTimeoutError(Exception):
    pass


class TransferLimitError(Exception):
    pass


def display_command(words: Sequence[str]) -> str:
    return subprocess.list2cmdline(words) if sys.platform == "win32" else shlex.join(words)


def terminal_accepts(arguments: Sequence[str]) -> bool:
    # Terminal interprets literal semicolons as command separators.
    return all(";" not in argument for argument in arguments)


def hidden_creation_flags() -> int:
    return subprocess.CREATE_NO_WINDOW if sys.platform == "win32" else 0


def is_member(environment: Mapping[str, str]) -> bool:
    return environment.get("LEGION_ROLE", "").lower() == "member" or bool(environment.get("LEGION_TASK"))


def launch_environment() -> dict[str, str]:
    environment = os.environ.copy()
    environment.pop("VIRTUAL_ENV", None)
    environment.pop("__PYVENV_LAUNCHER__", None)
    environment.pop("UV_PROJECT_ENVIRONMENT", None)
    environment.pop("LEGION_BOOTSTRAP_PATH", None)
    if sys.prefix != sys.base_prefix and "PATH" in environment:
        scripts = resolve_directory(Path(sysconfig.get_path("scripts")))
        environment["PATH"] = os.pathsep.join(entry for entry in environment["PATH"].split(os.pathsep) if not entry or not same_path(resolve_directory(Path(entry)), scripts))
    return environment


def tool_environment(
    inherited: Mapping[str, str],
    tool: ToolDescriptor | None,
    *,
    clear: Sequence[str] = (),
    empty_config: PurePath | None = None,
    probe: PurePath | None = None,
    account_probe: bool = False,
    guest: bool = False,
) -> dict[str, str]:
    names, prefixes = identity_controls(account_probe=account_probe)
    names.add("LEGION_BOOTSTRAP_PATH")
    names.update(name.upper() for name in clear)
    defaults: dict[str, str] = {}
    if probe is not None:
        names.update(("BASH_ENV", "ENV", "NODE_OPTIONS", "GIT_DIR", "GIT_WORK_TREE", "GIT_ASKPASS", "SSH_ASKPASS"))
        defaults.update(CI="1", GIT_TERMINAL_PROMPT="0", GIT_CEILING_DIRECTORIES=str(probe.parent), GIT_CONFIG_NOSYSTEM="1")
        if account_probe:
            defaults.update(GH_CONFIG_DIR=str(probe), GH_PROMPT_DISABLED="1")
    if tool is not None and (policy := tool.identity_environment) is not None:
        # Guest members receive approved grants. Tools with a separate identity directory still isolate that login.
        if not account_probe and (not guest or policy.config_variable):
            prefixes = tuple(policy.prefixes)
        if guest:
            defaults.update(policy.guest_defaults)
            empty_config = GUEST_CONFIG_ROOT / policy.directory if policy.directory else empty_config
        if probe is not None:
            defaults.update(policy.probe_defaults)
        if policy.config_variable and (scratch := empty_config or probe) is not None:
            defaults[policy.config_variable] = str(scratch)
    names.update(defaults)
    return {name: value for name, value in inherited.items() if name.upper() not in names and not name.upper().startswith(prefixes)} | defaults


class RunResult(BaseModel):
    model_config = ConfigDict(frozen=True)

    exit_code: int
    output: str
    error: str
    timed_out: bool


_command_limit: ContextVar[float | None] = ContextVar("command_limit", default=None)


# Bound each child command and keep its raw output away from progress callbacks.
@contextmanager
def bound_commands(seconds: float) -> Iterator[None]:
    token = _command_limit.set(seconds)
    try:
        yield
    finally:
        _command_limit.reset(token)


def _native_command(command: str, arguments: Sequence[str]) -> str | list[str]:
    words = [command, *arguments]
    if sys.platform == "win32" and Path(command).suffix.lower() in {".cmd", ".bat"}:
        return _cmd_line(words)
    return words


def run_foreground(command: str, arguments: Sequence[str]) -> int:
    # Keep the terminal on stdout and stderr so the program can draw its own progress.
    return subprocess.run(_native_command(command, arguments), stdin=subprocess.DEVNULL, check=False).returncode


def _start_command(command: str, arguments: Sequence[str], env: Mapping[str, str] | None, cwd: Path | None, live: bool, bounded: bool, stdin: IO[bytes] | None) -> subprocess.Popen[bytes]:
    if env is None and "LEGION_BOOTSTRAP_PATH" in os.environ:
        env = os.environ.copy()
        del env["LEGION_BOOTSTRAP_PATH"]
    return subprocess.Popen(
        _native_command(command, arguments),
        stdin=subprocess.DEVNULL if stdin is None else stdin,
        stdout=subprocess.PIPE,
        stderr=subprocess.DEVNULL if bounded else (subprocess.STDOUT if live else subprocess.PIPE),
        bufsize=0 if bounded else -1,
        env=env,
        cwd=cwd,
        start_new_session=sys.platform != "win32",
        # Suspended until it is in the job, so no process it starts can escape the timeout.
        creationflags=hidden_creation_flags() | (_CREATE_SUSPENDED if sys.platform == "win32" else 0),
    )


def _bounded_stdout(process: subprocess.Popen[bytes], job: int | None, limit: int, timeout: float | None) -> RunResult:
    if timeout is None or limit < 1:
        raise ValueError("Bounded stdout requires a timeout and a positive byte limit")
    assert process.stdout is not None
    stream = process.stdout
    output = bytearray()

    def read() -> None:
        try:
            while len(output) <= limit and (chunk := stream.read(limit + 1 - len(output))):
                output.extend(chunk)
        except OSError:
            output.clear()

    deadline = time.monotonic() + timeout
    reader = Thread(target=read, daemon=True)
    reader.start()
    try:
        reader.join(timeout)
        if not reader.is_alive() and len(output) <= limit:
            code = process.wait(timeout=max(0, deadline - time.monotonic()))
            return RunResult(exit_code=code, output=_text(bytes(output)), error="", timed_out=False)
        timed_out = reader.is_alive()
    except subprocess.TimeoutExpired:
        timed_out = True
    finally:
        if len(output) > limit or process.poll() is None or reader.is_alive():
            _kill_tree(process, job)
            process.wait()
        stream.close()
    if timed_out and _command_limit.get() is not None:
        raise CommandTimeoutError("Child command timed out")
    return RunResult(exit_code=-1, output="", error="", timed_out=timed_out)


# Return exit code -1 and timed_out when the timeout kills the process tree.
# A .cmd or .bat runs through cmd.exe with every character kept literal; a line break cannot pass and raises ValueError.
def run_command(
    command: str,
    arguments: Sequence[str],
    timeout: Optional[float] = None,
    env: Optional[Mapping[str, str]] = None,
    cwd: Optional[Path] = None,
    *,
    progress: Callable[[str], None] | None = None,
    stdout_limit: int | None = None,
    stdin: IO[bytes] | None = None,
) -> RunResult:
    limit = _command_limit.get()
    if limit is not None:
        timeout = limit if timeout is None else min(timeout, limit)
        progress = None
    if progress is not None and timeout is not None:
        raise ValueError("Live output requires a command without a timeout")
    # Small probes can cap stdout and discard stderr instead of capturing unbounded diagnostics.
    process = _start_command(command, arguments, env, cwd, progress is not None, stdout_limit is not None, stdin)
    job = None
    if sys.platform == "win32":
        try:
            job = _windows_job(process.pid)
        except OSError:
            process.kill()
            process.communicate()
            raise
    try:
        if stdout_limit is not None:
            return _bounded_stdout(process, job, stdout_limit, timeout)
        if progress is not None:
            assert process.stdout is not None
            with process.stdout:
                for line in process.stdout:
                    progress(_text(line).rstrip("\r\n"))
            return RunResult(exit_code=process.wait(), output="", error="", timed_out=False)
        try:
            output, error = process.communicate(timeout=timeout)
            timed_out = False
        except subprocess.TimeoutExpired:
            _kill_tree(process, job)
            try:
                output, error = process.communicate(timeout=DRAIN_SECONDS)
            except subprocess.TimeoutExpired:
                # A descendant can still hold the pipes after the first stop; try the tree again.
                _kill_tree(process, job)
                try:
                    output, error = process.communicate(timeout=DRAIN_SECONDS)
                except subprocess.TimeoutExpired:
                    process.kill()
                    process.wait()
                    output, error = b"", b""
            timed_out = True
    except BaseException:
        _kill_tree(process, job)
        process.wait()
        raise
    finally:
        if job:
            _close_job(job)
    result = RunResult(exit_code=process.returncode if limit is not None or not timed_out else -1, output=_text(output), error=_text(error), timed_out=timed_out)
    if timed_out and limit is not None:
        raise CommandTimeoutError("Child command timed out")
    return result


def _read_diagnostic(stderr: IO[bytes]) -> bytes:
    prefix = stderr.read(4096)
    while stderr.read(65536):
        pass
    return prefix


def _write_input(pipe: IO[bytes], data: bytes) -> None:
    with suppress(BrokenPipeError), pipe:
        pipe.write(data)


def receive_bytes(
    command: list[str],
    environment: Mapping[str, str],
    destination: IO[bytes],
    *,
    limit: int,
    timeout: float,
    label: str,
    stdin: bytes | None = None,
    progress: Callable[[bytes], None] | None = None,
) -> tuple[int, bytes]:
    with (
        subprocess.Popen(
            _native_command(command[0], command[1:]),
            stdin=subprocess.PIPE if stdin is not None else subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            env=environment,
            start_new_session=sys.platform != "win32",
            creationflags=hidden_creation_flags() | (_CREATE_SUSPENDED if sys.platform == "win32" else 0),
        ) as process,
        ThreadPoolExecutor(max_workers=2 if stdin is not None else 1) as executor,
    ):
        assert process.stdout is not None
        assert process.stderr is not None
        try:
            job = _windows_job(process.pid) if sys.platform == "win32" else None
        except OSError:
            process.kill()
            raise
        timed_out = Event()

        def kill() -> None:
            with suppress(OSError):
                _kill_tree(process, job)

        def expire() -> None:
            timed_out.set()
            kill()

        timer = Timer(timeout, expire)
        timer.start()
        complete = False
        try:
            diagnostic = executor.submit(_read_diagnostic, process.stderr)
            writer = None
            if stdin is not None:
                assert process.stdin is not None
                writer = executor.submit(_write_input, process.stdin, stdin)
            remaining = limit
            read = process.stdout.readline if progress is not None else process.stdout.read
            while chunk := read(min(remaining + 1, 65536) if progress is None else remaining + 1):
                if len(chunk) > remaining:
                    raise TransferLimitError(f"{label} exceeds the transfer limit")
                destination.write(chunk)
                remaining -= len(chunk)
                if progress is not None and chunk.endswith(b"\n"):
                    progress(chunk)
            code = process.wait()
            stderr = diagnostic.result()
            if timed_out.is_set():
                raise subprocess.TimeoutExpired(command, timeout)
            if writer is not None:
                writer.result()
            complete = True
            return code, stderr
        finally:
            timer.cancel()
            timer.join()
            if not complete:
                kill()
            process.stdout.close()
            if job is not None:
                _close_job(job)


# cmd.exe reads the whole line: quotes keep & | < > ^ literal, /v:off keeps !, and %cd:~,% (an empty
# slice of a variable that always exists) stops %NAME% expansion. Backslashes before a quote are doubled for the C runtime.
def _cmd_line(parts: Sequence[str]) -> str:
    quoted = []
    for part in parts:
        if "\n" in part or "\r" in part:
            raise ValueError("cmd.exe cannot pass a line break in an argument")
        doubled = re.sub(r'(\\+)(?="|\Z)', r"\1\1", part)
        quoted.append('"' + doubled.replace('"', '""').replace("%", "%%cd:~,%") + '"')
    return f'"{os.environ.get("COMSPEC", "cmd.exe")}" /d /v:off /s /c "{" ".join(quoted)}"'


def _text(data: bytes) -> str:
    # Children (legion, uv, agent CLIs) write UTF-8; the console code page would garble it.
    return data.decode("utf-8", errors="replace")


def _kill_tree(process: subprocess.Popen[bytes], job: Optional[int]) -> None:
    # The job or process group still contains descendants after the original child exits.
    if sys.platform == "win32":
        if not job or not ctypes.WinDLL("kernel32").TerminateJobObject(ctypes.c_void_p(job), 1):
            process.kill()
        return
    # The child leads its own session, so its process group holds every descendant that did not leave it.
    try:
        os.killpg(process.pid, signal.SIGKILL)
    except ProcessLookupError:
        pass
    except PermissionError:
        if sys.platform == "darwin":
            # Darwin may refuse the signal before an exiting leader can be reaped.
            # Its exit alone does not tell us whether the group still has descendants.
            try:
                process.wait(timeout=DRAIN_SECONDS)
                os.killpg(process.pid, 0)
            except ProcessLookupError:
                return
            except (PermissionError, subprocess.TimeoutExpired):
                pass
        raise


_CREATE_SUSPENDED = 0x00000004
_PROCESS_SET_QUOTA = 0x0100
_PROCESS_TERMINATE = 0x0001
_PROCESS_SUSPEND_RESUME = 0x0800
_JOB_EXTENDED_LIMITS = 9
_KILL_ON_JOB_CLOSE = 0x2000


class _BasicLimits(ctypes.Structure):
    _fields_ = [
        ("PerProcessUserTimeLimit", ctypes.c_int64),
        ("PerJobUserTimeLimit", ctypes.c_int64),
        ("LimitFlags", wintypes.DWORD),
        ("MinimumWorkingSetSize", ctypes.c_size_t),
        ("MaximumWorkingSetSize", ctypes.c_size_t),
        ("ActiveProcessLimit", wintypes.DWORD),
        ("Affinity", ctypes.c_size_t),
        ("PriorityClass", wintypes.DWORD),
        ("SchedulingClass", wintypes.DWORD),
    ]


class _ExtendedLimits(ctypes.Structure):
    _fields_ = [
        ("BasicLimitInformation", _BasicLimits),
        ("IoInfo", ctypes.c_uint64 * 6),
        ("ProcessMemoryLimit", ctypes.c_size_t),
        ("JobMemoryLimit", ctypes.c_size_t),
        ("PeakProcessMemoryUsed", ctypes.c_size_t),
        ("PeakJobMemoryUsed", ctypes.c_size_t),
    ]


# Put the suspended process in a job, so a timeout can end its children after their parent exits, then let it run.
def _windows_job(pid: int, *, kill_on_close: bool = False) -> int:
    assert sys.platform == "win32"
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel32.CreateJobObjectW.restype = ctypes.c_void_p
    kernel32.OpenProcess.restype = ctypes.c_void_p
    kernel32.CloseHandle.argtypes = (ctypes.c_void_p,)
    ntdll = ctypes.WinDLL("ntdll")
    ntdll.NtResumeProcess.argtypes = (ctypes.c_void_p,)
    job = kernel32.CreateJobObjectW(None, None)
    if not job:
        raise OSError("could not create a job for the process")
    try:
        if kill_on_close:
            limits = _ExtendedLimits()
            limits.BasicLimitInformation.LimitFlags = _KILL_ON_JOB_CLOSE
            if not kernel32.SetInformationJobObject(ctypes.c_void_p(job), _JOB_EXTENDED_LIMITS, ctypes.byref(limits), ctypes.sizeof(limits)):
                raise OSError("could not make the job end its processes on close")
        process = kernel32.OpenProcess(_PROCESS_SET_QUOTA | _PROCESS_TERMINATE | _PROCESS_SUSPEND_RESUME, False, pid)
        if not process:
            raise OSError("could not put the process in a job")
        try:
            if not _assign_to_job(job, process):
                raise OSError("could not put the process in a job")
            if ntdll.NtResumeProcess(process) != 0:
                raise OSError("could not start the process in its job")
        finally:
            kernel32.CloseHandle(process)
    except BaseException:
        _close_job(job)
        raise
    return job


def _assign_to_job(job: int, process: int) -> bool:
    assert sys.platform == "win32"
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel32.AssignProcessToJobObject.argtypes = (ctypes.c_void_p, ctypes.c_void_p)
    return bool(kernel32.AssignProcessToJobObject(job, process))


def _close_job(job: int) -> None:
    assert sys.platform == "win32"
    ctypes.WinDLL("kernel32").CloseHandle(ctypes.c_void_p(job))
