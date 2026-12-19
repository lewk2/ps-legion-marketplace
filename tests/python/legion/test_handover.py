import json
import os
import shutil
import subprocess
import sys
import time
from pathlib import Path
from typing import TextIO

import pytest
from app_fakes import make_link

from legion.services.installation import _handover, _uv_tool
from legion.services.status import status
from waiting import eventually

WINDOWS = sys.platform == "win32"


@pytest.mark.skipif(not WINDOWS, reason="Windows locked files")
def test_purge_retries_after_a_locked_file(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    file = tmp_path / "locked"
    file.touch()
    pauses: list[int] = []
    unlink = Path.unlink

    def unlink_after_pause(path: Path, missing_ok: bool = False) -> None:
        if path == file and not pauses:
            raise PermissionError("file is locked")
        unlink(path, missing_ok=missing_ok)

    monkeypatch.setattr(Path, "unlink", unlink_after_pause)
    monkeypatch.setattr(_handover.time, "sleep", pauses.append)
    _handover.purge_folder(file)
    assert pauses == [1]
    assert not file.exists()


@pytest.mark.parametrize("root_link", [False, True])
def test_cleanup_only_purge_spares_link_targets(tmp_path: Path, root_link: bool) -> None:
    legion = tmp_path / ".legion %PATH%"
    outside = tmp_path / "outside"
    outside.mkdir()
    (outside / "keep.txt").write_text("owner", encoding="utf-8")
    make_link(legion if root_link else legion / "configuration/link", outside)
    _handover.purge_folder(legion)
    assert not os.path.lexists(legion)
    assert (outside / "keep.txt").read_text(encoding="utf-8") == "owner"


def test_start_runs_base_python_detached_and_prepares_the_log(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    started: list[tuple[list[str], dict[str, object]]] = []
    monkeypatch.setattr(_handover.subprocess, "Popen", lambda command, **options: started.append((command, options)))
    log = tmp_path / ".legion/temp/uv-tool.log"
    stop = tmp_path / "stop"
    _handover.start(["uv", "tool", "uninstall", "legion"], [stop], purge=[tmp_path / ".legion"], log=log)
    ((command, options),) = started
    assert command[:3] == [getattr(sys, "_base_executable", sys.executable), "-I", "-c"]
    flags = subprocess.CREATE_NO_WINDOW if sys.platform == "win32" else 0
    assert json.loads(command[4]) == [[os.getpid()], _handover.UV_WAIT_SECONDS, [str(stop)], [str(tmp_path / ".legion")], ["uv", "tool", "uninstall", "legion"], str(log), None, flags, None]
    assert options["stdin"] == options["stdout"] == options["stderr"] == subprocess.DEVNULL
    assert log.is_file()
    assert ("creationflags" in options) if WINDOWS else options["start_new_session"] is True


def test_cleanup_only_purge_starts_when_it_cannot_create_the_log(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    folder = tmp_path / ".legion"
    folder.mkdir()
    (folder / "temp").touch()
    started: list[list[str]] = []
    monkeypatch.setattr(_handover.subprocess, "Popen", lambda command, **_options: started.append(command))

    _handover.start([], [], purge=[folder], log=folder / "temp/uv-tool.log")

    (command,) = started
    assert json.loads(command[4])[3:7] == [[str(folder)], [], None, None]


@pytest.mark.parametrize(("exit_code", "purge"), [(0, False), (2, False), (0, True), (2, True), (None, True), ("missing", True)])
def test_handover_result_controls_purge(tmp_path: Path, exit_code: int | str | None, purge: bool, monkeypatch: pytest.MonkeyPatch) -> None:
    purge_root = tmp_path / ".legion"
    log = tmp_path / _uv_tool.HANDOVER_LOG
    log.parent.mkdir(parents=True)
    stop = tmp_path / "stop"
    stop.touch()
    command = ["fake-uv", "legion[mcp] & 100% !x!"]

    def run(arguments: list[str], *, stdout: TextIO, stderr: TextIO, **_options: object) -> subprocess.CompletedProcess[bytes]:
        assert arguments == command
        assert stdout is stderr
        if exit_code == "missing":
            raise FileNotFoundError("uv is missing")
        assert isinstance(exit_code, int)
        print("uv output", file=stdout)
        print("uv error", file=stderr)
        return subprocess.CompletedProcess(arguments, exit_code)

    pids = [os.getpid()] if exit_code is None else []
    monkeypatch.setattr(sys, "argv", ["handover", json.dumps([pids, 0, [str(stop)], [str(purge_root)] if purge else [], command, str(log), None, 0, None])])
    monkeypatch.setattr(subprocess, "run", run)
    assert _handover.main() == (exit_code if isinstance(exit_code, int) else 1)
    assert not stop.exists()
    assert purge_root.exists() is (not purge or exit_code != 0)
    monkeypatch.setattr(shutil, "which", lambda _command: None)
    assert any("Legion handover failed" in line and str(log) in line for line in status(tmp_path, tmp_path).warnings) is (exit_code != 0)
    if purge_root.exists():
        output = log.read_text(encoding="utf-8")
        if exit_code is None:
            assert "Timed out waiting for the legion command to exit" in output
        elif exit_code == "missing":
            assert "legion handover failed: uv is missing" in output
        else:
            assert "uv output" in output
            assert "uv error" in output
            assert f"exited {exit_code}" in output
        assert (_handover.FAILURE_PREFIX in output) is (exit_code != 0)


@pytest.mark.parametrize("receipt_fails", [False, True])
def test_update_handover_reports_completion_after_recording_the_source(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, receipt_fails: bool) -> None:
    log = tmp_path / _uv_tool.HANDOVER_LOG
    log.parent.mkdir(parents=True)
    receipt = tmp_path / "source"
    if receipt_fails:
        receipt.mkdir()
    command = ["fake-uv", "tool", "install", "legion"]
    monkeypatch.setattr(sys, "argv", ["handover", json.dumps([[42], 10, [], [], command, str(log), [str(receipt), "test source"], 0, "1.2.3"])])

    def wait(pid: int, _deadline: float) -> None:
        assert pid == 42
        assert log.read_text(encoding="utf-8") == "Waiting for the Legion command to exit...\n"

    def run(arguments: list[str], **options: object) -> subprocess.CompletedProcess[bytes]:
        assert arguments == command
        assert options["stdout"] == options["stderr"] == subprocess.DEVNULL
        assert log.read_text(encoding="utf-8").splitlines()[-1] == "Installing Legion 1.2.3..."
        return subprocess.CompletedProcess(arguments, 0)

    monkeypatch.setattr(_handover, "_wait_for_exit", wait)
    monkeypatch.setattr(subprocess, "run", run)
    assert _handover.main() == int(receipt_fails)
    last_line = log.read_text(encoding="utf-8").splitlines()[-1]
    if receipt_fails:
        assert last_line.startswith(f"{_handover.FAILURE_PREFIX} could not record the installed source")
        assert _uv_tool.handover_failure(tmp_path) is not None
    else:
        assert last_line == "Legion updated."
        assert receipt.read_text(encoding="utf-8") == "test source"
        assert _uv_tool.handover_failure(tmp_path) is None


@pytest.mark.integration
def test_uv_handover_waits_for_exit_before_running_uv(tmp_path: Path) -> None:
    folder = tmp_path / "constraints %PATH%"
    folder.mkdir()
    log = tmp_path / "uv.log"
    ready = tmp_path / "ready"
    result_file = tmp_path / "uv ran"
    code = """
import sys
from pathlib import Path
from legion.services.installation import _handover
log, folder, ready, result_file = map(Path, sys.argv[1:])
command = [sys.executable, "-c", "import sys; from pathlib import Path; Path(sys.argv[1]).write_text(sys.argv[2]); print('uv output')", str(result_file), "legion[mcp] & 100% !x!"]
_handover.start(command, [folder], purge=[], log=log)
ready.touch()
sys.stdin.read()
"""
    command = [sys.executable, "-c", code, str(log), str(folder), str(ready), str(result_file)]
    environment = {**os.environ, "PYTHONDONTWRITEBYTECODE": "1"}
    with subprocess.Popen(command, stdin=subprocess.PIPE, stderr=subprocess.PIPE, env=environment) as parent:
        try:
            eventually(lambda: ready.exists() or parent.poll() is not None, "handover parent to report readiness or exit")
            if not ready.exists():
                _, errors = parent.communicate(timeout=30)
                pytest.fail(f"Handover parent did not report readiness: {errors.decode(errors='replace')}")
            deadline = time.monotonic() + 1.5
            while time.monotonic() < deadline:
                assert folder.is_dir()
                assert not result_file.exists()
                time.sleep(0.05)  # wait-ok: sample for premature handover throughout the observation window
        finally:
            if parent.poll() is None:
                parent.communicate(timeout=30)
    eventually(lambda: not folder.exists(), "handover to remove the folder")
    assert result_file.read_text(encoding="utf-8") == "legion[mcp] & 100% !x!"
    assert "uv output" in log.read_text(encoding="utf-8")
    assert _handover.FAILURE_PREFIX not in log.read_text(encoding="utf-8")
