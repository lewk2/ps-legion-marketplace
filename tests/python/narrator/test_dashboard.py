import json
import multiprocessing
import runpy
import subprocess
import sys
import threading
from _thread import interrupt_main
from contextlib import redirect_stdout
from http.client import HTTPConnection
from multiprocessing.synchronize import Event
from pathlib import Path
from unittest.mock import patch

import psutil
import pytest
from conftest import REPO, Fence
from test_watch import Commands
from waiting import eventually

SKILL = REPO / "plugins/legion/skills/legion-narrator"


def start_watcher(repo: Path, stop: Event) -> None:
    # Deliver the same KeyboardInterrupt as Ctrl+C, including on Windows CI without a console.
    def interrupt_on_stop() -> None:
        stop.wait()
        interrupt_main()

    threading.Thread(target=interrupt_on_stop, daemon=True).start()
    source = Commands(repo)
    sys.path.insert(0, str(SKILL))
    sys.argv = [str(SKILL / "watch.py"), "--port", "0"]
    with (repo / "console").open("w", encoding="utf-8") as log, redirect_stdout(log), patch.object(subprocess, "run", source.run):
        runpy.run_path(str(SKILL / "watch.py"), run_name="__main__")


@pytest.mark.integration
def test_watcher_binds_loopback_publishes_and_stops(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, fence: Fence) -> None:
    folder = tmp_path / ".legion/temp/narrator"
    monkeypatch.chdir(tmp_path)
    ctx = multiprocessing.get_context("spawn")
    stop = ctx.Event()
    child = ctx.Process(target=start_watcher, args=(tmp_path, stop))
    child.start()
    try:

        def live_snapshot() -> dict | None:
            assert child.is_alive(), "Watcher stopped before publishing the live stage"
            path = folder / "data.json"
            if path.exists():
                data = json.loads(path.read_text(encoding="utf-8"))
                if data["work"]["stage"] == "Tasks" and data["work"]["activity"] == "reviewing":
                    return data
            return None

        data = eventually(live_snapshot, "watcher to publish the live stage and activity", timeout=15)
        assert data is not None
        assert data["mode"] == "metrics-only"
        assert data["sourceHealth"]["narrator"]["state"] == "idle"
        assert data["identity"]["guardian"] == "guardian-a"
        assert child.pid is not None
        listeners = [c.laddr for c in psutil.Process(child.pid).net_connections(kind="tcp") if c.status == psutil.CONN_LISTEN]
        assert len(listeners) == 1
        host, port = listeners[0]
        assert host == "127.0.0.1"
        assert port > 0
        assert f"http://127.0.0.1:{port}/" in (tmp_path / "console").read_text(encoding="utf-8")
        fence.loopback_port = port
        connection = HTTPConnection(host, port, timeout=5)
        connection.request("GET", "/")
        page = connection.getresponse()
        assert page.status == 200
        assert page.getheader("Content-Type") == "text/html; charset=utf-8"
        assert page.read() == (SKILL / "assets/index.html").read_bytes()
        connection.request("GET", "/data.json")
        snapshot = connection.getresponse()
        assert snapshot.status == 200
        assert snapshot.getheader("Content-Type") == "application/json"
        assert json.load(snapshot)["work"] == data["work"]
        for target in ("/state.json", "/config.json", "/assets/", "/assets/index.html", "//data.json", "/../data.json", "/%2e%2e/data.json", "/data.json/", "/?file=state.json"):
            connection.request("GET", target)
            assert connection.getresponse().status == 404
        connection.close()
        stop.set()
        child.join(10)
        assert child.exitcode == 0
        assert (tmp_path / "console").read_text(encoding="utf-8").splitlines()[-1] == "Watcher stopped."
    finally:
        if child.is_alive():
            child.terminate()
            child.join(5)
