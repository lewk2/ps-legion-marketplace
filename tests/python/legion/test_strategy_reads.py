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
)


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


def test_list_and_show_keep_ids_order_and_depth(repo: Path, capsys: pytest.CaptureFixture[str]) -> None:
    state = seed(repo)
    write_json(state / "goals" / GOAL / "milestones" / DOCS / "milestone.json", item(DOCS, "Publish guide", "active", goalId=GOAL, stage="Tasks"))
    before = tree(repo)
    code, out, _ = command(capsys, "goals", "list", "--json")
    assert code == 0
    listed = json.loads(out)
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
        "  Review",
        "  Polish",
        "not ordered",
        "Side work [github#142]",
    ]

    code, out, _ = command(capsys, "goals", "show", "build", "--json")
    shown = json.loads(out)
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
    backlog = json.loads(out)
    assert backlog["order"] == [ITEM_TWO]
    assert [entry["id"] for entry in backlog["items"]] == [ITEM_TWO, ITEM_ONE]
    assert backlog["counts"] == {"backlog": 2}
    code, out, _ = command(capsys, "backlog", "list")
    assert out.splitlines() == ["backlog", "2026-11-02 Dark mode (owner)", "not ordered", "2026-11-02 Slugify registry (Build docs)"]
    code, out, _ = command(capsys, "backlog", "show", ITEM_ONE, "--json")
    assert [entry["id"] for entry in json.loads(out)["items"]] == [ITEM_ONE]
    assert tree(repo) == before


@pytest.mark.parametrize("words", [("list",), ("show", GOAL)])
def test_dropped_task_keeps_its_number_and_plan_order_in_text(repo: Path, capsys: pytest.CaptureFixture[str], words: tuple[str, ...]) -> None:
    state = seed(repo)
    write_json(state / f"goals/{GOAL}/milestones/{DOCS}/tasks/1.json", item("1", "Write intro", "dropped", goalId=GOAL, milestoneId=DOCS))

    code, out, _ = command(capsys, "goals", *words)

    assert code == 0
    tasks = [line.strip() for line in out.splitlines() if "task " in line]
    assert tasks[:2] == ["task 1 Write intro (dropped)", "▶ task 2 Edit"]


def test_empty_and_damaged_state_reports_problems(repo: Path, capsys: pytest.CaptureFixture[str]) -> None:
    legacy = repo / ".legion/state/roadmap/old.md"
    legacy.parent.mkdir(parents=True)
    legacy.write_text("# old\n", encoding="utf-8")
    before = tree(repo)
    for words, key in ((["goals", "list"], "goals"), (["backlog", "list"], "items")):
        code, out, _ = command(capsys, *words, "--json")
        assert code == 0
        assert json.loads(out)[key] == []
        assert json.loads(out)["problems"] == []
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
    listed = json.loads(out)
    assert [m["id"] for m in listed["goals"][0]["milestones"]] == [DOCS]
    assert len(listed["problems"]) >= 3
    assert any(POLISH in problem for problem in listed["problems"])
    assert any("20261101-000000-ffff" in problem for problem in listed["problems"])
    code, out, _ = command(capsys, "goals", "list")
    assert out.splitlines()[-1].startswith("problems: ")
    assert "▶ Build docs" in out
    code, out, _ = command(capsys, "backlog", "list", "--json")
    assert [entry["id"] for entry in json.loads(out)["items"]] == [ITEM_TWO]
    assert any(ITEM_ONE in problem for problem in json.loads(out)["problems"])


def test_closed_show_and_ambiguous_title(repo: Path, capsys: pytest.CaptureFixture[str]) -> None:
    state = seed(repo)
    history(state)
    code, out, err = command(capsys, "backlog", "show", ITEM_THREE)
    assert (code, err.strip()) == (1, f"Error: item {ITEM_THREE} not found; try --all")
    code, out, _ = command(capsys, "backlog", "show", ITEM_THREE, "--all", "--json")
    shown = json.loads(out)
    assert shown["items"] == []
    assert shown["closed"] == [{"id": ITEM_THREE, "kind": "backlog", "title": "Old | idea", "date": "2026-11-04", "outcome": "removed", "why": "not needed"}]
    code, out, _ = command(capsys, "backlog", "list", "--all", "--json")
    listed = json.loads(out)
    assert [entry["id"] for entry in listed["items"]] == [ITEM_TWO, ITEM_ONE]
    assert [entry["id"] for entry in listed["closed"]] == [ITEM_THREE]
    assert any("backlog-2026.md" in problem for problem in listed["problems"])
    code, out, _ = command(capsys, "goals", "list", "--all")
    assert "closed" in out
    assert "Shipped goal" in out
    code, out, _ = command(capsys, "goals", "show", CLOSED_GOAL, "--all", "--json")
    shown = json.loads(out)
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
    assert json.loads(out)["goal"]["id"] == SIDE
    assert json.loads(out)["goal"]["milestones"][0]["id"] == OTHER
