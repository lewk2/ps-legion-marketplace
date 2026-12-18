import importlib
import json
import socket
import subprocess
import sys
import threading
from collections import Counter
from collections.abc import Callable, Iterator
from concurrent.futures import ThreadPoolExecutor, wait
from datetime import UTC, datetime
from functools import partial
from pathlib import Path
from types import ModuleType
from typing import Any

import pytest
from conftest import REPO
from test_sources import (
    GH_FIELDS,
    MILESTONE,
    STATUS,
    status,
)

SKILL = REPO / "plugins/legion/skills/legion-narrator"
GOALS = ("legion", "goals", "list", "--json")
BACKLOG = ("legion", "backlog", "list", "--json")
LIMITS = ("legion", "limits", "--id", "claude-a", "--json")
STATE = ("git", "ls-tree", "HEAD", "--", "state")
START = int(datetime(2026, 1, 1, tzinfo=UTC).timestamp())


def stamp(seconds: int) -> str:
    return datetime.fromtimestamp(START + seconds, UTC).isoformat()


# Only the external tools are simulated. All reads use the real worker pool.
class Commands:
    def __init__(self, root: Path) -> None:
        (root / ".legion/.git").mkdir(parents=True)
        self.handoff = "## State\nActivity: reviewing\n## Next action\nRead report.\n## Open decisions\nnone\n"
        self.revision = 1
        self.calls: Counter = Counter()
        self.gates: dict[tuple, threading.Event] = {}
        milestone = {"id": MILESTONE, "title": "Monitor", "tasks": [], "status": "active", "stage": "Tasks"}
        goal = {"id": "g", "title": "Goal", "status": "active", "milestones": [milestone]}
        self.responses = {
            STATUS: {**status(), "accounts": status()["accounts"][:1]},
            GOALS: {"problems": [], "counts": {"goal": 1}, "goals": [goal]},
            BACKLOG: {"problems": [], "counts": {"backlog": 2}},
            LIMITS: [{"account": "claude-a", "state": "current", "running": 0, "reason": None, "observed_at": START, "rows": []}],
            ("git", "remote"): "upstream",
            ("git", "remote", "get-url", "--all", "upstream"): "https://github.com/example/project.git",
        }

    def commit(self, body: str) -> None:
        self.handoff = body
        self.revision += 1

    def run(self, argv: list[str], **options: Any) -> subprocess.CompletedProcess[str]:
        assert options["timeout"] > 0
        args = tuple(argv)
        self.calls[args] += 1
        if args in self.gates:
            assert self.gates[args].wait(10), "test did not release slow source"
        if args in self.responses:
            value = self.responses[args]
        elif args == STATE:
            value = f"040000 tree {self.revision:040x}\tstate\n"
        elif args[:2] == ("git", "ls-tree"):
            assert args[-1] in {"handoff/guardian-a.md", "handoff/guardian-b.md"}
            value = f"100644 blob {args[2]}\t{args[-1]}\n" if args[-1] == "handoff/guardian-a.md" else ""
        elif args[:3] == ("git", "cat-file", "blob"):
            value = self.handoff
        else:
            raise AssertionError(f"Unexpected source command {args}")
        return subprocess.CompletedProcess(argv, 0, value if isinstance(value, str) else json.dumps(value))


@pytest.fixture
def commands(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Commands:
    source = Commands(tmp_path)
    monkeypatch.setattr(subprocess, "run", source.run)
    return source


@pytest.fixture
def watch(monkeypatch: pytest.MonkeyPatch) -> ModuleType:
    monkeypatch.syspath_prepend(str(SKILL))
    return importlib.import_module("watch")


@pytest.fixture
def start_watcher(watch: ModuleType, tmp_path: Path) -> Iterator[Callable]:
    with ThreadPoolExecutor(max_workers=7) as pool:
        yield partial(watch.Watcher, tmp_path, pool)


def settle(watcher: Any, seconds: int, *, slow: str = "") -> None:
    for _ in range(8):
        watcher.step(START + seconds)
        running = [job for name, job in watcher.jobs.items() if name != slow]
        if not running:
            return
        assert not wait(running, timeout=3).not_done
    pytest.fail("source reads did not settle")


def read(repo: Path) -> dict:
    return json.loads((repo / ".legion/temp/narrator/data.json").read_text(encoding="utf-8"))


def test_watch_lock_is_exclusive_until_released(tmp_path: Path, watch: ModuleType) -> None:
    with watch.watch_lock(tmp_path), pytest.raises(SystemExit, match="Another Narrator is already watching"), watch.watch_lock(tmp_path):
        pytest.fail("A second watcher acquired the lock")
    with watch.watch_lock(tmp_path):
        assert (tmp_path / ".legion/temp/narrator/watch.lock").is_file()


@pytest.mark.integration
def test_second_watcher_exits_before_binding_or_publishing(tmp_path: Path, watch: ModuleType, monkeypatch: pytest.MonkeyPatch) -> None:
    data = tmp_path / ".legion/temp/narrator/data.json"
    monkeypatch.setenv("PATH", str(tmp_path))
    with watch.watch_lock(tmp_path), socket.socket() as listener:
        data.write_bytes(b'{"active":true}')
        listener.bind(("127.0.0.1", 0))
        listener.listen()
        port = listener.getsockname()[1]
        result = subprocess.run([sys.executable, SKILL / "watch.py", "--port", str(port)], cwd=tmp_path, capture_output=True, text=True, timeout=10, check=False)
    assert result.returncode != 0
    assert result.stdout == ""
    assert result.stderr == f"Another Narrator is already watching {tmp_path.name}. Stop it first, or open its page.\n"
    assert data.read_bytes() == b'{"active":true}'


def test_metrics_publish_during_slow_read(tmp_path: Path, start_watcher: Callable, commands: Commands) -> None:
    commands.gates[GOALS] = threading.Event()
    watcher = start_watcher()
    try:
        settle(watcher, 0, slow="goals")
        data = read(tmp_path)
        assert data["schemaVersion"] == 1
        assert data["mode"] == "metrics-only"
        assert data["counts"] == {"activeRuns": 0, "finishedOpen": 0, "openGoals": None, "backlog": 2}
        assert data["identity"] == {"repository": tmp_path.name, "guardian": "guardian-a"}
        assert data["work"] == {"milestoneId": None, "stage": None, "activity": "reviewing", "nextAction": "Read report.", "openDecision": None}
        assert data["sourceHealth"]["github"] == {"state": "idle", "observedAt": None}
        assert data["usage"][0]["account"] == "claude-a"
        assert "lastEvent" not in data
        assert data["narratedAt"] is data["narratedThrough"] is None
        assert not any(data["narrative"].values())
        assert "config_dir" not in json.dumps(data)
        assert not (tmp_path / ".legion/temp/narrator/state.json").exists()
        for second in range(1, 66):
            watcher.step(START + second)
            assert read(tmp_path)["updatedAt"] == stamp(second - second % 5)
            settle(watcher, second, slow="goals")
        assert commands.calls[GOALS] == 1
    finally:
        commands.gates[GOALS].set()
    settle(watcher, 65)
    assert read(tmp_path)["work"]["milestoneId"] == MILESTONE
    assert read(tmp_path)["work"]["stage"] == "Tasks"
    assert commands.calls[GOALS] <= 2
    assert commands.calls[BACKLOG] == 2
    assert commands.calls[LIMITS] == 1
    assert commands.calls[STATUS] == commands.calls[STATE] == 14

    commands.responses[STATUS]["warnings"] = ["partial"]
    settle(watcher, 70)
    data = read(tmp_path)
    assert data["sourceHealth"]["status"] == {"state": "stale", "observedAt": stamp(65)}
    assert data["counts"]["activeRuns"] == 0
    commands.responses[GOALS].update(problems=["partial"], goals=[], counts={"goal": 0})
    settle(watcher, 299)
    assert read(tmp_path)["roadmap"] == data["roadmap"]
    assert read(tmp_path)["sourceHealth"]["goals"] == {"state": "stale", "observedAt": stamp(65)}
    assert commands.calls[LIMITS] == 1
    commands.responses[LIMITS][0].update(state="unknown", reason="check timed out", observed_at=None)
    settle(watcher, 300)
    assert commands.calls[LIMITS] == 2
    assert read(tmp_path)["sourceHealth"]["usage"] == {"state": "stale", "observedAt": stamp(0)}


def test_handoff_follows_guardian_changes_without_a_commit(tmp_path: Path, start_watcher: Callable, commands: Commands) -> None:
    watcher = start_watcher()
    settle(watcher, 0)
    assert read(tmp_path)["work"]["activity"] == "reviewing"
    repository = commands.responses[STATUS]["repository"]
    repository["guardian"] = "guardian-b"
    settle(watcher, 5)
    data = read(tmp_path)
    assert data["identity"]["guardian"] == "guardian-b"
    assert data["work"]["activity"] is data["work"]["nextAction"] is None
    repository["guardian"] = "guardian-a"
    settle(watcher, 10)
    assert read(tmp_path)["work"]["nextAction"] == "Read report."
    repository["guardian"] = None
    settle(watcher, 15)
    assert read(tmp_path)["work"]["activity"] is None


def test_superseded_pr_response_is_discarded(tmp_path: Path, start_watcher: Callable, commands: Commands) -> None:
    def pr(number: int) -> tuple:
        return ("gh", "pr", "view", str(number), "--repo", "example/project", "--json", GH_FIELDS)

    for number in (1, 2):
        commands.responses[pr(number)] = {"number": number, "title": str(number), "state": "OPEN", "headRefOid": str(number) * 40, "statusCheckRollup": [{"name": "lint", "conclusion": "FAILURE"}]}
    commands.handoff += "## Branch\nPR #1\n"
    watcher = start_watcher()
    settle(watcher, 0)
    assert read(tmp_path)["pr"][0]["number"] == 1
    for number in (1, 2):
        commands.gates[pr(number)] = threading.Event()
    try:
        settle(watcher, 60, slow="github")
        commands.commit("## Branch\nPR #2\n")
        settle(watcher, 65, slow="github")
        data = read(tmp_path)
        assert data["pr"] == []
        assert data["sourceHealth"]["github"]["observedAt"] is None
        commands.gates[pr(1)].set()
        assert not wait([watcher.jobs["github"]], timeout=3).not_done
        settle(watcher, 66, slow="github")
        data = read(tmp_path)
        assert data["pr"] == []
        assert data["sourceHealth"]["github"]["observedAt"] is None
    finally:
        for gate in commands.gates.values():
            gate.set()
    settle(watcher, 67)
    data = read(tmp_path)
    assert [p["number"] for p in data["pr"]] == [2]
    assert "checks" not in data
    assert data["pr"][0]["checks"] == [{"name": "lint", "state": "FAILURE"}]
    assert commands.calls[pr(2)] == 1


def test_changed_sources_refresh_only_their_dependants(tmp_path: Path, start_watcher: Callable, commands: Commands) -> None:
    watcher = start_watcher()
    settle(watcher, 0)
    commands.commit(commands.handoff)
    settle(watcher, 5)
    assert commands.calls[BACKLOG] == 2
    commands.commit(commands.handoff)
    accounts = status()["accounts"][:2]
    commands.responses[STATUS]["accounts"] = accounts
    readings = commands.responses[LIMITS]
    cli = (*LIMITS[:-1], "--id", "claude-b", "--json")
    unknown = {**readings[0], "state": "unknown", "observed_at": None, "reason": "check timed out"}
    commands.responses[cli] = [unknown, {**readings[0], "account": "claude-b"}]
    settle(watcher, 10)
    data = read(tmp_path)
    assert commands.calls[GOALS] == commands.calls[BACKLOG] == 3
    assert commands.calls[cli] == 1
    assert [(u["account"], u["state"], u["observedAt"]) for u in data["usage"]] == [
        ("claude-a", "stale", stamp(0)),
        ("claude-b", "current", stamp(0)),
    ]
    assert data["recent"] == []


def test_failed_atomic_publish_keeps_complete_snapshot(tmp_path: Path, watch: ModuleType) -> None:
    path = tmp_path / "data.json"
    watch.atomic_json(path, {"schemaVersion": 1})
    with pytest.raises(ValueError, match="JSON"):
        watch.atomic_json(path, {"partial": float("nan")})
    assert json.loads(path.read_text(encoding="utf-8")) == {"schemaVersion": 1}
    assert list(tmp_path.iterdir()) == [path]
