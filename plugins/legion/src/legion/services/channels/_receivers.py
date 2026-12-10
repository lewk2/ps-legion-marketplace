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
# A socket outage shorter than this is a routine reconnect and stays off the terminal.
SOCKET_GRACE = 60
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


# An observer of the claim needs the same file and process identity on every poll.
# Telegram watches the original process even when its PID file disappears.
def watch_receiver(
    pid_file: Path,
    stop: Callable[[], bool],
    *,
    wait: Callable[[float], bool],
    clock: Callable[[], float],
    home: Path,
    observe_claim: Callable[[int], None] | None = None,
) -> bool:
    deadline = clock() + RECEIVER_START_TIMEOUT
    while not stop():
        if identity := _read_receiver(pid_file, home):
            break
        remaining = deadline - clock()
        if remaining <= 0:
            return not stop()
        if wait(min(POLL_INTERVAL, remaining)):
            return False
    else:
        return False

    current = identity if observe_claim is not None else _receiver_identity(identity[0])
    while not stop():
        if current != identity:
            return not wait(RECEIVER_EXIT_GRACE) and not stop()
        if observe_claim is not None:
            observe_claim(identity[0])
        if wait(POLL_INTERVAL):
            break
        current = _read_receiver(pid_file, home) if observe_claim is not None else _receiver_identity(identity[0])
    return False


def teams_socket_reporter(channel: str, clock: Callable[[], float]) -> Callable[[_teams.HealthState], None]:
    # Print the first ready socket, then only outages that outlast the grace period and their recovery.
    reported: _teams.HealthState | None = None
    current: _teams.HealthState | None = None
    since = clock()

    def observe(state: _teams.HealthState) -> None:
        nonlocal reported, current, since
        if state != current:
            current, since = state, clock()
        if state == reported or (state != "ready" and (reported is None or clock() - since < SOCKET_GRACE)):
            return
        click.echo(f"Teams receiver for channel {channel}: process running, socket {state}", err=True)
        reported = state

    return observe


def watch_teams_receiver(
    pid_file: Path,
    channel: str,
    launch_id: str,
    account: str,
    stop: Callable[[], bool],
    *,
    wait: Callable[[float], bool],
    clock: Callable[[], float],
    home: Path,
) -> None:
    seen = False
    report = teams_socket_reporter(channel, clock)

    def observe(pid: int) -> None:
        nonlocal seen
        seen = True
        _, state = _teams.receiver_status(home, channel, launch_id, pid=pid)
        if state != "stopped":
            report(state)

    if watch_receiver(pid_file, stop, wait=wait, clock=clock, home=home, observe_claim=observe) and not stop():
        if seen:
            click.echo(f"Teams receiver for channel {channel} stopped; close and reopen this session", err=True)
        else:
            click.echo(f"Teams channel {channel} did not start. Check Claude's MCP log for the Legion Teams server and run legion channel check --kind teams --account {account}", err=True)
