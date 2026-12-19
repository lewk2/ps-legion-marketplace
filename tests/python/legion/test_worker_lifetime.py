import ctypes
import os
import subprocess
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from contextlib import nullcontext, suppress
from functools import partial
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, call

import psutil
import pytest

from detach_job import kill_on_close_job
from legion.core import _lifetime
from legion.core._run import hidden_creation_flags
from waiting import eventually

SCRIPT = str(Path(__file__).resolve())


def await_file(path: Path) -> str:
    eventually(path.is_file, f"worker marker {path.name}")
    return path.read_text(encoding="ascii")


def mark(root: Path, name: str, value: object = "") -> None:
    pending = root / f"{name}.pending"
    pending.write_text(str(value), encoding="ascii")
    pending.rename(root / name)


def running(process: psutil.Process) -> bool:
    with suppress(psutil.NoSuchProcess):
        return process.is_running() and process.status() != psutil.STATUS_ZOMBIE
    return False


def kill(process: psutil.Process) -> None:
    if running(process):
        with suppress(psutil.NoSuchProcess):
            process.kill()


def exercise(root: Path, mode: str) -> None:
    if mode == "threaded-descendant":
        with ThreadPoolExecutor(max_workers=1) as executor:
            executor.submit(exercise, root, "descendant").result()
        return
    if mode in ("detach", "deny-breakaway"):
        mark(root, "supervisor", os.getpid())
        await_file(root / "start")
        if mode == "deny-breakaway":
            with pytest.raises(_lifetime.BreakawayDeniedError, match="job breakaway denied"):
                _lifetime.start_detached([sys.executable, "-c", "pass"])
        else:
            _lifetime.start_detached([sys.executable, SCRIPT, str(root), "detached-writer"])
        return
    if mode == "intermediate":
        command = [sys.executable, SCRIPT, str(root), "writer"]
        if sys.platform == "win32":
            subprocess.Popen(command, creationflags=hidden_creation_flags())
        else:
            subprocess.Popen(command, start_new_session=True)
        await_file(root / "release")
        return
    if mode in ("writer", "detached-writer"):
        if mode == "detached-writer" and sys.platform != "win32":
            assert os.getsid(0) == os.getpid()
        mark(root, "writer", os.getpid())
        time.sleep(30)  # wait-ok: keep the fixture writer alive for the supervisor to terminate
        return

    mark(root, "supervisor", os.getpid())
    writer_mode = "intermediate" if mode == "descendant" else "writer"
    with _lifetime.own([sys.executable, SCRIPT, str(root), writer_mode]) as owned:
        await_file(root / "writer")
        if mode == "descendant":
            owned.poll()  # Observe the writer before its intermediate parent exits.
            mark(root, "release")
            assert owned.process.wait(timeout=10) == 0
            mark(root, "parent-exited")
            await_file(root / "end")
            confirmed = _lifetime.end_and_confirm(owned)
        elif mode == "deadline":
            started = time.monotonic()
            with pytest.raises(subprocess.TimeoutExpired):
                _lifetime.wait_bounded(owned, timeout=0.1)
            assert 0.1 <= time.monotonic() - started < 5
            confirmed = _lifetime.end_and_confirm(owned)
        else:
            await_file(root / "end")
            confirmed = _lifetime.end_and_confirm(owned)
        mark(root, "confirmed", confirmed)


def macos_process(pid: int, *, created: float = 1.0) -> Mock:
    process = Mock(pid=pid)
    process.create_time.return_value = created
    process.is_running.return_value = True
    process.children.side_effect = partial(psutil.Process.children, process)

    def exit_process() -> None:
        process.is_running.return_value = False

    process.kill.side_effect = exit_process
    return process


def simulate_macos(monkeypatch: pytest.MonkeyPatch, ppid_map: Mock, clock: Mock, parent: Mock, *descendants: Mock) -> Mock:
    popen = Mock(pid=parent.pid, stdin=None, stdout=None, stderr=None)
    popen.poll.return_value = None
    processes = {process.pid: process for process in (parent, *descendants)}

    def advance(seconds: float) -> None:
        clock.monotonic.return_value += seconds

    clock.sleep.side_effect = advance
    monkeypatch.setattr(_lifetime, "sys", SimpleNamespace(platform="darwin"))
    monkeypatch.setattr(_lifetime, "signal", SimpleNamespace(SIGKILL=9))
    monkeypatch.setattr(_lifetime, "time", clock)
    monkeypatch.setattr(subprocess, "Popen", Mock(return_value=popen))
    monkeypatch.setattr(psutil, "Process", Mock(side_effect=processes.__getitem__))
    monkeypatch.setattr(psutil, "_ppid_map", ppid_map)
    monkeypatch.setattr(os, "killpg", Mock(side_effect=ProcessLookupError), raising=False)
    return popen


def test_macos_scans_once_per_disconnected_subtree(monkeypatch: pytest.MonkeyPatch) -> None:
    parent = macos_process(100, created=1)
    child = macos_process(101, created=2)
    sibling = macos_process(102, created=3)
    grandchild = macos_process(103, created=4)
    late_child = macos_process(104, created=5)
    unrelated = macos_process(200)
    unrelated.create_time.side_effect = psutil.AccessDenied(200)
    clock = Mock()
    clock.monotonic.return_value = 0.0
    ppid_map = Mock(return_value={103: 101, 101: 100, 102: 100, 100: 1, 200: 1})
    simulate_macos(monkeypatch, ppid_map, clock, parent, child, sibling, grandchild, late_child, unrelated)

    with _lifetime.own(["worker"]) as owned:
        owned.poll()
        assert ppid_map.call_count == 1

        clock.monotonic.return_value = 0.25
        owned.poll()
        assert ppid_map.call_count == 2

        ppid_map.return_value.update({101: 1, 104: 103})
        clock.monotonic.return_value = 0.5
        owned.poll()
        assert ppid_map.call_count == 4

        assert _lifetime.end_and_confirm(owned)

    parent.kill.assert_called()
    child.kill.assert_called()
    sibling.kill.assert_called()
    grandchild.kill.assert_called()
    late_child.kill.assert_called()
    unrelated.kill.assert_not_called()


def test_macos_throttles_observation_until_shutdown(monkeypatch: pytest.MonkeyPatch) -> None:
    parent = macos_process(100)
    child = macos_process(101)
    clock = Mock()
    clock.monotonic.return_value = 0.0
    ppid_map = Mock(return_value={100: 1})
    popen = simulate_macos(monkeypatch, ppid_map, clock, parent, child)
    calls = Mock()
    calls.attach_mock(ppid_map, "ppid_map")
    calls.attach_mock(popen.poll, "poll")

    with _lifetime.own(["worker"]) as owned:
        owned.poll()
        assert calls.mock_calls[-2:] == [call.ppid_map(), call.poll()]
        ppid_map.return_value[101] = 100
        clock.monotonic.return_value = 0.24
        owned.poll()
        owned.poll()
        assert ppid_map.call_count == 1
        assert popen.poll.call_count == 3

        assert _lifetime.end_and_confirm(owned)
        assert ppid_map.call_count == 2

    child.kill.assert_called()


def test_macos_observes_processes_on_each_shutdown_iteration(monkeypatch: pytest.MonkeyPatch) -> None:
    parent = macos_process(100)
    child = macos_process(101)
    clock = Mock()
    clock.monotonic.return_value = 0.0
    ppid_map = Mock(side_effect=[{100: 1}, {100: 1, 101: 100}])

    def exit_after_second_kill() -> None:
        if parent.kill.call_count == 2:
            parent.is_running.return_value = False

    parent.kill.side_effect = exit_after_second_kill
    simulate_macos(monkeypatch, ppid_map, clock, parent, child)

    with _lifetime.own(["worker"]) as owned:
        assert _lifetime.end_and_confirm(owned)

    assert ppid_map.call_count == 2
    assert clock.sleep.call_count == 2
    child.kill.assert_called_once()


@pytest.mark.parametrize("creation_error", [pytest.param(None, id="older"), psutil.NoSuchProcess, psutil.AccessDenied])
def test_macos_skips_children_without_a_valid_creation_time(monkeypatch: pytest.MonkeyPatch, creation_error: type[psutil.Error] | None) -> None:
    parent = macos_process(100, created=10)
    child = macos_process(101, created=30)
    invalid_child = macos_process(102, created=5)
    invalid_descendant = macos_process(103, created=40)
    if creation_error is not None:
        invalid_child.create_time.side_effect = creation_error(102)
    clock = Mock()
    clock.monotonic.return_value = 0.0
    ppid_map = Mock(return_value={100: 1, 101: 100})
    simulate_macos(monkeypatch, ppid_map, clock, parent, child, invalid_child, invalid_descendant)

    with _lifetime.own(["worker"]) as owned:
        owned.poll()
        ppid_map.return_value.update({102: 101, 103: 102})
        assert _lifetime.end_and_confirm(owned) is (creation_error is not psutil.AccessDenied)

    invalid_child.kill.assert_not_called()
    invalid_descendant.kill.assert_not_called()
    child.kill.assert_called()


@pytest.mark.parametrize("scan_method", ["children", "create_time", "is_running"])
def test_macos_cannot_confirm_shutdown_after_access_denied_for_tracked_process(monkeypatch: pytest.MonkeyPatch, scan_method: str) -> None:
    parent = macos_process(100)
    child = macos_process(101)
    clock = Mock()
    clock.monotonic.return_value = 0.0
    ppid_map = Mock(return_value={100: 1, 101: 100})
    simulate_macos(monkeypatch, ppid_map, clock, parent, child)

    with _lifetime.own(["worker"]) as owned:
        owned.poll()
        ppid_map.return_value[101] = 1
        method = getattr(child, scan_method)
        original = method.side_effect
        method.side_effect = psutil.AccessDenied(child.pid)
        owned.poll(force=True)
        method.side_effect = original
        assert not _lifetime.end_and_confirm(owned)

    child.kill.assert_called()


@pytest.mark.integration
@pytest.mark.parametrize(
    "mode",
    [
        "descendant",
        pytest.param("threaded-descendant", marks=pytest.mark.skipif(not sys.platform.startswith("linux"), reason="Linux subreaper adoption across threads")),
    ],
)
def test_detached_writer_ends_after_its_parent_exits(tmp_path: Path, mode: str) -> None:
    with subprocess.Popen([sys.executable, SCRIPT, str(tmp_path), mode]) as supervisor:
        writer = psutil.Process(int(await_file(tmp_path / "writer")))
        try:
            await_file(tmp_path / "parent-exited")
            assert running(writer)
            mark(tmp_path, "end")
            assert supervisor.wait(timeout=10) == 0
            assert await_file(tmp_path / "confirmed") == "True"
            assert not running(writer)
        finally:
            kill(writer)
            if supervisor.poll() is None:
                supervisor.kill()


@pytest.mark.integration
def test_dead_supervisor_cannot_confirm_shutdown(tmp_path: Path) -> None:
    with subprocess.Popen([sys.executable, SCRIPT, str(tmp_path), "death"]) as launcher:
        writer = psutil.Process(int(await_file(tmp_path / "writer")))
        supervisor = psutil.Process(int(await_file(tmp_path / "supervisor")))
        try:
            assert running(writer)
            supervisor.kill()
            assert launcher.wait(timeout=10) != 0
            assert not (tmp_path / "confirmed").exists()
            if sys.platform == "win32":
                writer.wait(timeout=10)
            else:
                assert running(writer)
        finally:
            kill(writer)


@pytest.mark.integration
def test_deadline_ends_a_hung_writer(tmp_path: Path) -> None:
    result = subprocess.run([sys.executable, SCRIPT, str(tmp_path), "deadline"], check=False, timeout=15)
    assert result.returncode == 0
    assert await_file(tmp_path / "confirmed") == "True"


@pytest.mark.integration
def test_detached_start_outlives_the_launcher(tmp_path: Path) -> None:
    with subprocess.Popen([sys.executable, SCRIPT, str(tmp_path), "detach"]) as launcher:
        pid = int(await_file(tmp_path / "supervisor"))
        with kill_on_close_job(pid, breakaway=True) if sys.platform == "win32" else nullcontext():
            mark(tmp_path, "start")
            assert launcher.wait(timeout=10) == 0
        writer = psutil.Process(int(await_file(tmp_path / "writer")))
        try:
            assert running(writer)
        finally:
            kill(writer)


@pytest.mark.integration
@pytest.mark.skipif(sys.platform != "win32", reason="Windows job objects")
def test_detached_start_refuses_when_the_job_denies_breakaway(tmp_path: Path) -> None:
    with subprocess.Popen([sys.executable, SCRIPT, str(tmp_path), "deny-breakaway"]) as launcher:
        pid = int(await_file(tmp_path / "supervisor"))
        with kill_on_close_job(pid, breakaway=False):
            mark(tmp_path, "start")
            assert launcher.wait(timeout=10) == 0


@pytest.mark.skipif(sys.platform != "win32", reason="Windows process creation")
def test_detached_start_keeps_access_denied_outside_a_job(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    assert sys.platform == "win32"
    executable = tmp_path / "denied.exe"
    executable.mkdir()  # CreateProcess refuses to execute a directory with ERROR_ACCESS_DENIED.
    kernel = Mock()
    kernel.GetCurrentProcess.return_value = -1
    kernel.IsProcessInJob.return_value = 1  # The query succeeds and the output BOOL stays false.
    monkeypatch.setattr(ctypes, "WinDLL", Mock(return_value=kernel))

    with pytest.raises(PermissionError) as error:
        _lifetime.start_detached([str(executable)])

    assert error.value.winerror == 5


@pytest.mark.skipif(sys.platform == "win32", reason="POSIX effective UID")
def test_administrator_uses_effective_uid() -> None:
    assert sys.platform != "win32"
    assert _lifetime.administrator() == (os.geteuid() == 0)


@pytest.mark.skipif(sys.platform != "win32", reason="Windows elevation token")
def test_administrator_uses_windows_elevation() -> None:
    assert sys.platform == "win32"
    # On the test runner, a filtered token has the Administrators SID disabled.
    assert _lifetime.administrator() == bool(ctypes.WinDLL("shell32").IsUserAnAdmin())


if __name__ == "__main__":
    exercise(Path(sys.argv[1]), sys.argv[2])
