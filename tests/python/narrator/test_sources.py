import json
import subprocess
from pathlib import Path
from types import ModuleType
from typing import Any

import pytest
from test_replay import DATE
from test_replay import sources as sources_fixture

sources = sources_fixture
STATUS = ("legion", "status", "--json")
GH_FIELDS = "number,title,state,headRefOid,statusCheckRollup"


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
    }


def test_warning_then_healthy_empty_establishes_departure_only(tmp_path: Path, sources: ModuleType, commands: dict) -> None:
    row = dispatch("running")
    commands[STATUS] = status(row)
    first = sources.read_status(tmp_path, None, DATE)
    assert first.identity == {"repository": tmp_path.name, "guardian": "guardian-a"}
    assert first.events == []
    assert first.accounts["claude-a"] == {"tool": "claude", "placement": "local", "config_dir": "~/local-a"}
    assert first.accounts["claude-b"]["config_dir"] is first.accounts["codex-c"]["config_dir"] is None
    assert first.runs["run-17"]["elapsedSeconds"] == 0
    assert first.active == 1
    assert first.finished_open == 0

    commands[STATUS] = {**status(), "warnings": ["incomplete"]}
    with pytest.raises(ValueError):
        sources.read_status(tmp_path, first.runs, DATE)
    commands[STATUS] = status()
    empty = sources.read_status(tmp_path, first.runs, DATE)
    assert empty.active == empty.finished_open == 0
    assert [(e["source"], e["type"], e["detail"]) for e in empty.events] == [("run-17", "departure", "Review monitor · left open list")]
    assert sources.read_status(tmp_path, empty.runs, DATE).events == []

    commands[STATUS] = status(dispatch("failed", "run-18"))
    later = sources.read_status(tmp_path, empty.runs, DATE)
    assert [(e["source"], e["type"]) for e in later.events] == [("run-18", "dispatched"), ("run-18", "failed")]
    assert "summary" not in later.events[-1]
    assert later.finished_open == 1
    assert sources.read_status(tmp_path, later.runs, DATE).events == []
    commands[STATUS] = {**status(), "dispatches": {}}
    with pytest.raises(ValueError):
        sources.read_status(tmp_path, later.runs, DATE)


def test_strategy_and_limits_preserve_order_and_unknowns(tmp_path: Path, sources: ModuleType, commands: dict) -> None:
    task = {"id": "4.1", "title": "Check", "status": "waiting", "waitingOn": "Owner ruling"}
    milestone = {"id": "m", "title": "Current", "status": "active", "tasks": [task, {**task, "id": "2"}]}
    goal = {"id": "g", "title": "Monitor", "status": "active", "milestones": [milestone]}
    side = {"id": "s", "title": "Side work", "status": "planned", "milestones": []}
    commands["legion", "goals", "list", "--json"] = {"counts": {"goal": 2}, "problems": [], "goals": [side, goal]}
    commands["legion", "backlog", "list", "--json"] = {"counts": {"backlog": 3}, "problems": []}
    count, roadmap = sources.read_goals(tmp_path)
    assert count == 2
    assert [item["id"] for item in roadmap] == ["s", "g"]
    current = roadmap[1]["milestones"][0]
    assert current["id"] == "m"
    assert current["waitingOn"] is None
    assert [t["id"] for t in current["tasks"]] == ["4.1", "2"]
    assert current["tasks"][0]["waitingOn"] == "Owner ruling"
    assert sources.read_backlog(tmp_path) == 3
    commands["legion", "goals", "list", "--json"]["goals"] = [side, {**goal, "milestones": None}]
    commands["legion", "goals", "show", "g", "--json"] = {"goal": goal, "problems": []}
    assert sources.read_goals(tmp_path) == (count, roadmap)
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


def test_github_upstream_with_gitlab_origin(tmp_path: Path, sources: ModuleType, commands: dict) -> None:
    commands["git", "remote"] = "origin\nupstream\n"
    commands["git", "remote", "get-url", "--all", "origin"] = "https://gitlab.com/fork/project.git"
    commands["git", "remote", "get-url", "--all", "upstream"] = "https://github.com/example/project.git"
    assert sources.github_target(tmp_path) == "example/project"


def test_checks_belong_to_named_upstream_pr_and_head(tmp_path: Path, sources: ModuleType, commands: dict) -> None:
    handoff = """## Branch
PRs: #9 and #11
## State
PR #9. [PR #1](https://github.com/example/elsewhere/pull/1)
## Recent evidence
- ad hoc | Closed PR #15.
"""
    refs = sources.handoff_records(handoff)
    commands["git", "remote"] = "origin\nupstream\n"
    origin = ("git", "remote", "get-url", "--all", "origin")
    upstream = (*origin[:-1], "upstream")
    commands[origin] = "git@github.com:fork/project.git"
    commands[upstream] = "https://github.com/example/project.git"
    pr = {"number": 9, "state": "OPEN", "title": "Monitor", "headRefOid": "a" * 40, "statusCheckRollup": [{"name": "lint", "conclusion": "FAILURE"}]}
    cli = ("gh", "pr", "view", "9", "--repo", "example/project", "--json", GH_FIELDS)
    commands[cli] = pr
    commands[(*cli[:3], "11", *cli[4:])] = {**pr, "number": 11, "statusCheckRollup": []}
    prs, checks = sources.read_prs(tmp_path, refs)
    assert [p["number"] for p in prs] == [9, 11]
    assert checks == [{"pr": 9, "headRefOid": "a" * 40, "name": "lint", "state": "FAILURE"}]
    commands[cli] = {**pr, "headRefOid": "b" * 40, "statusCheckRollup": [{"context": "test", "state": "PENDING"}]}
    prs, checks = sources.read_prs(tmp_path, refs)
    assert checks == [{"pr": 9, "headRefOid": prs[0]["headRefOid"], "name": "test", "state": "PENDING"}]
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
    assert sources.read_prs(tmp_path, refs)[0][0]["headRefOid"] == "a" * 40
