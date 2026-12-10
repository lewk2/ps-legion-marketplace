import importlib
import shutil
import subprocess
from pathlib import Path
from types import ModuleType

import pytest
from conftest import REPO

MILESTONE = "20260101-090000-aaaa"
DATE = "2026-01-01T09:00:00+00:00"


@pytest.fixture
def sources(monkeypatch: pytest.MonkeyPatch) -> ModuleType:
    monkeypatch.syspath_prepend(str(REPO / "plugins/legion/skills/legion-narrator"))
    return importlib.import_module("sources")


def handoff(stage: str, evidence: str = "none", activity: str = "none") -> str:
    return f"## State\nMilestone stage: {MILESTONE} | {stage}\nActivity: {activity}\n\n## Recent evidence\n{evidence}\n"


def test_replays_intermediate_stages_in_commit_order(sources: ModuleType) -> None:
    parents = []
    events = []
    for sha, stage in zip(("a", "b", "c"), ("Tasks", "Review evidence", "Tasks"), strict=True):
        records = sources.handoff_records(handoff(stage))
        events.extend(sources.transitions(sha, DATE, records, [parents]))
        parents = records
    assert [event["detail"] for event in events] == [f"{MILESTONE} | {stage}" for stage in ("Tasks", "Review evidence", "Tasks")]
    assert [event["source"] for event in events] == ["a", "b", "c"]
    assert len({event["key"] for event in events}) == 3


def test_free_form_and_unchanged_records_emit_no_transition(sources: ModuleType) -> None:
    legacy = "## State\nReviewing reports after Judge.\n## Legion running\n- dispatch run-17 | report expected\n"
    assert sources.handoff_records(legacy) == []
    example = f"```markdown\n{handoff('Judge')}```\n"
    assert sources.handoff_records(example) == []
    evidence = "- ad hoc | Fixed the typo. | commit abc1234\n- dispatch run-17 | Collected the report."
    records = sources.handoff_records(handoff("Reflect", evidence))
    events = sources.transitions("f", DATE, records, [])
    assert [event["type"] for event in events] == ["stage", "outcome", "outcome"]
    assert "abc1234" in events[1]["detail"]
    assert len({event["key"] for event in events}) == 3
    reordered = "\n".join(reversed(evidence.splitlines())) + "\n"
    following = sources.handoff_records(handoff("Reflect", reordered, "reviewing reports"))
    assert sources.transitions("g", DATE, following, [records]) == []
    assert sources.handoff_records(handoff("Reflect", evidence).replace(" | Reflect", "  |  Reflect")) == records


@pytest.mark.parametrize("citation", ["", " | commit abc1234"])
def test_replays_outcome_containing_pipes(sources: ModuleType, citation: str) -> None:
    detail = f"dispatch run-2 | Merged PR #4 | done{citation}"
    records = sources.handoff_records(f"## Recent evidence\n- {detail}\n")
    events = sources.transitions("f", DATE, records, [])
    assert [(event["type"], event["detail"]) for event in events] == [("outcome", detail)]


@pytest.mark.integration
@pytest.mark.parametrize("private", [True, False], ids=["Private", "Shared"])
def test_git_replay_in_both_layouts(tmp_path: Path, sources: ModuleType, private: bool, monkeypatch: pytest.MonkeyPatch) -> None:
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

    root = commit("Research")
    first = sources.read_handoff_history(tmp_path)
    assert first.cursor == root
    assert {(e["type"], e["source"]) for e in first.events} == {("stage", root)}
    assert first.rebuild
    assert dict(first.handoff).get("stage") == f"{MILESTONE} | Research"
    middle = commit("Spec")
    tip = commit("Research", "reviewing reports")
    (state / "handoff.md").write_text(handoff("Judge"), encoding="utf-8")
    (owner / "unrelated.txt").write_text("change", encoding="utf-8")
    run(owner, "add", "unrelated.txt")
    run(owner, "commit", "-qm", "Unrelated")
    live = sources.read_handoff_history(tmp_path, root)
    assert [e["source"] for e in live.events] == [middle, tip]
    assert [e["detail"] for e in live.events] == [f"{MILESTONE} | Spec", f"{MILESTONE} | Research"]
    assert all(e["time"] == DATE for e in live.events)
    assert dict(live.handoff).get("stage") == f"{MILESTONE} | Research"
    assert dict(live.handoff).get("activity") == "reviewing reports"
    assert not live.rebuild
    assert sources.read_handoff_history(tmp_path, live.cursor) is None
    (state / "handoff.md").write_text("## State\nTasks are in review.\n", encoding="utf-8")
    run(owner, "add", ".")
    run(owner, "commit", "-qm", "Free-form state")
    unknown = sources.read_handoff_history(tmp_path, live.cursor)
    assert dict(unknown.handoff).get("stage") is None
    assert unknown.events == []

    # A strategy-only commit refreshes the roadmap without adding a feed entry.
    (state / "backlog").mkdir()
    (state / "backlog/order.json").write_text("[]", encoding="utf-8")
    run(owner, "add", ".")
    run(owner, "commit", "-qm", "Update backlog")
    strategy = sources.read_handoff_history(tmp_path, unknown.cursor)
    assert strategy.state_changed
    assert strategy.events == []
    (owner / "unrelated.txt").write_text("another change", encoding="utf-8")
    run(owner, "add", "unrelated.txt")
    run(owner, "commit", "-qm", "Code only")
    assert not sources.read_handoff_history(tmp_path, strategy.cursor).state_changed

    # Both sides edit different sections. The merge inherits their events.
    base = commit("Simplify")
    run(owner, "checkout", "-qb", "side-work")
    body = handoff("Simplify", "- ad hoc | Closed Side work.")
    (state / "handoff.md").write_text(body, encoding="utf-8")
    run(owner, "commit", "-qam", "Settle Side work")
    outcome = run(owner, "rev-parse", "HEAD")
    run(owner, "checkout", "-qb", "milestone", base)
    final_stage = commit("Close-out")
    run(owner, "merge", "-q", "--no-edit", "side-work")
    merged = sources.read_handoff_history(tmp_path, base)
    assert sorted((e["type"], e["source"]) for e in merged.events) == [("outcome", outcome), ("stage", final_stage)]
    assert dict(merged.handoff)["stage"] == f"{MILESTONE} | Close-out"
