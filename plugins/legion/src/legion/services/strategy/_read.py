# Reads goals, milestones, tasks, the backlog and their history from .legion/state without changing anything.
# These readers carry no tags; the guarded reads in _activity add them from the same snapshot.
# A damaged record becomes a finding in `problems`; the rest of the read stays usable.
#
# History rows are Markdown table lines in history/backlog-<year>.md and history/goals-<year>.md, cells separated by
# unescaped pipes (a pipe inside a cell is written \| and a backslash \\):
#   backlog: | id | title | date | outcome | why |
#   goals:   | id | kind | title | parent | date | outcome | why | link |

import json
import os
from collections.abc import Callable
from pathlib import Path
from typing import Any, Optional, TypeVar

from pydantic import BaseModel, ConfigDict, ValidationError

from legion.core._strategy_models import (
    BacklogItem,
    BacklogList,
    ClosedItem,
    Goal,
    GoalList,
    GoalShow,
    Milestone,
    Task,
)

Item = TypeVar("Item", bound=BaseModel)


class StrategyError(Exception):
    pass


class StrategySummary(BaseModel):
    model_config = ConfigDict(frozen=True)

    goal: Optional[str] = None
    milestone: Optional[str] = None
    tasks: list[str] = []
    waiting: list[str] = []
    backlog: int = 0


def state_folder(repo: Path) -> Path:
    return repo / ".legion" / "state"


def current[Item: BaseModel](items: list[Item]) -> Optional[Item]:
    # The first item that is running or waiting; the lists put ordered items first.
    return next((item for item in items if getattr(item, "status", "") in ("active", "waiting")), None)


def _task_key(number: str) -> tuple[int, ...]:
    return tuple(int(part) for part in number.split("."))


def _first_line(error: Exception) -> str:
    if isinstance(error, ValidationError):
        found = error.errors()[0]
        place = ".".join(str(part) for part in found["loc"])
        return f"{place}: {found['msg']}" if place else found["msg"]
    return str(error).splitlines()[0] if str(error) else type(error).__name__


def _cells(line: str) -> list[str]:
    cells: list[str] = []
    cell = ""
    escaped = False
    for character in line.strip()[1:]:
        if escaped:
            cell += character if character in "|\\" else "\\" + character
            escaped = False
        elif character == "\\":
            escaped = True
        elif character == "|":
            cells.append(cell.strip())
            cell = ""
        else:
            cell += character
    if cell.strip():
        cells.append(cell.strip())
    return cells


# What a scan read: every state file's bytes by relative POSIX path, and every folder (empty ones too).
StateFiles = tuple[dict[str, bytes], set[str]]


class _Reader:
    # With `state`, reads exactly those bytes, so a tag is never paired with bytes the reader did not get.
    # Without it, reads from disk.
    def __init__(self, repo: Path, state: StateFiles | None = None) -> None:
        self.root = state_folder(repo)
        self.problems: list[str] = []
        self.snapshot = state is not None
        self.children: dict[str, set[str]] = {}  # A folder to the names directly inside it.
        files, folders = state or ({}, set())
        self.data = {os.path.normcase(name): data for name, data in files.items()}
        self.dirs = {os.path.normcase(name) for name in folders}  # The scan lists every folder, empty ones too.
        for name in [*files, *folders]:
            parent, _, child = name.rpartition("/")
            self.children.setdefault(os.path.normcase(parent), set()).add(child)

    def _key(self, path: Path) -> str:
        return os.path.normcase(path.relative_to(self.root).as_posix())

    def _is_file(self, path: Path) -> bool:
        return self._key(path) in self.data if self.snapshot else path.is_file()

    def _is_dir(self, path: Path) -> bool:
        return self._key(path) in self.dirs if self.snapshot else path.is_dir()

    def _names(self, folder: Path) -> list[str]:
        if self.snapshot:
            return sorted(self.children.get(self._key(folder), ()))
        try:
            return sorted(child.name for child in folder.iterdir()) if folder.is_dir() else []
        except OSError as error:
            self._problem(folder, _first_line(error))
            return []

    def _text(self, path: Path) -> str:
        return self.data[self._key(path)].decode("utf-8") if self.snapshot else path.read_text(encoding="utf-8")

    def _problem(self, path: Path, text: str) -> None:
        self.problems.append(f"{path.relative_to(self.root).as_posix()}: {text}")

    def _load(self, path: Path, model: type[Item]) -> Optional[Item]:
        try:
            if not self.snapshot and path.is_symlink():
                raise ValueError("links are not followed")
            if not self._is_file(path):
                raise ValueError("the file is missing")
            return model.model_validate_json(self._text(path))
        except (OSError, ValueError) as error:
            self._problem(path, _first_line(error))
            return None

    def _files(self, folder: Path, start: str, end: str) -> list[Path]:
        return [folder / name for name in self._names(folder) if name.startswith(start) and name.endswith(end) and self._is_file(folder / name)]

    def _order(self, path: Path) -> list[str]:
        if not self._is_file(path):
            return []
        try:
            value = json.loads(self._text(path))
        except (OSError, ValueError) as error:
            self._problem(path, _first_line(error))
            return []
        if not isinstance(value, list) or not all(isinstance(entry, str) for entry in value) or len(set(value)) < len(value):
            self._problem(path, "the order must be a list of unique ids")
            return []
        return value

    # Ordered items first, then the rest by id. Returns the items and the ids of the ordered ones.
    def _arrange(self, items: dict[str, Item], order_file: Path, key: Callable[[str], Any], *, complete: bool = False) -> tuple[list[Item], list[str]]:
        order = self._order(order_file)
        known = [identifier for identifier in order if identifier in items]
        for identifier in order:
            if identifier not in items:
                self._problem(order_file, f"the order names {identifier}, which is not an open item")
        tail = sorted((identifier for identifier in items if identifier not in known), key=key)
        if complete and tail and self._is_file(order_file):
            self._problem(order_file, f"the order does not list {', '.join(tail)}")
        return [items[identifier] for identifier in [*known, *tail]], known

    def _folders(self, folder: Path, filename: str, model: type[Item]) -> dict[str, Item]:
        found: dict[str, Item] = {}
        for name in self._names(folder):
            child = folder / name
            if not self._is_dir(child):
                continue
            item = self._load(child / filename, model)
            if item is None:
                continue
            if getattr(item, "id", None) != child.name:
                self._problem(child / filename, f"the id does not match the folder {child.name}")
                continue
            found[child.name] = item
        return found

    def goals(self) -> tuple[list[Goal], list[str]]:
        folder = self.root / "goals"
        return self._arrange(self._folders(folder, "goal.json", Goal), folder / "order.json", str)

    def with_children(self, goal: Goal) -> Goal:
        folder = self.root / "goals" / goal.id / "milestones"
        found = {key: item for key, item in self._folders(folder, "milestone.json", Milestone).items() if self._owned(item.goal_id == goal.id, folder / key / "milestone.json", "goalId")}
        milestones, order = self._arrange(found, folder / "order.json", str)
        return goal.model_copy(update={"milestones": [self._with_tasks(milestone, folder / milestone.id) for milestone in milestones], "milestone_order": order})

    def _owned(self, matches: bool, path: Path, field: str) -> bool:
        if not matches:
            self._problem(path, f"{field} does not match its parent")
        return matches

    def _with_tasks(self, milestone: Milestone, folder: Path) -> Milestone:
        tasks_folder = folder / "tasks"
        found: dict[str, Task] = {}
        for path in self._files(tasks_folder, "", ".json"):
            if path.name == "order.json":
                continue
            task = self._load(path, Task)
            if task is None:
                continue
            if task.id != path.stem:
                self._problem(path, "the number does not match the file name")
            elif self._owned(task.goal_id == milestone.goal_id and task.milestone_id == milestone.id, path, "goalId and milestoneId"):
                found[task.id] = task
        tasks, _ = self._arrange(found, tasks_folder / "order.json", _task_key, complete=True)
        return milestone.model_copy(update={"tasks": tasks, "task_order": [task.id for task in tasks]})

    def backlog(self) -> tuple[list[BacklogItem], list[str]]:
        folder = self.root / "backlog"
        found: dict[str, BacklogItem] = {}
        for path in self._files(folder, "", ".json"):
            if path.name == "order.json":
                continue
            item = self._load(path, BacklogItem)
            if item is None:
                continue
            if item.id != path.stem:
                self._problem(path, "the id does not match the file name")
            else:
                found[item.id] = item
        return self._arrange(found, folder / "order.json", str)

    def closed(self, prefix: str) -> list[ClosedItem]:
        rows: list[ClosedItem] = []
        folder = self.root / "history"
        for path in self._files(folder, f"{prefix}-", ".md"):
            try:
                lines = self._text(path).splitlines()
            except (OSError, ValueError) as error:
                self._problem(path, _first_line(error))
                continue
            for number, line in enumerate(lines, 1):
                if not line.startswith("|"):
                    continue
                cells = _cells(line)
                if cells[:1] == ["id"] or all(set(cell) <= set("-: ") for cell in cells):
                    continue
                try:
                    if prefix == "backlog" and len(cells) == 5:
                        rows.append(ClosedItem(id=cells[0], kind="backlog", title=cells[1], date=cells[2], outcome=cells[3], why=cells[4]))
                    elif prefix == "goals" and len(cells) == 8:
                        rows.append(ClosedItem.model_validate({"id": cells[0], "kind": cells[1], "title": cells[2], "date": cells[4], "outcome": cells[5], "why": cells[6]}))
                    else:
                        raise ValueError("not a history row")
                except ValueError as error:
                    self._problem(path, f"line {number}: {_first_line(error)}")
        return rows


def _loaded(milestone: Milestone) -> list[Task]:
    return milestone.tasks or []


def goals_list(repo: Path, all_items: bool = False, state: StateFiles | None = None) -> GoalList:
    reader = _Reader(repo, state)
    heads, order = reader.goals()
    goals = [reader.with_children(goal) for goal in heads]
    milestones = [milestone for goal in goals for milestone in goal.milestones or []]
    counts = {"goal": len(goals), "milestone": len(milestones), "task": sum(len(_loaded(milestone)) for milestone in milestones)}
    closed = reader.closed("goals") if all_items else []
    return GoalList(tags={}, interrupted=None, goals=goals, goal_order=order, counts=counts, closed=closed, problems=reader.problems)


def _queues(milestones: list[Milestone], order: list[str]) -> dict[str, str]:
    now = current(milestones)
    queues: dict[str, str] = {}
    waiting_turn = 0
    after_current = now is None
    for milestone in milestones:
        if milestone.status == "done":
            queues[milestone.id] = "done"
        elif milestone is now:
            queues[milestone.id] = "current"
            after_current = True
        elif after_current and milestone.id in order:
            waiting_turn += 1
            queues[milestone.id] = str(waiting_turn)
        else:
            queues[milestone.id] = "-"
    return queues


def goals_show(repo: Path, reference: str, all_items: bool = False, state: StateFiles | None = None) -> GoalShow:
    reader = _Reader(repo, state)
    heads, _ = reader.goals()
    wanted = [goal for goal in heads if goal.id == reference]
    if not wanted:
        wanted = [goal for goal in heads if reference.lower() in goal.title.lower()]
    if len(wanted) > 1:
        raise StrategyError("title matches several goals; use an id")
    if not wanted:
        return GoalShow(tags={}, interrupted=None, goal=None, closed=_closed_match(reader, "goals", reference, all_items), counts={}, problems=reader.problems)
    goal = reader.with_children(wanted[0])
    milestones = goal.milestones or []
    now = current(milestones)
    queues = _queues(milestones, goal.milestone_order or [])
    shown = [milestone.model_copy(update={"queue": queues[milestone.id], **({} if milestone is now else {"tasks": None, "task_order": None})}) for milestone in milestones]
    counts = {"milestone": len(shown), "task": sum(len(_loaded(milestone)) for milestone in shown)}
    return GoalShow(tags={}, interrupted=None, goal=goal.model_copy(update={"milestones": shown}), closed=None, counts=counts, problems=reader.problems)


def _closed_match(reader: _Reader, prefix: str, reference: str, all_items: bool) -> ClosedItem:
    if all_items:
        for row in reader.closed(prefix):
            if row.id == reference:
                return row
    raise StrategyError(f"item {reference} not found" + ("" if all_items else "; try --all"))


def backlog_list(repo: Path, all_items: bool = False, state: StateFiles | None = None) -> BacklogList:
    reader = _Reader(repo, state)
    items, order = reader.backlog()
    closed = reader.closed("backlog") if all_items else []
    return BacklogList(tags={}, interrupted=None, items=items, order=order, counts={"backlog": len(items)}, closed=closed, problems=reader.problems)


def backlog_show(repo: Path, identifier: str, all_items: bool = False, state: StateFiles | None = None) -> BacklogList:
    reader = _Reader(repo, state)
    items, order = reader.backlog()
    found = [item for item in items if item.id == identifier]
    closed = [] if found else [_closed_match(reader, "backlog", identifier, all_items)]
    return BacklogList(tags={}, interrupted=None, items=found, order=order, counts={"backlog": len(found)}, closed=closed, problems=reader.problems)


def summarize(goals: list[Goal], backlog: int) -> StrategySummary:
    # `goals` holds the milestones and tasks of at least the current goal.
    head = current(goals)
    if head is None:
        return StrategySummary(backlog=backlog)
    milestone = current(head.milestones or [])
    tasks = [task for task in (milestone.tasks or []) if task.status in ("active", "waiting")] if milestone else []
    waiting = [item.waiting_on for item in [head, milestone, *tasks] if item is not None and item.waiting_on]
    return StrategySummary(goal=head.title, milestone=milestone.title if milestone else None, tasks=[task.id for task in tasks], waiting=list(dict.fromkeys(waiting)), backlog=backlog)


def summary(repo: Path) -> StrategySummary:
    reader = _Reader(repo)
    heads, _ = reader.goals()
    head = current(heads)
    return summarize([reader.with_children(head)] if head else [], len(reader.backlog()[0]))
