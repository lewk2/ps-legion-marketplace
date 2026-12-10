import json
import multiprocessing
import runpy
import subprocess
import sys
import threading
import time
from _thread import interrupt_main
from contextlib import redirect_stdout
from multiprocessing.synchronize import Event
from pathlib import Path
from types import ModuleType
from unittest.mock import patch

import psutil
import pytest
from conftest import REPO
from test_replay import watch as watch_fixture
from test_watch import Commands

watch = watch_fixture
SKILL = REPO / "plugins/legion/skills/legion-narrator"


def test_route_serves_only_page_and_snapshot(watch: ModuleType, tmp_path: Path) -> None:
    page = SKILL / "assets/index.html"
    data = tmp_path / "data.json"
    assert watch.route("/", page, data) == (page, "text/html; charset=utf-8")
    assert watch.route("/data.json", page, data) == (data, "application/json")
    for path in ("/state.json", "/config.json", "/assets/", "/assets/index.html", "/../data.json", "/%2e%2e/data.json", "/data.json/", "/?file=state.json"):
        assert watch.route(path, page, data) is None
    assert "Work update" in page.read_text(encoding="utf-8")


def start_watcher(repo: Path, stop: Event) -> None:
    # Deliver the same KeyboardInterrupt as Ctrl+C, including on Windows CI without a console.
    def interrupt_on_stop() -> None:
        stop.wait()
        interrupt_main()

    threading.Thread(target=interrupt_on_stop, daemon=True).start()
    source = Commands(repo)
    sys.path.insert(0, str(SKILL))
    with (repo / "console").open("w", encoding="utf-8") as log, redirect_stdout(log), patch.object(subprocess, "run", source.run):
        runpy.run_path(str(SKILL / "watch.py"), run_name="__main__")


@pytest.mark.integration
def test_watcher_binds_loopback_publishes_and_stops(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    folder = tmp_path / ".legion/temp/narrator"
    folder.mkdir(parents=True)
    (folder / "config.json").write_text('{"provider":"none","port":0}', encoding="utf-8")
    monkeypatch.chdir(tmp_path)
    ctx = multiprocessing.get_context("spawn")
    stop = ctx.Event()
    child = ctx.Process(target=start_watcher, args=(tmp_path, stop))
    child.start()
    try:
        deadline = time.monotonic() + 15
        while time.monotonic() < deadline and child.is_alive():
            path = folder / "data.json"
            if path.exists() and (data := json.loads(path.read_text(encoding="utf-8")))["work"]["stage"] == "Tasks":
                break
            time.sleep(0.05)
        else:
            pytest.fail("Watcher did not publish the live stage")
        assert data["mode"] == "metrics-only"
        assert data["identity"]["guardian"] == "guardian-a"
        assert child.pid is not None
        listeners = [c.laddr for c in psutil.Process(child.pid).net_connections(kind="tcp") if c.status == psutil.CONN_LISTEN]
        assert len(listeners) == 1
        host, port = listeners[0]
        assert host == "127.0.0.1"
        assert port > 0
        assert f"http://127.0.0.1:{port}/" in (tmp_path / "console").read_text(encoding="utf-8")
        stop.set()
        child.join(10)
        assert child.exitcode == 0
        assert (tmp_path / "console").read_text(encoding="utf-8").splitlines()[-1] == "Watcher stopped."
    finally:
        if child.is_alive():
            child.terminate()
            child.join(5)
