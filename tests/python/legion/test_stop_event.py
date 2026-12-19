# The stop event: registered processes, the stop file, and the wait an update does before uv replaces legion.
import os
import subprocess
import sys
import time
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock

import psutil
import pytest

from legion.core import _process, _stop_event
from legion.core._home import run_folder
from waiting import eventually


@pytest.mark.parametrize("account", [None, ("codex", "owner-a")])
def test_a_registered_process_leaves_a_file_with_its_pid_and_removes_it_at_the_end(tmp_path: Path, account: tuple[str, str] | None) -> None:
    registration = run_folder(tmp_path) / f"{os.getpid()}.pid"
    with _stop_event.registered(tmp_path, lambda: None, account=account):
        assert registration.read_text(encoding="ascii").splitlines() == [str(os.getpid()), *(account or ())]
        assert _stop_event.running(tmp_path) == [os.getpid()]
    assert not registration.exists()
    assert _stop_event.running(tmp_path) == []


def test_the_registration_goes_even_when_the_block_fails(tmp_path: Path) -> None:
    with pytest.raises(RuntimeError), _stop_event.registered(tmp_path, lambda: None):
        raise RuntimeError("boom")
    assert list(run_folder(tmp_path).glob("*.pid")) == []


@pytest.mark.integration
def test_the_stop_file_makes_a_registered_process_call_its_stop_handler_once(tmp_path: Path) -> None:
    stopped: list[int] = []
    with _stop_event.registered(tmp_path, lambda: stopped.append(1)):
        time.sleep(0.2)  # wait-ok: observe that registration alone does not trigger a stop callback
        assert stopped == []
        _stop_event.raise_stop(tmp_path)
        eventually(lambda: stopped, "registered process to handle the stop")
        time.sleep(0.3)  # wait-ok: observe that the watcher does not deliver a second callback
    assert stopped == [1]


def test_a_stop_file_left_by_a_dead_update_stops_nothing(tmp_path: Path) -> None:
    _stop_event.raise_stop(tmp_path)
    old = time.time() - _stop_event.STOP_VALID_SECONDS - 5
    os.utime(_stop_event.stop_path(tmp_path), (old, old))
    assert not _stop_event.stop_raised(tmp_path)


def test_global_stop_honours_protected_pids(tmp_path: Path) -> None:
    _stop_event.raise_stop(tmp_path, {os.getpid()})
    assert _stop_event.stop_raised(tmp_path)
    assert not _stop_event.stop_raised(tmp_path, pid=os.getpid())


def test_clearing_the_stop_event_twice_is_fine(tmp_path: Path) -> None:
    _stop_event.raise_stop(tmp_path)
    _stop_event.clear_stop(tmp_path)
    _stop_event.clear_stop(tmp_path)
    assert not _stop_event.stop_path(tmp_path).exists()


def test_running_removes_the_files_of_dead_processes_and_unreadable_files(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    folder = run_folder(tmp_path)
    folder.mkdir(parents=True)
    dead_pid = os.getpid() + 1
    process = psutil.Process

    def inspect(pid: int) -> psutil.Process:
        if pid == dead_pid:
            raise psutil.NoSuchProcess(pid)
        return process(pid)

    monkeypatch.setattr(_stop_event, "psutil", SimpleNamespace(Process=inspect, Error=psutil.Error, NoSuchProcess=psutil.NoSuchProcess, STATUS_ZOMBIE=psutil.STATUS_ZOMBIE))
    dead = folder / f"{dead_pid}.pid"
    dead.write_text(str(dead_pid), encoding="ascii")
    garbage = folder / "oops.pid"
    garbage.write_text("not a number", encoding="ascii")
    own = folder / f"{os.getpid()}.pid"
    own.write_text(str(os.getpid()), encoding="ascii")
    assert _stop_event.running(tmp_path) == [os.getpid()]
    assert not dead.exists()
    assert not garbage.exists()
    assert own.exists()


def test_a_pid_that_a_newer_process_reuses_is_stale(tmp_path: Path) -> None:
    folder = run_folder(tmp_path)
    folder.mkdir(parents=True)
    registration = folder / f"{os.getpid()}.pid"
    registration.write_text(str(os.getpid()), encoding="ascii")
    long_ago = time.time() - 86400 * 365
    os.utime(registration, (long_ago, long_ago))
    assert _stop_event.running(tmp_path) == []
    assert not registration.exists()


def test_stop_all_raises_the_event_and_returns_at_once_when_nothing_runs(tmp_path: Path) -> None:
    assert _stop_event.stop_all(tmp_path) == []
    assert _stop_event.stop_path(tmp_path).is_file()


@pytest.mark.parametrize(("platform", "remaining"), [("win32", [4242]), ("linux", [])])
def test_stop_waits_for_a_windows_legion_launcher_after_its_python_unregisters(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, platform: str, remaining: list[int]) -> None:
    launcher = Mock(pid=4242)
    launcher.name.return_value = "Legion.EXE"
    python = Mock(pid=4243)
    python.name.return_value = "python.exe"
    registered = Mock(pid=4244)
    registered.parents.return_value = [python, launcher]
    monkeypatch.setattr(_stop_event, "sys", SimpleNamespace(platform=platform, stderr=sys.stderr))
    # The real parent chain is the process table; a real process may hold a fake id there.
    monkeypatch.setattr(_process, "ancestors", lambda _pid, _lookup=None: [])
    folder = run_folder(tmp_path)
    folder.mkdir(parents=True)
    (folder / "4244.pid").write_text("4244", encoding="ascii")
    process = psutil.Process
    registered.create_time.return_value = 0
    registered.status.return_value = psutil.STATUS_RUNNING
    registered.is_running.side_effect = lambda: not _stop_event.stop_path(tmp_path).exists()
    monkeypatch.setattr(
        _stop_event,
        "psutil",
        SimpleNamespace(
            Process=lambda pid: registered if pid == 4244 else process(pid),
            Error=psutil.Error,
            NoSuchProcess=psutil.NoSuchProcess,
            STATUS_ZOMBIE=psutil.STATUS_ZOMBIE,
        ),
    )
    launcher.is_running.return_value = True
    launcher.status.return_value = psutil.STATUS_RUNNING
    assert _stop_event.stop_all(tmp_path, timeout=0, updating=True) == remaining


def test_stop_all_protects_the_caller_and_its_registered_ancestor(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    stopped: list[bool] = []
    parent = run_folder(tmp_path) / f"{os.getppid()}.pid"
    with _stop_event.registered(tmp_path, lambda: stopped.append(True)):
        parent.write_text(str(os.getppid()), encoding="ascii")
        assert _stop_event.stop_all(tmp_path, timeout=0.2, updating=True) == []
        assert not _stop_event.stop_raised(tmp_path, pid=os.getppid())
        time.sleep(0.2)  # wait-ok: observe that no stop callback fires for the protected process
        assert stopped == []
        assert set(_stop_event.running(tmp_path)) == {os.getpid(), os.getppid()}
    assert capsys.readouterr().err.splitlines() == ["Restart this session after the legion update."]


def test_stop_all_during_uninstall_does_not_ask_a_registered_ancestor_to_restart(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    with _stop_event.registered(tmp_path, lambda: None):
        parent = run_folder(tmp_path) / f"{os.getppid()}.pid"
        parent.write_text(str(os.getppid()), encoding="ascii")
        assert _stop_event.stop_all(tmp_path) == []
        assert not _stop_event.stop_raised(tmp_path, pid=os.getppid())
    assert capsys.readouterr().err == ""


# The process id a started process registered: on Windows a venv's python.exe starts the real one, so it is not the Popen pid.
def registered_pid(home: Path) -> int:
    eventually(lambda: list(run_folder(home).glob("*.pid")), "child to register for stop")
    (registration,) = run_folder(home).glob("*.pid")
    return int(registration.read_text(encoding="utf-8").splitlines()[0])


# A process that registers, then sleeps; `handler` is the Python text of its stop handler.
def start_registered(home: Path, handler: str, seconds: float, account: tuple[str, str] | None = None) -> subprocess.Popen[bytes]:
    lines = [
        "import os, sys, time",
        "from pathlib import Path",
        "from legion.core import _stop_event",
        f"with _stop_event.registered(Path(sys.argv[1]), {handler}, account={account!r}):",
        f"    time.sleep({seconds})",
    ]
    return subprocess.Popen([sys.executable, "-c", os.linesep.join(lines), str(home)])


@pytest.mark.integration
def test_stop_all_waits_until_a_registered_process_is_gone(tmp_path: Path) -> None:
    child = start_registered(tmp_path, "lambda: None", 1.5)
    try:
        registered_pid(tmp_path)
        started = time.monotonic()
        assert _stop_event.stop_all(tmp_path, timeout=30, poll=0.05) == []
        assert time.monotonic() - started >= 0.5
    finally:
        child.kill()
        child.wait()


@pytest.mark.integration
def test_stop_all_times_out_if_a_process_unregisters_but_is_still_shutting_down(tmp_path: Path) -> None:
    code = """
import sys, threading, time
from pathlib import Path
from legion.core import _stop_event
stopped = threading.Event()
with _stop_event.registered(Path(sys.argv[1]), stopped.set):
    stopped.wait(30)
sys.stdin.read()
"""
    with subprocess.Popen([sys.executable, "-c", code, str(tmp_path)], stdin=subprocess.PIPE) as child:
        try:
            pid = registered_pid(tmp_path)
            assert _stop_event.stop_all(tmp_path, timeout=2, poll=0.05) == [pid]
            assert list(run_folder(tmp_path).glob("*.pid")) == []
        finally:
            child.communicate(timeout=10)


@pytest.mark.integration
def test_stop_all_waits_for_a_real_process_that_ends_on_the_stop_file_and_leaves_no_registration(tmp_path: Path) -> None:
    child = start_registered(tmp_path, "lambda: os._exit(0)", 60, ("codex", "owner-a"))
    try:
        pid = registered_pid(tmp_path)
        registration = run_folder(tmp_path) / f"{pid}.pid"
        assert registration.read_text(encoding="utf-8").splitlines() == [str(pid), "codex", "owner-a"]
        assert _stop_event.running(tmp_path) == [pid]
        assert _stop_event.stop_all(tmp_path, timeout=30, poll=0.05, updating=True) == []
        assert child.poll() == 0 or child.wait(30) == 0
    finally:
        child.kill()
    assert list(run_folder(tmp_path).glob("*.pid")) == []


@pytest.mark.integration
def test_stop_all_times_out_naming_a_process_that_ignores_the_stop_file(tmp_path: Path) -> None:
    child = start_registered(tmp_path, "lambda: None", 60)
    try:
        pid = registered_pid(tmp_path)
        assert _stop_event.stop_all(tmp_path, timeout=0.5, poll=0.05) == [pid]
    finally:
        child.kill()
        child.wait()


# The real MCP server: it registers, serves over stdio and exits when the stop file appears.
@pytest.mark.integration
def test_the_mcp_server_registers_and_exits_on_the_stop_event(tmp_path: Path) -> None:
    pytest.importorskip("mcp")
    server = subprocess.Popen([sys.executable, "-I", "-m", "legion.cli", "--home", str(tmp_path), "mcp"], stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    try:
        registered_pid(tmp_path)
        _stop_event.raise_stop(tmp_path)
        assert server.wait(30) == 0
    finally:
        if server.poll() is None:
            server.kill()
        for stream in (server.stdin, server.stdout, server.stderr):
            if stream:
                stream.close()
    assert _stop_event.running(tmp_path) == []
