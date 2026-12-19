import contextlib
import dataclasses
import io
import json
import subprocess
import sys
import threading
import time
import urllib.request
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import pytest
from cli_runner import run

from legion.core import _plugin, _stop_event
from legion.services.installation import _update
from legion.services.lifecycle import _lifecycle

SOURCE = "BlackGad/ps-legion-marketplace"
URL = f"https://raw.githubusercontent.com/{SOURCE}/stable/plugins/legion/plugin.json"
FAILURE = "Update check failed. Could not read the installed or GitHub plugin manifest.\n"
CHECKING = "Checking the stable release...\n"
AVAILABLE = "Run legion update to install the available release.\nLegion 0.3.0 is installed. Stable release 0.4.0 is available.\n"


@pytest.fixture
def plugin(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    root = tmp_path / "fork" / "plugins" / "legion"
    root.mkdir(parents=True)
    (root / "plugin.json").write_text('{"name":"legion","version":"0.3.0"}', encoding="utf-8")
    monkeypatch.setattr(_plugin, "PLUGIN_ROOT", root)
    return root


@pytest.fixture
def remote(monkeypatch: pytest.MonkeyPatch) -> dict[str, Any]:
    state: dict[str, Any] = {"text": '{"name":"legion","version":"0.4.0"}', "calls": [], "fail": False}

    # Cache and manifest tests must not depend on the daemon worker meeting its real deadline.
    # The subprocess tests below exercise that deadline with the real downloader.
    def download_fake(_deadline: float) -> str:
        state["calls"].append(URL)
        if state["fail"]:
            raise OSError("private fixture detail")
        return state["text"]

    monkeypatch.setattr(_update, "_download", download_fake)
    return state


def cache_path(home: Path) -> Path:
    return home / ".legion" / "temp" / "update.json"


def save_cache(home: Path, **changes: Any) -> Path:
    path = cache_path(home)
    path.parent.mkdir(parents=True, exist_ok=True)
    record = {"Source": SOURCE, "CheckedAt": datetime.now(UTC).isoformat(), "Available": "0.4.0", "Failed": False}
    record.update(changes)
    path.write_text(json.dumps(record), encoding="utf-8")
    return path


def test_check_cache_and_running_manifest(plugin: Path, remote: dict[str, Any], tmp_path: Path) -> None:
    result = _update.get_update(plugin, tmp_path)
    assert result is not None
    assert (result.installed, result.available, result.newer) == ("0.3.0", "0.4.0", True)
    assert remote["calls"] == [URL]
    path = cache_path(tmp_path)
    before = path.read_bytes()
    record = _update.UpdateCache.from_json(before.decode())
    assert dataclasses.is_dataclass(record)
    field = "failed"
    with pytest.raises(dataclasses.FrozenInstanceError):
        setattr(record, field, True)
    assert set(json.loads(before)) == {"Source", "CheckedAt", "Available", "Failed"}
    assert _update.get_update(plugin, tmp_path) == result
    assert path.read_bytes() == before
    (plugin / "plugin.json").write_text('{"name":"legion","version":"0.4.0"}', encoding="utf-8")
    updated = _update.get_update(plugin, tmp_path)
    assert updated is not None
    assert not updated.newer
    assert remote["calls"] == [URL]
    remote["text"] = '{"name":"legion","version":"0.10.0"}'
    forced = _update.get_update(plugin, tmp_path, force=True)
    assert forced is not None
    assert forced.available == "0.10.0"
    assert forced.newer
    assert remote["calls"] == [URL, URL]


@pytest.mark.parametrize(
    "changes",
    [
        {"CheckedAt": (datetime.now(UTC) - timedelta(days=2)).isoformat()},
        {"CheckedAt": (datetime.now(UTC) - timedelta(days=1, seconds=1)).isoformat()},
        {"CheckedAt": (datetime.now(UTC) + timedelta(days=1)).isoformat()},
        {"CheckedAt": "bad"},
        {"Source": SOURCE.lower()},
        {"Available": "bad"},
        {"Available": None},
    ],
)
def test_invalid_or_expired_cache_refreshes(plugin: Path, remote: dict[str, Any], tmp_path: Path, changes: dict[str, Any]) -> None:
    save_cache(tmp_path, **changes)
    assert _update.get_update(plugin, tmp_path) is not None
    assert remote["calls"] == [URL]


@pytest.mark.parametrize("text", ["{", "[]", "null", "{}", '{"Source": 1}', '{"Source": "x", "CheckedAt": false}'])
def test_bad_cache_shape_refreshes(plugin: Path, remote: dict[str, Any], tmp_path: Path, text: str) -> None:
    save_cache(tmp_path).write_text(text, encoding="utf-8")
    assert _update.get_update(plugin, tmp_path) is not None
    assert remote["calls"] == [URL]


@pytest.mark.usefixtures("plugin")
def test_failure_cached_and_force_reports_one_safe_line(remote: dict[str, Any], tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    remote["fail"] = True
    assert run(["--home", str(tmp_path), "update", "--check"]) == 1
    captured = capsys.readouterr()
    assert captured.out == CHECKING
    assert captured.err == FAILURE
    record = json.loads(cache_path(tmp_path).read_text())
    assert record["Failed"] is True
    assert record["Available"] is None
    assert run(["--home", str(tmp_path), "update", "--check"]) == 1
    assert len(remote["calls"]) == 1
    captured = capsys.readouterr()
    assert captured.out == CHECKING
    assert captured.err == FAILURE
    assert run(["--home", str(tmp_path), "update", "--check", "--force"]) == 1
    captured = capsys.readouterr()
    assert captured.out == CHECKING
    assert captured.err == FAILURE
    assert len(remote["calls"]) == 2


@pytest.mark.parametrize("bad", ["{", "[]", "null", '{"name":"other","version":"0.4.0"}', '{"name":"legion","version":"invalid"}', '{"name":"legion"}', '{"name":"legion","version":null}'])
@pytest.mark.parametrize("installed", [False, True])
def test_bad_manifests(plugin: Path, remote: dict[str, Any], tmp_path: Path, capsys: pytest.CaptureFixture[str], bad: str, installed: bool) -> None:
    if installed:
        (plugin / "plugin.json").write_text(bad, encoding="utf-8")
    else:
        remote["text"] = bad
    assert run(["--home", str(tmp_path), "update", "--check", "--force"]) == 1
    captured = capsys.readouterr()
    assert captured.out == CHECKING
    assert captured.err == FAILURE
    assert len(remote["calls"]) == (0 if installed else 1)


@pytest.mark.parametrize("flags", [["--check"], ["--check", "--force"], ["--force", "--check"]])
@pytest.mark.usefixtures("plugin")
def test_check_output(remote: dict[str, Any], tmp_path: Path, capsys: pytest.CaptureFixture[str], flags: list[str]) -> None:
    assert run(["--home", str(tmp_path), "update", *flags]) == 0
    assert capsys.readouterr().out == CHECKING + AVAILABLE
    remote["text"] = '{"name":"legion","version":"0.3.0"}'
    assert run(["--home", str(tmp_path), "update", "--check", "--force"]) == 0
    assert capsys.readouterr().out == CHECKING + "Legion 0.3.0 is installed. Stable release 0.3.0 is available.\n"


@pytest.mark.usefixtures("plugin", "remote")
def test_check_json(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    assert run(["--home", str(tmp_path), "update", "--check", "--json"]) == 0
    captured = capsys.readouterr()
    assert json.loads(captured.out) == {"ok": True, "data": {"installed": "0.3.0", "available": "0.4.0", "newer": True}, "warnings": [], "error": None}
    assert captured.err == CHECKING


@pytest.mark.usefixtures("plugin")
def test_check_json_failure(remote: dict[str, Any], tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    remote["fail"] = True
    assert run(["--home", str(tmp_path), "update", "--check", "--json"]) == 1
    captured = capsys.readouterr()
    assert json.loads(captured.out) == {"ok": False, "data": None, "warnings": [], "error": {"code": "failed", "message": FAILURE.strip()}}
    assert captured.err == CHECKING


def test_update_json_requires_check(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]) -> None:
    def refuse(_home: Path) -> None:
        pytest.fail("update started before rejecting --json")

    monkeypatch.setattr(_lifecycle, "first_run", refuse)
    assert run(["--home", str(tmp_path), "update", "--json", "--dry-run"]) == 2
    captured = capsys.readouterr()
    assert captured.out == ""
    assert captured.err.endswith("Error: --json requires --check\n")


@pytest.mark.usefixtures("plugin", "remote")
def test_check_with_a_running_member_reports_only_availability(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    with _stop_event.registered(tmp_path, account=("claude-a", "claude", "member")):
        assert run(["--home", str(tmp_path), "update", "--check"]) == 0
    assert capsys.readouterr().out == CHECKING + AVAILABLE


@pytest.mark.parametrize("blocker", ["file as the parent", "folder at the destination", "cleanup refused"])
@pytest.mark.usefixtures("plugin")
def test_unsavable_cache_keeps_the_check_result(remote: dict[str, Any], tmp_path: Path, capsys: pytest.CaptureFixture[str], blocker: str) -> None:
    path = cache_path(tmp_path)
    if blocker == "file as the parent":
        path.parent.parent.mkdir(parents=True)
        path.parent.write_text("not a folder", encoding="utf-8")
    else:
        path.mkdir(parents=True)

    def refuse(_path: Path, **_options: object) -> None:
        raise PermissionError(13, "Permission denied")

    with pytest.MonkeyPatch.context() as patch:
        if blocker == "cleanup refused":
            patch.setattr(Path, "unlink", refuse)
        assert run(["--home", str(tmp_path), "update", "--check", "--force"]) == 0
    assert capsys.readouterr().out == CHECKING + AVAILABLE
    assert remote["calls"] == [URL]
    assert [item.name for item in path.parent.parent.iterdir()] == ["temp"]
    if blocker == "folder at the destination":
        assert [item.name for item in path.parent.iterdir()] == ["update.json"]


def test_concurrent_writers_never_show_a_reader_a_partial_cache(plugin: Path, remote: dict[str, Any], tmp_path: Path) -> None:
    remote["text"] = '{"name":"legion","version":"10.20.30-a-much-longer-prerelease-name"}'
    path = cache_path(tmp_path)
    assert _update.get_update(plugin, tmp_path, force=True) is not None
    stop = threading.Event()
    broken: list[str] = []

    def write(fail: bool) -> None:
        while not stop.is_set():
            remote["fail"] = fail
            with contextlib.suppress(OSError, ValueError):
                _update.get_update(plugin, tmp_path, force=True)

    def read() -> None:
        while not stop.is_set():
            try:
                text = path.read_text(encoding="utf-8-sig")
            except OSError:
                continue  # Windows may refuse an open while the file is being replaced; that is not a partial record.
            try:
                _update.UpdateCache.from_json(text)
            except (ValueError, TypeError):
                broken.append(text)

    workers = [threading.Thread(target=write, args=(fail,)) for fail in (False, True)] + [threading.Thread(target=read) for _ in range(2)]
    for worker in workers:
        worker.start()
    time.sleep(3)  # wait-ok: give concurrent readers and writers a fixed stress-test window
    stop.set()
    for worker in workers:
        worker.join()
    assert broken == []
    assert [item.name for item in path.parent.iterdir()] == [path.name]


def test_default_home_and_powershell_timestamp(plugin: Path, remote: dict[str, Any]) -> None:
    path = save_cache(Path.home(), CheckedAt=datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%S.%f") + "0+00:00")
    assert _update.get_update(plugin) is not None
    assert remote["calls"] == []
    assert path.exists()


@pytest.mark.parametrize(
    ("left", "right", "expected"),
    [
        ("0.10.0", "0.9.0", 1),
        ("2.0.0", "10.0.0", -1),
        ("1.0.0-alpha", "1.0.0", -1),
        ("1.0.0-alpha.2", "1.0.0-alpha.10", -1),
        ("1.0.0-1", "1.0.0-alpha", -1),
        ("1.0.0-alpha", "1.0.0-alpha.1", -1),
        ("1.0.0+one", "1.0.0+two", 0),
        ("1", "1.0.0", 0),
        ("1.2", "1.2.0", 0),
        ("01.2.3", "1.2.3", 0),
        ("1.0.0-A", "1.0.0-a", -1),
        ("1.0.0-999999999999999", "1.0.0-999999999999998", 1),
        ("1.0.0-9999999999", "1.0.0-10000000000", 1),
        ("1.0.0-2147483648", "1.0.0-9", 1),
    ],
)
def test_version_order(left: str, right: str, expected: int) -> None:
    assert _update.compare_versions(left, right) == expected
    assert _update.compare_versions(right, left) == -expected


@pytest.mark.parametrize("version", ["", "v1.2.3", "1.2.3.4", "1.2.3-01", "1.2.3-", "1.2.3+", "2147483648.0.0"])
def test_invalid_version(version: str) -> None:
    with pytest.raises(ValueError):
        _update.compare_versions(version, "1.0.0")


@pytest.mark.parametrize("elapsed", [0.0, 1.25])
def test_download_reads_remote_body(monkeypatch: pytest.MonkeyPatch, elapsed: float) -> None:
    calls = []
    started = 500.2
    deadline = started + 30
    monkeypatch.setattr(_update.time, "monotonic", lambda: started + elapsed)

    def open_fake(url: str, *, timeout: float) -> io.BytesIO:
        calls.append((url, timeout))
        return io.BytesIO(b"\xef\xbb\xbfnull")

    monkeypatch.setattr(urllib.request, "urlopen", open_fake)
    # The fake clock isolates timeout arithmetic; subprocess tests verify the real three-second deadline.
    assert _update._download(deadline) == "null"
    assert len(calls) == 1
    assert calls[0][0] == URL
    # (500.2 + 30) - 500.2 is 30.000000000000057 because of floating-point rounding.
    assert calls[0][1] == pytest.approx(30 - elapsed, rel=0, abs=1e-12)


@pytest.mark.integration
@pytest.mark.parametrize("stage", ["open", "body"])
def test_stalled_download_deadline_through_process_exit(plugin: Path, tmp_path: Path, stage: str) -> None:
    # Replaces the opener in a fresh interpreter: includes daemon/shutdown behavior, not just the caller's timeout.
    script = """
import sys, time, urllib.request
from pathlib import Path
from legion import cli as _cli
from legion.core import _plugin
class Response:
    def __enter__(self): return self
    def __exit__(self, *args): pass
    def read(self):
        time.sleep(60)
def stalled(*args, **kwargs):
    if sys.argv[3] == 'open': time.sleep(60)
    return Response()
urllib.request.urlopen = stalled
_plugin.PLUGIN_ROOT = Path(sys.argv[1])
Path(sys.argv[4]).write_text(str(time.monotonic()), encoding='utf-8')
_cli.main(['--home', sys.argv[2], 'update', '--check', '--force'], prog_name='legion')
"""
    marker = tmp_path / "cli-started"
    process = subprocess.run([sys.executable, "-c", script, str(plugin), str(tmp_path), stage, str(marker)], capture_output=True, text=True, timeout=60, check=False)
    finished = time.monotonic()
    assert process.returncode == 1, process.stderr
    assert process.stdout == CHECKING
    assert process.stderr == FAILURE
    # Exclude interpreter startup and imports, but include the CLI call and process exit.
    elapsed = finished - float(marker.read_text(encoding="utf-8"))
    # With 32 CPU workers on one core, exit/wait overhead reached 5.5 s and marker-to-exit 9.3 s.
    # Leave scheduling slack while staying well below the fake opener's 60 s stall.
    assert 2.5 <= elapsed < 12
    assert json.loads(cache_path(tmp_path).read_text())["Failed"] is True
