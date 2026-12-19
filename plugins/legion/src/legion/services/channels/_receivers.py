import os
import subprocess
import sys
import threading
import time
from collections import deque
from collections.abc import Callable
from contextlib import ExitStack, suppress
from pathlib import Path
<<<<<<< HEAD
from typing import Literal
||||||| 5bcfea52
=======
from typing import TYPE_CHECKING
>>>>>>> upstream/main

<<<<<<< HEAD
import click
import psutil
||||||| 5bcfea52
import psutil
=======
import click
from filelock import FileLock
>>>>>>> upstream/main

from legion.core import _home, _stop_event
from legion.core._atomic_write import atomic_write_bytes
from legion.core._launch_record import LAUNCH_ID
from legion.core._settings_models import Channel, PersonalisationSettings
from legion.services.channels import _channel, _telegram

if TYPE_CHECKING:
    from legion.services.channels._overseer import Launch

STOPPED = 0
CONFLICT = 3
UNAUTHORIZED = 4
REFUSED = 5
WARNING_SECONDS = 5.0
RESTART_DELAY = 5
RESTART_WINDOW = 600
MAX_RESTARTS = 5
RECEIVER_START_TIMEOUT = 60
RECEIVER_EXIT_GRACE = 3
POLL_INTERVAL = 0.2
STOP_REASONS = {
    CONFLICT: "another receiver is polling this bot",
    UNAUTHORIZED: "the bot token was rejected",
    REFUSED: "the listener could not open or keep its channel",
}


def supervise_listener(
    start: Callable[[], int],
    registration_live: Callable[[], bool],
    stop: Callable[[], bool],
    *,
    kind: str,
    wait: Callable[[float], bool],
    clock: Callable[[], float],
    on_warning: Callable[[str], None],
) -> None:
    restarts: deque[float] = deque()
    while True:
        code = start()
        if code == STOPPED or stop() or not registration_live():
            return
        if reason := STOP_REASONS.get(code):
            on_warning(reason)
            return
        if wait(RESTART_DELAY):
            return
        now = clock()
        while restarts and now - restarts[0] >= RESTART_WINDOW:
            restarts.popleft()
        if not registration_live() or stop():
            return
        if len(restarts) == MAX_RESTARTS:
<<<<<<< HEAD
            print(f"{kind}: the bridge stopped {len(restarts) + 1} times in 10 minutes; close and reopen this session", file=sys.stderr)
||||||| 5bcfea52
            print(f"telegram: the bridge stopped {len(restarts) + 1} times in 10 minutes; close and reopen this session", file=sys.stderr)
=======
            on_warning(f"the listener stopped {len(restarts) + 1} times in 10 minutes")
>>>>>>> upstream/main
            return
        restarts.append(now)


<<<<<<< HEAD
def _receiver_identity(pid: int) -> tuple[int, float] | None:
    if pid <= 0:
        return None
    try:
        process = psutil.Process(pid)
        if _stop_event.still_running(process):
            return pid, process.create_time()
    except (psutil.NoSuchProcess, psutil.AccessDenied, OverflowError):
        pass
    return None


def _read_receiver(pid_file: Path, home: Path) -> tuple[int, float] | None:
    if not _home.owner_path_safe(pid_file, home):
        return None
    try:
        pid = int(pid_file.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    return _receiver_identity(pid)


# Teams needs the same claim and process identity on every poll.
# Telegram watches the original process even when its PID file disappears.
||||||| 5bcfea52
def _receiver_identity(pid: int) -> tuple[int, float] | None:
    if pid <= 0:
        return None
    try:
        process = psutil.Process(pid)
        if _stop_event.still_running(process):
            return pid, process.create_time()
    except (psutil.NoSuchProcess, psutil.AccessDenied, OverflowError):
        pass
    return None


def _read_receiver(pid_file: Path, home: Path) -> tuple[int, float] | None:
    if not _home.owner_path_safe(pid_file, home):
        return None
    try:
        pid = int(pid_file.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    return _receiver_identity(pid)


# The caller supplies the channel name and prints its warning if the receiver fails.
=======
# The caller supplies the channel name and prints its warning if the receiver fails.
>>>>>>> upstream/main
def watch_receiver(
    pid_file: Path,
    stop: Callable[[], bool],
    *,
    wait: Callable[[float], bool],
    clock: Callable[[], float],
    home: Path,
    track_claim: bool = False,
) -> Literal["missing", "stopped"] | None:
    deadline = clock() + RECEIVER_START_TIMEOUT
    while not stop():
        if identity := _channel.read_receiver(pid_file, home):
            break
        remaining = deadline - clock()
        if remaining <= 0:
            return None if stop() else "missing"
        if wait(min(POLL_INTERVAL, remaining)):
            return None
    else:
        return None

    current = identity if track_claim else _receiver_identity(identity[0])
    while not stop():
<<<<<<< HEAD
        if current != identity:
            return None if wait(RECEIVER_EXIT_GRACE) or stop() else "stopped"
||||||| 5bcfea52
        if _receiver_identity(identity[0]) != identity:
            return not wait(RECEIVER_EXIT_GRACE) and not stop()
=======
        current = _channel.receiver_identity(identity[0])
        if current is None or (identity[1] is not None and current[1] is not None and current != identity):
            return not wait(RECEIVER_EXIT_GRACE) and not stop()
        if current[1] is not None:
            identity = current
>>>>>>> upstream/main
        if wait(POLL_INTERVAL):
            break
<<<<<<< HEAD
        current = _read_receiver(pid_file, home) if track_claim else _receiver_identity(identity[0])
    return None


def watch_teams_receiver(
    pid_file: Path,
    channel: str,
    account: str,
    stop: Callable[[], bool],
    *,
    wait: Callable[[float], bool],
    clock: Callable[[], float],
    home: Path,
) -> None:
    failure = watch_receiver(pid_file, stop, wait=wait, clock=clock, home=home, track_claim=True)
    if failure is None or stop():
        return
    if failure == "stopped":
        click.echo(f"Teams receiver for channel {channel} stopped; close and reopen this session", err=True)
    else:
        click.echo(f"Teams channel {channel} did not start. Check Claude's MCP log for the Legion Teams server and run legion channel check --kind teams --account {account}", err=True)
||||||| 5bcfea52
    return False
=======
    return False


def check_receiver(path: Path, home: Path) -> None:
    if identity := _channel.read_receiver(path, home, strict=True):
        raise _channel.ChannelError(f"{path} names live process {identity[0]}. Close that receiver, or delete the file if none runs.")


def claim_pid_file(pid_file: Path, paths: list[Path], home: Path, require_owner: Callable[[], object]) -> bool:
    lock = pid_file.with_suffix(".lock")
    if not _home.owner_path_safe(lock, home):
        raise _channel.ChannelError(_home.link_refusal(lock))
    with FileLock(lock):
        require_owner()
        receivers = [_channel.read_receiver(path, home, strict=True) for path in paths]
        if any(receivers):
            return False
        atomic_write_bytes(pid_file, str(os.getpid()).encode("ascii"), keep_mode=False)
        return True


def release_pid_file(path: Path, pid: int, home: Path) -> None:
    lock = path.with_suffix(".lock")
    if not _home.owner_path_safe(lock, home) or not _home.owner_path_safe(path, home) or not path.is_file():
        return
    with suppress(OSError, UnicodeError), FileLock(lock):
        if _home.owner_path_safe(path, home) and path.read_text(encoding="utf-8").strip() == str(pid):
            path.unlink()


def start_listener(launch: "Launch", repo: Path, home: Path, folders: dict[str, Path], environment: dict[str, str]) -> subprocess.Popen[bytes] | None:
    folder = folders.get("telegram")
    ref = _channel._descriptor("telegram").tools.get(launch.tool)
    if folder is None or not ref or not ref.listener:
        return None
    channel = launch.channels["telegram"]
    python = sys.executable
    child_env = environment | {LAUNCH_ID: launch.launch_id}
    if sys.platform == "win32" and sys.prefix != sys.base_prefix:
        # Use CPython's virtual-environment lookup without the Windows redirector process.
        python = getattr(sys, "_base_executable", sys.executable)
        child_env["__PYVENV_LAUNCHER__"] = sys.executable
    command = [python, "-m", "legion.cli", "--home", str(home), "channel", "listen", "--channel", channel, "--repo", str(repo), "--launch", launch.launch_id]
    output_path, error_path = folder / "listener.log", folder / "listener.err"
    for path in (output_path, error_path):
        if not _home.owner_path_safe(path, home):
            raise _channel.ChannelError(_home.link_refusal(path))
    with output_path.open("ab") as output, error_path.open("ab") as error:
        # Inherit the tab's console so closing it also ends the listener, even without parent cleanup.
        if _stop_event.stop_raised(home, pid=os.getpid()):
            return None
        return subprocess.Popen(command, cwd=repo, env=child_env, stdin=subprocess.DEVNULL, stdout=output, stderr=error)


def stop_listener(process: subprocess.Popen[bytes], pid_file: Path, home: Path) -> None:
    # The direct interpreter owns the PID claim. Kill only the process this launch started.
    try:
        process.kill()
        process.wait(timeout=5)
    except (OSError, subprocess.TimeoutExpired):
        pass
    release_pid_file(pid_file, process.pid, home)


# The bound chat of this launch is the only place the warning goes. One short attempt; a failed send is one console line.
def warn_stopped(binding: Channel, home: Path, reason: str) -> None:
    click.echo(f"{binding.kind}: {reason}; close and reopen this session", err=True)
    if binding.kind != "telegram":
        return
    try:
        _telegram.send(
            binding.id,
            binding.target,
            f"Telegram stopped listening for this session: {reason}. Close and reopen it to hear you again.",
            "text",
            None,
            [],
            home=home,
            deadline=time.monotonic() + WARNING_SECONDS,
        )
    except _telegram.TelegramError as error:
        click.echo(" ".join(str(error).split()), err=True)


def _listener_worker(
    launch: "Launch",
    repo: Path,
    home: Path,
    folders: dict[str, Path],
    environment: dict[str, str],
    stop: threading.Event,
    cleanup: ExitStack,
    filename: str,
    stopping: Callable[[], bool],
    on_warning: Callable[[str], None],
) -> Callable[[], None] | None:
    registration = _stop_event.guardian_registration(home, launch.launch_id)
    if registration is None:
        return None
    # Start the first listener in the launch thread so startup errors reach the existing launcher error path.
    pending = start_listener(launch, repo, home, folders, environment)
    if pending is None:
        return None
    pid_file = folders["telegram"] / filename

    def clean_pending() -> None:
        if pending is not None:
            stop_listener(pending, pid_file, home)

    def run_listener() -> int:
        nonlocal pending
        process, pending = pending, None
        if process is None:
            try:
                process = start_listener(launch, repo, home, folders, environment)
            except (OSError, _channel.ChannelError) as error:
                click.echo(f"telegram: {' '.join(str(error).split())}", err=True)
                return REFUSED
            if process is None:
                return REFUSED
        try:
            while not stopping():
                if (code := process.poll()) is not None:
                    return code
                stop.wait(POLL_INTERVAL)
            return STOPPED
        finally:
            stop_listener(process, pid_file, home)

    def registration_live() -> bool:
        return _stop_event.guardian_registration(home, launch.launch_id) == registration

    def supervise() -> None:
        supervise_listener(run_listener, registration_live, stopping, wait=stop.wait, clock=time.monotonic, on_warning=on_warning)

    cleanup.callback(clean_pending)
    return supervise


def start_receivers(launch: "Launch", repo: Path, home: Path, settings: PersonalisationSettings, folders: dict[str, Path], environment: dict[str, str], cleanup: ExitStack) -> None:
    if not launch.channels:
        return
    kind, channel = next(iter(launch.channels.items()))
    folder = folders.get(kind)
    ref = _channel._descriptor(kind).tools[launch.tool]
    if folder is None or not ref.receiver_pid_file:
        return
    binding = next(row for row in settings.channels if row.id == channel)
    stop = threading.Event()
    pid_file = folder / ref.receiver_pid_file

    def stopping() -> bool:
        return stop.is_set() or _stop_event.stop_raised(home, pid=os.getpid())

    def warn(reason: str) -> None:
        warn_stopped(binding, home, reason)

    def watch() -> None:
        if watch_receiver(pid_file, stopping, wait=stop.wait, clock=time.monotonic, home=home) and not stopping():
            warn(f"receiver for channel {binding.id} stopped")

    worker = _listener_worker(launch, repo, home, folders, environment, stop, cleanup, ref.receiver_pid_file, stopping, warn) if ref.listener else watch
    if worker is not None:
        thread = threading.Thread(target=worker)
        thread.start()
        cleanup.callback(thread.join)
        cleanup.callback(stop.set)
>>>>>>> upstream/main
