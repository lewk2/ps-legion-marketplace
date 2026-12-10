import subprocess
import sys
from collections.abc import Iterator
from pathlib import Path
from threading import Event
from types import SimpleNamespace

import psutil
import pytest

from legion.services.channels import _bridge
from legion.services.channels._teams import HealthState
from legion.services.channels._receivers import (
    SOCKET_GRACE,
    supervise_bridge,
    teams_socket_reporter,
    watch_receiver,
)


class Clock:
    now = 0.0

    def time(self) -> float:
        return self.now

    def wait(self, seconds: float) -> bool:
        self.now += seconds
        return False


def test_crashed_bridge_restarts_after_five_seconds_up_to_five_times_in_ten_minutes() -> None:
    clock = Clock()
    starts = []

    def start() -> int:
        starts.append(clock.time())
        return 1

    supervise_bridge(start, lambda: True, Event().is_set, kind="telegram", wait=clock.wait, clock=clock.time)
    assert starts == [0, 5, 10, 15, 20, 25]


def test_the_oldest_restart_expires_from_the_window() -> None:
    clock = Clock()
    starts = []

    def start() -> int:
        starts.append(clock.time())
        if len(starts) == 6:
            clock.now = 605
        return _bridge.STOPPED if len(starts) == 7 else 1

    supervise_bridge(start, lambda: True, Event().is_set, kind="telegram", wait=clock.wait, clock=clock.time)
    assert starts == [0, 5, 10, 15, 20, 25, 610]


@pytest.mark.parametrize("exit_code", [_bridge.STOPPED, _bridge.CONFLICT, _bridge.UNAUTHORIZED, _bridge.REFUSED, 1])
def test_no_restart_after_conflict_unauthorized_refused_or_lost_registration(exit_code: int) -> None:
    clock = Clock()
    starts = []

    def start() -> int:
        starts.append(clock.time())
        return exit_code

    def registered() -> bool:
        return exit_code != 1 or clock.time() < 5

    supervise_bridge(start, registered, Event().is_set, kind="teams", wait=clock.wait, clock=clock.time)
    assert starts == [0]
    assert clock.time() == (5 if exit_code == 1 else 0)


@pytest.mark.parametrize("interrupts_wait", [True, False])
def test_stop_during_the_delay_or_before_spawn_ends_without_restart(interrupts_wait: bool) -> None:
    clock = Clock()
    stop = Event()
    starts = []

    def start() -> int:
        starts.append(clock.time())
        return 1

    def wait(seconds: float) -> bool:
        clock.wait(seconds)
        stop.set()
        return interrupts_wait

    supervise_bridge(start, lambda: True, stop.is_set, kind="telegram", wait=wait, clock=clock.time)
    assert starts == [0]
    assert clock.time() == 5


@pytest.mark.parametrize("kind", ["telegram", "teams"])
def test_restart_exhaustion_warns_once(capsys: pytest.CaptureFixture[str], kind: str) -> None:
    clock = Clock()
    supervise_bridge(lambda: 1, lambda: True, Event().is_set, kind=kind, wait=clock.wait, clock=clock.time)
    assert capsys.readouterr().err == f"{kind}: the bridge stopped 6 times in 10 minutes; close and reopen this session\n"


@pytest.mark.parametrize("contents", [None, "invalid", "4294967295", "-1"])
def test_claude_receiver_missing_after_60_seconds_warns_once(tmp_path: Path, contents: str | None) -> None:
    pid_file = tmp_path / "bot.pid"
    if contents is not None:
        pid_file.write_text(contents, encoding="utf-8")
    clock = Clock()
    assert watch_receiver(pid_file, Event().is_set, wait=clock.wait, clock=clock.time, home=tmp_path)
    assert clock.time() == 60


@pytest.fixture
def receiver() -> Iterator[subprocess.Popen[bytes]]:
    with subprocess.Popen([sys.executable, "-c", "import time; time.sleep(60)"]) as child:
        try:
            yield child
        finally:
            if child.poll() is None:
                child.kill()
            child.wait(timeout=5)


@pytest.mark.parametrize("reused", [False, True])
def test_claude_receiver_end_or_pid_reuse_warns_once_and_sends_nothing(tmp_path: Path, receiver: subprocess.Popen[bytes], monkeypatch: pytest.MonkeyPatch, reused: bool) -> None:
    pid_file = tmp_path / "bot.pid"
    pid_file.write_text(str(receiver.pid), encoding="utf-8")
    clock = Clock()
    process = psutil.Process(receiver.pid)
    create_time = process.create_time()

    def wait(seconds: float) -> bool:
        if clock.time() == 0:
            if reused:
                replacement = SimpleNamespace(pid=process.pid, create_time=lambda: create_time + 1, status=lambda: psutil.STATUS_RUNNING, is_running=lambda: True)
                monkeypatch.setattr(psutil, "Process", lambda _pid: replacement)
            else:
                receiver.kill()
                receiver.wait(timeout=5)
        return clock.wait(seconds)

    assert watch_receiver(pid_file, Event().is_set, wait=wait, clock=clock.time, home=tmp_path)
    assert clock.time() == pytest.approx(3.2)


@pytest.mark.parametrize("replace", [False, True])
def test_file_gone_while_the_receiver_lives_does_not_warn(tmp_path: Path, receiver: subprocess.Popen[bytes], replace: bool) -> None:
    pid_file = tmp_path / "bot.pid"
    pid_file.write_text(str(receiver.pid), encoding="utf-8")
    clock = Clock()
    stop = Event()

    def wait(seconds: float) -> bool:
        if clock.time() == 0:
            if replace:
                pid_file.write_text("4294967295", encoding="utf-8")
            else:
                pid_file.unlink()
        elif clock.time() >= 60:
            stop.set()
        return clock.wait(seconds)

    assert not watch_receiver(pid_file, stop.is_set, wait=wait, clock=clock.time, home=tmp_path)
    assert receiver.poll() is None


def test_teams_socket_reporter_prints_ready_and_long_outages_only(capsys: pytest.CaptureFixture[str]) -> None:
    clock = [0.0]
    report = teams_socket_reporter("main", lambda: clock[0])
    outage = 20 + SOCKET_GRACE
    timeline: list[tuple[float, HealthState]] = [
        (0, "starting"),
        (1, "ready"),
        (5, "disconnected"),
        (6, "ready"),
        (10, "stale"),
        (11, "ready"),
        (20, "disconnected"),
        (outage, "disconnected"),
        (outage + 5, "ready"),
    ]
    for clock[0], state in timeline:
        report(state)

    prefix = "Teams receiver for channel main: process running, socket "
    assert capsys.readouterr().err.splitlines() == [prefix + "ready", prefix + "disconnected", prefix + "ready"]
