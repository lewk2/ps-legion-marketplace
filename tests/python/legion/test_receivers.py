import subprocess
import sys
from collections.abc import Iterator
from pathlib import Path
from threading import Event
from types import SimpleNamespace

import psutil
import pytest

<<<<<<< HEAD
from legion.services.channels import _bridge
from legion.services.channels._receivers import (
    supervise_bridge,
    watch_receiver,
)
||||||| 5bcfea52
from legion.services.channels import _bridge
from legion.services.channels._receivers import supervise_bridge, watch_receiver
=======
from legion.core._settings_models import Channel
from legion.services.channels import _receivers, _telegram
from legion.services.channels._receivers import supervise_listener, watch_receiver


def not_warned(_reason: str) -> None:
    pytest.fail("the listener warning must not run")
>>>>>>> upstream/main


class Clock:
    now = 0.0

    def time(self) -> float:
        return self.now

    def wait(self, seconds: float) -> bool:
        self.now += seconds
        return False


def test_crashed_listener_restarts_after_five_seconds_up_to_five_times_in_ten_minutes() -> None:
    clock = Clock()
    starts = []

    def start() -> int:
        starts.append(clock.time())
        return 1

<<<<<<< HEAD
    supervise_bridge(start, lambda: True, Event().is_set, kind="telegram", wait=clock.wait, clock=clock.time)
||||||| 5bcfea52
    supervise_bridge(start, lambda: True, Event().is_set, wait=clock.wait, clock=clock.time)
=======
    warned = []
    supervise_listener(start, lambda: True, Event().is_set, wait=clock.wait, clock=clock.time, on_warning=warned.append)
>>>>>>> upstream/main
    assert starts == [0, 5, 10, 15, 20, 25]
    assert warned == ["the listener stopped 6 times in 10 minutes"]


def test_the_oldest_restart_expires_from_the_window() -> None:
    clock = Clock()
    starts = []

    def start() -> int:
        starts.append(clock.time())
        if len(starts) == 6:
            clock.now = 605
        return _receivers.STOPPED if len(starts) == 7 else 1

<<<<<<< HEAD
    supervise_bridge(start, lambda: True, Event().is_set, kind="telegram", wait=clock.wait, clock=clock.time)
||||||| 5bcfea52
    supervise_bridge(start, lambda: True, Event().is_set, wait=clock.wait, clock=clock.time)
=======
    supervise_listener(start, lambda: True, Event().is_set, wait=clock.wait, clock=clock.time, on_warning=not_warned)
>>>>>>> upstream/main
    assert starts == [0, 5, 10, 15, 20, 25, 610]


@pytest.mark.parametrize("exit_code", [_receivers.STOPPED, _receivers.CONFLICT, _receivers.UNAUTHORIZED, 1])
def test_no_restart_after_normal_end_conflict_unauthorized_or_lost_registration(exit_code: int) -> None:
    clock = Clock()
    starts = []

    def start() -> int:
        starts.append(clock.time())
        return exit_code

    def registered() -> bool:
        return exit_code != 1 or clock.time() < 5

<<<<<<< HEAD
    supervise_bridge(start, registered, Event().is_set, kind="teams", wait=clock.wait, clock=clock.time)
||||||| 5bcfea52
    supervise_bridge(start, registered, Event().is_set, wait=clock.wait, clock=clock.time)
=======
    warned = []
    supervise_listener(start, registered, Event().is_set, wait=clock.wait, clock=clock.time, on_warning=lambda _reason: warned.append(1))
    assert warned == ([1] if exit_code in {_receivers.CONFLICT, _receivers.UNAUTHORIZED} else [])
>>>>>>> upstream/main
    assert starts == [0]
    assert clock.time() == (5 if exit_code == 1 else 0)


@pytest.mark.parametrize("case", ["live", "missing-token", "requested-stop", "unregistered"])
def test_refused_listener_warns_once_if_the_launch_is_still_listening(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str], case: str) -> None:
    binding = Channel(id="main", kind="telegram", target="42", guardian="fixture")
    token_path = tmp_path / ".legion/channels/telegram/main/.env"
    token_path.parent.mkdir(parents=True)
    if case != "missing-token":
        token_path.write_text("TELEGRAM_BOT_TOKEN=123:fixture\n", encoding="utf-8")
    clock = Clock()
    starts = []
    sends = []

    def start() -> int:
        starts.append(clock.time())
        return _receivers.REFUSED

    def post(_token, method, fields, _files, **_options):
        sends.append((method, fields))
        return {"message_id": 7, "chat": {"id": 42, "type": "private"}}

    monkeypatch.setattr(_telegram, "call_bot", post)
    supervise_listener(
        start,
        lambda: case != "unregistered",
        lambda: case == "requested-stop",
        wait=clock.wait,
        clock=clock.time,
        on_warning=lambda reason: _receivers.warn_stopped(binding, tmp_path, reason),
    )
    assert starts == [0]
    assert clock.time() == 0
    lines = capsys.readouterr().err.splitlines()
    if case in {"requested-stop", "unregistered"}:
        assert lines == []
        assert sends == []
        return
    reason = "the listener could not open or keep its channel"
    assert lines[:1] == [f"telegram: {reason}; close and reopen this session"]
    if case == "missing-token":
        assert len(lines) == 2
        assert "no bot token" in lines[1]
        assert sends == []
    else:
        assert len(lines) == 1
        assert sends == [("sendMessage", {"chat_id": "42", "text": f"Telegram stopped listening for this session: {reason}. Close and reopen it to hear you again."})]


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

<<<<<<< HEAD
    supervise_bridge(start, lambda: True, stop.is_set, kind="telegram", wait=wait, clock=clock.time)
||||||| 5bcfea52
    supervise_bridge(start, lambda: True, stop.is_set, wait=wait, clock=clock.time)
=======
    supervise_listener(start, lambda: True, stop.is_set, wait=wait, clock=clock.time, on_warning=not_warned)
>>>>>>> upstream/main
    assert starts == [0]
    assert clock.time() == 5


<<<<<<< HEAD
@pytest.mark.parametrize("kind", ["telegram", "teams"])
def test_restart_exhaustion_warns_once(capsys: pytest.CaptureFixture[str], kind: str) -> None:
    clock = Clock()
    supervise_bridge(lambda: 1, lambda: True, Event().is_set, kind=kind, wait=clock.wait, clock=clock.time)
    assert capsys.readouterr().err == f"{kind}: the bridge stopped 6 times in 10 minutes; close and reopen this session\n"


||||||| 5bcfea52
def test_restart_exhaustion_warns_once(capsys: pytest.CaptureFixture[str]) -> None:
    clock = Clock()
    supervise_bridge(lambda: 1, lambda: True, Event().is_set, wait=clock.wait, clock=clock.time)
    assert capsys.readouterr().err == "telegram: the bridge stopped 6 times in 10 minutes; close and reopen this session\n"


=======
>>>>>>> upstream/main
@pytest.mark.parametrize("contents", [None, "invalid", "4294967295", "-1"])
def test_claude_receiver_missing_after_60_seconds_warns_once(tmp_path: Path, contents: str | None) -> None:
    pid_file = tmp_path / "bot.pid"
    if contents is not None:
        pid_file.write_text(contents, encoding="utf-8")
    clock = Clock()
    assert watch_receiver(pid_file, Event().is_set, wait=clock.wait, clock=clock.time, home=tmp_path) == "missing"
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

    assert watch_receiver(pid_file, Event().is_set, wait=wait, clock=clock.time, home=tmp_path) == "stopped"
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

    assert watch_receiver(pid_file, stop.is_set, wait=wait, clock=clock.time, home=tmp_path) is None
    assert receiver.poll() is None
