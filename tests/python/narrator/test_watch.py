import importlib
import json
import subprocess
import threading
from collections import Counter
from concurrent.futures import ThreadPoolExecutor, wait
from datetime import UTC, datetime
from pathlib import Path
from types import ModuleType
from typing import Any

import pytest
from conftest import REPO
from test_replay import MILESTONE, handoff
from test_sources import (
    GH_FIELDS,
    STATUS,
    dispatch,
    status,
)

GOALS = ("legion", "goals", "list", "--json")
BACKLOG = ("legion", "backlog", "list", "--json")
LIMITS = ("legion", "limits", "--id", "claude-a", "--json")
HEAD = ("git", "rev-parse", "--verify", "HEAD")
START = int(datetime(2026, 1, 1, tzinfo=UTC).timestamp())


def stamp(seconds: int) -> str:
    return datetime.fromtimestamp(START + seconds, UTC).isoformat()


# Only the external tools are simulated. All reads use the real worker pool.
class Commands:
    def __init__(self, root: Path) -> None:
        (root / ".legion/.git").mkdir(parents=True)
        self.history = [handoff("Tasks", activity="reviewing") + "## Next action\nRead report.\n## Open decisions\nnone\n"]
        self.timeline = [1]
        self.backlog_at: set[int] = set()
        self.calls: Counter = Counter()
        self.gates: dict[tuple, threading.Event] = {}
        milestone = {"id": MILESTONE, "title": "Monitor", "tasks": [], "status": "active"}
        goal = {"id": "g", "title": "Goal", "status": "active", "milestones": [milestone]}
        self.responses = {
            STATUS: {**status(), "accounts": status()["accounts"][:1]},
            GOALS: {"problems": [], "counts": {"goal": 1}, "goals": [goal]},
            BACKLOG: {"problems": [], "counts": {"backlog": 2}},
            LIMITS: [{"account": "claude-a", "state": "current", "running": 0, "reason": None, "observed_at": START, "rows": []}],
            ("git", "remote"): "upstream",
            ("git", "remote", "get-url", "--all", "upstream"): "https://github.com/example/project.git",
        }

    def commit(self, body: str) -> int:
        self.history.append(body)
        self.timeline.append(len(self.history))
        return len(self.history)

    def run(self, argv: list[str], **options: Any) -> subprocess.CompletedProcess[str]:
        assert options["timeout"] > 0
        args = tuple(argv)
        self.calls[args] += 1
        if args in self.gates:
            assert self.gates[args].wait(10), "test did not release slow source"
        if args in self.responses:
            value = self.responses[args]
        elif args == HEAD:
            value = f"{self.timeline[-1]:040x}"
        elif args[:3] == ("git", "merge-base", "--is-ancestor"):
            if int(args[3], 16) not in self.timeline:
                raise subprocess.CalledProcessError(1, args)
            value = ""
        elif args[:2] == ("git", "log"):
            revision = args[args.index("--") - 1]
            after = int(revision.split("..")[0], 16) if ".." in revision else 0
            value = "\n".join(f"{n:040x} {START + n} " + (f"{self.timeline[i - 1]:040x}" if i else "") for i, n in enumerate(self.timeline) if n > after)
        elif args[:2] == ("git", "ls-tree"):
            value = f"100644 blob {args[3]}\tstate/handoff.md\0"
            if int(args[3], 16) in self.backlog_at:
                value += f"100644 blob {'f' * 40}\tstate/backlog/order.json\0"
        elif args[:3] == ("git", "cat-file", "blob"):
            value = "[]" if args[3] == "f" * 40 else self.history[int(args[3], 16) - 1]
        else:
            raise AssertionError(f"Unexpected source command {args}")
        return subprocess.CompletedProcess(argv, 0, value if isinstance(value, str) else json.dumps(value))


@pytest.fixture
def commands(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Commands:
    source = Commands(tmp_path)
    monkeypatch.setattr(subprocess, "run", source.run)
    return source


@pytest.fixture
def snapshot(monkeypatch: pytest.MonkeyPatch) -> ModuleType:
    monkeypatch.syspath_prepend(str(REPO / "plugins/legion/skills/legion-narrator"))
    return importlib.import_module("snapshot")


def settle(watcher: Any, seconds: int, *, slow: str = "") -> None:
    for _ in range(8):
        watcher.step(START + seconds)
        running = [job for name, job in watcher.jobs.items() if name != slow]
        if not running:
            return
        assert not wait(running, timeout=3).not_done
    pytest.fail("source reads did not settle")


def read(repo: Path, name: str = "data") -> dict:
    return json.loads((repo / f".legion/temp/narrator/{name}.json").read_text(encoding="utf-8"))


def test_metrics_publish_during_slow_read(tmp_path: Path, snapshot: ModuleType, commands: Commands) -> None:
    commands.gates[GOALS] = threading.Event()
    with ThreadPoolExecutor(max_workers=6) as pool:
        watcher = snapshot.Watcher(tmp_path, pool)
        try:
            settle(watcher, 0, slow="goals")
            data = read(tmp_path)
            assert data["schemaVersion"] == 1
            assert data["mode"] == "metrics-only"
            assert data["counts"] == {"activeRuns": 0, "finishedOpen": 0, "openGoals": None, "backlog": 2}
            assert data["identity"] == {"repository": tmp_path.name, "guardian": "guardian-a"}
            assert data["work"] == {"milestoneId": MILESTONE, "stage": "Tasks", "activity": "reviewing", "nextAction": "Read report.", "openDecision": None}
            assert data["sourceHealth"]["github"] == {"state": "idle", "observedAt": None}
            assert data["usage"][0]["account"] == "claude-a"
            assert data["lastEvent"] == data["recent"][0]
            assert data["narratedAt"] is data["narratedThrough"] is None
            assert not any(data["narrative"].values())
            assert "config_dir" not in json.dumps(data)
            assert read(tmp_path, "state")["pending"] == []
            for second in range(1, 66):
                watcher.step(START + second)
                assert read(tmp_path)["updatedAt"] == stamp(second - second % 5)
                settle(watcher, second, slow="goals")
            assert commands.calls[GOALS] == 1
        finally:
            commands.gates[GOALS].set()
        settle(watcher, 65)
        assert read(tmp_path)["roadmap"][0]["milestones"][0]["stage"] == "Tasks"
        assert commands.calls[GOALS] <= 2
        assert commands.calls[BACKLOG] == 2
        assert commands.calls[LIMITS] == 1
        assert commands.calls[STATUS] == commands.calls[HEAD] == 14

        commands.responses[STATUS]["warnings"] = ["partial"]
        settle(watcher, 70)
        data = read(tmp_path)
        assert data["sourceHealth"]["status"] == {"state": "stale", "observedAt": stamp(65)}
        assert data["counts"]["activeRuns"] == 0
        settle(watcher, 299)
        assert commands.calls[LIMITS] == 1
        commands.responses[LIMITS][0].update(state="unknown", reason="check timed out", observed_at=None)
        settle(watcher, 300)
        assert commands.calls[LIMITS] == 2
        assert read(tmp_path)["sourceHealth"]["usage"] == {"state": "stale", "observedAt": stamp(0)}


def test_superseded_pr_response_is_discarded(tmp_path: Path, snapshot: ModuleType, commands: Commands) -> None:
    def pr(number: int) -> tuple:
        return ("gh", "pr", "view", str(number), "--repo", "example/project", "--json", GH_FIELDS)

    for number in (1, 2):
        commands.responses[pr(number)] = {"number": number, "title": str(number), "state": "OPEN", "headRefOid": str(number) * 40, "statusCheckRollup": [{"name": "lint", "conclusion": "FAILURE"}]}
    commands.history[0] += "## Branch\nPR #1\n"
    with ThreadPoolExecutor(max_workers=6) as pool:
        watcher = snapshot.Watcher(tmp_path, pool)
        settle(watcher, 0)
        assert read(tmp_path)["pr"][0]["number"] == 1
        for number in (1, 2):
            commands.gates[pr(number)] = threading.Event()
        try:
            settle(watcher, 60, slow="github")
            commands.commit(handoff("Judge") + "## Branch\nPR #2\n")
            settle(watcher, 65, slow="github")
            data = read(tmp_path)
            assert data["pr"] == data["checks"] == []
            assert data["sourceHealth"]["github"]["observedAt"] is None
            commands.gates[pr(1)].set()
            assert not wait([watcher.jobs["github"]], timeout=3).not_done
            settle(watcher, 66, slow="github")
            data = read(tmp_path)
            assert data["pr"] == data["checks"] == []
            assert data["sourceHealth"]["github"]["observedAt"] is None
        finally:
            for gate in commands.gates.values():
                gate.set()
        settle(watcher, 67)
        data = read(tmp_path)
        assert [p["number"] for p in data["pr"]] == [2]
        assert data["checks"] == [{"pr": 2, "name": "lint", "state": "FAILURE", "headRefOid": "2" * 40}]
        assert commands.calls[pr(2)] == 1
        assert len(read(tmp_path, "state")["pending"]) == 1


@pytest.mark.parametrize("restart", ["healthy", "unreadable", "malformed", "unreachable"])
def test_restart_requeues_pending_and_replays_each_fact_once(tmp_path: Path, snapshot: ModuleType, commands: Commands, restart: str) -> None:
    with ThreadPoolExecutor(max_workers=6) as pool:
        watcher = snapshot.Watcher(tmp_path, pool)
        settle(watcher, 0)
        commands.commit(handoff("Judge"))
        commands.responses[STATUS]["dispatches"] = [dispatch("running", tmp_path / "report.md")]
        settle(watcher, 5)
        before = read(tmp_path)
        pending = read(tmp_path, "state")["pending"]
        assert {e["type"] for e in pending} == {"stage", "dispatched"}
        # A prior validated reply and one queued batch are durable. A running call is process-local.
        checkpoint = tmp_path / ".legion/temp/narrator/state.json"
        state = read(tmp_path, "state")
        state["narrative"]["whatHappened"] = "Task settled."
        state.update(narratedThrough=before["lastEvent"]["key"], narratedAt=stamp(5), lastCall=START + 4, inFlight=[{"key": "interrupted"}])
        checkpoint.write_text(json.dumps(state), encoding="utf-8")
        if restart == "unreadable":
            checkpoint.write_bytes(b"broken")
        elif restart == "malformed":
            checkpoint.write_text(json.dumps({**state, "runs": [], "roadmap": [{}]}), encoding="utf-8")
        elif restart == "unreachable":
            commands.timeline.clear()
        commands.commit(handoff("Reflect"))
        watcher = snapshot.Watcher(tmp_path, pool)
        watcher.step(START + 10)
        if restart == "healthy":
            restored = read(tmp_path)
            assert restored["sourceHealth"]["status"] == {"state": "stale", "observedAt": stamp(5)}
            assert restored["runs"] == before["runs"]
        settle(watcher, 10)
        data = read(tmp_path)
        keys = [e["key"] for e in data["recent"]]
        assert len(set(keys)) == len(keys)
        assert data["work"]["stage"] == "Reflect"
        assert data["lastEvent"] == data["recent"][0]
        assert "interrupted" not in [e["key"] for e in read(tmp_path, "state")["pending"]]
        if restart == "healthy":
            assert data["narrative"]["whatHappened"] == "Task settled."
            assert data["narratedThrough"] == before["lastEvent"]["key"]
            assert data["narratedAt"] == stamp(5)
            assert read(tmp_path, "state")["lastCall"] == START + 4
            assert {e["key"] for e in before["recent"]} < set(keys)
            assert {e["key"] for e in read(tmp_path, "state")["pending"]} == {e["key"] for e in pending} | {e["key"] for e in data["recent"] if "Reflect" in e["detail"]}
        else:
            assert any(e["type"] == "replay-gap" for e in data["recent"])
            assert all("Reflect" not in e["detail"] for e in read(tmp_path, "state")["pending"])
        settle(watcher, 15)
        assert [e["key"] for e in read(tmp_path)["recent"]] == keys


def test_changed_sources_refresh_only_their_dependants(tmp_path: Path, snapshot: ModuleType, commands: Commands) -> None:
    with ThreadPoolExecutor(max_workers=6) as pool:
        watcher = snapshot.Watcher(tmp_path, pool)
        settle(watcher, 0)
        second = commands.commit(handoff("Tasks"))
        commands.backlog_at.add(second)
        settle(watcher, 5)
        assert commands.calls[BACKLOG] == 2
        commands.commit(handoff("Tasks"))
        accounts = status()["accounts"][:2]
        commands.responses[STATUS]["accounts"] = accounts
        readings = commands.responses[LIMITS]
        cli = (*LIMITS[:-1], "--id", "claude-b", "--json")
        unknown = {**readings[0], "state": "unknown", "observed_at": None, "reason": "check timed out"}
        commands.responses[cli] = [unknown, {**readings[0], "account": "claude-b"}]
        settle(watcher, 10)
        data = read(tmp_path)
        assert commands.calls[GOALS] == 1
        assert commands.calls[BACKLOG] == 3
        assert commands.calls[cli] == 1
        assert [(u["account"], u["state"], u["observedAt"]) for u in data["usage"]] == [
            ("claude-a", "stale", stamp(0)),
            ("claude-b", "current", stamp(0)),
        ]
        assert [e["type"] for e in read(tmp_path, "state")["pending"]] == ["order"]


def test_failed_atomic_publish_keeps_complete_snapshot(tmp_path: Path, snapshot: ModuleType) -> None:
    path = tmp_path / "data.json"
    snapshot.atomic_json(path, {"schemaVersion": 1})
    with pytest.raises(ValueError, match="JSON"):
        snapshot.atomic_json(path, {"partial": float("nan")})
    assert json.loads(path.read_text(encoding="utf-8")) == {"schemaVersion": 1}
    assert list(tmp_path.iterdir()) == [path]


@pytest.mark.usefixtures("commands")
def test_first_start_replays_history_without_gap(tmp_path: Path, snapshot: ModuleType) -> None:
    assert not (tmp_path / ".legion/temp/narrator/state.json").exists()
    with ThreadPoolExecutor(max_workers=6) as pool:
        watcher = snapshot.Watcher(tmp_path, pool)
        settle(watcher, 0)
        data = read(tmp_path)
        assert data["lastEvent"]["detail"] == f"{MILESTONE} | Tasks"
        assert all(event["type"] != "replay-gap" for event in data["recent"])
        assert read(tmp_path, "state")["pending"] == []
