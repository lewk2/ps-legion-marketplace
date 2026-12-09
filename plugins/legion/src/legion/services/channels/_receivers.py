import sys
from collections import deque
from collections.abc import Callable
from pathlib import Path

import click
import psutil

from legion.core import _home, _stop_event
from legion.services.channels import _bridge, _teams

RESTART_DELAY = 5
RESTART_WINDOW = 600
MAX_RESTARTS = 5
RECEIVER_START_TIMEOUT = 60
RECEIVER_EXIT_GRACE = 3
POLL_INTERVAL = 0.2
FINISHED = {_bridge.STOPPED, _bridge.CONFLICT, _bridge.UNAUTHORIZED, _bridge.REFUSED}


# Run the initial bridge cycle, then retry crashes while its registration lives.
def supervise_bridge(
    start: Callable[[], int],
    registration_live: Callable[[], bool],
    stop: Callable[[], bool],
    *,
    kind: str,
    wait: Callable[[float], bool],
    clock: Callable[[], float],
) -> None:
    restarts: deque[float] = deque()
    while start() not in FINISHED:
        if stop() or not registration_live() or wait(RESTART_DELAY):
            return
        now = clock()
        while restarts and now - restarts[0] >= RESTART_WINDOW:
            restarts.popleft()
        if not registration_live() or stop():
            return
        if len(restarts) == MAX_RESTARTS:
            print(f"{kind}: the bridge stopped {len(restarts) + 1} times in 10 minutes; close and reopen this session", file=sys.stderr)
            return
        restarts.append(now)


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


def _watch_receiver(
    find: Callable[[], tuple[int, float] | None],
    running: Callable[[tuple[int, float]], bool],
    stop: Callable[[], bool],
    *,
    wait: Callable[[float], bool],
    clock: Callable[[], float],
) -> bool:
    deadline = clock() + RECEIVER_START_TIMEOUT
    while not stop():
        if identity := find():
            break
        remaining = deadline - clock()
        if remaining <= 0:
            return not stop()
        if wait(min(POLL_INTERVAL, remaining)):
            return False
    else:
        return False

    while not stop() and running(identity):
        if wait(POLL_INTERVAL):
            return False
    return not stop() and not wait(RECEIVER_EXIT_GRACE) and not stop()


def watch_receiver(pid_file: Path, stop: Callable[[], bool], *, wait: Callable[[float], bool], clock: Callable[[], float], home: Path) -> bool:
    # Telegram watches the original process even when its PID file disappears.
    return _watch_receiver(lambda: _read_receiver(pid_file, home), lambda identity: _receiver_identity(identity[0]) == identity, stop, wait=wait, clock=clock)


def report_teams_socket(channel: str, state: _teams.HealthState) -> None:
    click.echo(f"Teams receiver for channel {channel}: process running, socket {state}", err=True)


def watch_teams_receiver(
    channel: str,
    launch_id: str,
    account: str,
    stop: Callable[[], bool],
    *,
    wait: Callable[[float], bool],
    clock: Callable[[], float],
    home: Path,
) -> None:
    socket: _teams.HealthState | None = None

    def observe(expected: tuple[int, float] | None = None) -> tuple[int, float] | None:
        nonlocal socket
        pid, state = _teams.receiver_observation(home, channel, launch_id)
        current = _receiver_identity(pid) if pid is not None and state != "stale" else None
        if current is None or (expected is not None and current != expected):
            return None
        if state != socket:
            report_teams_socket(channel, state)
            socket = state
        return current

    if _watch_receiver(observe, lambda identity: observe(identity) is not None, stop, wait=wait, clock=clock):
        if socket is not None:
            click.echo(f"Teams receiver for channel {channel} stopped; close and reopen this session", err=True)
        else:
            click.echo(f"Teams channel {channel} did not start. Check Claude's MCP log for the Legion Teams server and run legion channel check --kind teams --account {account}", err=True)
