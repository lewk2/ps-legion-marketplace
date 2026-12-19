import json
from pathlib import Path

import pytest
from cli_runner import run
from strategy_fixtures import (
    CLOSED_GOAL,
    DOCS,
    GOAL,
    ITEM_ONE,
    ITEM_THREE,
    ITEM_TWO,
    OTHER,
    POLISH,
    REVIEW,
    SIDE,
    history,
    item,
    seed,
    write_json,
    write_tasks,
)

from legion.services import strategy


@pytest.fixture
def repo(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    folder = tmp_path / "repo"
    folder.mkdir()
    monkeypatch.chdir(folder)
    return folder


def command(capsys: pytest.CaptureFixture[str], *words: str) -> tuple[int, str, str]:
    code = run(["--home", str(Path.cwd().parent / "home"), *words])
    captured = capsys.readouterr()
    return code, captured.out, captured.err


def tree(root: Path) -> dict[str, bytes]:
    return {str(path): path.read_bytes() for path in root.rglob("*") if path.is_file()}


def test_strategy_json_answers_preserve_each_payload(repo: Path, capsys: pytest.CaptureFixture[str]) -> None:
    seed(repo)
    cases = [
        (["goals", "list"], strategy.goals_list(repo)),
        (["goals", "show", GOAL], strategy.goals_show(repo, GOAL)),
        (["backlog", "list"], strategy.backlog_list(repo)),
        (["backlog", "show", ITEM_ONE], strategy.backlog_show(repo, ITEM_ONE)),
    ]
    for words, report in cases:
        code, out, err = command(capsys, *words, "--json")
        assert (code, err) == (0, "")
        assert json.loads(out) == {"ok": True, "data": report.model_dump(mode="json", by_alias=True), "warnings": [], "error": None}


def test_list_and_show_keep_ids_order_and_depth(repo: Path, capsys: pytest.CaptureFixture[str]) -> None:
    state = seed(repo)
    write_json(state / "goals" / GOAL / "milestones" / DOCS / "milestone.json", item(DOCS, "Publish guide", "active", goalId=GOAL, stage="Tasks"))
    before = tree(repo)
    code, out, _ = command(capsys, "goals", "list", "--json")
    assert code == 0
    listed = json.loads(out)["data"]
    assert listed["goalOrder"] == [GOAL]
    assert [goal["id"] for goal in listed["goals"]] == [GOAL, SIDE]
    docs = listed["goals"][0]
    assert docs["milestoneOrder"] == [DOCS, REVIEW]
    assert [milestone["id"] for milestone in docs["milestones"]] == [DOCS, REVIEW, POLISH]
    # Identical task numbers live under distinct milestones; every task id is listed with its parents.
    first, second = docs["milestones"][0], docs["milestones"][1]
    assert first["stage"] == "Tasks"
    assert [t["id"] for t in first["tasks"]] == ["1", "2", "2.1", "3"]
    assert [t["id"] for t in second["tasks"]] == ["1"]
    assert {(t["goalId"], t["milestoneId"]) for t in first["tasks"]} == {(GOAL, DOCS)}
    assert first["taskOrder"] == ["1", "2", "2.1", "3"]
    assert listed["goals"][1]["milestones"][0]["tasks"] == []
    assert listed["goals"][1]["external"] == {"provider": "github", "id": "142", "url": None}
    assert listed["counts"] == {"goal": 2, "milestone": 4, "task": 5}
    assert listed["problems"] == []

    code, out, _ = command(capsys, "goals", "list")
    assert out.splitlines() == [
        "goals",
        "▶ Build docs",
        "  ▶ Publish guide",
        "    ✓ task 1 Write intro",
        "    ▶ task 2 Edit",
        "    ▶ task 2.1 Fix links",
        "    ⏸ task 3 Ship (waiting: CI)",
        "    Stage: Tasks",
        "    Rethink (ahead)",
        "    Simplify (ahead)",
        "    Judge (ahead)",
        "    Reflect (ahead)",
        "    Close-out (ahead)",
        "  Review (planned)",
        "    task 1 Read it (planned)",
        "  Polish (planned)",
        "not ordered",
        "Side work [github#142] (planned)",
        "  Chores (planned)",
    ]
    assert command(capsys, "goals", "list") == (0, out, "")

    code, out, _ = command(capsys, "goals", "show", "build", "--json")
    shown = json.loads(out)["data"]
    assert shown["goal"]["id"] == GOAL
    assert shown["goal"]["milestones"][0]["stage"] == "Tasks"
    queues = {m["title"]: m["queue"] for m in shown["goal"]["milestones"]}
    assert queues == {"Publish guide": "current", "Review": "1", "Polish": "-"}
    tasks = {m["title"]: m["tasks"] for m in shown["goal"]["milestones"]}
    assert tasks["Review"] is None
    assert len(tasks["Publish guide"]) == 4
    assert shown["counts"] == {"milestone": 3, "task": 4}

    code, out, _ = command(capsys, "goals", "show", GOAL)
    assert out.splitlines() == [
        "Build docs (active)",
        "Queue    Status   Milestone",
        "current  active   Publish guide",
        "1        planned  Review",
        "-        planned  Polish",
        "Tasks of Publish guide",
        "  ✓ task 1 Write intro",
        "  ▶ task 2 Edit",
        "  ▶ task 2.1 Fix links",
        "  ⏸ task 3 Ship (waiting: CI)",
    ]

    code, out, _ = command(capsys, "backlog", "list", "--json")
    backlog = json.loads(out)["data"]
    assert backlog["order"] == [ITEM_TWO]
    assert [entry["id"] for entry in backlog["items"]] == [ITEM_TWO, ITEM_ONE]
    assert backlog["counts"] == {"backlog": 2}
    code, out, _ = command(capsys, "backlog", "list")
    assert out.splitlines() == ["backlog", "2026-11-02 Dark mode (owner)", "not ordered", "2026-11-02 Slugify registry (Build docs)"]
    code, out, _ = command(capsys, "backlog", "show", ITEM_ONE, "--json")
    assert [entry["id"] for entry in json.loads(out)["data"]["items"]] == [ITEM_ONE]
    assert tree(repo) == before


def test_list_shows_each_current_milestone(repo: Path, capsys: pytest.CaptureFixture[str]) -> None:
    state = seed(repo)
    write_json(state / f"goals/{SIDE}/goal.json", item(SIDE, "Side work", "active"))
    write_json(state / f"goals/{SIDE}/milestones/{OTHER}/milestone.json", item(OTHER, "Chores", "active", goalId=SIDE, stage="Close-out"))
    write_json(state / f"goals/{GOAL}/milestones/{REVIEW}/milestone.json", item(REVIEW, "Review", "waiting", goalId=GOAL, waitingOn="Feedback", stage="Rethink"))
    write_json(state / f"goals/{GOAL}/milestones/{POLISH}/milestone.json", item(POLISH, "Polish", "paused", goalId=GOAL, stage="Judge"))

    code, out, err = command(capsys, "goals", "list")
    assert (code, err) == (0, "")
    assert out.splitlines() == [
        "goals",
        "Multiple current milestones",
        "▶ Build docs",
        "  ▶ Publish guide",
        "    ✓ task 1 Write intro",
        "    ▶ task 2 Edit",
        "    ▶ task 2.1 Fix links",
        "    ⏸ task 3 Ship (waiting: CI)",
        "    Stage not recorded",
        "  ⏸ Review (waiting: Feedback)",
        "    task 1 Read it (planned)",
        "    Stage: Rethink",
        "    Rethink (current)",
        "    Simplify (ahead)",
        "    Judge (ahead)",
        "    Reflect (ahead)",
        "    Close-out (ahead)",
        "  Polish (paused)",
        "    Stage: Judge",
        "not ordered",
        "▶ Side work",
        "  ▶ Chores",
        "    No tasks recorded",
        "    Stage: Close-out",
        "    Rethink (done)",
        "    Simplify (done)",
        "    Judge (done)",
        "    Reflect (done)",
        "    Close-out (current)",
    ]


def test_list_marks_the_next_planned_task_of_the_active_milestone(repo: Path, capsys: pytest.CaptureFixture[str]) -> None:
    state = seed(repo)
    docs = state / f"goals/{GOAL}/milestones/{DOCS}"
    write_tasks(docs, GOAL, DOCS, [("3", "Launch", "done", None), ("4", "Trial", "planned", None), ("5", "Later", "planned", None)])
    write_json(docs / "milestone.json", item(DOCS, "Publish guide", "active", goalId=GOAL, stage="Tasks"))

    code, out, err = command(capsys, "goals", "list")
    assert (code, err) == (0, "")
    lines = out.splitlines()
    assert lines[3:6] == ["    ✓ task 3 Launch", "    task 4 Trial (next)", "    task 5 Later (planned)"]
    assert "    task 1 Read it (planned)" in lines
    assert not any("(next)" in line for line in lines if "Read it" in line)


def test_list_closing_progress_follows_the_current_pass(repo: Path, capsys: pytest.CaptureFixture[str]) -> None:
    milestone = repo / f".legion/state/goals/{GOAL}/milestones/{DOCS}/milestone.json"
    write_json(repo / f".legion/state/goals/{GOAL}/goal.json", item(GOAL, "Build docs", "active"))
    write_json(repo / ".legion/state/goals/order.json", [GOAL])
    for stage, (rethink, simplify, judge, reflect, close_out) in [
        ("Simplify", ("done", "current", "ahead", "ahead", "ahead")),
        ("Judge", ("done", "done", "current", "ahead", "ahead")),
        ("Reflect", ("done", "done", "done", "current", "ahead")),
        ("Rethink", ("current", "ahead", "ahead", "ahead", "ahead")),
    ]:
        write_json(milestone, item(DOCS, "Publish guide", "active", goalId=GOAL, stage=stage))
        code, out, err = command(capsys, "goals", "list")
        assert (code, err) == (0, "")
        assert out.splitlines() == [
            "goals",
            "▶ Build docs",
            "  ▶ Publish guide",
            "    No tasks recorded",
            f"    Stage: {stage}",
            f"    Rethink ({rethink})",
            f"    Simplify ({simplify})",
            f"    Judge ({judge})",
            f"    Reflect ({reflect})",
            f"    Close-out ({close_out})",
        ]


@pytest.mark.parametrize("words", [("list",), ("show", GOAL)])
def test_dropped_task_keeps_its_number_and_plan_order_in_text(repo: Path, capsys: pytest.CaptureFixture[str], words: tuple[str, ...]) -> None:
    state = seed(repo)
    write_json(state / f"goals/{GOAL}/milestones/{DOCS}/tasks/1.json", item("1", "Write intro", "dropped", goalId=GOAL, milestoneId=DOCS))

    code, out, _ = command(capsys, "goals", *words)

    assert code == 0
    tasks = [line.strip() for line in out.splitlines() if "task " in line]
    assert tasks[:2] == ["task 1 Write intro (dropped)", "▶ task 2 Edit"]


def test_list_reports_a_damaged_task_without_claiming_emptiness(repo: Path, capsys: pytest.CaptureFixture[str]) -> None:
    state = seed(repo)
    milestone = state / f"goals/{GOAL}/milestones/{REVIEW}"
    write_json(milestone / "milestone.json", item(REVIEW, "Review", "active", goalId=GOAL))
    (milestone / "tasks/1.json").write_text("{bad", encoding="utf-8")

    code, out, err = command(capsys, "goals", "list")

    assert (code, err) == (0, "")
    assert f"problems: goals/{GOAL}/milestones/{REVIEW}/tasks/1.json: Invalid JSON" in out
    assert "No tasks recorded" not in out


def test_empty_and_damaged_state_reports_problems(repo: Path, capsys: pytest.CaptureFixture[str]) -> None:
    legacy = repo / ".legion/state/roadmap/old.md"
    legacy.parent.mkdir(parents=True)
    legacy.write_text("# old\n", encoding="utf-8")
    before = tree(repo)
    for words, key in ((["goals", "list"], "goals"), (["backlog", "list"], "items")):
        code, out, _ = command(capsys, *words, "--json")
        assert code == 0
        assert json.loads(out)["data"][key] == []
        assert json.loads(out)["data"]["problems"] == []
    assert command(capsys, "goals", "list")[1] == "goals\n"
    assert tree(repo) == before
    assert not (repo / ".legion/state/goals").exists()

    state = seed(repo)
    (state / "goals" / DOCS).mkdir()
    (state / "goals" / GOAL / "milestones" / POLISH / "milestone.json").write_text("{not json", encoding="utf-8")
    write_json(state / "goals" / GOAL / "milestones" / REVIEW / "milestone.json", item(REVIEW, "x" * 61, "planned", goalId=GOAL))
    write_json(state / "goals" / GOAL / "milestones" / "order.json", [DOCS, "20261101-000000-ffff", REVIEW])
    write_json(state / "backlog" / f"{ITEM_ONE}.json", item(ITEM_ONE, "Waits", "open", origin="o", reason="r", extra=1))
    code, out, _ = command(capsys, "goals", "list", "--json")
    assert code == 0
    listed = json.loads(out)["data"]
    assert [m["id"] for m in listed["goals"][0]["milestones"]] == [DOCS]
    assert len(listed["problems"]) >= 3
    assert any(POLISH in problem for problem in listed["problems"])
    assert any("20261101-000000-ffff" in problem for problem in listed["problems"])
    code, out, _ = command(capsys, "goals", "list")
    assert out.splitlines()[-1].startswith("problems: ")
    assert "▶ Build docs" in out
    code, out, _ = command(capsys, "backlog", "list", "--json")
    assert [entry["id"] for entry in json.loads(out)["data"]["items"]] == [ITEM_TWO]
    assert any(ITEM_ONE in problem for problem in json.loads(out)["data"]["problems"])


def test_closed_show_and_ambiguous_title(repo: Path, capsys: pytest.CaptureFixture[str]) -> None:
    state = seed(repo)
    history(state)
    code, out, err = command(capsys, "backlog", "show", ITEM_THREE)
    assert (code, err.strip()) == (1, f"Error: item {ITEM_THREE} not found; try --all")
    code, out, _ = command(capsys, "backlog", "show", ITEM_THREE, "--all", "--json")
    shown = json.loads(out)["data"]
    assert shown["items"] == []
    assert shown["closed"] == [{"id": ITEM_THREE, "kind": "backlog", "title": "Old | idea", "date": "2026-11-04", "outcome": "removed", "why": "not needed"}]
    code, out, _ = command(capsys, "backlog", "list", "--all", "--json")
    listed = json.loads(out)["data"]
    assert [entry["id"] for entry in listed["items"]] == [ITEM_TWO, ITEM_ONE]
    assert [entry["id"] for entry in listed["closed"]] == [ITEM_THREE]
    assert any("backlog-2026.md" in problem for problem in listed["problems"])
    code, out, _ = command(capsys, "goals", "list", "--all")
    assert "closed" in out
    assert "Shipped goal" in out
    code, out, _ = command(capsys, "goals", "show", CLOSED_GOAL, "--all", "--json")
    shown = json.loads(out)["data"]
    assert shown["goal"] is None
    assert shown["closed"]["title"] == "Shipped goal"
    code, _, err = command(capsys, "goals", "show", CLOSED_GOAL)
    assert (code, err.strip()) == (1, f"Error: item {CLOSED_GOAL} not found; try --all")
    code, _, err = command(capsys, "goals", "show", "nothing", "--all")
    assert (code, err.strip()) == (1, "Error: item nothing not found")
    # "Side work" and "Build docs" both contain "d"; a title part must be unique.
    code, _, err = command(capsys, "goals", "show", "d")
    assert (code, err.strip()) == (1, "Error: title matches several goals; use an id")
    code, out, _ = command(capsys, "goals", "show", "SIDE", "--json")
    assert json.loads(out)["data"]["goal"]["id"] == SIDE
    assert json.loads(out)["data"]["goal"]["milestones"][0]["id"] == OTHER
