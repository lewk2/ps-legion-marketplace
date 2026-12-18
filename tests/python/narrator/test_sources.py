import importlib
import json
import os
import shutil
import subprocess
from pathlib import Path
from types import ModuleType
from typing import Any

import pytest
from conftest import REPO

DATE = "2026-01-01T09:00:00+00:00"
MILESTONE = "20260101-090000-aaaa"
STATUS = ("legion", "status", "--json")
GH_FIELDS = "number,title,state,headRefOid,statusCheckRollup"


@pytest.fixture
def sources(monkeypatch: pytest.MonkeyPatch) -> ModuleType:
    monkeypatch.syspath_prepend(str(REPO / "plugins/legion/skills/legion-narrator"))
    return importlib.import_module("sources")


@pytest.fixture
def commands(monkeypatch: pytest.MonkeyPatch) -> dict[tuple[str, ...], Any]:
    responses = {}

    def run(argv: list[str], **options: Any) -> subprocess.CompletedProcess[str]:
        assert options["timeout"] > 0
        assert options["stdin"] == subprocess.DEVNULL
        if argv[0] == "gh":
            assert options["env"]["GH_HOST"] == "github.com"
        response = responses[tuple(argv)]
        return subprocess.CompletedProcess(argv, 0, response if isinstance(response, str) else json.dumps(response))

    monkeypatch.setattr(subprocess, "run", run)
    return responses


def dispatch(state: str, run: str = "run-17") -> dict:
    return {"id": run, "account": "claude-a", "task": "Review monitor", "mode": "review", "state": state, "started": DATE}


def status(*runs: dict) -> dict:
    return {
        "warnings": [],
        "settings": {"state": "ok"},
        "repository": {"guardian": "guardian-a"},
        "accounts": [
            {"id": "claude-a", "tool": "claude", "placement": "local", "config_dir": "~/local-a"},
            {"id": "claude-b", "tool": "claude", "placement": "container", "config_dir": "~/guest-b"},
            {"id": "codex-c", "tool": "codex", "placement": "ssh", "config_dir": None},
        ],
        "dispatches": list(runs),
        "recent_dispatches": [],
    }


@pytest.mark.parametrize("encoding", ["utf-8", "utf-8-sig"])
def test_status_reads_closed_history_from_the_exact_report(tmp_path: Path, sources: ModuleType, commands: dict, encoding: str) -> None:
    report = tmp_path / "report.md"
    report.write_text("## Summary\n\nVerified the fix.\nChecks passed.\n\n## Checks run\nPrivate body.", encoding=encoding)
    raw = commands[STATUS] = status({**dispatch("running"), "intent": "Review watcher", "report": str(report)})
    raw["recent_dispatches"] = [
        {**dispatch("done", "run-new"), "ended": "2026-01-01T09:00:10Z", "report": str(report)},
        {**dispatch("failed", "run-old"), "ended": DATE, "report": str(tmp_path / "missing.md"), "intent": "Check limits"},
    ]
    result = sources.read_status(tmp_path, DATE)
    assert result.active == 1
    assert result.finished_open == 0
    assert result.runs[0]["intent"] == "Review watcher"
    assert [row["id"] for row in result.recent] == ["run-new", "run-old"]
    assert result.recent[0]["summary"] == "Verified the fix.\nChecks passed."
    assert result.recent[1]["summary"] is None
    assert result.recent[1]["intent"] == "Check limits"
    assert result.recent[1]["task"] == "Review monitor"
    assert result.recent[1]["state"] == "failed"
    assert "report.md" not in str(result)
    assert "Private body" not in str(result)


@pytest.mark.parametrize("kind", ["missing", "outside", "relative", "traversal", "directory", "file link", "parent link", "fifo", "heading", "empty", "too many lines", "overlong", "invalid utf8"])
def test_closed_report_falls_back_to_run_fields(tmp_path: Path, sources: ModuleType, commands: dict, kind: str) -> None:
    repo = tmp_path / "repo"
    repo.mkdir()
    good = b"## Summary\nShould never appear.\n"
    report = repo / "exact.md"
    (repo / "exact.md.last.md").write_bytes(good)
    if kind == "outside":
        report = tmp_path / "outside.md"
        report.write_bytes(good)
        commands["git", "worktree", "list", "--porcelain", "-z"] = ""
    elif kind == "relative":
        report = Path("exact.md.last.md")
    elif kind == "traversal":
        report = repo / ".." / "repo" / "exact.md.last.md"
    elif kind == "directory":
        report.mkdir()
    elif kind in {"file link", "parent link"}:
        try:
            if kind == "file link":
                report.symlink_to(repo / "exact.md.last.md")
            else:
                link = repo / "link"
                link.symlink_to(repo, target_is_directory=True)
                report = link / "exact.md.last.md"
        except OSError:
            pytest.skip("symlink creation unavailable")
    elif kind == "fifo":
        make_fifo = getattr(os, "mkfifo", None)
        if make_fifo is None:
            pytest.skip("FIFO unavailable")
        make_fifo(report)
    elif kind != "missing":
        body = {
            "heading": b"## Results\nShould never appear.",
            "empty": b"## Summary\n\n## Checks",
            "too many lines": good + b"Line two.\nLine three.\n",
            "overlong": good + b"X" * 9000,
            "invalid utf8": b"## Summary\n\xff",
        }
        report.write_bytes(body[kind])
    raw = commands[STATUS] = status()
    raw["recent_dispatches"] = [{**dispatch("lost"), "intent": "Find the issue", "report": str(report), "ended": DATE}]
    (run,) = sources.read_status(repo, DATE).recent
    assert run == {"id": "run-17", "task": "Review monitor", "intent": "Find the issue", "account": "claude-a", "mode": "review", "state": "lost", "endedAt": DATE, "summary": None}


@pytest.mark.integration
def test_status_admits_a_real_linked_worktree_report(tmp_path: Path, sources: ModuleType, monkeypatch: pytest.MonkeyPatch) -> None:
    repo, lane, foreign = (tmp_path / name for name in ("repo", "lane", "foreign"))
    repo.mkdir()
    foreign.mkdir()
    run = subprocess.run
    for folder in (repo, foreign):
        run(["git", "init", "-q"], cwd=folder, check=True)
    run(["git", "-c", "user.email=test@example.invalid", "-c", "user.name=Fixture", "commit", "--allow-empty", "-qm", "Start"], cwd=repo, check=True)
    run(["git", "worktree", "add", "-q", "--detach", str(lane)], cwd=repo, check=True)
    raw = status()
    for folder in (lane, foreign):
        report = folder / "exact.md"
        report.write_text("## Summary\nLinked result.\n## Details\n" + "private body " * 3000, encoding="utf-8")
        raw["recent_dispatches"].append({**dispatch("done", folder.name), "report": str(report), "ended": DATE})

    def command(argv: list[str], **options: Any) -> subprocess.CompletedProcess[str]:
        if tuple(argv) == STATUS:
            return subprocess.CompletedProcess(argv, 0, json.dumps(raw))
        return run(argv, **options)

    monkeypatch.setattr(subprocess, "run", command)
    assert [row["summary"] for row in sources.read_status(repo, DATE).recent] == ["Linked result.", None]
    (lane / ".git").unlink()
    run(["git", "init", "-q"], cwd=lane, check=True)
    assert [row["summary"] for row in sources.read_status(repo, DATE).recent] == [None, None]


@pytest.mark.integration
@pytest.mark.parametrize("private", [True, False], ids=["Private", "Shared"])
def test_reads_current_committed_handoff(tmp_path: Path, sources: ModuleType, private: bool) -> None:
    state = tmp_path / ".legion/state"
    state.mkdir(parents=True)
    owner = state.parent if private else tmp_path
    path = state / "handoff/guardian-a.md"
    path.parent.mkdir()
    (path.parent / "guardian-b.md").write_text("## State\nActivity: Planning.\n", encoding="utf-8")
    executable = shutil.which("git")
    assert executable is not None

    def git(*args: str) -> None:
        subprocess.run([executable, *args], cwd=owner, check=True, capture_output=True)

    git("init", "-q")
    path.write_text(
        "## State\nMilestone stage: legacy\nActivity: Reviewing.  Awaiting checks.\n"
        "## Next action\nRead the result.\nKeep going.\n"
        "## Open decisions\nPublish?\n"
        "## Branch\nPR #7\n## Recent evidence\n- legacy | Closed work.\n",
        encoding="utf-8",
    )
    git("add", ".")
    git("-c", "user.email=test@example.invalid", "-c", "user.name=Fixture", "commit", "-qm", "Current state")
    path.write_text("## State\nActivity: Pending edit.\n", encoding="utf-8")
    cursor, handoff = sources.read_handoff(tmp_path, "guardian-a", None)
    assert dict(handoff) == {"activity": "Reviewing.  Awaiting checks.", "nextAction": "Read the result.\nKeep going.", "openDecision": "Publish?", "pr": "7"}
    assert sources.read_handoff(tmp_path, "guardian-a", cursor) is None
    assert sources.read_handoff(tmp_path, "guardian-b", None) == (cursor, [("activity", "Planning.")])


@pytest.mark.parametrize(
    ("goal_status", "milestone_status", "other_goal", "other_milestone", "expected"),
    [
        ("active", "active", "planned", "waiting", "Judge"),
        ("waiting", "waiting", "active", "active", "Judge"),
        ("waiting", "active", "paused", "planned", "Judge"),
        ("active", "waiting", "planned", "paused", "Judge"),
        ("paused", "active", "planned", "paused", None),
        ("waiting", "paused", "active", "done", None),
    ],
)
def test_goals_choose_the_first_current_milestone_of_the_first_current_goal(
    tmp_path: Path, sources: ModuleType, commands: dict, goal_status: str, milestone_status: str, other_goal: str, other_milestone: str, expected: str | None
) -> None:
    first = {"id": MILESTONE, "title": "Monitor", "status": milestone_status, "stage": "Judge", "tasks": []}
    goal = {"id": "g", "title": "Goal", "status": goal_status, "milestones": [first, {**first, "id": "other", "status": other_milestone}]}
    second = {**first, "id": "second", "status": "active", "stage": "Tasks"}
    commands["legion", "goals", "list", "--json"] = {
        "counts": {"goal": 2},
        "problems": [],
        "goals": [goal, {**goal, "id": "g2", "status": other_goal, "milestones": [second]}],
    }
    _, _, current = sources.read_goals(tmp_path)
    assert current == {"milestoneId": MILESTONE if expected else None, "stage": expected}


def test_status_reads_open_runs_counts_and_elapsed_time(tmp_path: Path, sources: ModuleType, commands: dict) -> None:
    row = dispatch("running")
    commands[STATUS] = status(row)
    first = sources.read_status(tmp_path, "2026-01-01T09:00:05+00:00")
    assert first.identity == {"repository": tmp_path.name, "guardian": "guardian-a"}
    assert first.accounts["claude-a"] == {"tool": "claude", "placement": "local", "config_dir": "~/local-a"}
    assert first.accounts["claude-b"]["config_dir"] is first.accounts["codex-c"]["config_dir"] is None
    assert first.runs[0]["elapsedSeconds"] == 5
    assert first.active == 1
    assert first.finished_open == 0

    commands[STATUS] = {**status(), "warnings": ["incomplete"]}
    with pytest.raises(ValueError):
        sources.read_status(tmp_path, DATE)
    commands[STATUS] = status()
    empty = sources.read_status(tmp_path, DATE)
    assert empty.active == empty.finished_open == 0
    commands[STATUS] = status(dispatch("failed", "run-18"))
    later = sources.read_status(tmp_path, DATE)
    assert later.finished_open == 1
    assert later.runs[0]["state"] == "failed"
    commands[STATUS] = {**status(), "dispatches": {}}
    with pytest.raises(ValueError):
        sources.read_status(tmp_path, DATE)
    commands[STATUS] = {**status(), "recent_dispatches": [dispatch("running")]}
    with pytest.raises(ValueError):
        sources.read_status(tmp_path, DATE)


def test_status_prefers_open_rows_when_a_dispatch_closes_between_queries(tmp_path: Path, sources: ModuleType, commands: dict) -> None:
    running = dispatch("running", "run-running")
    finished = dispatch("done", "run-finished")
    raw = commands[STATUS] = status(running, finished)
    raw["recent_dispatches"] = [
        {**running, "state": "done", "ended": DATE},
        {**finished, "ended": DATE},
        {**dispatch("done", "run-older"), "ended": DATE},
    ]
    result = sources.read_status(tmp_path, DATE)
    assert [(row["id"], row["state"]) for row in result.runs] == [("run-running", "running"), ("run-finished", "done")]
    assert result.active == result.finished_open == 1
    assert [row["id"] for row in result.recent] == ["run-older"]

    for key in ("dispatches", "recent_dispatches"):
        raw[key].append(raw[key][0])
        with pytest.raises(ValueError):
            sources.read_status(tmp_path, DATE)
        raw[key].pop()


def test_strategy_and_limits_preserve_order_and_unknowns(tmp_path: Path, sources: ModuleType, commands: dict) -> None:
    task = {"id": "4.1", "title": "Check", "status": "waiting", "waitingOn": "Owner ruling"}
    milestone = {"id": "m", "title": "Current", "status": "active", "tasks": [task, {**task, "id": "2"}]}
    goal = {"id": "g", "title": "Monitor", "status": "active", "milestones": [milestone]}
    side = {"id": "s", "title": "Side work", "status": "planned", "milestones": []}
    commands["legion", "goals", "list", "--json"] = {"counts": {"goal": 2}, "problems": [], "goals": [side, goal]}
    commands["legion", "backlog", "list", "--json"] = {"counts": {"backlog": 3}, "problems": []}
    count, roadmap, selection = sources.read_goals(tmp_path)
    assert selection == {"milestoneId": "m", "stage": None}
    assert count == 2
    assert [item["id"] for item in roadmap] == ["s", "g"]
    current = roadmap[1]["milestones"][0]
    assert current["id"] == "m"
    assert current["waitingOn"] is None
    assert [t["id"] for t in current["tasks"]] == ["4.1", "2"]
    assert current["tasks"][0]["waitingOn"] == "Owner ruling"
    assert sources.read_backlog(tmp_path) == 3
    commands["legion", "backlog", "list", "--json"]["problems"] = ["partial"]
    with pytest.raises(ValueError):
        sources.read_backlog(tmp_path)

    cli = ("legion", "limits", "--id", "claude-a", "--id", "codex-b", "--json")
    window = {"window": "week", "used": "0%", "reset_at": DATE}
    commands[cli] = [
        {"account": "claude-a", "state": "current", "running": 1, "reason": None, "observed_at": 0, "rows": [window]},
        {"account": "codex-b", "state": "unknown", "running": 0, "reason": "no limit readout", "observed_at": None, "rows": [{**window, "used": "unknown", "reset_at": None}]},
    ]
    usage = sources.read_limits(tmp_path, ["claude-a", "codex-b"])
    assert usage[0]["windows"][0]["usedPercent"] == 0
    assert usage[0]["windows"][0]["resetAt"] == DATE
    assert usage[0]["observedAt"] == "1970-01-01T00:00:00+00:00"
    assert usage[1]["windows"][0]["usedPercent"] is usage[1]["observedAt"] is None
    assert usage[1]["reason"] == "no limit readout"
    commands[cli].pop()
    with pytest.raises(ValueError):
        sources.read_limits(tmp_path, ["claude-a", "codex-b"])


def test_checks_belong_to_named_upstream_pr_and_head(tmp_path: Path, sources: ModuleType, commands: dict) -> None:
    handoff = """## Branch
PRs: #9 and #11
## State
PR #9. [PR #1](https://github.com/example/elsewhere/pull/1)
## Recent evidence
- ad hoc | Closed PR #15.
"""
    refs = {value for kind, value in sources.handoff_records(handoff) if kind == "pr"}
    commands["git", "remote"] = "origin\nupstream\n"
    origin = ("git", "remote", "get-url", "--all", "origin")
    upstream = (*origin[:-1], "upstream")
    commands[origin] = "https://gitlab.com/fork/project.git"
    commands[upstream] = "https://github.com/example/project.git"
    pr = {"number": 9, "state": "OPEN", "title": "Monitor", "headRefOid": "a" * 40, "statusCheckRollup": [{"name": "lint", "conclusion": "FAILURE"}]}
    cli = ("gh", "pr", "view", "9", "--repo", "example/project", "--json", GH_FIELDS)
    commands[cli] = pr
    commands[(*cli[:3], "11", *cli[4:])] = {**pr, "number": 11, "statusCheckRollup": []}
    prs = sources.read_prs(tmp_path, refs)
    assert [p["number"] for p in prs] == [9, 11]
    assert prs[0]["headRefOid"] == "a" * 40
    assert prs[0]["checks"] == [{"name": "lint", "state": "FAILURE"}]
    assert prs[1]["checks"] == []
    commands[cli] = {**pr, "headRefOid": "b" * 40, "statusCheckRollup": [{"context": "test", "state": "PENDING"}]}
    prs = sources.read_prs(tmp_path, refs)
    assert prs[0]["checks"] == [{"name": "test", "state": "PENDING"}]
    assert prs[0]["headRefOid"] == "b" * 40
    commands[cli]["statusCheckRollup"] = None
    with pytest.raises(ValueError):
        sources.read_prs(tmp_path, refs)
    for bad in ("https://gitlab.com/example/project.git", "not a remote", "https://othergithub.com/example/project"):
        commands[upstream] = bad
        with pytest.raises(ValueError):
            sources.read_prs(tmp_path, refs)
    commands[origin] = "https://github.com/example/project.git"
    commands["git", "remote"] = "origin\n"
    commands[cli] = pr
    assert sources.read_prs(tmp_path, refs)[0]["headRefOid"] == "a" * 40
