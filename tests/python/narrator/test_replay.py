import importlib.util
import json
import shutil
import subprocess
import sys
from pathlib import Path
from types import ModuleType

import pytest
from conftest import REPO

MILESTONE = "20260101-090000-aaaa"
GOAL = "20260101-080000-bbbb"
DATE = "2026-01-01T09:00:00+00:00"


@pytest.fixture
def watch() -> ModuleType:
    spec = importlib.util.spec_from_file_location("narrator_watch", REPO / "plugins/legion/skills/legion-narrator/watch.py")
    assert spec is not None
    assert spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def handoff(stage: str, evidence: str = "none", activity: str = "none") -> str:
    return f"## State\nMilestone stage: {MILESTONE} | {stage}\nActivity: {activity}\n\n## Recent evidence\n{evidence}\n"


def test_replays_intermediate_stages_in_commit_order(watch: ModuleType) -> None:
    parents = []
    events = []
    for sha, stage in zip(("a", "b", "c"), ("Tasks", "Judge", "Tasks"), strict=True):
        records = watch.records("handoff.md", handoff(stage))
        events.extend(watch.transitions(sha, DATE, "handoff.md", records, [parents]))
        parents = records
    assert [event["detail"] for event in events] == [f"{MILESTONE} | {stage}" for stage in ("Tasks", "Judge", "Tasks")]
    assert [event["source"] for event in events] == ["a", "b", "c"]
    assert len({event["key"] for event in events}) == 3


def test_side_work_receipt_survives_removal(watch: ModuleType) -> None:
    path = f"goals/{GOAL}/milestones/{MILESTONE}/tasks/2.json"
    task = {"id": "2", "title": "Fix caption", "goalId": GOAL, "milestoneId": MILESTONE, "status": "done", "revision": 3}
    previous = watch.records(path, json.dumps(task))
    assert any("Fix caption" in e["detail"] for e in watch.transitions("c", DATE, path, previous, []))
    receipt = "| 2 | task | Fix caption | Small requests | 2026-01-01 | done | Verified A \\| B. | - |\n"
    records = watch.records("history/goals-2026.md", receipt)
    events = watch.transitions("d", DATE, "history/goals-2026.md", records, [])
    assert len(events) == 1
    assert events[0]["type"] == "closure"
    assert all(value in events[0]["detail"] for value in ("task 2", "Small requests", "Fix caption", "done", "Verified A | B."))
    assert events[0]["time"] == DATE
    assert watch.transitions("e", DATE, path, [], [previous]) == []
    another = watch.records("history/goals-2026.md", receipt + receipt)
    assert len(watch.transitions("e", DATE, "history/goals-2026.md", another, [records])) == 1


def test_free_form_and_unchanged_records_emit_no_transition(watch: ModuleType) -> None:
    legacy = "## State\nReviewing reports after Judge.\n## Legion running\n- dispatch run-17 | report expected\n"
    assert watch.records("handoff.md", legacy) == []
    example = f"```markdown\n{handoff('Judge')}```\n"
    assert watch.records("handoff.md", example) == []
    evidence = "- ad hoc | Fixed the typo. | commit abc1234\n- dispatch run-17 | Collected the report."
    records = watch.records("handoff.md", handoff("Reflect", evidence))
    events = watch.transitions("f", DATE, "handoff.md", records, [])
    assert [event["type"] for event in events] == ["stage", "outcome", "outcome"]
    assert "abc1234" in events[1]["detail"]
    assert len({event["key"] for event in events}) == 3
    reordered = "\n".join(reversed(evidence.splitlines())) + "\n"
    following = watch.records("handoff.md", handoff("Reflect", reordered, "reviewing reports"))
    assert watch.transitions("g", DATE, "handoff.md", following, [records]) == []
    assert watch.records("handoff.md", handoff("Reflect", evidence).replace(" | Reflect", "  |  Reflect")) == records
    path = f"backlog/{GOAL}.json"
    item = {"id": GOAL, "title": "Monitor", "status": "open", "reason": "Requested", "origin": "owner", "revision": 1}
    before = watch.records(path, json.dumps(item))
    assert before
    assert watch.records(path, json.dumps({**item, "revision": 2}, indent=2)) == before
    assert watch.records(path, json.dumps({**item, "status": "planned"})) != before


@pytest.mark.integration
@pytest.mark.parametrize("private", [True, False], ids=["Private", "Shared"])
def test_git_replay_in_both_layouts(tmp_path: Path, watch: ModuleType, private: bool, monkeypatch: pytest.MonkeyPatch) -> None:
    git = shutil.which("git")
    assert git is not None
    state = tmp_path / ".legion/state"
    state.mkdir(parents=True)
    owner = state.parent if private else tmp_path

    def run(folder: Path, *args: str) -> str:
        return subprocess.run([git, *args], cwd=folder, capture_output=True, check=True, encoding="utf-8").stdout.strip()

    run(tmp_path, "init", "-q")
    if private:
        run(owner, "init", "-q")
    run(owner, "config", "user.email", "fixture@example.invalid")
    run(owner, "config", "user.name", "Fixture")
    monkeypatch.setenv("GIT_COMMITTER_DATE", "2026-01-01T10:00:00+01:00")

    def commit(stage: str, activity: str = "none") -> str:
        (state / "handoff.md").write_text(handoff(stage, activity=activity), encoding="utf-8")
        run(owner, "add", ".")
        run(owner, "commit", "-qm", "Update handoff")
        return run(owner, "rev-parse", "HEAD")

    small_requests = "20260101-080000-cccc"
    side_task = state / f"goals/{GOAL}/milestones/{small_requests}/tasks/2.json"
    side_task.parent.mkdir(parents=True)
    task = {"id": "2", "title": "Fix caption", "status": "done", "milestoneId": small_requests, "goalId": GOAL, "revision": 3}
    side_task.write_text(json.dumps(task), encoding="utf-8")
    root = commit("Research")
    first = watch.replay(tmp_path)
    assert first.cursor == root
    assert {(e["type"], e["source"]) for e in first.events} == {("strategy", root), ("stage", root)}
    assert first.pending == []
    assert first.stage == f"{MILESTONE} | Research"
    middle = commit("Spec")
    tip = commit("Research", "reviewing reports")
    (state / "handoff.md").write_text(handoff("Judge"), encoding="utf-8")
    (owner / "unrelated.txt").write_text("change", encoding="utf-8")
    run(owner, "add", "unrelated.txt")
    run(owner, "commit", "-qm", "Unrelated")
    live = watch.replay(tmp_path, root)
    assert [e["source"] for e in live.events] == [middle, tip]
    assert [e["detail"] for e in live.events] == [f"{MILESTONE} | Spec", f"{MILESTONE} | Research"]
    assert all(e["time"] == DATE for e in live.events)
    assert live.stage == f"{MILESTONE} | Research"
    assert live.activity == "reviewing reports"
    assert live.pending == live.events
    assert watch.replay(tmp_path, live.cursor).events == []
    (state / "handoff.md").write_text("## State\nTasks are in review.\n", encoding="utf-8")
    run(owner, "add", ".")
    run(owner, "commit", "-qm", "Free-form state")
    unknown = watch.replay(tmp_path, live.cursor)
    assert unknown.stage is None
    assert unknown.events == []

    # Two branches settle different work. The merge inherits both records.
    run(owner, "checkout", "-qb", "side-work")
    side_task.unlink()
    (state / "history").mkdir()
    (state / "history/goals-2026.md").write_text("| 2 | task | Fix caption | Small requests | 2026-01-01 | done | Owner verified. | - |\n", encoding="utf-8")
    run(owner, "add", ".")
    run(owner, "commit", "-qm", "Close Side work")
    receipt = run(owner, "rev-parse", "HEAD")
    run(owner, "checkout", "-qb", "milestone", unknown.cursor)
    final_stage = commit("Close-out")
    run(owner, "merge", "-q", "--no-edit", "side-work")
    merged = watch.replay(tmp_path, unknown.cursor)
    assert sorted((e["type"], e["source"]) for e in merged.events) == [("closure", receipt), ("stage", final_stage)]
    assert merged.stage == f"{MILESTONE} | Close-out"
    assert watch.__file__
    result = subprocess.run([sys.executable, watch.__file__], cwd=tmp_path, capture_output=True, encoding="utf-8", check=True)
    assert result.stdout.count("Owner verified.") == 1
    assert f"{receipt[:12]}  task 2 (Fix caption) in Small requests | done | Owner verified." in result.stdout
    assert "Close-out" in result.stdout.splitlines()[-1]
