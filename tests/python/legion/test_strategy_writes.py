import json
import os
import re
import shutil
import subprocess
import sys
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Literal, cast

import anyio
import pytest
from app_fakes import make_link
from lease_fakes import authorize, register_launch, write_lease
from mcp.shared.memory import create_connected_server_and_client_session
from mcp.types import TextContent
from mcp_protocol_fake import Connection
from strategy_fixtures import (
    CLOSED_GOAL,
    DOCS,
    GOAL,
    ITEM_ONE,
    ITEM_TWO,
    POLISH,
    REVIEW,
    SIDE,
    history,
    item,
    seed,
    write_json,
    write_scaffold,
)
from waiting import eventually

from legion.core._launch_record import launch_path
from legion.core._run import RunResult, run_command
from legion.core._strategy_models import TITLE_LIMIT
from legion.mcp.server import build
from legion.services.repository import _repository
from legion.services.strategy import (
    StrategyError,
    Target,
    activity as read_activity,
    backlog_list,
    backlog_show,
    goals_list,
    goals_show,
    write as write_strategy,
)
from legion.services.strategy import _write
from legion.services.strategy._activity import repair, session
from legion.services.strategy._write import (
    Files,
    Outcome,
    apply_change,
    check_saved,
    plan_write,
    take_snapshot,
)

Mode = Literal["private", "shared"]

# Decision tests plan each change with `plan_write` on a plain folder and apply it with `apply_change`: no Git.
# Tests marked `integration` go through the MCP server and real Git: ownership, publishing, rollback and writers.


def git(folder: Path, *args: str) -> str:
    result = run_command("git", ["--literal-pathspecs", "-C", str(folder), *args])
    assert result.exit_code == 0, result.error
    return result.output.strip()


def init_repo(folder: Path) -> None:
    folder.mkdir()
    git(folder, "init", "--quiet")
    git(folder, "config", "user.name", "Fixture Owner")
    git(folder, "config", "user.email", "fixture@example.invalid")


def plain_repo(root: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    repo = root / "repo"
    repo.mkdir()
    authorize(repo, monkeypatch)
    write_scaffold(repo)
    seed(repo)
    history(repo / ".legion/state")
    return repo


def make_repo(root: Path, mode: Mode, monkeypatch: pytest.MonkeyPatch) -> Path:
    repo = root / "repo"
    authorize(repo, monkeypatch)
    init_repo(repo)
    owner = owner_of(repo, mode)
    if mode == "private":
        (repo / ".gitignore").write_text(".legion/\n", encoding="utf-8")
        git(repo, "add", ".gitignore")
        git(repo, "commit", "--quiet", "-m", "Fixture code repository")
        init_repo(owner)
    (owner / ".gitignore").write_text(".legion/temp/\n" if mode == "shared" else "temp/\n", encoding="utf-8")
    write_scaffold(repo)
    seed(repo)
    history(repo / ".legion/state")
    git(owner, "add", "-A")
    git(owner, "commit", "--quiet", "-m", "Fixture")
    return repo


@pytest.fixture
def plain(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    return plain_repo(tmp_path, monkeypatch)


@pytest.fixture(params=["private", "shared"])
def mode(request: pytest.FixtureRequest) -> Mode:
    return request.param


@pytest.fixture
def repo(tmp_path: Path, mode: Mode, monkeypatch: pytest.MonkeyPatch) -> Path:
    return make_repo(tmp_path, mode, monkeypatch)


@pytest.fixture
def shared_repo(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    return make_repo(tmp_path, "shared", monkeypatch)


def owner_of(repo: Path, mode: Mode) -> Path:
    return repo if mode == "shared" else repo / ".legion"


def initialize_activity(repo: Path) -> None:
    with session(repo, repo.parent, operation="read"):
        pass


def call(repo: Path, tool: str, arguments: dict[str, Any], *, use_cwd: bool = False, meta: dict[str, Any] | None = None, home: Path | None = None) -> tuple[bool, Any]:
    result: dict[str, Any] = {}

    async def check() -> None:
        async with create_connected_server_and_client_session(build(home or repo.parent)) as session:
            reply = await session.call_tool(tool, arguments if use_cwd else {**arguments, "repo": str(repo)}, meta=meta)
            if reply.isError:
                assert len(reply.content) == 1
                assert isinstance(reply.content[0], TextContent)
                result["value"] = (True, reply.content[0].text)
            else:
                result["value"] = (False, reply.structuredContent)

    anyio.run(check)
    return result["value"]


def mcp_write(repo: Path, tool: str, **arguments: Any) -> dict[str, Any]:
    failed, value = call(repo, tool, arguments)
    assert not failed, value
    return value


def mcp_refuse(repo: Path, tool: str, message: str, **arguments: Any) -> None:
    failed, value = call(repo, tool, arguments)
    assert failed
    assert message in value, value


def snapshot(repo: Path) -> dict[str, bytes]:
    return {str(path): path.read_bytes() for path in (repo / ".legion/state").rglob("*") if path.is_file()}


def plan(repo: Path, tool: str, **arguments: Any) -> Outcome:
    # Plans one change exactly as the MCP tool hands it to the service.
    group: Literal["goals", "backlog"] = "goals" if tool == "goals_write" else "backlog"
    target = Target.model_validate(arguments.pop("target", None) or {})
    return plan_write(repo / ".legion/state", group, arguments.pop("action"), arguments.pop("item", None), arguments.pop("why", None), target, arguments.pop("intent", None))


def data(outcome: Outcome) -> dict[str, Any]:
    return cast(dict[str, Any], outcome.result)


def act(repo: Path, tool: str, **arguments: Any) -> Outcome:
    outcome = plan(repo, tool, **arguments)
    apply_change(outcome.change, take_snapshot(repo / ".legion/state", outcome.change))
    return outcome


def write(repo: Path, tool: str, **arguments: Any) -> dict[str, Any]:
    return data(act(repo, tool, **arguments))


def refuse(repo: Path, tool: str, message: str, **arguments: Any) -> None:
    before = snapshot(repo)
    with pytest.raises(StrategyError, match=re.escape(message)):
        plan(repo, tool, **arguments)
    assert snapshot(repo) == before


def changed_files(repo: Path, outcome: Outcome) -> set[str]:
    return {path.relative_to(repo / ".legion/state").as_posix() for path in outcome.change.paths}


def subject(owner: Path) -> str:
    return git(owner, "log", "-1", "--format=%s")


def commits(owner: Path) -> int:
    return int(git(owner, "rev-list", "--count", "HEAD"))


def stored(repo: Path, relative: str) -> dict[str, Any]:
    return json.loads((repo / ".legion/state" / relative).read_text(encoding="utf-8"))


def move_item(current: dict[str, Any], status: str) -> dict[str, Any]:
    return {"id": current["id"], "revision": current["revision"], "status": status}


ADDS_BY_TOOL = {
    "goals_write": {"action": "add", "item": {"title": "Park it"}, "target": {"kind": "goal"}, "intent": "Park the request."},
    "backlog_write": {"action": "add", "item": {"title": "Park it", "origin": "owner", "reason": "later"}, "intent": "Park the request."},
}


@pytest.mark.integration
@pytest.mark.parametrize("tool", ["goals_write", "backlog_write"])
def test_write_without_tags_is_refused_through_mcp(shared_repo: Path, tool: str) -> None:
    before = snapshot(shared_repo), git(shared_repo, "rev-parse", "HEAD")
    failed, value = call(shared_repo, tool, ADDS_BY_TOOL[tool])
    assert failed
    assert "'tags' is a required property" in value
    assert (snapshot(shared_repo), git(shared_repo, "rev-parse", "HEAD")) == before
    # The same request is valid once it carries the empty map.
    assert not call(shared_repo, tool, {**ADDS_BY_TOOL[tool], "tags": {}})[0]


@pytest.mark.integration
def test_write_refuses_a_repository_without_orchestration(tmp_path: Path) -> None:
    repo = tmp_path / "repo"
    init_repo(repo)
    git(repo, "commit", "--quiet", "--allow-empty", "-m", "Fixture")
    head = git(repo, "rev-parse", "HEAD")

    failed, value = call(repo, "backlog_write", {"action": "add", "item": {"title": "Park it", "origin": "owner", "reason": "later"}, "tags": {}})

    assert failed, value
    assert value == "Error executing tool backlog_write: this repository is not orchestrated"
    assert not (repo / ".legion").exists()
    assert git(repo, "rev-parse", "HEAD") == head


@pytest.mark.integration
@pytest.mark.parametrize("use_cwd", [False, True])
def test_write_from_a_subfolder_uses_the_owning_repository(repo: Path, mode: Mode, monkeypatch: pytest.MonkeyPatch, use_cwd: bool) -> None:
    owner = owner_of(repo, mode)
    before = commits(owner)
    sub = repo / "sub"
    sub.mkdir()
    if use_cwd:
        monkeypatch.chdir(sub)

    arguments = {"action": "add", "item": {"title": "Park it", "origin": "owner", "reason": "later"}, "intent": "Park the request.", "tags": {}}
    failed, value = call(sub, "backlog_write", arguments, use_cwd=use_cwd, home=repo.parent)

    assert not failed, value
    created = value["item"]
    assert stored(repo, f"backlog/{created['id']}.json") == created
    assert not (sub / ".legion").exists()
    assert commits(owner) == before + 1


@pytest.mark.integration
def test_each_action_publishes_one_commit(repo: Path, mode: Mode) -> None:
    owner = owner_of(repo, mode)

    def changed(name: str) -> str:
        return git(owner, "show", "--format=", "--name-only", name)

    before = commits(owner)
    goal = mcp_write(repo, "goals_write", action="add", item={"title": "New goal"}, target={"kind": "goal"}, intent="Start a new goal.", tags={})
    assert commits(owner) == before + 1
    assert subject(owner) == 'goals: add "New goal"'
    path = Path(goal["markdown"])
    assert path == repo / ".legion/state/goals" / goal["item"]["id"] / "goal.md"
    assert set(changed("HEAD").splitlines()) == {path.relative_to(owner).as_posix(), path.with_suffix(".json").relative_to(owner).as_posix()}
    assert git(owner, "show", f"HEAD:{path.relative_to(owner).as_posix()}") == "> Start a new goal."
    assert json.loads(git(owner, "show", f"HEAD:{path.with_suffix('.json').relative_to(owner).as_posix()}")) == goal["item"]

    entry = mcp_write(repo, "backlog_write", action="add", item={"title": "Idea", "origin": "owner", "reason": "later"}, intent="Park this idea.", tags={})["item"]
    assert subject(owner) == 'backlog: add "Idea"'
    entry = mcp_write(repo, "backlog_write", action="set", item={**entry, "reason": "sooner"}, tags=backlog_show(repo, entry["id"]).tags)["item"]
    before = commits(owner)
    assert mcp_write(repo, "backlog_write", action="set", item={**entry}, tags=backlog_show(repo, entry["id"]).tags)["skip"] == "already done"
    assert commits(owner) == before
    entry = mcp_write(repo, "backlog_write", action="move", item={**entry, "status": "planned"}, tags=backlog_show(repo, entry["id"]).tags)["item"]
    mcp_write(repo, "backlog_write", action="reorder", target={"order": [entry["id"], ITEM_TWO]}, tags=backlog_list(repo).tags)
    assert subject(owner) == 'backlog: reorder "Backlog"'

    source = stored(repo, f"backlog/{ITEM_ONE}.json")
    before = commits(owner)
    mcp_write(repo, "backlog_write", action="pick_up", item=source, target={"kind": "goal"}, why="the owner chose it", tags=backlog_show(repo, ITEM_ONE).tags | backlog_list(repo).tags)
    assert commits(owner) == before + 1
    files = changed("HEAD")
    assert f"backlog/{ITEM_ONE}.json" in files
    assert "history/backlog-" in files

    mcp_write(repo, "backlog_write", action="close", item=entry, why="done", tags=backlog_show(repo, entry["id"]).tags | backlog_list(repo).tags)
    assert subject(owner) == 'backlog: close "Idea"'
    assert "history/backlog-" in changed("HEAD")
    assert git(owner, "status", "--porcelain") == ""


# One state for each source status: the item is written straight to disk, then moved.
LEGAL = [
    ("goal", "planned", "active"),
    ("goal", "planned", "done"),
    ("goal", "planned", "dropped"),
    ("goal", "active", "waiting"),
    ("goal", "active", "paused"),
    ("goal", "active", "done"),
    ("goal", "active", "dropped"),
    ("goal", "waiting", "active"),
    ("goal", "waiting", "dropped"),
    ("goal", "paused", "active"),
    ("goal", "paused", "dropped"),
    ("milestone", "planned", "active"),
    ("milestone", "planned", "done"),
    ("milestone", "planned", "dropped"),
    ("milestone", "active", "waiting"),
    ("milestone", "active", "paused"),
    ("milestone", "active", "done"),
    ("milestone", "active", "dropped"),
    ("milestone", "waiting", "active"),
    ("milestone", "waiting", "dropped"),
    ("milestone", "paused", "active"),
    ("milestone", "paused", "dropped"),
    ("task", "planned", "active"),
    ("task", "planned", "done"),
    ("task", "planned", "dropped"),
    ("task", "active", "waiting"),
    ("task", "active", "done"),
    ("task", "active", "dropped"),
    ("task", "waiting", "active"),
    ("task", "waiting", "dropped"),
    ("backlog", "open", "planned"),
    ("backlog", "planned", "open"),
]
ILLEGAL = [
    ("task", "done", "active"),
    ("goal", "done", "active"),
    ("task", "dropped", "active"),
    ("backlog", "open", "open"),
]
NEW_GOAL = "20261105-100000-e001"
NEW_MILESTONE = "20261105-100100-e002"


def prepare(repo: Path, kind: str, status: str) -> tuple[str, dict[str, Any], dict[str, Any]]:
    # Returns the tool, the item as stored and the target describing it.
    waiting = {"waitingOn": "CI"} if status == "waiting" else {}
    state = repo / ".legion/state"
    if kind == "goal":
        write_json(state / "goals" / NEW_GOAL / "goal.json", item(NEW_GOAL, "Moves", status, **waiting))
        stored_item = item(NEW_GOAL, "Moves", status, **waiting)
    elif kind == "milestone":
        write_json(state / "goals" / GOAL / "milestones" / NEW_MILESTONE / "milestone.json", item(NEW_MILESTONE, "Moves", status, goalId=GOAL, **waiting))
        stored_item = item(NEW_MILESTONE, "Moves", status, goalId=GOAL, **waiting)
    elif kind == "task":
        write_json(state / "goals" / GOAL / "milestones" / REVIEW / "tasks" / "9.json", item("9", "Moves", status, goalId=GOAL, milestoneId=REVIEW, **waiting))
        stored_item = item("9", "Moves", status, goalId=GOAL, milestoneId=REVIEW, **waiting)
    else:
        write_json(state / "backlog" / "20261105-100200-e003.json", item("20261105-100200-e003", "Moves", status, origin="owner", reason="asked"))
        stored_item = item("20261105-100200-e003", "Moves", status, origin="owner", reason="asked")
    return ("backlog_write" if kind == "backlog" else "goals_write"), stored_item, ({} if kind == "backlog" else {"kind": kind})


@pytest.mark.parametrize("stage", ["Plan dry-run", "Milestone gate", "Gate fixes", "Performance check"])
def test_milestone_stage_set_and_read(plain: Path, stage: str) -> None:
    report = goals_show(plain, GOAL)
    assert report.problems == []
    assert report.goal
    assert report.goal.milestones
    milestone = report.goal.milestones[0]
    assert milestone.id == DOCS
    assert milestone.stage is None

    updated = write(plain, "goals_write", action="set", item={**milestone.model_dump(by_alias=True), "stage": stage}, target={"kind": "milestone"})["item"]
    assert updated["stage"] == stage
    assert updated["revision"] == milestone.revision + 1
    milestones = goals_list(plain).goals[0].milestones
    assert milestones
    assert milestones[0].stage == stage


@pytest.mark.parametrize(("status", "stage", "error"), [("active", "Reviewing reports", "stage: Input should be"), ("planned", "Research", "stage is only allowed")])
def test_milestone_stage_refuses_invalid_set(plain: Path, status: str, stage: str, error: str) -> None:
    tool, current, target = prepare(plain, "milestone", status)
    refuse(plain, tool, error, action="set", item={**current, "stage": stage}, target=target)


@pytest.mark.parametrize("status", ["waiting", "paused", "done", "dropped"])
def test_milestone_stage_on_move(plain: Path, status: str) -> None:
    tool, current, target = prepare(plain, "milestone", "active")
    staged = write(plain, tool, action="set", item={**current, "stage": "Spec"}, target=target)["item"]
    moving = move_item(staged, status)
    if status == "waiting":
        moving["waitingOn"] = "Owner approval"
    receipt = write(plain, tool, action="move", item=moving, why="Scope settled", target=target)
    report = goals_list(plain, all_items=True)
    assert report.problems == []
    resident = next((m for m in report.goals[0].milestones or [] if m.id == current["id"]), None)
    if status == "dropped":
        assert resident is None
        assert any(row.id == current["id"] and row.outcome == "dropped" for row in report.closed)
    elif status == "done":
        assert resident
        assert resident.stage is None
        assert "stage" not in receipt["item"]
    else:
        assert resident
        assert resident.stage == "Spec"


@pytest.mark.parametrize(("kind", "source", "destination"), LEGAL)
def test_move_table(plain: Path, kind: str, source: str, destination: str) -> None:
    tool, current, target = prepare(plain, kind, source)
    desired = {**current, "status": destination} if kind == "backlog" else move_item(current, destination)
    if destination == "waiting":
        desired["waitingOn"] = "the owner"
    arguments: dict[str, Any] = {"action": "move", "item": desired}
    if target:
        arguments["target"] = target
    if destination == "dropped":
        refuse(plain, tool, "a reason is required", **arguments)
        arguments["why"] = "not needed"
    outcome = act(plain, tool, **arguments)
    result = data(outcome)
    assert outcome.subject.startswith(("goals: ", "backlog: "))
    if destination == "dropped" and kind in ("goal", "milestone"):
        assert result == {"id": current["id"], "outcome": "dropped"}
        assert not (plain / ".legion/state/goals" / (NEW_GOAL if kind == "goal" else f"{GOAL}/milestones/{NEW_MILESTONE}")).exists()
        assert outcome.subject == 'goals: drop "Moves"'
    else:
        expected = {**current, "status": destination, "revision": 2}
        expected.pop("waitingOn", None)
        if destination == "waiting":
            expected["waitingOn"] = "the owner"
        assert result["item"] == expected


@pytest.mark.parametrize(("kind", "source", "destination"), ILLEGAL)
def test_illegal_moves_change_nothing(plain: Path, kind: str, source: str, destination: str) -> None:
    tool, current, target = prepare(plain, kind, source)
    desired = {**current, "status": destination} if kind == "backlog" else move_item(current, destination)
    arguments: dict[str, Any] = {"action": "move", "item": desired, "why": "because"}
    if target:
        arguments["target"] = target
    refuse(plain, tool, f"cannot move {kind} from {source} to {destination}", **arguments)


def test_move_resolves_duplicate_task_numbers_by_source_parents(plain: Path) -> None:
    relative = f"goals/{GOAL}/milestones/{REVIEW}/tasks/1.json"
    current = {**stored(plain, relative), "revision": 3}
    write_json(plain / ".legion/state" / relative, current)
    target = {"kind": "task"}
    desired = move_item(current, "active")
    refuse(plain, "goals_write", "ambiguous", action="move", item=desired, target=target)
    refuse(plain, "goals_write", "milestoneId", action="move", item={**desired, "goalId": GOAL}, target=target)
    refuse(plain, "goals_write", "item 1 not found", action="move", item={**desired, "goalId": SIDE, "milestoneId": REVIEW}, target=target)
    sibling = f"goals/{GOAL}/milestones/{DOCS}/tasks/1.json"
    before = stored(plain, sibling)
    moved = write(plain, "goals_write", action="move", item={**desired, "goalId": GOAL, "milestoneId": REVIEW}, target=target)
    assert moved["item"] == {**current, "status": "active", "revision": 4}
    assert stored(plain, sibling) == before


def test_move_resolves_duplicate_milestone_ids_by_source_goal(plain: Path) -> None:
    relative = f"goals/{SIDE}/milestones/{REVIEW}/milestone.json"
    current = item(REVIEW, "Side review", "planned", goalId=SIDE)
    write_json(plain / ".legion/state" / relative, current)
    desired = move_item(current, "active")
    target = {"kind": "milestone"}
    refuse(plain, "goals_write", "ambiguous", action="move", item=desired, target=target)
    moved = write(plain, "goals_write", action="move", item={**desired, "goalId": SIDE}, target=target)
    assert moved["item"] == {**current, "status": "active", "revision": 2}
    assert stored(plain, f"goals/{GOAL}/milestones/{REVIEW}/milestone.json")["status"] == "planned"


def test_move_refuses_a_nested_lookup_through_a_linked_milestone(plain: Path, tmp_path: Path) -> None:
    folder = plain / ".legion/state/goals" / GOAL / "milestones" / REVIEW
    outside = folder.rename(tmp_path / "linked-milestone")
    try:
        folder.symlink_to(outside, target_is_directory=True)
    except OSError:
        pytest.skip("this account cannot create symbolic links")
    path = outside / "tasks/1.json"
    before = path.read_bytes()
    refuse(plain, "goals_write", "links are not followed", action="move", item={"id": "1", "revision": 1, "status": "active"}, target={"kind": "task"})
    assert path.read_bytes() == before


@pytest.mark.parametrize("revision", [None, True, "1", 1.0, 0])
def test_move_requires_a_strict_revision(plain: Path, revision: object) -> None:
    refuse(plain, "goals_write", "revision", action="move", item={"id": "2", "revision": revision, "status": "done"}, target={"kind": "task"})


@pytest.mark.parametrize(("extra", "error"), [({"title": "Edit"}, "title"), ({"historyFile": "note.md"}, "historyFile"), ({"waitingOn": "CI"}, "waitingOn")])
def test_move_refuses_fields_outside_its_payload(plain: Path, extra: dict[str, str], error: str) -> None:
    desired = {"id": "2", "revision": 1, "status": "done"}
    refuse(plain, "goals_write", error, action="move", item={**desired, **extra}, target={"kind": "task"})


def test_move_refuses_history_file_in_target(plain: Path) -> None:
    desired = {"id": "2", "revision": 1, "status": "done"}
    refuse(plain, "goals_write", "target.historyFile is not used by move", action="move", item=desired, target={"kind": "task", "historyFile": "note.md"})


def test_move_milestone_to_a_new_goal_with_its_tasks(plain: Path) -> None:
    source = f"goals/{GOAL}/milestones"
    relative = f"{source}/{DOCS}"
    folder = plain / ".legion/state" / relative
    milestone = stored(plain, f"{relative}/milestone.json")
    numbers = stored(plain, f"{relative}/tasks/order.json")
    tasks = {number: stored(plain, f"{relative}/tasks/{number}.json") for number in numbers}
    (folder / "milestone.md").write_text("Keep the plan.\n", encoding="utf-8")
    goal = write(plain, "goals_write", action="add", item={"title": "Extracted goal"}, target={"kind": "goal"}, intent="Extract the milestone.", tags={})["item"]
    sibling = write(plain, "goals_write", action="add", item={"title": "First"}, target={"kind": "milestone", "goalId": goal["id"]}, intent="Add the first milestone.")["item"]
    write(plain, "goals_write", action="reorder", target={"kind": "milestone", "goalId": goal["id"], "order": [sibling["id"]]})
    target = {"kind": "milestone", "goalId": goal["id"]}

    desired = move_item(milestone, milestone["status"])
    refuse(plain, "goals_write", "changed since you read it; read it again", action="move", item={**desired, "revision": 7}, target=target)
    moved = write(plain, "goals_write", action="move", item=desired, target=target)["item"]

    destination = f"goals/{goal['id']}/milestones"
    moved_path = f"{destination}/{DOCS}"
    assert moved == {**milestone, "goalId": goal["id"], "revision": milestone["revision"] + 1}
    assert stored(plain, f"{moved_path}/milestone.json") == moved
    assert not folder.exists()
    assert (plain / ".legion/state" / moved_path / "milestone.md").read_text(encoding="utf-8") == "Keep the plan.\n"
    assert stored(plain, f"{source}/order.json") == [REVIEW]
    assert stored(plain, f"{destination}/order.json") == [sibling["id"]]
    assert stored(plain, f"{moved_path}/tasks/order.json") == numbers
    for number, task in tasks.items():
        assert stored(plain, f"{moved_path}/tasks/{number}.json") == {**task, "goalId": goal["id"], "revision": task["revision"] + 1}
    assert goals_show(plain, goal["id"]).problems == []
    refuse(plain, "goals_write", "changed since you read it; read it again", action="move", item=desired, target=target)


@pytest.mark.parametrize("destination", [NEW_GOAL, CLOSED_GOAL], ids=["missing", "closed"])
def test_move_milestone_refuses_a_goal_that_is_no_longer_open(plain: Path, destination: str) -> None:
    milestone = stored(plain, f"goals/{GOAL}/milestones/{DOCS}/milestone.json")
    desired = move_item(milestone, milestone["status"])
    refuse(plain, "goals_write", f"item {destination} not found", action="move", item=desired, target={"kind": "milestone", "goalId": destination})


def test_move_reparents_a_waiting_milestone_by_id_and_updates_its_reason(plain: Path) -> None:
    relative = f"goals/{GOAL}/milestones/{DOCS}/milestone.json"
    state = plain / ".legion/state"
    current = {**stored(plain, relative), "status": "waiting", "waitingOn": "CI", "stage": "Spec"}
    write_json(state / relative, current)
    desired = {**move_item(current, "waiting"), "waitingOn": "Owner approval"}
    result = write(plain, "goals_write", action="move", item=desired, target={"kind": "milestone", "goalId": SIDE})
    expected = {**current, "goalId": SIDE, "revision": 2, "waitingOn": "Owner approval"}
    assert result["item"] == expected
    assert stored(plain, f"goals/{SIDE}/milestones/{DOCS}/milestone.json") == expected
    assert not (state / relative).exists()


def test_a_title_at_the_limit_is_accepted(plain: Path) -> None:
    task = stored(plain, f"goals/{GOAL}/milestones/{DOCS}/tasks/2.json")
    item = {**task, "title": "x" * TITLE_LIMIT}
    assert write(plain, "goals_write", action="set", item=item, target={"kind": "task"})["item"]["title"] == "x" * TITLE_LIMIT


def test_waiting_needs_a_reason_and_stale_revisions_are_refused(plain: Path) -> None:
    task = stored(plain, f"goals/{GOAL}/milestones/{DOCS}/tasks/2.json")
    target = {"kind": "task"}
    refuse(plain, "goals_write", "waitingOn is required while waiting", action="move", item=move_item(task, "waiting"), target=target)
    refuse(plain, "goals_write", "changed since you read it; read it again", action="move", item={**move_item(task, "planned"), "revision": 7}, target=target)
    refuse(plain, "goals_write", "title must be 1 to 60 characters", action="set", item={**task, "title": "x" * 61}, target=target)


def test_move_updates_a_waiting_reason_in_place(plain: Path) -> None:
    relative = f"goals/{GOAL}/milestones/{DOCS}/tasks/3.json"
    current = stored(plain, relative)
    target = {"kind": "task"}
    desired = {**move_item(current, "waiting"), "waitingOn": "Owner approval"}
    moved = write(plain, "goals_write", action="move", item=desired, target=target)
    assert moved["item"] == {**current, "revision": 2, "waitingOn": "Owner approval"}
    assert stored(plain, relative) == moved["item"]
    repeated = {**desired, "revision": 2}
    assert write(plain, "goals_write", action="move", item=repeated, target=target) == {"skip": "already done", "item": moved["item"]}


@pytest.mark.parametrize("action", ["add", "set"])
def test_task_write_refuses_external_tag(plain: Path, action: str) -> None:
    target = {"kind": "task"}
    if action == "add":
        target.update(goalId=GOAL, milestoneId=DOCS, number="4")
        task = {"title": "New task"}
    else:
        task = stored(plain, f"goals/{GOAL}/milestones/{DOCS}/tasks/2.json")

    refuse(plain, "goals_write", "external", action=action, item={**task, "external": {"provider": "github", "id": "142"}}, target=target)


@pytest.mark.parametrize(
    ("tool", "arguments", "companion"),
    [
        ("goals_write", {"item": {"title": "New goal"}, "target": {"kind": "goal"}}, "goals/{id}/goal.md"),
        (
            "goals_write",
            {"item": {"title": "New milestone"}, "target": {"kind": "milestone", "goalId": GOAL}},
            f"goals/{GOAL}/milestones/{{id}}/milestone.md",
        ),
        ("backlog_write", {"item": {"title": "Idea", "origin": "owner", "reason": "later"}}, "backlog/{id}.md"),
    ],
    ids=["goal", "milestone", "backlog"],
)
def test_add_saves_owner_intent(plain: Path, tool: str, arguments: dict[str, Any], companion: str) -> None:
    reason = "later" if tool == "backlog_write" else "It helps new users."
    for mcp_intent in ({}, {"intent": " \t\n "}):
        refuse(plain, tool, "pass the owner's shaped words in intent", action="add", **arguments, **mcp_intent)

    intent = "Give users an example.\nKeep it short."
    if tool == "goals_write":
        arguments = {**arguments, "why": reason}
    outcome = plan(plain, tool, action="add", **arguments, intent=intent)
    result = data(outcome)
    path = plain / ".legion/state" / companion.format(id=result["item"]["id"])
    json_path = path.with_suffix(".json")
    assert set(outcome.change.paths) == {path, json_path}
    assert outcome.change.companions == {path: f"> Give users an example.\n> Keep it short.\n\n{reason}\n".encode()}
    assert json.loads(outcome.change.writes[json_path]) == result["item"]
    assert "intent" not in result["item"]


def test_existing_items_without_companions_still_read(plain: Path) -> None:
    state = plain / ".legion/state"
    assert not list(state.glob("goals/**/*.md"))
    assert not list(state.glob("backlog/*.md"))
    assert goals_show(plain, GOAL).goal is not None
    assert backlog_show(plain, ITEM_ONE).items[0].id == ITEM_ONE


def test_add_set_and_reorder_decide_one_change_each(plain: Path) -> None:
    created = act(plain, "goals_write", action="add", item={"title": "New goal"}, target={"kind": "goal"}, intent="Start a new goal.")
    goal = data(created)["item"]
    assert (goal["status"], goal["revision"]) == ("planned", 1)
    assert created.subject == 'goals: add "New goal"'
    assert (plain / ".legion/state/goals" / goal["id"] / "goal.md").read_bytes() == b"> Start a new goal.\n"
    assert goal["id"] not in stored(plain, "goals/order.json")
    milestone = write(plain, "goals_write", action="add", item={"title": "New milestone"}, target={"kind": "milestone", "goalId": goal["id"]}, intent="Start a new milestone.")["item"]
    assert milestone["goalId"] == goal["id"]
    base = {"kind": "task", "goalId": GOAL, "milestoneId": DOCS}
    task = act(plain, "goals_write", action="add", item={"title": "Inserted"}, target={**base, "number": "2.2"})
    assert not task.change.companions
    assert stored(plain, f"goals/{GOAL}/milestones/{DOCS}/tasks/order.json") == ["1", "2", "2.1", "2.2", "3"]
    refuse(plain, "goals_write", "task 2.2 already exists", action="add", item={"title": "Again"}, target={**base, "number": "2.2"})
    refuse(plain, "goals_write", "target.goalId is required", action="add", item={"title": "Lost"}, target={"kind": "milestone"})
    refuse(plain, "goals_write", "target.order is not used by add", action="add", item={"title": "Odd"}, target={"kind": "goal", "order": []})
    refuse(plain, "goals_write", "item is not used by reorder", action="reorder", item={"title": "x"}, target={"kind": "goal", "order": []})
    added = act(plain, "backlog_write", action="add", item={"title": "Idea", "origin": "owner", "reason": "later"}, intent="Park this idea.")
    entry = data(added)["item"]
    assert (entry["status"], added.subject) == ("open", 'backlog: add "Idea"')
    changed = write(plain, "backlog_write", action="set", item={**entry, "reason": "sooner"})["item"]
    assert changed["revision"] == 2
    again = act(plain, "backlog_write", action="set", item={**changed})
    assert data(again)["skip"] == "already done"
    assert again.subject == ""
    refuse(plain, "backlog_write", "status cannot be changed", action="set", item={**changed, "status": "planned", "reason": "x"})
    ordered = act(plain, "backlog_write", action="reorder", target={"order": [entry["id"], ITEM_TWO]})
    assert data(ordered) == {"order": [entry["id"], ITEM_TWO]}
    assert ordered.subject == 'backlog: reorder "Backlog"'
    refuse(plain, "backlog_write", "invalid order for backlog", action="reorder", target={"order": ["20261109-000000-ffff"]})
    refuse(plain, "goals_write", "invalid order for tasks", action="reorder", target={"kind": "task", "goalId": GOAL, "milestoneId": DOCS, "order": ["1"]})
    reordered = act(plain, "goals_write", action="reorder", target={"kind": "goal", "order": [GOAL, goal["id"]]})
    assert reordered.subject == 'goals: reorder "Goals"'
    assert goals_list(plain).goal_order == [GOAL, goal["id"]]


@pytest.mark.parametrize(
    ("target", "companion"),
    [
        ({"kind": "goal", "title": "Docs goal"}, "goals/{id}/goal.md"),
        ({"kind": "milestone", "goalId": GOAL}, f"goals/{GOAL}/milestones/{{id}}/milestone.md"),
        ({"kind": "task", "goalId": GOAL, "milestoneId": REVIEW, "number": "5"}, None),
    ],
    ids=["goal", "milestone", "task"],
)
@pytest.mark.parametrize("source_note", [None, b"> Explain slugify.\n\nA follow-up link.\n"])
def test_pick_up_into_each_kind(plain: Path, target: dict[str, Any], companion: str | None, source_note: bytes | None) -> None:
    state = plain / ".legion/state"
    source_markdown = state / "backlog" / f"{ITEM_ONE}.md"
    if source_note is not None:
        source_markdown.write_bytes(source_note)
    source = stored(plain, f"backlog/{ITEM_ONE}.json")
    source = write(plain, "backlog_write", action="set", item={**source, "external": {"provider": "github", "id": "142"}})["item"]
    outcome = act(plain, "backlog_write", action="pick_up", item=source, target=target, why="the owner chose it")
    created = data(outcome)["item"]
    assert (created["status"], created["fromBacklog"], created["revision"]) == ("planned", ITEM_ONE, 1)
    assert created["title"] == target.get("title", source["title"])
    if companion is None:
        assert not outcome.change.companions
    else:
        path = state / companion.format(id=created["id"])
        assert list(outcome.change.companions) == [path]
        assert path.read_bytes() == (source_note or b"")
    if target["kind"] == "task":
        assert "external" not in created
    else:
        assert created["external"] == source["external"]
    assert not (state / "backlog" / f"{ITEM_ONE}.json").exists()
    assert not source_markdown.exists()
    assert outcome.subject == f'backlog: pick up "{source["title"]}"'
    # One change holds the new item, the removed source and the history row.
    files = changed_files(plain, outcome)
    assert f"backlog/{ITEM_ONE}.json" in files
    assert any(name.startswith("history/backlog-") for name in files)
    assert backlog_show(plain, ITEM_ONE, True).closed[0].outcome == f"taken into {created['title']}"


def test_pick_up_with_a_bad_parent_or_number_changes_nothing(plain: Path) -> None:
    source = stored(plain, f"backlog/{ITEM_ONE}.json")
    refuse(plain, "backlog_write", "not found", action="pick_up", item=source, target={"kind": "milestone", "goalId": "20261109-000000-ffff"})
    refuse(plain, "backlog_write", "task 1 already exists", action="pick_up", item=source, target={"kind": "task", "goalId": GOAL, "milestoneId": DOCS, "number": "1"})
    refuse(plain, "backlog_write", "changed since you read it", action="pick_up", item={**source, "revision": 3}, target={"kind": "goal"})


def test_close_removes_only_owned_paths(plain: Path, tmp_path: Path) -> None:
    state = plain / ".legion/state"
    outside = tmp_path / "outside"
    outside.mkdir()
    (outside / "keep.txt").write_text("keep", encoding="utf-8")
    milestone_folder = state / "goals" / GOAL / "milestones" / REVIEW
    note = state / "history" / "review-note.md"
    note.write_text("Shipped: review.\n", encoding="utf-8")
    target = {"kind": "milestone", "historyFile": "review-note.md"}
    milestone = stored(plain, f"goals/{GOAL}/milestones/{REVIEW}/milestone.json")
    refuse(plain, "goals_write", "cannot move milestone from planned to closed", action="close", item=milestone, why="done", target=target)
    done = finish(plain, milestone, {"kind": "milestone"})
    refuse(plain, "goals_write", "a reason is required", action="close", item=done, target=target)
    refuse(plain, "goals_write", "history file", action="close", item=done, why="shipped", target={"kind": "milestone", "historyFile": "missing.md"})
    refuse(plain, "goals_write", "history file", action="close", item=done, why="shipped", target={"kind": "milestone", "historyFile": "../outside.md"})

    link = milestone_folder / "tasks" / "link"
    make_link(link, outside)
    before = snapshot(plain)
    with pytest.raises(StrategyError, match="links are not followed"):
        act(plain, "goals_write", action="close", item=done, why="shipped", target=target)
    assert snapshot(plain) == before
    assert link.exists()
    link.unlink()

    closing = act(plain, "goals_write", action="close", item=done, why="shipped", target=target)
    assert data(closing) == {"id": REVIEW, "outcome": "done"}
    assert not milestone_folder.exists()
    assert (outside / "keep.txt").read_text(encoding="utf-8") == "keep"
    assert (state / "goals" / GOAL / "milestones" / DOCS / "milestone.json").is_file()
    assert (state / "goals" / GOAL / "milestones" / "order.json").read_text(encoding="utf-8").count(REVIEW) == 0
    assert closing.subject == 'goals: close "Review"'
    closed = goals_list(plain, True).closed
    assert any(row.id == REVIEW and row.outcome == "done" and row.why == "shipped" for row in closed)
    # A goal with unclosed milestones cannot close or drop.
    goal = stored(plain, f"goals/{GOAL}/goal.json")
    refuse(plain, "goals_write", "unclosed milestones", action="move", item=move_item(goal, "dropped"), why="gone", target={"kind": "goal"})
    # A backlog item closes with its reason; a title with a pipe survives the history row.
    entry = stored(plain, f"backlog/{ITEM_ONE}.json")
    refuse(plain, "backlog_write", "a reason is required", action="close", item=entry)
    write(plain, "backlog_write", action="close", item={**entry, "title": entry["title"]}, why="not | needed")
    assert not (state / "backlog" / f"{ITEM_ONE}.md").exists()
    shown = backlog_show(plain, ITEM_ONE, True).closed[0]
    assert shown.why == "not | needed"
    assert shown.outcome == "removed"
    assert backlog_list(plain).problems == []


def finish(repo: Path, item: dict[str, Any], target: dict[str, Any]) -> dict[str, Any]:
    # Moves a new item planned -> active -> done and returns it as stored.
    item = write(repo, "goals_write", action="move", item=move_item(item, "active"), target=target)["item"]
    return write(repo, "goals_write", action="move", item=move_item(item, "done"), target=target)["item"]


@pytest.mark.parametrize(("number", "status"), [("1", "done"), ("2", "dropped")])
def test_close_task_archives_only_that_task(plain: Path, number: str, status: str) -> None:
    state = plain / ".legion/state"
    tasks = f"goals/{GOAL}/milestones/{DOCS}/tasks"
    task = stored(plain, f"{tasks}/{number}.json")
    target = {"kind": "task"}
    if status == "dropped":
        task = write(plain, "goals_write", action="move", item=move_item(task, "dropped"), why="out of scope", target=target)["item"]
    now = datetime.now(UTC)
    history_path = state / "history" / f"goals-{now.year}.md"
    before_rows = history_path.read_text(encoding="utf-8").splitlines() if history_path.is_file() else []
    order = stored(plain, f"{tasks}/order.json")

    outcome = act(plain, "goals_write", action="close", item=task, why="request settled", target=target)

    assert data(outcome) == {"id": number, "outcome": status}
    assert outcome.subject == f'goals: close "{task["title"]}"'
    assert not (state / tasks / f"{number}.json").exists()
    assert stored(plain, f"{tasks}/order.json") == [entry for entry in order if entry != number]
    assert (state / tasks / "2.1.json").is_file()
    rows = history_path.read_text(encoding="utf-8").splitlines()
    assert rows[:-1] == before_rows or (not before_rows and len(rows) == 3)
    date = now.date().isoformat()
    assert rows[-1] == f"| {number} | task | {task['title']} | Publish guide | {date} | {status} | request settled | - |"
    goals = goals_list(plain, True)
    assert goals.problems == []
    assert {"id": number, "kind": "task", "title": task["title"], "date": date, "outcome": status, "why": "request settled"} in [row.model_dump() for row in goals.closed]


@pytest.mark.parametrize(("milestone", "number", "status"), [(REVIEW, "1", "planned"), (DOCS, "2", "active"), (DOCS, "3", "waiting")])
def test_close_unfinished_task_reports_one_plain_error(plain: Path, milestone: str, number: str, status: str) -> None:
    task = stored(plain, f"goals/{GOAL}/milestones/{milestone}/tasks/{number}.json")
    before = snapshot(plain)

    with pytest.raises(StrategyError) as error:
        plan(plain, "goals_write", action="close", item=task, why="settled", target={"kind": "task"})

    assert str(error.value) == f"cannot move task from {status} to closed"
    assert snapshot(plain) == before


def test_close_milestone_removes_its_remaining_tasks(plain: Path) -> None:
    path = f"goals/{GOAL}/milestones/{REVIEW}"
    milestone = finish(plain, stored(plain, f"{path}/milestone.json"), {"kind": "milestone"})
    target = {"kind": "milestone", "historyFile": f"goals-{datetime.now(UTC).year}.md"}
    assert (plain / ".legion/state" / path / "tasks/1.json").is_file()

    receipt = write(plain, "goals_write", action="close", item=milestone, why="shipped", target=target)

    assert receipt == {"id": REVIEW, "outcome": "done"}
    assert not (plain / ".legion/state" / path).exists()


@pytest.mark.parametrize("kind", ["goal", "milestone"])
def test_close_dropped_goal_or_milestone_archives_its_reason(plain: Path, kind: str) -> None:
    _, dropped, _ = prepare(plain, kind, "dropped")
    target = {"kind": kind, "historyFile": f"goals-{datetime.now(UTC).year}.md"}
    relative = dropped["id"] if kind == "goal" else f"{GOAL}/milestones/{dropped['id']}"

    receipt = write(plain, "goals_write", action="close", item=dropped, why="scope changed", target=target)

    assert receipt == {"id": dropped["id"], "outcome": "dropped"}
    rows = [row for row in goals_list(plain, True).closed if row.id == dropped["id"]]
    assert [(row.kind, row.outcome, row.why) for row in rows] == [(kind, "dropped", "scope changed")]
    assert not (plain / ".legion/state/goals" / relative).exists()


def test_close_dropped_goal_with_a_milestone_changes_nothing(plain: Path) -> None:
    goal = {**stored(plain, f"goals/{GOAL}/goal.json"), "status": "dropped"}
    write_json(plain / ".legion/state/goals" / GOAL / "goal.json", goal)
    target = {"kind": "goal", "historyFile": f"goals-{datetime.now(UTC).year}.md"}

    with pytest.raises(StrategyError) as error:
        plan(plain, "goals_write", action="close", item=goal, why="scope changed", target=target)

    assert str(error.value) == "goal Build docs has unclosed milestones; close or drop them first"


@pytest.mark.integration
@pytest.mark.parametrize("status", ["done", "dropped"])
def test_close_milestone_archives_each_remaining_dropped_task(repo: Path, mode: Mode, status: str) -> None:
    # The reason a dropped task kept comes from the Git history of the state.
    owner = owner_of(repo, mode)
    path = f"goals/{GOAL}/milestones/{DOCS}"
    milestone = stored(repo, f"{path}/milestone.json")
    task = stored(repo, f"{path}/tasks/2.json")
    before = commits(owner)
    result = mcp_write(repo, "goals_write", action="move", item=move_item(task, "dropped"), why="covered elsewhere", target={"kind": "task"}, tags=goals_show(repo, GOAL).tags)
    dropped = result["item"]
    assert commits(owner) == before + 1
    assert dropped == {**task, "status": "dropped", "revision": task["revision"] + 1}
    assert stored(repo, f"{path}/tasks/2.json") == dropped
    mcp_write(repo, "goals_write", action="set", item={**dropped, "title": "Cut from the plan"}, target={"kind": "task"}, tags=result["tags"])
    without_reason = {**stored(repo, f"{path}/tasks/2.1.json"), "status": "dropped"}
    write_json(repo / ".legion/state" / path / "tasks/2.1.json", without_reason)
    git(owner, "add", "-A")
    git(owner, "commit", "--quiet", "-m", "Record a cut without a reason")
    if status == "done":
        goal = mcp_write(repo, "goals_write", action="add", item={"title": "Extracted goal"}, target={"kind": "goal"}, intent="Extract the milestone.", tags={})["item"]
        before = commits(owner)
        moved = mcp_write(
            repo,
            "goals_write",
            action="move",
            item=move_item(milestone, milestone["status"]),
            target={"kind": "milestone", "goalId": goal["id"]},
            tags=goals_show(repo, GOAL).tags,
        )["item"]
        assert commits(owner) == before + 1
        assert moved == {**milestone, "goalId": goal["id"], "revision": milestone["revision"] + 1}
        path = f"goals/{goal['id']}/milestones/{DOCS}"
        before = commits(owner)
        milestone = mcp_write(repo, "goals_write", action="move", item=move_item(moved, "done"), target={"kind": "milestone"}, tags=goals_show(repo, goal["id"]).tags)["item"]
        assert commits(owner) == before + 1
        assert milestone == {**moved, "status": "done", "revision": moved["revision"] + 1}
    else:
        milestone["status"] = "dropped"
        write_json(repo / ".legion/state" / path / "milestone.json", milestone)
        git(owner, "add", "-A")
        git(owner, "commit", "--quiet", "-m", "Record the drop")
    history_file = f"goals-{datetime.now(UTC).year}.md"
    target = {"kind": "milestone", "historyFile": history_file}
    before = commits(owner)

    receipt = mcp_write(repo, "goals_write", action="close", item=milestone, why="milestone settled", target=target, tags=goals_show(repo, milestone["goalId"]).tags)
    mcp_refuse(repo, "goals_write", "changed since you read it; read it again", action="close", item=milestone, why="milestone settled", target=target, tags={})

    assert {key: value for key, value in receipt.items() if key != "tags"} == {"id": DOCS, "outcome": status}
    assert f"history/{history_file}" in receipt["tags"]
    assert not (repo / ".legion/state" / path).exists()
    assert commits(owner) == before + 1
    closed = mcp_write(repo, "goals", action="list", all=True)["closed"]
    assert sorted((row["id"], row["title"], row["outcome"], row["why"]) for row in closed if row["kind"] == "task") == [
        ("2", "Cut from the plan", "dropped", "covered elsewhere"),
        ("2.1", "Fix links", "dropped", "milestone settled"),
    ]
    rows = (repo / ".legion/state/history" / history_file).read_text(encoding="utf-8").splitlines()
    assert all("| task |" in row for row in rows[-3:-1])
    assert f"| {DOCS} | milestone |" in rows[-1]


def test_goal_closes_once_its_milestones_are_closed(plain: Path) -> None:
    history_file = f"goals-{datetime.now(UTC).year}.md"
    goal = write(plain, "goals_write", action="add", item={"title": "Ship it"}, target={"kind": "goal"}, intent="Ship the goal.")["item"]
    milestone = write(plain, "goals_write", action="add", item={"title": "First"}, target={"kind": "milestone", "goalId": goal["id"]}, intent="Ship the first milestone.")["item"]
    write(plain, "goals_write", action="reorder", target={"kind": "milestone", "goalId": goal["id"], "order": [milestone["id"]]})
    milestone = finish(plain, milestone, {"kind": "milestone"})
    refuse(plain, "goals_write", "has unclosed milestones", action="move", item=move_item(goal, "dropped"), why="gone", target={"kind": "goal"})
    goal = finish(plain, goal, {"kind": "goal"})
    refuse(plain, "goals_write", "has unclosed milestones", action="close", item=goal, why="shipped", target={"kind": "goal", "historyFile": history_file})
    write(plain, "goals_write", action="close", item=milestone, why="shipped", target={"kind": "milestone", "historyFile": history_file})
    closed = act(plain, "goals_write", action="close", item=goal, why="shipped", target={"kind": "goal", "historyFile": history_file})
    assert data(closed) == {"id": goal["id"], "outcome": "done"}
    assert closed.subject == 'goals: close "Ship it"'
    assert not (plain / ".legion/state/goals" / goal["id"]).exists()
    rows = (plain / ".legion/state/history" / history_file).read_text(encoding="utf-8")
    assert f"| {goal['id']} | goal | Ship it | - |" in rows
    assert f"| {milestone['id']} | milestone | First | Ship it |" in rows


def test_goal_with_an_open_sibling_milestone_cannot_close(plain: Path) -> None:
    goal = write(plain, "goals_write", action="add", item={"title": "Ship it"}, target={"kind": "goal"}, intent="Ship the goal.")["item"]
    first = write(plain, "goals_write", action="add", item={"title": "First"}, target={"kind": "milestone", "goalId": goal["id"]}, intent="Ship the first milestone.")["item"]
    second = write(plain, "goals_write", action="add", item={"title": "Second"}, target={"kind": "milestone", "goalId": goal["id"]}, intent="Ship the next milestone.")["item"]
    write(plain, "goals_write", action="reorder", target={"kind": "milestone", "goalId": goal["id"], "order": [first["id"], second["id"]]})
    first = finish(plain, first, {"kind": "milestone"})
    write(plain, "goals_write", action="close", item=first, why="shipped", target={"kind": "milestone", "historyFile": f"goals-{datetime.now(UTC).year}.md"})
    goal = finish(plain, goal, {"kind": "goal"})
    refuse(plain, "goals_write", "has unclosed milestones", action="close", item=goal, why="shipped", target={"kind": "goal", "historyFile": f"goals-{datetime.now(UTC).year}.md"})


@pytest.mark.integration
def test_failed_commit_leaves_pending_and_refuses_next_write(repo: Path, mode: Mode) -> None:
    owner = owner_of(repo, mode)
    hook = Path(git(owner, "rev-parse", "--git-path", "hooks/pre-commit"))
    hook = hook if hook.is_absolute() else owner / hook
    hook.write_text("#!/bin/sh\nexit 1\n", encoding="utf-8")
    hook.chmod(0o755)
    head = git(owner, "rev-parse", "HEAD")
    mcp_refuse(
        repo,
        "backlog_write",
        "strategy change could not be committed; retry after checking Git",
        action="add",
        item={"title": "Hooked", "origin": "owner", "reason": "r"},
        intent="Park this request.",
        tags={},
    )
    assert git(owner, "rev-parse", "HEAD") == head
    hook.unlink()
    mcp_refuse(repo, "backlog_write", "an earlier write was interrupted:", action="add", item={"title": "Retried", "origin": "owner", "reason": "r"}, intent="Park the request again.", tags={})
    with pytest.raises(StrategyError, match=r"commit or restore .* first"):
        repair(repo, repo.parent)
    mcp_refuse(repo, "backlog_write", "an earlier write was interrupted:", action="add", item={"title": "Retried", "origin": "owner", "reason": "r"}, intent="Park the request again.", tags={})
    git(owner, "commit", "--quiet", "-m", "Reconcile the interrupted write")
    assert repair(repo, repo.parent).startswith("repaired:")
    mcp_write(repo, "backlog_write", action="add", item={"title": "Retried", "origin": "owner", "reason": "r"}, intent="Park the request again.", tags={})
    assert subject(owner) == 'backlog: add "Retried"'


@pytest.mark.integration
def test_state_commit_preserves_staged_work(repo: Path, mode: Mode) -> None:
    initialize_activity(repo)
    owner = owner_of(repo, mode)
    unrelated = owner / "notes.txt"
    unrelated.write_text("staged", encoding="utf-8")
    git(owner, "add", "notes.txt")
    other = repo / ".legion/state/history" / "scratch.md"
    other.write_text("modified but not staged", encoding="utf-8")
    mcp_write(repo, "backlog_write", action="add", item={"title": "Staged test", "origin": "owner", "reason": "r"}, intent="Park the test request.", tags={})
    assert git(owner, "diff", "--cached", "--name-only") == "notes.txt"
    assert "notes.txt" not in git(owner, "show", "--name-only", "--format=", "HEAD")
    assert other.read_text(encoding="utf-8") == "modified but not staged"
    assert "scratch.md" not in git(owner, "show", "--name-only", "--format=", "HEAD")


@pytest.mark.integration
def test_concurrent_writers_get_one_winner(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    repo = make_repo(tmp_path, "shared", monkeypatch)
    source = stored(repo, f"backlog/{ITEM_ONE}.json")
    hosts = [Connection(tmp_path), Connection(tmp_path)]
    # Closing and picking up the same revision race; exactly one write may succeed.
    tags = backlog_show(repo, ITEM_ONE).tags | backlog_list(repo).tags
    arguments = [
        ("backlog_write", {"action": "close", "item": source, "why": "gone", "tags": tags, "repo": str(repo)}),
        ("backlog_write", {"action": "pick_up", "item": source, "target": {"kind": "goal"}, "tags": tags, "repo": str(repo)}),
    ]
    try:
        for host in hosts:
            host.ready()
        for number, (host, (tool, call_arguments)) in enumerate(zip(hosts, arguments, strict=True), 10):
            host.send("tools/call", {"name": tool, "arguments": call_arguments}, number)
        results = [host.receive(number)["result"] for number, host in enumerate(hosts, 10)]
    finally:
        for host in hosts:
            host.close()
    assert sorted(bool(result["isError"]) for result in results) == [False, True]
    loser = next(result for result in results if result["isError"])
    assert "changed since you read it" in loser["content"][0]["text"]
    assert int(git(repo, "rev-list", "--count", "HEAD")) == 2
    assert git(repo, "status", "--porcelain", "--", ".legion/state") == ""


def test_each_write_leaves_history_unrewritten(plain: Path) -> None:
    path = plain / ".legion/state/history"
    existing = (path / "backlog-2026.md").read_text(encoding="utf-8")
    entry = stored(plain, f"backlog/{ITEM_TWO}.json")
    outcome = act(plain, "backlog_write", action="close", item=entry, why="done")
    assert (path / "backlog-2026.md").read_text(encoding="utf-8").startswith(existing)
    assert outcome.subject == 'backlog: close "Dark mode"'


def test_planned_milestone_finishes_only_without_unfinished_tasks(plain: Path) -> None:
    path = f"goals/{GOAL}/milestones/{REVIEW}"
    milestone = stored(plain, f"{path}/milestone.json")
    assert milestone["status"] == "planned"
    arguments: dict[str, Any] = {"action": "move", "item": move_item(milestone, "done"), "target": {"kind": "milestone"}}
    refuse(plain, "goals_write", "is unfinished; finish or drop it first", **arguments)

    task_path = plain / ".legion/state" / path / "tasks/1.json"
    write_json(task_path, {**stored(plain, f"{path}/tasks/1.json"), "status": "dropped"})
    outcome = act(plain, "goals_write", **arguments)

    assert data(outcome)["item"]["status"] == "done"
    assert data(outcome)["item"]["revision"] == milestone["revision"] + 1
    assert (plain / ".legion/state" / path / "milestone.json").is_file()


def planned_goal_with_milestone(plain: Path, milestone_status: str = "done") -> dict[str, Any]:
    state = plain / ".legion/state/goals" / NEW_GOAL
    write_json(state / "goal.json", item(NEW_GOAL, "Moves", "planned"))
    write_json(state / "milestones" / NEW_MILESTONE / "milestone.json", item(NEW_MILESTONE, "Open", milestone_status, goalId=NEW_GOAL))
    return {"action": "move", "item": move_item(item(NEW_GOAL, "Moves", "planned"), "done"), "target": {"kind": "goal"}}


def test_planned_goal_finishes_only_without_unfinished_milestones(plain: Path) -> None:
    arguments = planned_goal_with_milestone(plain, "planned")
    refuse(plain, "goals_write", "is unfinished; finish or drop it first", **arguments)

    write_json(plain / ".legion/state/goals" / NEW_GOAL / "milestones" / NEW_MILESTONE / "milestone.json", item(NEW_MILESTONE, "Open", "done", goalId=NEW_GOAL))
    assert data(act(plain, "goals_write", **arguments))["item"]["status"] == "done"


def test_planned_milestone_does_not_finish_while_changing_goal(plain: Path) -> None:
    write_json(plain / ".legion/state/goals" / NEW_GOAL / "goal.json", item(NEW_GOAL, "Moves", "active"))
    path = f"goals/{GOAL}/milestones/{DOCS}"
    write_json(plain / ".legion/state" / path / "milestone.json", {**stored(plain, f"{path}/milestone.json"), "status": "planned"})
    current = stored(plain, f"{path}/milestone.json")
    refuse(plain, "goals_write", "in the same write", action="move", item=move_item(current, "done"), target={"kind": "milestone", "goalId": NEW_GOAL})


def test_planned_goal_checks_tasks_under_finished_milestones(plain: Path) -> None:
    arguments = planned_goal_with_milestone(plain)
    tasks = plain / ".legion/state/goals" / NEW_GOAL / "milestones" / NEW_MILESTONE / "tasks"
    write_json(tasks / "1.json", item("1", "Open", "planned", goalId=NEW_GOAL, milestoneId=NEW_MILESTONE))
    refuse(plain, "goals_write", "is unfinished; finish or drop it first", **arguments)


def test_planned_goal_refuses_a_milestone_folder_without_its_record(plain: Path) -> None:
    arguments = planned_goal_with_milestone(plain)
    (plain / ".legion/state/goals" / NEW_GOAL / "milestones" / NEW_MILESTONE / "milestone.json").unlink()
    write_json(plain / ".legion/state/goals" / NEW_GOAL / "milestones" / NEW_MILESTONE / "tasks/1.json", item("1", "Open", "planned", goalId=NEW_GOAL, milestoneId=NEW_MILESTONE))
    refuse(plain, "goals_write", "has no milestone.json", **arguments)


def test_planned_milestone_refuses_a_task_that_names_another_parent(plain: Path) -> None:
    path = f"goals/{GOAL}/milestones/{REVIEW}"
    write_json(plain / ".legion/state" / path / "tasks/1.json", item("1", "Other", "done", goalId=GOAL, milestoneId=DOCS))
    milestone = stored(plain, f"{path}/milestone.json")
    refuse(plain, "goals_write", "does not belong in milestone", action="move", item=move_item(milestone, "done"), target={"kind": "milestone"})


def test_planned_milestone_refuses_a_task_file_that_is_not_a_number(plain: Path) -> None:
    path = f"goals/{GOAL}/milestones/{REVIEW}"
    write_json(plain / ".legion/state" / path / "tasks/1.json", {**stored(plain, f"{path}/tasks/1.json"), "status": "dropped"})
    write_json(plain / ".legion/state" / path / "tasks/invalid.json", item("1", "Odd", "done", goalId=GOAL, milestoneId=REVIEW))
    milestone = stored(plain, f"{path}/milestone.json")
    refuse(plain, "goals_write", "not a valid id", action="move", item=move_item(milestone, "done"), target={"kind": "milestone"})


def test_planned_milestone_refuses_an_unreadable_task_folder(plain: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    path = f"goals/{GOAL}/milestones/{REVIEW}"
    tasks = plain / ".legion/state" / path / "tasks"
    milestone = stored(plain, f"{path}/milestone.json")
    scandir = os.scandir

    def deny_task_listing(folder: Any) -> Any:
        if folder == tasks or folder == str(tasks):
            raise PermissionError("task folder listing denied")
        return scandir(folder)

    monkeypatch.setattr(os, "scandir", deny_task_listing)
    refuse(plain, "goals_write", "could not list tasks", action="move", item=move_item(milestone, "done"), target={"kind": "milestone"})


def test_planned_milestone_finishes_with_its_own_goal_as_target(plain: Path) -> None:
    write_json(plain / ".legion/state/goals" / NEW_GOAL / "goal.json", item(NEW_GOAL, "Moves", "active"))
    milestone_path = plain / ".legion/state/goals" / NEW_GOAL / "milestones" / NEW_MILESTONE / "milestone.json"
    write_json(milestone_path, item(NEW_MILESTONE, "Empty", "planned", goalId=NEW_GOAL))
    outcome = act(plain, "goals_write", action="move", item=move_item(item(NEW_MILESTONE, "Empty", "planned"), "done"), target={"kind": "milestone", "goalId": NEW_GOAL})
    assert data(outcome)["item"]["status"] == "done"


def test_planned_milestone_refuses_a_file_where_tasks_belong(plain: Path) -> None:
    path = f"goals/{GOAL}/milestones/{DOCS}"
    write_json(plain / ".legion/state" / path / "milestone.json", {**stored(plain, f"{path}/milestone.json"), "status": "planned"})
    shutil.rmtree(plain / ".legion/state" / path / "tasks")
    (plain / ".legion/state" / path / "tasks").write_text("not a folder", encoding="utf-8")
    milestone = stored(plain, f"{path}/milestone.json")
    refuse(plain, "goals_write", "tasks is not a folder", action="move", item=move_item(milestone, "done"), target={"kind": "milestone"})


def test_planned_goal_refuses_a_file_where_milestones_belong(plain: Path) -> None:
    write_json(plain / ".legion/state/goals" / NEW_GOAL / "goal.json", item(NEW_GOAL, "Moves", "planned"))
    (plain / ".legion/state/goals" / NEW_GOAL / "milestones").write_text("not a folder", encoding="utf-8")
    refuse(plain, "goals_write", "milestones is not a folder", action="move", item=move_item(item(NEW_GOAL, "Moves", "planned"), "done"), target={"kind": "goal"})


# Safe roadmap writes: one guard, links refused, unsaved files kept, files checked again before each change.


IDEA = {"action": "add", "item": {"title": "Idea", "origin": "owner", "reason": "Later"}, "intent": "Park the idea.", "tags": {}}
NEW_TASK = {"action": "add", "item": {"title": "New"}, "target": {"kind": "task", "goalId": GOAL, "milestoneId": REVIEW, "number": "2"}}


def add_idea(repo: Path) -> dict[str, Any]:
    return mcp_write(repo, "backlog_write", **IDEA)["item"]


@pytest.mark.integration
def test_write_takes_guard_once_and_succeeds(shared_repo: Path) -> None:
    # A second guard taken inside the write would wait for the first and fail.
    assert add_idea(shared_repo)["title"] == "Idea"


HOLDER = """
import sys
import time
from pathlib import Path

from legion.services.repository import _guard

repo, ready, release = (Path(argument) for argument in sys.argv[1:])
with _guard.guard(repo):
    ready.write_text("held")
    while not release.exists():
        time.sleep(0.05)  # wait-ok: the holder polls for the test's release file
"""


@pytest.mark.integration
def test_strategy_busy_when_guard_held(shared_repo: Path, tmp_path: Path) -> None:
    ready, release = tmp_path / "ready", tmp_path / "release"
    holder = subprocess.Popen([sys.executable, "-c", HOLDER, str(shared_repo), str(ready), str(release)])
    try:
        eventually(ready.exists, "the other process to hold the guard")
        mcp_refuse(shared_repo, "backlog_write", "strategy is busy; try again", **IDEA)
        release.write_text("go")
        eventually(lambda: holder.poll() == 0, "the holder to release the guard")
        assert add_idea(shared_repo)["title"] == "Idea"
    finally:
        if holder.poll() is None:
            holder.kill()
            holder.wait()


@pytest.mark.integration
def test_write_from_linked_worktree_is_refused_before_any_io(shared_repo: Path, tmp_path: Path) -> None:
    linked = tmp_path / "linked"
    git(shared_repo, "worktree", "add", "--quiet", str(linked))
    assert (linked / ".legion/state").is_dir()

    mcp_refuse(linked, "backlog_write", "roadmap writes run only in the main checkout", **IDEA)

    assert not (linked / ".legion/temp").exists()


UNSAVED = ["edited", "staged", "untracked", "ignored"]


def make_unsaved(owner: Path, path: Path, how: str) -> None:
    if how in ("edited", "staged"):
        path.write_text(path.read_text(encoding="utf-8") + "\nowner edit\n", encoding="utf-8")
    if how == "staged":
        git(owner, "add", str(path))
    if how in ("untracked", "ignored"):
        if how == "ignored":
            with (owner / ".gitignore").open("a", encoding="utf-8") as ignore:
                ignore.write(f"{path.name}\n")
            git(owner, "add", ".gitignore")
        git(owner, "rm", "--cached", "--quiet", str(path))
        git(owner, "commit", "--quiet", "-m", "Untrack the note")


@pytest.mark.integration
@pytest.mark.parametrize("how", UNSAVED)
def test_close_refuses_unsaved_companion(repo: Path, mode: Mode, how: str) -> None:
    created = add_idea(repo)
    note = repo / f".legion/state/backlog/{created['id']}.md"
    make_unsaved(owner_of(repo, mode), note, how)
    before = snapshot(repo)

    advice = "commit or unstage" if how == "staged" else "commit or restore"
    mcp_refuse(
        repo,
        "backlog_write",
        f"{advice} backlog/{created['id']}.md first",
        action="close",
        item=stored(repo, f"backlog/{created['id']}.json"),
        why="done",
        tags=backlog_show(repo, created["id"]).tags | backlog_list(repo).tags,
    )

    assert snapshot(repo) == before


@pytest.mark.integration
def test_pickup_into_task_refuses_unsaved_source_markdown(repo: Path, mode: Mode) -> None:
    created = add_idea(repo)
    make_unsaved(owner_of(repo, mode), repo / f".legion/state/backlog/{created['id']}.md", "edited")
    before = snapshot(repo)
    target = {"kind": "task", "goalId": GOAL, "milestoneId": REVIEW, "number": "2"}

    mcp_refuse(
        repo,
        "backlog_write",
        f"commit or restore backlog/{created['id']}.md first",
        action="pick_up",
        item=stored(repo, f"backlog/{created['id']}.json"),
        target=target,
        why="chosen",
        tags=backlog_show(repo, created["id"]).tags | backlog_list(repo).tags | goals_list(repo).tags,
    )

    assert snapshot(repo) == before


def milestone_folder(repo: Path) -> Path:
    return repo / ".legion/state/goals" / GOAL / "milestones" / REVIEW


def review_move(repo: Path, status: str, **target: str) -> dict[str, Any]:
    current = stored(repo, f"goals/{GOAL}/milestones/{REVIEW}/milestone.json")
    return {"action": "move", "item": move_item(current, status), "why": "gone", "target": {"kind": "milestone", **target}, "tags": goals_show(repo, GOAL).tags}


@pytest.mark.integration
def test_drop_refuses_untracked_child_in_folder(repo: Path) -> None:
    initialize_activity(repo)
    (milestone_folder(repo) / "notes.md").write_text("owner notes\n", encoding="utf-8")
    before = snapshot(repo)

    mcp_refuse(repo, "goals_write", f"commit or restore goals/{GOAL}/milestones/{REVIEW}/notes.md first", **review_move(repo, "dropped"))

    assert snapshot(repo) == before


@pytest.mark.integration
def test_move_refuses_unsaved_file_in_source(repo: Path) -> None:
    initialize_activity(repo)
    (milestone_folder(repo) / "notes.md").write_text("owner notes\n", encoding="utf-8")
    before = snapshot(repo)

    mcp_refuse(repo, "goals_write", f"commit or restore goals/{GOAL}/milestones/{REVIEW}/notes.md first", **review_move(repo, "planned", goalId=SIDE))

    assert snapshot(repo) == before


def test_created_path_that_appeared_is_refused(plain: Path) -> None:
    outcome = plan(plain, "backlog_write", **IDEA)
    companion = next(iter(outcome.change.companions))
    companion.write_text("owner text\n", encoding="utf-8")

    with pytest.raises(StrategyError, match=re.escape(f"backlog/{companion.name} already exists; read it first")):
        take_snapshot(plain / ".legion/state", outcome.change)
    assert companion.read_text(encoding="utf-8") == "owner text\n"


def test_new_task_file_that_appeared_is_refused(plain: Path) -> None:
    state = plain / ".legion/state"
    outcome = plan(plain, "goals_write", **NEW_TASK)
    task = state / "goals" / GOAL / "milestones" / REVIEW / "tasks/2.json"
    task.write_text("owner text\n", encoding="utf-8")

    with pytest.raises(StrategyError, match=r"tasks/2\.json already exists; read it first"):
        take_snapshot(state, outcome.change)
    assert task.read_text(encoding="utf-8") == "owner text\n"


def test_new_task_file_that_appears_after_the_snapshot_is_kept(plain: Path) -> None:
    state = plain / ".legion/state"
    outcome = plan(plain, "goals_write", **NEW_TASK)
    snapshot = take_snapshot(state, outcome.change)
    task = state / "goals" / GOAL / "milestones" / REVIEW / "tasks/2.json"
    task.write_text("owner text\n", encoding="utf-8")

    with pytest.raises(StrategyError, match=r"changed while Legion was writing: goals/.*tasks/2\.json; nothing was committed"):
        apply_change(outcome.change, snapshot)
    assert task.read_text(encoding="utf-8") == "owner text\n"


def inject_once(monkeypatch: pytest.MonkeyPatch, action: Any) -> None:
    # Runs `action` right after the first file replace, as an editor saving at that moment would.
    real = Path.replace
    done: list[bool] = []

    def replace(self: Path, target: Any) -> Path:
        result = real(self, target)
        if not done and Path(target).name not in ("head.json", "activity.json"):
            done.append(True)
            action()
        return result

    monkeypatch.setattr(Path, "replace", replace)


@pytest.mark.integration
def test_change_between_scan_and_write_stops_with_pending(shared_repo: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    order = shared_repo / ".legion/state/goals" / GOAL / "milestones/order.json"
    head = git(shared_repo, "rev-parse", "HEAD")
    inject_once(monkeypatch, lambda: order.write_text('["owner"]\n', encoding="utf-8"))

    mcp_refuse(shared_repo, "goals_write", f"changed while Legion was writing: goals/{GOAL}/milestones/order.json; nothing was committed", **review_move(shared_repo, "dropped"))

    assert order.read_text(encoding="utf-8") == '["owner"]\n'
    assert git(shared_repo, "rev-parse", "HEAD") == head
    mcp_refuse(shared_repo, "backlog_write", "an earlier write was interrupted:", **IDEA)


@pytest.mark.integration
def test_new_child_before_folder_removal_stops(shared_repo: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    late = milestone_folder(shared_repo) / "late.md"
    head = git(shared_repo, "rev-parse", "HEAD")
    inject_once(monkeypatch, lambda: late.write_text("owner text\n", encoding="utf-8"))

    mcp_refuse(shared_repo, "goals_write", f"changed while Legion was writing: goals/{GOAL}/milestones/{REVIEW}/late.md; nothing was committed", **review_move(shared_repo, "dropped"))

    assert late.read_text(encoding="utf-8") == "owner text\n"
    assert git(shared_repo, "rev-parse", "HEAD") == head


@pytest.mark.integration
def test_file_created_during_folder_removal_survives_and_the_refusal_names_what_was_removed(shared_repo: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    folder = milestone_folder(shared_repo)
    late = folder / "late.md"
    head = git(shared_repo, "rev-parse", "HEAD")
    real = Path.unlink
    removed: list[Path] = []

    def unlink(self: Path, missing_ok: bool = False) -> None:
        real(self, missing_ok=missing_ok)
        if self.is_relative_to(folder) and not removed:
            removed.append(self)
            late.write_text("owner text\n", encoding="utf-8")

    monkeypatch.setattr(Path, "unlink", unlink)

    failed, message = call(shared_repo, "goals_write", review_move(shared_repo, "dropped"))
    assert failed
    gone = removed[0].relative_to(shared_repo / ".legion/state").as_posix()
    assert f"changed while Legion was writing: goals/{GOAL}/milestones/{REVIEW}/late.md; nothing was committed; already written: " in message
    assert gone in message
    assert late.read_text(encoding="utf-8") == "owner text\n"
    assert not removed[0].exists()
    assert git(shared_repo, "rev-parse", "HEAD") == head
    mcp_refuse(shared_repo, "backlog_write", "an earlier write was interrupted:", **IDEA)


@pytest.mark.integration
def test_file_saved_into_a_moved_folder_stays_on_disk_uncommitted_and_is_logged_as_an_outside_edit(shared_repo: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    initialize_activity(shared_repo)
    folder = milestone_folder(shared_repo)
    real = Path.rename

    def rename(self: Path, target: Any) -> Path:
        if self == folder:
            (folder / "note.md").write_text("owner note\n", encoding="utf-8")
        return real(self, target)

    with monkeypatch.context() as patch:
        patch.setattr(Path, "rename", rename)
        mcp_write(shared_repo, "goals_write", **review_move(shared_repo, "planned", goalId=SIDE))

    state = shared_repo / ".legion/state"
    [note] = state.glob("goals/**/note.md")
    assert note.read_text(encoding="utf-8") == "owner note\n"
    assert note.relative_to(state).as_posix() not in git(state, "show", "--name-only", "--format=", "HEAD")
    assert note.relative_to(state).as_posix() in git(state, "status", "--porcelain", "--untracked-files=all")
    goals_list(shared_repo)
    last = json.loads((shared_repo / ".legion/temp/activity.json").read_text(encoding="utf-8"))["entries"][-1]
    assert (last["what"], note.relative_to(state).as_posix() in last["files"]) == ("changed outside Legion", True)


@pytest.mark.integration
def test_nested_link_in_removed_tree_is_refused(shared_repo: Path, tmp_path: Path) -> None:
    initialize_activity(shared_repo)
    outside = tmp_path / "outside"
    outside.mkdir()
    (outside / "keep.md").write_text("outside\n", encoding="utf-8")
    make_link(milestone_folder(shared_repo) / "linked", outside)

    mcp_refuse(shared_repo, "goals_write", "links are not followed", **review_move(shared_repo, "dropped"))

    assert (outside / "keep.md").read_text(encoding="utf-8") == "outside\n"


@pytest.mark.integration
def test_unreadable_subtree_is_refused(shared_repo: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    real = os.walk

    def walk(top: Any, topdown: bool = True, onerror: Any = None, followlinks: bool = False) -> Any:
        if Path(top).name == REVIEW and onerror is not None:
            onerror(OSError(13, "access denied", str(Path(top) / "tasks")))
        return real(top, topdown, onerror, followlinks)

    monkeypatch.setattr(os, "walk", walk)
    before = snapshot(shared_repo)

    mcp_refuse(shared_repo, "goals_write", f"could not read goals/{GOAL}/milestones/{REVIEW}/tasks", **review_move(shared_repo, "dropped"))

    assert snapshot(shared_repo) == before


@pytest.mark.integration
def test_move_stops_without_rewriting_files_already_changed(shared_repo: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    destination = shared_repo / ".legion/state/goals" / SIDE / "milestones" / REVIEW

    def edit_both() -> None:
        (destination / "tasks/1.json").write_text('{"owner": "edit"}\n', encoding="utf-8")
        (destination / "milestone.json").write_text('{"owner": "edit"}\n', encoding="utf-8")

    inject_once(monkeypatch, edit_both)

    moved = f"goals/{SIDE}/milestones/{REVIEW}"
    message = f"changed while Legion was writing: {moved}/milestone.json; nothing was committed; already written: {moved}, {moved}/tasks/1.json, goals/{GOAL}/milestones/order.json"
    recovery = "the move from {0} to {1} stopped half way. Keep your edits, reconcile the move against the state Git history, then retry"
    message += "; " + recovery.format(f"goals/{GOAL}/milestones/{REVIEW}", moved)
    mcp_refuse(shared_repo, "goals_write", message, **review_move(shared_repo, "planned", goalId=SIDE))

    assert (destination / "tasks/1.json").read_text(encoding="utf-8") == '{"owner": "edit"}\n'


@pytest.mark.integration
def test_close_refuses_an_edit_hidden_by_assume_unchanged(shared_repo: Path) -> None:
    created = add_idea(shared_repo)
    note = shared_repo / f".legion/state/backlog/{created['id']}.md"
    git(shared_repo, "update-index", "--assume-unchanged", str(note))
    note.write_text("owner edit\n", encoding="utf-8")

    mcp_refuse(
        shared_repo,
        "backlog_write",
        f"commit or restore backlog/{created['id']}.md first",
        action="close",
        item=stored(shared_repo, f"backlog/{created['id']}.json"),
        why="done",
        tags=backlog_show(shared_repo, created["id"]).tags | backlog_list(shared_repo).tags,
    )

    assert note.read_text(encoding="utf-8") == "owner edit\n"


@pytest.mark.integration
def test_drop_refuses_a_tracked_file_deleted_on_disk(shared_repo: Path) -> None:
    initialize_activity(shared_repo)
    (milestone_folder(shared_repo) / "tasks/1.json").unlink()

    mcp_refuse(shared_repo, "goals_write", f"commit or restore goals/{GOAL}/milestones/{REVIEW}/tasks/1.json first", **review_move(shared_repo, "dropped"))


@pytest.mark.integration
def test_drop_names_the_dirty_file_among_same_named_neighbours(shared_repo: Path) -> None:
    nested = milestone_folder(shared_repo) / "z" / "notes.md"
    nested.parent.mkdir()
    for path in (milestone_folder(shared_repo) / "notes.md", nested):
        path.write_text("saved\n", encoding="utf-8")
    git(shared_repo, "add", "-A")
    git(shared_repo, "commit", "--quiet", "-m", "Add notes")
    initialize_activity(shared_repo)
    nested.write_text("owner edit\n", encoding="utf-8")

    mcp_refuse(shared_repo, "goals_write", f"commit or restore goals/{GOAL}/milestones/{REVIEW}/z/notes.md first", **review_move(shared_repo, "dropped"))


@pytest.mark.integration
def test_drop_of_a_large_saved_folder_succeeds(shared_repo: Path) -> None:
    folder = milestone_folder(shared_repo) / "notes"
    folder.mkdir()
    for number in range(400):
        (folder / f"n{number:03d}.md").write_text("saved\n", encoding="utf-8")
    git(shared_repo, "add", "-A")
    git(shared_repo, "commit", "--quiet", "-m", "Add notes")

    assert mcp_write(shared_repo, "goals_write", **review_move(shared_repo, "dropped"))["outcome"] == "dropped"
    assert not milestone_folder(shared_repo).exists()


@pytest.mark.integration
def test_move_stopped_by_an_io_error_tells_how_to_recover(shared_repo: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    real = Path.replace
    calls: list[int] = []

    def replace(self: Path, target: Any) -> Path:
        if Path(target).name not in ("head.json", "activity.json"):
            calls.append(1)
            if len(calls) == 2:
                raise OSError("disk full")
        return real(self, target)

    monkeypatch.setattr(Path, "replace", replace)
    moved = f"goals/{SIDE}/milestones/{REVIEW}"

    message = f"disk full; already written: {moved}, {moved}/tasks/1.json; the move from goals/{GOAL}/milestones/{REVIEW} to {moved} stopped half way. Keep your edits, reconcile"
    mcp_refuse(shared_repo, "goals_write", message, **review_move(shared_repo, "planned", goalId=SIDE))


@pytest.mark.integration
def test_close_refuses_a_staged_edit_that_the_working_copy_no_longer_shows(shared_repo: Path) -> None:
    created = add_idea(shared_repo)
    note = shared_repo / f".legion/state/backlog/{created['id']}.md"
    saved = note.read_bytes()
    note.write_text("staged edit\n", encoding="utf-8")
    git(shared_repo, "add", str(note))
    note.write_bytes(saved)

    mcp_refuse(
        shared_repo,
        "backlog_write",
        f"commit or unstage backlog/{created['id']}.md first",
        action="close",
        item=stored(shared_repo, f"backlog/{created['id']}.json"),
        why="done",
        tags=backlog_show(shared_repo, created["id"]).tags | backlog_list(shared_repo).tags,
    )

    assert "staged edit" in git(shared_repo, "diff", "--cached")


def test_a_name_with_a_line_break_is_refused(tmp_path: Path) -> None:
    change = _write.Change(removes=[tmp_path / "folder"])
    files = Files(created=set(), rewritten=set(), removed={Path("folder/odd\nname.md")})

    with pytest.raises(StrategyError, match="contains a line break; rename it first"):
        check_saved(tmp_path, change, files)


# Exercise tag checks through the guarded public write, including the first creation of an order file.
BACKLOG_ORDER = "backlog/order.json"
BACKLOG_ITEM = f"backlog/{ITEM_TWO}.json"
BACKLOG_NOTE = f"backlog/{ITEM_TWO}.md"
MILESTONES = f"goals/{GOAL}/milestones"
MILESTONE_ORDER = f"{MILESTONES}/order.json"
REVIEW_ORDER = f"{MILESTONES}/{REVIEW}/tasks/order.json"
TASKS = f"{MILESTONES}/{DOCS}/tasks"
GOAL_FILE = f"goals/{NEW_GOAL}/goal.json"
GOAL_NOTE = f"goals/{NEW_GOAL}/goal.md"
GOAL_TARGET = {"kind": "goal"}
REVIEW_TARGET = {"kind": "milestone"}
ORDER_TARGET = {"kind": "milestone", "goalId": GOAL}
TASK_TARGET = {"kind": "task", "goalId": GOAL, "milestoneId": REVIEW, "number": "2"}


@pytest.fixture
def tagged_repo(plain: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    # Git is the external boundary. The guard, file table, scan and on-disk writes stay real.
    (plain / ".git").mkdir()

    def git_boundary(command: str, arguments: list[str], **_options: object) -> RunResult:
        assert Path(command).stem == "git"
        operation = arguments[3 if arguments[0] == "--literal-pathspecs" else 2]
        assert operation in ("rev-parse", "ls-files", "log", "status", "add", "commit")
        output = str(plain) if "--show-toplevel" in arguments else "fixture-commit" if operation == "rev-parse" else ""
        return RunResult(exit_code=0, output=output, error="", timed_out=False)

    monkeypatch.setattr(_repository, "run_command", git_boundary)
    monkeypatch.setattr(_write, "run_command", git_boundary)
    return plain


@pytest.fixture
def closing_repo(shared_repo: Path) -> Path:
    state = shared_repo / ".legion/state"
    write_json(state / GOAL_FILE, item(NEW_GOAL, "Finished work", "done"))
    (state / GOAL_NOTE).write_text("Goal details\n", encoding="utf-8")
    write_json(state / "goals/order.json", [GOAL, NEW_GOAL])
    write_json(state / f"{MILESTONES}/{POLISH}/milestone.json", item(POLISH, "Polish", "done", goalId=GOAL))
    write_json(state / MILESTONE_ORDER, [DOCS, REVIEW, POLISH])
    (state / BACKLOG_NOTE).write_text("Backlog details\n", encoding="utf-8")
    git(shared_repo, "add", "-A")
    git(shared_repo, "commit", "--quiet", "-m", "Fixture for closing items")
    return shared_repo


@pytest.mark.integration
@pytest.mark.parametrize(
    ("group", "action", "source", "fields", "target", "needed"),
    [
        pytest.param("goals", "add", None, {"title": "New"}, GOAL_TARGET, (), id="add-goal"),
        pytest.param("goals", "add", None, {"title": "New"}, ORDER_TARGET, (), id="add-milestone"),
        pytest.param("backlog", "add", None, IDEA["item"], {}, (), id="add-backlog"),
        pytest.param("goals", "add", None, {"title": "New"}, TASK_TARGET, (REVIEW_ORDER,), id="add-task"),
        pytest.param("goals", "set", f"goals/{GOAL}/goal.json", {"title": "Edited"}, GOAL_TARGET, (f"goals/{GOAL}/goal.json",), id="set"),
        pytest.param("backlog", "move", BACKLOG_ITEM, {"status": "open"}, {}, (BACKLOG_ITEM,), id="move-status"),
        pytest.param("goals", "reorder", None, {}, {**ORDER_TARGET, "order": [REVIEW, DOCS]}, (MILESTONE_ORDER,), id="reorder"),
        pytest.param("goals", "move", GOAL_FILE, {"status": "dropped"}, GOAL_TARGET, (GOAL_FILE, GOAL_NOTE, "goals/order.json"), id="drop-goal"),
        pytest.param("goals", "close", GOAL_FILE, {}, {**GOAL_TARGET, "historyFile": "goals-2026.md"}, (GOAL_FILE, GOAL_NOTE, "goals/order.json"), id="close-goal"),
        pytest.param(
            "goals",
            "move",
            f"{MILESTONES}/{REVIEW}/milestone.json",
            {"status": "dropped"},
            REVIEW_TARGET,
            (f"{MILESTONES}/{REVIEW}/milestone.json", REVIEW_ORDER, f"{MILESTONES}/{REVIEW}/tasks/1.json", MILESTONE_ORDER),
            id="drop-milestone",
        ),
        pytest.param(
            "goals",
            "close",
            f"{MILESTONES}/{POLISH}/milestone.json",
            {},
            {**REVIEW_TARGET, "historyFile": "goals-2026.md"},
            (f"{MILESTONES}/{POLISH}/milestone.json", MILESTONE_ORDER),
            id="close-milestone",
        ),
        pytest.param("goals", "close", f"{TASKS}/1.json", {}, {"kind": "task"}, (f"{TASKS}/1.json", f"{TASKS}/order.json"), id="close-task"),
        pytest.param("backlog", "close", BACKLOG_ITEM, {}, {}, (BACKLOG_ITEM, BACKLOG_NOTE, BACKLOG_ORDER), id="close-backlog"),
        pytest.param(
            "goals",
            "move",
            f"{MILESTONES}/{REVIEW}/milestone.json",
            {"status": "planned"},
            {**REVIEW_TARGET, "goalId": SIDE},
            (f"{MILESTONES}/{REVIEW}/milestone.json", REVIEW_ORDER, f"{MILESTONES}/{REVIEW}/tasks/1.json", MILESTONE_ORDER),
            id="move-milestone",
        ),
        pytest.param("backlog", "pick_up", BACKLOG_ITEM, {}, GOAL_TARGET, (BACKLOG_ITEM, BACKLOG_NOTE, BACKLOG_ORDER), id="pick-up-goal"),
        pytest.param("backlog", "pick_up", BACKLOG_ITEM, {}, TASK_TARGET, (BACKLOG_ITEM, BACKLOG_NOTE, BACKLOG_ORDER, REVIEW_ORDER), id="pick-up-task"),
    ],
)
def test_tags_needed_per_write(
    closing_repo: Path,
    group: Literal["goals", "backlog"],
    action: Any,
    source: str | None,
    fields: dict[str, Any],
    target: dict[str, Any],
    needed: tuple[str, ...],
) -> None:
    repo = closing_repo
    payload = {**stored(repo, source), **fields} if source else fields
    if action == "move" and group == "goals":
        payload = {name: value for name, value in payload.items() if name in {"id", "revision", "status", "goalId", "milestoneId"}}
    if action == "move" and source == GOAL_FILE:
        # The same fixture serves close and drop. Only a goal that is still open can drop.
        write_json(repo / ".legion/state" / GOAL_FILE, {**stored(repo, GOAL_FILE), "status": "planned"})
        git(repo, "commit", "--quiet", "-am", "Keep the goal open for dropping")
    read_tags = goals_show(repo, GOAL).tags | goals_show(repo, NEW_GOAL).tags | goals_list(repo).tags | backlog_list(repo).tags | backlog_show(repo, ITEM_TWO).tags
    tags = {path: read_tags[path] for path in needed}
    why = "Owner chose it" if action in ("close", "pick_up") or fields.get("status") == "dropped" else None
    intent = "Owner wants this." if action == "add" and target.get("kind") != "task" else None

    def run(tags: dict[str, str]) -> dict[str, object]:
        return write_strategy(repo, group, action, None if action == "reorder" else payload, why, Target.model_validate(target), intent=intent, tags=tags, home=repo.parent)

    for path in needed:
        with pytest.raises(StrategyError, match=re.escape(path)):
            run({name: tag for name, tag in tags.items() if name != path})
    assert run(tags)["tags"]


def reorder_backlog(repo: Path, order: list[str], tags: dict[str, str]) -> dict[str, Any]:
    return write_strategy(repo, "backlog", "reorder", target=Target(order=order), tags=tags, home=repo.parent)


def set_reason(repo: Path, entry: dict[str, Any], reason: str, tags: dict[str, str]) -> dict[str, Any]:
    return write_strategy(repo, "backlog", "set", {**entry, "reason": reason}, tags=tags, home=repo.parent)


def test_empty_vs_none_order_tags(tagged_repo: Path) -> None:
    repo = tagged_repo
    order_file = repo / ".legion/state" / BACKLOG_ORDER
    order_file.unlink()
    with pytest.raises(StrategyError, match=r"^read backlog/order\.json first$"):
        reorder_backlog(repo, [ITEM_ONE], {})
    assert not order_file.exists()
    assert reorder_backlog(repo, [ITEM_ONE], {BACKLOG_ORDER: "none"})["order"] == [ITEM_ONE]


def other_launch(repo: Path, monkeypatch: pytest.MonkeyPatch, kind: str) -> None:
    # Replace the fixture's Guardian with a caller whose receipt must not authorize a write.
    if kind == "none":
        monkeypatch.delenv("LEGION_LAUNCH_ID")
    elif kind == "blank":
        monkeypatch.setenv("LEGION_LAUNCH_ID", "")
    elif kind == "generic":  # A launch receipt without a Guardian or repository.
        monkeypatch.setenv("LEGION_LAUNCH_ID", register_launch(repo.parent, guardian=""))
    elif kind == "other-repository":
        authorize(repo.parent / "elsewhere", monkeypatch, "c")
    elif kind == "lease-without-receipt":  # A matching lease grants nothing.
        write_lease(repo, launchId="e" * 32)
        monkeypatch.setenv("LEGION_LAUNCH_ID", "e" * 32)
    else:  # The receipt's own file is gone.
        launch_path(repo.parent, "a" * 32).unlink()


@pytest.mark.integration
@pytest.mark.parametrize("tool", ["goals_write", "backlog_write"])
def test_write_without_a_guardian_launch_is_refused_through_mcp(shared_repo: Path, monkeypatch: pytest.MonkeyPatch, tool: str) -> None:
    arguments = IDEA if tool == "backlog_write" else {"action": "add", "item": {"title": "Follow up"}, "target": {"kind": "goal"}, "intent": "Follow up on this", "tags": {}}
    other_launch(shared_repo, monkeypatch, "none")
    before = snapshot(shared_repo), git(shared_repo, "rev-parse", "HEAD")
    mcp_refuse(shared_repo, tool, f"open this repository through Legion: no Guardian launch for {shared_repo}", **arguments)
    assert (snapshot(shared_repo), git(shared_repo, "rev-parse", "HEAD")) == before


@pytest.mark.parametrize("kind", ["none", "blank", "generic", "other-repository", "missing-receipt", "lease-without-receipt"])
def test_write_and_repair_without_a_guardian_launch_change_nothing(shared_repo: Path, monkeypatch: pytest.MonkeyPatch, kind: str) -> None:
    other_launch(shared_repo, monkeypatch, kind)
    before = snapshot(shared_repo), git(shared_repo, "rev-parse", "HEAD"), git(shared_repo, "status", "--porcelain")
    with pytest.raises(StrategyError, match="no Guardian launch for"):
        write_strategy(shared_repo, "backlog", "add", IDEA["item"], intent=IDEA["intent"], tags={}, home=shared_repo.parent)
    with pytest.raises(StrategyError, match="no Guardian launch for"):
        repair(shared_repo, shared_repo.parent)
    assert (snapshot(shared_repo), git(shared_repo, "rev-parse", "HEAD"), git(shared_repo, "status", "--porcelain")) == before
    assert not (shared_repo / ".legion/temp/activity.json").exists()


def test_another_guardian_writes_with_current_tags_whoever_holds_the_lease(shared_repo: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    write_lease(shared_repo, launchId="d" * 32)
    seen = backlog_list(shared_repo).tags
    entry = stored(shared_repo, BACKLOG_ITEM)
    authorize(shared_repo, monkeypatch, "b")
    set_reason(shared_repo, entry, "first edit", seen)
    authorize(shared_repo, monkeypatch, "a")
    with pytest.raises(StrategyError, match="changed since you read it"):
        set_reason(shared_repo, entry, "second edit", seen)  # A receipt does not excuse stale tags.
    assert set_reason(shared_repo, stored(shared_repo, BACKLOG_ITEM), "second edit", backlog_list(shared_repo).tags)["item"]["reason"] == "second edit"


def test_direct_writes_use_the_launched_home_and_an_explicit_home_wins(shared_repo: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("LEGION_HOME", str(tmp_path))  # The receipt lives here.
    monkeypatch.setattr(Path, "home", lambda: tmp_path / "elsewhere")
    assert write_strategy(shared_repo, "backlog", "add", IDEA["item"], intent=IDEA["intent"], tags={})["item"]
    with pytest.raises(StrategyError, match="no Guardian launch for"):
        write_strategy(shared_repo, "backlog", "add", IDEA["item"], intent=IDEA["intent"], tags={}, home=tmp_path / "other")


def test_write_through_an_alias_of_the_repository_uses_the_receipt(shared_repo: Path, tmp_path: Path) -> None:
    alias = tmp_path / "alias"
    make_link(alias, shared_repo)
    result = write_strategy(alias, "backlog", "add", IDEA["item"], intent=IDEA["intent"], tags={}, home=tmp_path)
    assert cast(dict[str, Any], result["item"])["title"] == "Idea"


def test_write_without_tags_is_a_type_error(shared_repo: Path) -> None:
    with pytest.raises(TypeError, match="tags"):
        cast(Any, write_strategy)(shared_repo, "backlog", "add", IDEA["item"], intent=IDEA["intent"], home=shared_repo.parent)


def test_set_without_item_tag_is_refused(shared_repo: Path) -> None:
    repo = shared_repo
    before = snapshot(repo)
    with pytest.raises(StrategyError, match=rf"^read {re.escape(BACKLOG_ITEM)} first$"):
        set_reason(repo, stored(repo, BACKLOG_ITEM), "changed", {})
    assert snapshot(repo) == before


def test_add_goal_with_empty_tags_succeeds(shared_repo: Path) -> None:
    result = write_strategy(shared_repo, "goals", "add", {"title": "New"}, target=Target.model_validate(GOAL_TARGET), intent="Owner wants this.", tags={}, home=shared_repo.parent)
    assert result["tags"]


def test_first_task_add_needs_explicit_none_for_order_file(shared_repo: Path) -> None:
    repo = shared_repo
    order_file = repo / ".legion/state" / REVIEW_ORDER
    order_file.unlink()
    git(repo, "commit", "--quiet", "-am", "Review has no tasks yet")
    task = Target.model_validate(TASK_TARGET)
    with pytest.raises(StrategyError, match=rf"^read {re.escape(REVIEW_ORDER)} first$"):
        write_strategy(repo, "goals", "add", {"title": "New"}, target=task, tags={}, home=repo.parent)
    assert not order_file.exists()
    first_order_tag = goals_list(repo).tags[REVIEW_ORDER]
    assert first_order_tag == "none"
    assert write_strategy(repo, "goals", "add", {"title": "New"}, target=task, tags={REVIEW_ORDER: first_order_tag}, home=repo.parent)["tags"]


def test_stale_tag_is_refused_with_paths_and_log_tag(tagged_repo: Path) -> None:
    repo = tagged_repo
    old = backlog_list(repo).tags[BACKLOG_ORDER]
    reorder_backlog(repo, [ITEM_ONE], {BACKLOG_ORDER: old})
    with pytest.raises(StrategyError) as failure:
        reorder_backlog(repo, [ITEM_TWO], {BACKLOG_ORDER: old})
    assert str(failure.value) == f"changed since you read it:\n{BACKLOG_ORDER} (you saw {old})\nread the log from {old}"
    assert stored(repo, BACKLOG_ORDER) == [ITEM_ONE]


def test_missing_tag_asks_to_read_first(tagged_repo: Path) -> None:
    with pytest.raises(StrategyError, match=r"^read backlog/.+\.json first$"):
        set_reason(tagged_repo, stored(tagged_repo, BACKLOG_ITEM), "changed", {})


def test_none_for_existing_file_is_refused(tagged_repo: Path) -> None:
    with pytest.raises(StrategyError, match=rf"{BACKLOG_ITEM} \(you saw none\)"):
        set_reason(tagged_repo, stored(tagged_repo, BACKLOG_ITEM), "changed", {BACKLOG_ITEM: "none"})


def test_seen_order_that_disappeared_is_refused(tagged_repo: Path) -> None:
    repo = tagged_repo
    seen = backlog_list(repo).tags
    order_file = repo / ".legion/state" / BACKLOG_ORDER
    order_file.unlink()
    with pytest.raises(StrategyError, match=rf"{BACKLOG_ORDER} \(you saw {seen[BACKLOG_ORDER]}\)"):
        reorder_backlog(repo, [ITEM_ONE], seen)
    assert not order_file.exists()


@pytest.mark.integration
def test_unnamed_file_under_removed_folder_is_refused(closing_repo: Path) -> None:
    repo = closing_repo
    tags = goals_show(repo, NEW_GOAL).tags | goals_list(repo).tags
    note = f"goals/{NEW_GOAL}/late.md"
    (repo / ".legion/state" / note).write_text("Someone added a file\n", encoding="utf-8")
    git(repo, "add", "-A")
    git(repo, "commit", "--quiet", "-m", "Add a file inside the goal")
    before = commits(repo)
    with pytest.raises(StrategyError) as failure:
        write_strategy(repo, "goals", "close", stored(repo, GOAL_FILE), "Done", Target(kind="goal", history_file="goals-2026.md"), tags=tags, home=repo.parent)
    assert str(failure.value).splitlines() == ["changed since you read it:", f"{note} (you saw no tag)", "read fresh"]
    assert (repo / ".legion/state" / note).is_file()
    assert commits(repo) == before


def test_unrelated_extra_tags_are_ignored(tagged_repo: Path) -> None:
    repo = tagged_repo
    tags = backlog_list(repo).tags
    reorder_backlog(repo, [ITEM_ONE], tags)
    assert set_reason(repo, stored(repo, BACKLOG_ITEM), "changed", tags)["item"]["reason"] == "changed"


@pytest.mark.integration
def test_close_with_merged_list_and_show_tags_succeeds(closing_repo: Path) -> None:
    repo = closing_repo
    shown = backlog_show(repo, ITEM_TWO)
    result = write_strategy(repo, "backlog", "close", stored(repo, BACKLOG_ITEM), "Done", tags=backlog_list(repo).tags | shown.tags, home=repo.parent)
    assert result["outcome"] == "removed"
    assert not (repo / ".legion/state" / BACKLOG_NOTE).exists()
    assert stored(repo, BACKLOG_ORDER) == []


@pytest.mark.integration
def test_refusal_lists_all_conflicts_and_uses_the_oldest_seen_tag(closing_repo: Path) -> None:
    repo = closing_repo
    old_order = backlog_list(repo).tags[BACKLOG_ORDER]
    note = repo / ".legion/state" / BACKLOG_NOTE
    note.write_text("Updated details\n", encoding="utf-8")
    tags = backlog_show(repo, ITEM_TWO).tags | {BACKLOG_ORDER: old_order, BACKLOG_ITEM: "none"}
    assert tags[BACKLOG_NOTE] > old_order
    reorder_backlog(repo, [ITEM_TWO, ITEM_ONE], backlog_list(repo).tags)
    note.write_text("More details\n", encoding="utf-8")
    git(repo, "commit", "--quiet", "-am", "Save new details")
    with pytest.raises(StrategyError) as failure:
        write_strategy(repo, "backlog", "close", stored(repo, BACKLOG_ITEM), "Done", tags=tags, home=repo.parent)
    assert str(failure.value).splitlines() == [
        "changed since you read it:",
        f"{BACKLOG_ITEM} (you saw none)",
        f"{BACKLOG_NOTE} (you saw {tags[BACKLOG_NOTE]})",
        f"{BACKLOG_ORDER} (you saw {old_order})",
        f"read the log from {old_order}",
    ]


def test_two_writes_from_one_read_second_is_refused_with_tag(tagged_repo: Path) -> None:
    repo = tagged_repo
    seen = backlog_list(repo).tags
    entry = stored(repo, BACKLOG_ITEM)
    set_reason(repo, entry, "first edit", seen)
    with pytest.raises(StrategyError) as failure:
        set_reason(repo, entry, "second edit", seen)
    old = seen[BACKLOG_ITEM]
    assert str(failure.value) == f"changed since you read it:\n{BACKLOG_ITEM} (you saw {old})\nread the log from {old}"


@pytest.mark.parametrize("extra", [{}, {BACKLOG_ITEM: "none"}])
def test_revision_only_mismatch_keeps_generic_stale(tagged_repo: Path, extra: dict[str, str]) -> None:
    repo = tagged_repo
    entry = stored(repo, BACKLOG_ITEM)
    set_reason(repo, entry, "new", backlog_list(repo).tags)
    tags = backlog_list(repo).tags | extra
    with pytest.raises(StrategyError, match=r"^changed since you read it; read it again$"):
        set_reason(repo, entry, "changed", tags)


def test_refusal_without_real_tag_says_read_fresh(tagged_repo: Path) -> None:
    with pytest.raises(StrategyError) as failure:
        reorder_backlog(tagged_repo, [ITEM_ONE], {BACKLOG_ORDER: "none"})
    assert str(failure.value).endswith("\nread fresh")


def test_worked_example_reorder_refused_then_adjusted_retry_accepted(tagged_repo: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    repo = tagged_repo
    target = {**ORDER_TARGET, "order": [REVIEW, DOCS]}
    authorize(repo, monkeypatch, "a")
    tag = goals_show(repo, GOAL).tags[MILESTONE_ORDER]
    authorize(repo, monkeypatch, "b")
    write_strategy(repo, "goals", "reorder", target=Target.model_validate(target), tags={MILESTONE_ORDER: tag}, home=repo.parent)
    authorize(repo, monkeypatch, "a")
    adjusted = Target.model_validate({**target, "order": [POLISH, REVIEW, DOCS]})
    with pytest.raises(StrategyError, match=f"read the log from {tag}$"):
        write_strategy(repo, "goals", "reorder", target=adjusted, tags={MILESTONE_ORDER: tag}, home=repo.parent)
    entries = read_activity(repo, tag).entries
    assert entries[0].tag == tag
    assert entries[-1].by == "guardian-b"
    assert entries[-1].what == 'goals: reorder "Build docs"'
    assert entries[-1].files == [MILESTONE_ORDER]
    fresh = goals_show(repo, GOAL).tags
    assert write_strategy(repo, "goals", "reorder", target=adjusted, tags=fresh, home=repo.parent)["order"] == [POLISH, REVIEW, DOCS]


def test_backlog_add_by_other_does_not_refuse(tagged_repo: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    repo = tagged_repo
    authorize(repo, monkeypatch, "a")
    tags = goals_show(repo, GOAL).tags
    authorize(repo, monkeypatch, "b")
    write_strategy(repo, "backlog", "add", IDEA["item"], intent=IDEA["intent"], tags={}, home=repo.parent)
    authorize(repo, monkeypatch, "a")
    target = Target.model_validate({**ORDER_TARGET, "order": [REVIEW, DOCS]})
    assert write_strategy(repo, "goals", "reorder", target=target, tags=tags, home=repo.parent)["order"] == [REVIEW, DOCS]


@pytest.mark.integration
def test_matching_tags_keep_the_unsaved_edit_check(closing_repo: Path) -> None:
    repo = closing_repo
    note = repo / ".legion/state" / BACKLOG_NOTE
    assert backlog_list(repo).tags
    note.write_text("Unsaved owner edit\n", encoding="utf-8")
    entry = stored(repo, BACKLOG_ITEM)
    tags = backlog_list(repo).tags | backlog_show(repo, ITEM_TWO).tags
    with pytest.raises(StrategyError, match=f"commit or restore {BACKLOG_NOTE} first"):
        write_strategy(repo, "backlog", "close", entry, "Done", tags=tags, home=repo.parent)
    assert note.read_text(encoding="utf-8") == "Unsaved owner edit\n"


def test_returned_tags_allow_follow_up_write(tagged_repo: Path) -> None:
    repo = tagged_repo
    seen = backlog_list(repo).tags
    first = set_reason(repo, stored(repo, BACKLOG_ITEM), "first edit", seen)
    second = set_reason(repo, first["item"], "second edit", first["tags"])
    assert second["item"]["reason"] == "second edit"
    assert second["tags"][BACKLOG_ITEM] != first["tags"][BACKLOG_ITEM]
