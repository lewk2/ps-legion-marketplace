# Changes goals, milestones, tasks and the backlog under .legion/state and commits each change in the Git repository
# that owns the state. The repository guard covers a whole write: reread, revision check, safety checks, write, commit.
# A stale revision is refused and Git holds the last good state; a failed commit leaves the written files in place.
# Before it touches a file, a write lists them, refuses links and unsaved removals, and checks each file again
# right before its own change.
#
# Closed items leave one history row (the format is described in _read.py) and their files.

import json
import os
import re
import tempfile
import uuid
from collections.abc import Callable, Iterator
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import (
    IO,
    Any,
    Literal,
    Optional,
)

from pydantic import (
    BaseModel,
    ConfigDict,
    TypeAdapter,
    ValidationError,
)
from pydantic.alias_generators import to_camel

from legion.core._atomic_write import atomic_write_bytes
from legion.core._home import (
    is_reparse,
    legion_home,
    selected_home,
    tree_has_reparse,
)
from legion.core._run import run_command
from legion.core._strategy_models import (
    BacklogItem,
    Goal,
    Milestone,
    Revision,
    TaskNumber,
    TimestampId,
    Task,
)
from legion.services.strategy import _activity
from legion.services.strategy._read import StrategyError, _task_key

GIT_SECONDS = 20
GoalAction = Literal["add", "set", "move", "reorder", "close"]
BacklogAction = Literal[GoalAction, "pick_up"]
STALE = "changed since you read it; read it again"
MODELS: dict[str, type[Any]] = {"goal": Goal, "milestone": Milestone, "task": Task, "backlog": BacklogItem}
# Filled in on read, never stored.
DERIVED = {"milestones", "milestoneOrder", "tasks", "taskOrder", "queue"}
# These come from the service when an item is created; the caller never supplies them.
ASSIGNED = {"id", "status", "revision", "goalId", "milestoneId", "fromBacklog", "waitingOn"}
# Never changed by `set`.
FIXED = {"id", "status", "waitingOn", "fromBacklog", "goalId", "milestoneId", "origin"}
WORK_MOVES = {
    "planned": ("active", "done", "dropped"),
    "active": ("waiting", "paused", "done", "dropped"),
    "waiting": ("active", "dropped"),
    "paused": ("active", "dropped"),
}
MOVES = {
    "goal": WORK_MOVES,
    "milestone": WORK_MOVES,
    "task": {"planned": ("active", "done", "dropped"), "active": ("waiting", "done", "dropped"), "waiting": ("active", "dropped")},
    "backlog": {"open": ("planned",), "planned": ("open",)},
}
PARENTS = {"goal": set(), "milestone": {"goal_id"}, "task": {"goal_id", "milestone_id"}}


class Target(BaseModel):
    model_config = ConfigDict(extra="forbid", alias_generator=to_camel, populate_by_name=True)

    kind: Optional[Literal["goal", "milestone", "task"]] = None
    goal_id: Optional[str] = None
    milestone_id: Optional[str] = None
    number: Optional[str] = None
    title: Optional[str] = None
    order: Optional[list[str]] = None
    history_file: Optional[str] = None


@dataclass(frozen=True)
class Place:
    state: Path
    kind: str
    goal: str = ""
    milestone: str = ""
    id: str = ""

    @property
    def collection(self) -> Path:
        goals = self.state / "goals"
        if self.kind == "goal":
            return goals
        if self.kind == "milestone":
            return goals / self.goal / "milestones"
        if self.kind == "task":
            return goals / self.goal / "milestones" / self.milestone / "tasks"
        return self.state / "backlog"

    @property
    def folder(self) -> Path:
        return self.collection / self.id

    @property
    def file(self) -> Path:
        if self.kind in ("goal", "milestone"):
            return self.folder / f"{self.kind}.json"
        return self.collection / f"{self.id}.json"

    @property
    def companion(self) -> Optional[Path]:
        if self.kind in ("goal", "milestone"):
            return self.folder / f"{self.kind}.md"
        return self.collection / f"{self.id}.md" if self.kind == "backlog" else None

    @property
    def order(self) -> Path:
        return self.collection / "order.json"

    @property
    def owned(self) -> list[Path]:
        if self.kind in ("goal", "milestone"):
            return [self.folder]
        return [self.file, *([self.companion] if self.companion else [])]


@dataclass
class Change:
    writes: dict[Path, bytes] = field(default_factory=dict)
    companions: dict[Path, bytes] = field(default_factory=dict)
    created: set[Path] = field(default_factory=set)  # Files in `writes` that the plan found absent.
    removes: list[Path] = field(default_factory=list)
    move: Optional[tuple[Path, Path]] = None

    @property
    def paths(self) -> list[Path]:
        return [*self.writes, *self.companions, *self.removes, *(self.move or ())]


@dataclass
class Outcome:
    result: dict[str, object]
    subject: str = ""
    why: str = ""
    change: Change = field(default_factory=Change)


def _invalid(error: ValidationError) -> str:
    found = error.errors()[0]
    place = ".".join(str(part) for part in found["loc"])
    if place == "title":
        return "title must be 1 to 60 characters"
    message = found["msg"].removeprefix("Value error, ")
    return f"{place}: {message}" if place else message


def _check_id(adapter_type: Any, value: Optional[str], name: str) -> str:
    try:
        return TypeAdapter(adapter_type).validate_python(value)
    except ValidationError:
        raise StrategyError(f"{name}: not a valid id") from None


def _place(state: Path, kind: str, ident: Optional[str], goal: Optional[str] = None, milestone: Optional[str] = None) -> Place:
    if kind == "task":
        number = _check_id(TaskNumber, ident, "id")
        return Place(state, kind, _check_id(TimestampId, goal, "goalId"), _check_id(TimestampId, milestone, "milestoneId"), number)
    identifier = _check_id(TimestampId, ident, "id")
    if kind == "milestone":
        return Place(state, kind, _check_id(TimestampId, goal, "goalId"), id=identifier)
    return Place(state, kind, id=identifier)


def _no_links(state: Path, path: Path) -> None:
    current = path
    while current != state.parent:
        if current.is_symlink():
            raise StrategyError("links are not followed")
        current = current.parent


def _stored(place: Place, missing: str = STALE) -> Any:
    _no_links(place.state, place.file)
    if not place.file.is_file():
        raise StrategyError(missing)
    try:
        return MODELS[place.kind].model_validate_json(place.file.read_text(encoding="utf-8"))
    except ValidationError as error:
        raise StrategyError(f"{place.file.name}: {_invalid(error)}") from None
    except (OSError, ValueError) as error:
        raise StrategyError(f"{place.file.name}: {error}") from None


def _dict(model: BaseModel) -> dict[str, object]:
    return model.model_dump(mode="json", by_alias=True, exclude_none=True, exclude={"milestones", "milestone_order", "tasks", "task_order", "queue"})


def _bytes(data: dict[str, object]) -> bytes:
    return (json.dumps(data, indent=2, ensure_ascii=False) + "\n").encode("utf-8")


def _parse(kind: str, raw: dict[str, object], **replace: Any) -> Any:
    data = {key: value for key, value in raw.items() if key not in DERIVED}
    for key, value in replace.items():
        if value is None:
            data.pop(key, None)
        else:
            data[key] = value
    try:
        return MODELS[kind].model_validate(data)
    except ValidationError as error:
        raise StrategyError(_invalid(error)) from None


def _order(path: Path) -> list[str]:
    if not path.is_file():
        return []
    try:
        value = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        value = None
    if not isinstance(value, list) or not all(isinstance(entry, str) for entry in value) or len(set(value)) < len(value):
        raise StrategyError(f"{path.name}: the order must be a list of unique ids")
    return value


def _open_ids(place: Place) -> list[str]:
    folder = place.collection
    if not folder.is_dir():
        return []
    if place.kind in ("goal", "milestone"):
        return sorted(child.name for child in folder.iterdir() if (child / f"{place.kind}.json").is_file())
    return sorted(path.stem for path in folder.glob("*.json") if path.name != "order.json")


def _row(cells: list[str]) -> str:
    safe = [cell.replace("\\", "\\\\").replace("|", "\\|").replace("\r", " ").replace("\n", " ") for cell in cells]
    return "| " + " | ".join(safe) + " |\n"


def _add_history(state: Path, change: Change, prefix: str, cells: list[str], now: datetime) -> None:
    path = state / "history" / f"{prefix}-{now.year}.md"
    header = (
        "| id | title | date | outcome | why |\n| --- | --- | --- | --- | --- |\n"
        if prefix == "backlog"
        else "| id | kind | title | parent | date | outcome | why | link |\n| --- | --- | --- | --- | --- | --- | --- | --- |\n"
    )
    if not path.is_file():
        change.created.add(path)
    existing = change.writes.get(path) or (path.read_bytes() if path.is_file() else header.encode("utf-8"))
    change.writes[path] = existing + _row(cells).encode("utf-8")


def _without(change: Change, place: Place, order: list[str]) -> None:
    if place.id in order:
        change.writes[place.order] = _bytes_list([entry for entry in order if entry != place.id])


def _bytes_list(order: list[str]) -> bytes:
    return (json.dumps(order, indent=2) + "\n").encode("utf-8")


def _history_link(state: Path, name: Optional[str]) -> str:
    folder = state / "history"
    path = Path(os.path.normpath(folder / (name or "")))
    if not name or not path.is_relative_to(folder) or path.is_symlink() or folder.is_symlink() or not path.is_file():
        raise StrategyError("historyFile must name an existing history file")
    return path.relative_to(folder).as_posix()


def _new_id(collection: Path, suffix: str) -> str:
    while True:
        identifier = datetime.now(UTC).strftime("%Y%m%d-%H%M%S") + "-" + uuid.uuid4().hex[:4]
        if not (collection / identifier).exists() and not (collection / f"{identifier}{suffix}").exists():
            return identifier


def _parent(state: Path, kind: str, goal: Optional[str], milestone: Optional[str]) -> None:
    if kind in ("milestone", "task"):
        _stored(_place(state, "goal", goal), missing=f"item {goal} not found")
    if kind == "task":
        found = _stored(_place(state, "milestone", milestone, goal), missing=f"item {milestone} not found")
        if found.goal_id != goal:
            raise StrategyError("milestoneId: the milestone belongs to another goal")


# Builds a planned (or open) item, and for a task its place in the plan order.
def _create(state: Path, kind: str, fields: dict[str, object], target: Target, change: Change, from_backlog: Optional[str] = None) -> tuple[Place, dict[str, object]]:
    _parent(state, kind, target.goal_id, target.milestone_id)
    probe = _place(state, kind, "1" if kind == "task" else "20260101-000000-0000", target.goal_id, target.milestone_id)
    if kind == "task":
        number = _check_id(TaskNumber, target.number, "number")
        place = _place(state, kind, number, target.goal_id, target.milestone_id)
        if place.file.exists():
            raise StrategyError(f"task {number} already exists")
    else:
        place = Place(state, kind, probe.goal, id=_new_id(probe.collection, ".md" if kind == "backlog" else ""))
    data: dict[str, object] = {**fields, "id": place.id, "status": "open" if kind == "backlog" else "planned", "revision": 1}
    if kind in ("milestone", "task"):
        data["goalId"] = target.goal_id
    if kind == "task":
        data["milestoneId"] = target.milestone_id
    if from_backlog:
        data["fromBacklog"] = from_backlog
    model = _parse(kind, data)
    created = _dict(model)
    change.writes[place.file] = _bytes(created)
    change.created.add(place.file)
    if kind == "task":
        if not place.order.is_file():
            change.created.add(place.order)
        order = _order(place.order)
        later = next((index for index, entry in enumerate(order) if _task_key(entry) > _task_key(place.id)), len(order))
        change.writes[place.order] = _bytes_list([*order[:later], place.id, *order[later:]])
    return place, created


def _clean(raw: dict[str, object]) -> dict[str, object]:
    found = ASSIGNED & set(raw)
    if found:
        raise StrategyError(f"{min(found)} is set by the service")
    return raw


def _add(state: Path, group: str, kind: str, raw: dict[str, object], target: Target, intent: str, why: Optional[str]) -> Outcome:
    change = Change()
    place, created = _create(state, kind, _clean(raw), target, change)
    if (companion := place.companion) is not None:
        quote = "\n".join(f"> {line}" if line else ">" for line in intent.splitlines())
        reason = _text(created.get("reason")) if kind == "backlog" else why
        text = f"{quote}\n\n{reason.strip()}\n" if reason and reason.strip() else f"{quote}\n"
        change.companions[companion] = text.encode("utf-8")
    return Outcome({"item": created}, f'{group}: add "{created["title"]}"', change=change)


def _set(state: Path, group: str, kind: str, raw: dict[str, object]) -> Outcome:
    place = _place(state, kind, _text(raw.get("id")), _text(raw.get("goalId")), _text(raw.get("milestoneId")))
    old = _stored(place)
    new = _parse(kind, raw)
    if new.revision != old.revision:
        raise StrategyError(STALE)
    before, after = _dict(old), _dict(new)
    for name in sorted(FIXED):
        if before.get(name) != after.get(name):
            raise StrategyError(f"{name} cannot be changed")
    if {**before, "revision": 0} == {**after, "revision": 0}:
        return Outcome({"skip": "already done", "item": before})
    after["revision"] = old.revision + 1
    change = Change(writes={place.file: _bytes(after)})
    return Outcome({"item": after}, f'{group}: set "{after["title"]}"', change=change)


def _text(value: object) -> Optional[str]:
    return value if isinstance(value, str) else None


def _remove(state: Path, place: Place, change: Change) -> None:
    # A companion the agent never wrote does not exist, and Git would reject it as a pathspec.
    owned = [path for path in place.owned if path.exists()]
    for path in owned:
        _no_links(state, path)
    change.removes.extend(owned)
    _without(change, place, _order(place.order))


def _tasks(milestone: Place) -> Iterator[tuple[Place, Task]]:
    tasks = Place(milestone.state, "task", milestone.goal, milestone.id)
    _no_links(milestone.state, tasks.collection)
    for number in sorted(_open_ids(tasks), key=_task_key):
        place = _place(milestone.state, "task", number, milestone.goal, milestone.id)
        task = _stored(place)
        yield place, task


def _task_drop_reason(place: Place) -> str:
    # The task number and milestone ID survive a change of goal. An add or close
    # marks the boundary if the same task number has been used before.
    pattern = f":(glob)goals/*/milestones/{place.milestone}/tasks/{place.id}.json"
    args = ["-C", str(place.state), "log", "-1", "--format=%s%n%b", "--extended-regexp", '--grep=^goals: (add|drop|close) "', "--", pattern]
    result = run_command("git", args, timeout=GIT_SECONDS)
    if result.exit_code:
        raise StrategyError("task drop reason could not be read from Git")
    subject, _, body = result.output.partition("\n")
    if not subject.startswith('goals: drop "'):
        return ""
    return re.sub(rf"(?:\A|\n\n){_activity.TRAILER_LINE}\Z", "", body.strip()).strip()


def _archive(state: Path, place: Place, old: Any, outcome: str, why: str, link: str, change: Change) -> None:
    now = datetime.now(UTC)
    date = now.date().isoformat()
    if place.kind == "backlog":
        _add_history(state, change, "backlog", [old.id, old.title, date, outcome, why], now)
    else:
        parent = "-"
        if place.kind == "task":
            parent = _stored(_place(state, "milestone", place.milestone, place.goal), missing=f"item {place.milestone} not found").title
        elif place.kind == "milestone":
            parent = _stored(_place(state, "goal", place.goal), missing=f"item {place.goal} not found").title
            for task_place, task in _tasks(place):
                if task.status == "dropped":
                    reason = _task_drop_reason(task_place) or why
                    _add_history(state, change, "goals", [task.id, "task", task.title, old.title, date, "dropped", reason, "-"], now)
        _add_history(state, change, "goals", [old.id, place.kind, old.title, parent, date, outcome, why, link], now)
    _remove(state, place, change)


def _check_children(place: Place, old: Any) -> None:
    folder = place.folder / "milestones"
    if place.kind == "goal" and folder.is_dir() and any(child.is_dir() for child in folder.iterdir()):
        raise StrategyError(f"goal {old.title} has unclosed milestones; close or drop them first")


def _finished_milestone(state: Path, goal: str, name: str) -> None:
    place = _place(state, "milestone", name, goal)
    milestone = _stored(place, missing=f"milestone {name} has no milestone.json")
    if milestone.id != name or milestone.goal_id != goal:
        raise StrategyError(f"milestone {name} does not belong in goal {goal}")
    if milestone.status not in ("done", "dropped"):
        raise StrategyError(f"milestone {milestone.title} is unfinished; finish or drop it first")
    _finished_tasks(place)


def _finished_tasks(milestone: Place) -> None:
    tasks = Place(milestone.state, "task", milestone.goal, milestone.id)
    _no_links(milestone.state, tasks.collection)
    if not tasks.collection.exists():
        return
    if not tasks.collection.is_dir():
        raise StrategyError(f"milestone {milestone.id}: tasks is not a folder")
    try:
        with os.scandir(tasks.collection) as entries:
            paths = sorted(Path(entry.path) for entry in entries)
    except OSError:
        raise StrategyError(f"milestone {milestone.id}: could not list tasks") from None
    for path in paths:
        if not path.match("*.json") or path.name == "order.json":
            continue
        place = _place(milestone.state, "task", path.stem, milestone.goal, milestone.id)
        task = _stored(place)
        if task.id != path.stem or task.goal_id != milestone.goal or task.milestone_id != milestone.id:
            raise StrategyError(f"task {path.stem} does not belong in milestone {milestone.id}")
        if task.status not in ("done", "dropped"):
            raise StrategyError(f"task {task.title} is unfinished; finish or drop it first")


def _check_finished_children(place: Place) -> None:
    # Planned work goes straight to done only when nothing under it, at any depth, is unfinished.
    if place.kind == "milestone":
        _finished_tasks(place)
    elif place.kind == "goal":
        milestones = Place(place.state, "milestone", place.id)
        _no_links(place.state, milestones.collection)
        if milestones.collection.exists() and not milestones.collection.is_dir():
            raise StrategyError(f"goal {place.id}: milestones is not a folder")
        if milestones.collection.is_dir():
            for child in sorted(milestones.collection.iterdir()):
                if child.is_dir():
                    _finished_milestone(place.state, place.id, child.name)


def _move_milestone(place: Place, goal_id: str, change: Change) -> Place:
    state = place.state
    _parent(state, "milestone", goal_id, None)
    destination = _place(state, "milestone", place.id, goal_id)
    _no_links(state, destination.folder)
    if destination.folder.exists():
        raise StrategyError(f"milestone {place.id} already exists in goal {goal_id}")
    for task_place, task in _tasks(place):
        updated = {**_dict(task), "goalId": goal_id, "revision": task.revision + 1}
        change.writes[destination.folder / task_place.file.relative_to(place.folder)] = _bytes(updated)
    _without(change, place, _order(place.order))
    change.move = (place.folder, destination.folder)
    return destination


def _move_candidates(state: Path, kind: str, ident: str) -> Iterator[Place]:
    goals = Place(state, "goal")
    _no_links(state, goals.collection)
    for goal in _open_ids(goals):
        if kind == "milestone":
            yield Place(state, kind, goal, id=ident)
            continue
        milestones = Place(state, "milestone", goal)
        _no_links(state, milestones.collection)
        for milestone in _open_ids(milestones):
            yield Place(state, kind, goal, milestone, ident)


def _move_place(state: Path, kind: str, raw: dict[str, object]) -> Place:
    ident = _text(raw.get("id"))
    if kind == "goal" or "goalId" in raw or "milestoneId" in raw:
        return _place(state, kind, ident, _text(raw.get("goalId")), _text(raw.get("milestoneId")))
    identifier = _check_id(TaskNumber if kind == "task" else TimestampId, ident, "id")
    match = None
    for candidate in _move_candidates(state, kind, identifier):
        _no_links(state, candidate.file)
        if candidate.file.is_file():
            if match is not None:
                raise StrategyError(f"item {identifier} is ambiguous; supply its source parent IDs")
            match = candidate
    if match is None:
        raise StrategyError(f"item {identifier} not found")
    return _place(state, kind, identifier, match.goal, match.milestone)


def _goals_move_source(state: Path, kind: str, raw: dict[str, object]) -> tuple[Place, Any]:
    allowed = {"id", "revision", "status"} | {to_camel(parent) for parent in PARENTS[kind]}
    if raw.get("status") == "waiting":
        allowed.add("waitingOn")
    if extra := raw.keys() - allowed:
        raise StrategyError(f"item.{min(extra)} is not used by move")
    place = _move_place(state, kind, raw)
    old = _stored(place, missing=f"item {place.id} not found")
    try:
        revision = TypeAdapter(Revision).validate_python(raw.get("revision"), strict=True)
    except ValidationError:
        raise StrategyError("item.revision must be a positive integer") from None
    if revision != old.revision:
        raise StrategyError(STALE)
    return place, old


def _check_move_status(kind: str, old_status: str, desired: object) -> None:
    if desired not in MOVES[kind].get(old_status, ()):
        raise StrategyError(f"cannot move {kind} from {old_status} to {desired}")


def _backlog_move_source(state: Path, raw: dict[str, object]) -> tuple[Place, Any]:
    place = _place(state, "backlog", _text(raw.get("id")))
    old = _stored(place)
    parsed = _parse("backlog", raw, status=old.status, waitingOn=None)
    if parsed.revision != old.revision:
        raise StrategyError(STALE)
    _check_move_status("backlog", old.status, raw.get("status"))
    if {**_dict(parsed), "revision": 0} != {**_dict(old), "revision": 0}:
        raise StrategyError("only the status can change with move; use set for other fields")
    return place, old


def _move(state: Path, group: str, kind: str, raw: dict[str, object], why: Optional[str], target: Target) -> Outcome:
    desired = raw.get("status")
    update_waiting = desired == "waiting" and "waitingOn" in raw
    goal_id = None
    if kind == "backlog":
        place, old = _backlog_move_source(state, raw)
    else:
        place, old = _goals_move_source(state, kind, raw)
        if "goal_id" in target.model_fields_set:
            goal_id = _check_id(TimestampId, target.goal_id, "target.goalId")
        if desired != old.status or (goal_id is None and not update_waiting):
            _check_move_status(kind, old.status, desired)
    if desired == "dropped" and not (why and why.strip()):
        raise StrategyError("a reason is required")
    if kind != "backlog" and old.status == "planned" and desired == "done":
        if goal_id not in (None, place.goal):
            raise StrategyError("a milestone cannot move to another goal and finish in the same write")
        _check_finished_children(place)
    change = Change()
    if goal_id in (None, place.goal) and desired == old.status and (not update_waiting or raw["waitingOn"] == old.waiting_on):
        return Outcome({"skip": "already done", "item": _dict(old)})
    if desired == "dropped" and kind in ("goal", "milestone"):
        if goal_id is not None:
            raise StrategyError("a milestone cannot move to another goal and drop in the same write")
        _check_children(place, old)
        _archive(state, place, old, "dropped", why or "", "-", change)
        return Outcome({"id": old.id, "outcome": "dropped"}, f'{group}: drop "{old.title}"', change=change)
    data = {**_dict(old), "status": desired, "revision": old.revision + 1}
    if desired == "waiting":
        if desired != old.status or update_waiting:
            data["waitingOn"] = raw.get("waitingOn")
    else:
        data.pop("waitingOn", None)
    if kind == "milestone" and desired == "done":
        data.pop("stage", None)
    new = _parse(kind, data)
    updated = _dict(new)
    if goal_id is not None and goal_id != place.goal:
        place = _move_milestone(place, goal_id, change)
        updated["goalId"] = goal_id
    change.writes[place.file] = _bytes(updated)
    verb = "drop" if desired == "dropped" else "move"
    return Outcome({"item": updated}, f'{group}: {verb} "{old.title}"', why=why or "" if desired == "dropped" else "", change=change)


def _close(state: Path, group: str, kind: str, raw: dict[str, object], why: Optional[str], history_file: Optional[str]) -> Outcome:
    place = _place(state, kind, _text(raw.get("id")), _text(raw.get("goalId")), _text(raw.get("milestoneId")))
    old = _stored(place)
    if _parse(kind, raw, status=old.status, waitingOn=getattr(old, "waiting_on", None)).revision != old.revision:
        raise StrategyError(STALE)
    if kind != "backlog" and old.status not in ("done", "dropped"):
        raise StrategyError(f"cannot move {kind} from {old.status} to closed")
    if not (why and why.strip()):
        raise StrategyError("a reason is required")
    link = _history_link(state, history_file) if kind in ("goal", "milestone") else "-"
    _check_children(place, old)
    change = Change()
    outcome = "removed" if kind == "backlog" else old.status
    _archive(state, place, old, outcome, why, link, change)
    return Outcome({"id": old.id, "outcome": outcome}, f'{group}: close "{old.title}"', change=change)


def _reorder(state: Path, group: str, kind: str, target: Target) -> Outcome:
    _parent(state, kind, target.goal_id, target.milestone_id)
    place = _place(state, kind, "1" if kind == "task" else "20260101-000000-0000", target.goal_id, target.milestone_id)
    order = target.order or []
    names = {"goal": "goals", "milestone": "milestones", "task": "tasks", "backlog": "backlog"}
    resident = _open_ids(place)
    if len(set(order)) < len(order) or not set(order) <= set(resident) or (kind == "task" and set(order) != set(resident)):
        raise StrategyError(f"invalid order for {names[kind]}")
    if order == _order(place.order):
        return Outcome({"skip": "already done", "order": order})
    if kind == "goal":
        title = "Goals"
    elif kind == "backlog":
        title = "Backlog"
    else:
        title = _stored(_place(state, "goal" if kind == "milestone" else "milestone", target.goal_id if kind == "milestone" else target.milestone_id, target.goal_id)).title
    created = set() if place.order.is_file() else {place.order}
    return Outcome({"order": order}, f'{group}: reorder "{title}"', change=Change(writes={place.order: _bytes_list(order)}, created=created))


def _pick_up(state: Path, raw: dict[str, object], why: Optional[str], target: Target) -> Outcome:
    place = _place(state, "backlog", _text(raw.get("id")))
    old = _stored(place)
    if _parse("backlog", raw).revision != old.revision:
        raise StrategyError(STALE)
    assert target.kind is not None
    fields: dict[str, object] = {"title": target.title or old.title}
    if target.kind != "task" and old.external is not None:
        fields["external"] = _dict(old)["external"]
    change = Change()
    destination, created = _create(state, target.kind, fields, target, change, from_backlog=old.id)
    if (companion := destination.companion) is not None:
        source = place.companion
        assert source is not None
        _no_links(state, source)
        try:
            change.companions[companion] = source.read_bytes()
        except FileNotFoundError:
            change.companions[companion] = b""
        except OSError as error:
            raise StrategyError(f"could not read {source.name}: {error}") from None
    _archive(state, place, old, f"taken into {created['title']}", why or old.reason, "-", change)
    return Outcome({"item": created, "taken": old.id}, f'backlog: pick up "{old.title}"', change=change)


def _check_arguments(group: str, action: str, item: Optional[dict[str, object]], why: Optional[str], target: Target) -> None:
    if (item is None) == (action != "reorder"):
        raise StrategyError("item is not used by reorder" if action == "reorder" else "item is required")
    kind = target.kind
    needed: set[str] = set()
    optional: set[str] = set()
    if group == "goals":
        if kind is None:
            raise StrategyError("target.kind is required")
        needed = {"kind"}
        if action in ("add", "reorder"):
            needed |= PARENTS[kind]
        if action == "add" and kind == "task":
            needed.add("number")
        if action == "reorder":
            needed.add("order")
        if action == "close" and kind in ("goal", "milestone"):
            needed.add("history_file")
        if action == "move" and kind == "milestone":
            optional.add("goal_id")
    elif action == "reorder":
        needed = {"order"}
    elif action == "pick_up":
        if kind is None:
            raise StrategyError("target.kind is required")
        needed = {"kind"} | PARENTS[kind] | ({"number"} if kind == "task" else set())
        optional = {"title"}
    names = {name: to_camel(name) for name in Target.model_fields}
    given = set(target.model_fields_set)
    for name in sorted(needed - given):
        raise StrategyError(f"target.{names[name]} is required")
    for name in sorted(given - needed - optional):
        raise StrategyError(f"target.{names[name]} is not used by {action}")
    if why is not None and action not in ("move", "close", "pick_up") and not (action == "add" and kind in ("goal", "milestone")):
        raise StrategyError(f"why is not used by {action}")


@dataclass
class Files:
    # State-relative paths a change touches.
    created: set[Path]
    rewritten: set[Path]
    removed: set[Path]


@dataclass
class Snapshot:
    state: Path
    files: Files
    hashes: dict[Path, Optional[str]]  # Absolute path to a BLAKE2b digest, or None for absent.


class _ChangedError(Exception):
    def __init__(self, path: Path) -> None:
        super().__init__()
        self.path = path


def _name(state: Path, path: Path) -> str:
    return path.relative_to(state).as_posix()


def _walk(state: Path, folder: Path) -> list[Path]:
    def on_error(error: OSError) -> None:
        raise StrategyError(f"could not read {_name(state, Path(error.filename) if error.filename else folder)}")

    return [Path(root) / name for root, _, names in os.walk(folder, followlinks=False, onerror=on_error) for name in names]


def _trees(change: Change) -> list[Path]:
    return [*change.removes, *([change.move[0]] if change.move else [])]


def change_files(state: Path, change: Change) -> Files:
    destination = change.move[1] if change.move else None
    created = {*change.companions, *change.created, *([destination] if destination else [])}
    # Files under a move destination are checked against their source file.
    rewritten = {path for path in change.writes if path not in created and not (destination and path.is_relative_to(destination))}
    removed: set[Path] = set()
    for tree in _trees(change):
        removed.update(_walk(state, tree) if tree.is_dir() else [tree])
    return Files(*({path.relative_to(state) for path in paths} for paths in (created, rewritten, removed)))


def _refuse_links(state: Path, change: Change, files: Files) -> None:
    trees = _trees(change)
    for path in [*(state / name for names in (files.created, files.rewritten, files.removed) for name in names), *trees]:
        for current in (path, *path.parents):
            if is_reparse(current):
                raise StrategyError("links are not followed")
            if current == state:
                break
    if any(tree.is_dir() and tree_has_reparse(tree) for tree in trees):
        raise StrategyError("links are not followed")


def take_snapshot(state: Path, change: Change) -> Snapshot:
    # Call right after planning, inside the guard: what is hashed here is what each later step must still find.
    files = change_files(state, change)
    _refuse_links(state, change, files)
    hashes = {state / name: _activity.file_digest(state, state / name) for name in files.rewritten | files.removed}
    for name in sorted(files.created):
        if os.path.lexists(state / name):
            raise StrategyError(f"{name.as_posix()} already exists; read it first")
    if change.move:
        source, destination = change.move
        for path in change.writes:
            if path.is_relative_to(destination):
                hashes[path] = hashes.get(source / path.relative_to(destination))
    return Snapshot(state, files, hashes)


def _git(state: Path, arguments: list[str], stdin: Optional[IO[bytes]] = None) -> str:
    try:
        result = run_command("git", ["--literal-pathspecs", "-C", str(state), *arguments], timeout=GIT_SECONDS, stdin=stdin)
    except OSError:
        raise StrategyError("strategy files could not be checked in Git; retry after checking Git") from None
    if result.exit_code:
        raise StrategyError("strategy files could not be checked in Git; retry after checking Git")
    return result.output


def check_saved(state: Path, change: Change, files: Files) -> None:
    # A file Legion deletes must match its blob in the last commit, so Git can bring it back.
    # The folders go to Git, and the file names go through its input, so a large folder fits any command line.
    roots = sorted(_name(state, tree) for tree in _trees(change))
    if not roots:
        return
    tracked: dict[str, str] = {}
    for entry in _git(state, ["ls-tree", "-r", "-z", "HEAD", "--", *roots]).split("\0"):
        if entry:
            meta, _, name = entry.partition("\t")
            tracked[name] = meta.split()[2]
    names = sorted(path.as_posix() for path in files.removed)
    # The file list goes to Git one name per line. Legion never creates a name with a line break.
    if any("\n" in name or "\r" in name for name in names):
        raise StrategyError("a file name under the state folder contains a line break; rename it first")
    for name in sorted(set(names) ^ set(tracked)):
        raise StrategyError(f"commit or restore {name} first")
    staged = _git(state, ["diff", "--cached", "--relative", "--name-only", "-z", "--", *roots]).split("\0")
    for name in staged:
        if name:
            raise StrategyError(f"commit or unstage {name} first")
    with tempfile.TemporaryFile() as listing:
        # Git reads these names from the repository root, so they are absolute.
        listing.write("\n".join(str(state / name) for name in names).encode("utf-8"))
        listing.seek(0)
        blobs = _git(state, ["hash-object", "--stdin-paths"], listing).splitlines()
    if len(blobs) != len(names):
        raise StrategyError("strategy files could not be checked in Git; retry after checking Git")
    for name, blob in zip(names, blobs, strict=True):
        if tracked[name] != blob:
            raise StrategyError(f"commit or restore {name} first")


def _verifier(snapshot: Snapshot, path: Path) -> Callable[[], bool]:
    def check() -> bool:
        if _activity.file_digest(snapshot.state, path) != snapshot.hashes.get(path):
            raise _ChangedError(path)
        return True

    return check


def _check_tree(snapshot: Snapshot, tree: Path) -> None:
    if tree_has_reparse(tree):
        raise _ChangedError(tree)
    expected = {path: digest for path, digest in snapshot.hashes.items() if path.is_relative_to(tree)}
    found = {path: _activity.file_digest(snapshot.state, path) for path in _walk(snapshot.state, tree)}
    if found != expected:
        raise _ChangedError(min(path for path, _ in set(found.items()) ^ set(expected.items())))


def _remove_tree(snapshot: Snapshot, tree: Path, done: list[Path]) -> None:
    # Only verified files are deleted, one by one. A folder that still holds anything else stays, with that file.
    _check_tree(snapshot, tree)
    for path in _walk(snapshot.state, tree):
        _remove_path(snapshot, path, done)
    for root, _, _ in os.walk(tree, topdown=False):
        try:
            Path(root).rmdir()
        except OSError:
            raise _ChangedError(next(Path(root).iterdir(), Path(root))) from None


def _remove_path(snapshot: Snapshot, path: Path, done: list[Path]) -> None:
    if path.is_dir():
        _remove_tree(snapshot, path, done)
        return
    if _activity.file_digest(snapshot.state, path) != snapshot.hashes.get(path):
        raise _ChangedError(path)
    path.unlink(missing_ok=True)
    done.append(path)


def apply_change(change: Change, snapshot: Snapshot) -> None:
    # Each file is checked again right before its own change. A mismatch stops the write and leaves what is done in place.
    done: list[Path] = []
    try:
        if change.move is not None:
            source, destination = change.move
            _check_tree(snapshot, source)
            if os.path.lexists(destination):
                raise _ChangedError(destination)
            destination.parent.mkdir(parents=True, exist_ok=True)
            source.rename(destination)
            done.append(destination)
        for path, data in change.companions.items():
            path.parent.mkdir(parents=True, exist_ok=True)
            with path.open("xb") as file:
                file.write(data)
            done.append(path)
        for path, data in change.writes.items():
            atomic_write_bytes(path, data, verify=_verifier(snapshot, path))
            done.append(path)
        for path in change.removes:
            _remove_path(snapshot, path, done)
    except (_ChangedError, OSError) as error:
        if isinstance(error, _ChangedError):
            message = f"changed while Legion was writing: {_name(snapshot.state, error.path)}; nothing was committed"
        else:
            message = f"strategy change could not be written: {error}"
        if done:
            message += f"; already written: {', '.join(_name(snapshot.state, path) for path in done)}"
        if change.move is not None and change.move[1] in done:
            source, destination = (_name(snapshot.state, path) for path in change.move)
            message += f"; the move from {source} to {destination} stopped half way. Keep your edits, reconcile the move against the state Git history, then retry"
        raise StrategyError(message) from None


def _planned_files(state: Path, change: Change, snapshot: Snapshot) -> list[str]:
    # Every file the change writes, creates, deletes or moves: never a folder, so a file saved meanwhile is not collected.
    paths = {*change.writes, *change.companions, *(state / name for name in snapshot.files.removed)}
    if change.move:
        source, destination = change.move
        paths.update(destination / path.relative_to(source) for path in list(paths) if path.is_relative_to(source))
    return sorted(path.relative_to(state).as_posix() for path in paths)


def _publish(state: Path, change: Change, snapshot: Snapshot, subject: str, why: str, tag: str) -> None:
    message = ["-m", subject, *(["-m", why] if why else []), "-m", f"{_activity.TRAILER}: {tag}"]
    names = _planned_files(state, change, snapshot)
    # Git reads the file names from its input, one per line, so a large folder fits any command line.
    for arguments in (["add", "-A"], ["commit", "--quiet", *message]):
        with tempfile.TemporaryFile() as listing:
            listing.write("\n".join(names).encode("utf-8"))
            listing.seek(0)
            result = run_command("git", ["--literal-pathspecs", "-C", str(state), *arguments, "--pathspec-from-file=-"], timeout=GIT_SECONDS, stdin=listing)
        if result.exit_code:
            raise StrategyError("strategy change could not be committed; retry after checking Git")


def plan_write(
    state: Path,
    group: Literal["goals", "backlog"],
    action: BacklogAction,
    item: Optional[dict[str, object]] = None,
    why: Optional[str] = None,
    target: Optional[Target] = None,
    intent: Optional[str] = None,
) -> Outcome:
    # Decides one change from the stored state and the request, without writing or committing it.
    target = target or Target()
    _check_arguments(group, action, item, why, target)
    kind = target.kind if group == "goals" else "backlog"
    assert kind is not None or action == "pick_up"
    shaped = (intent or "").strip()
    if action == "add" and kind != "task":
        if not shaped:
            raise StrategyError("pass the owner's shaped words in intent")
    elif intent is not None:
        raise StrategyError("intent is only used when adding a backlog item, goal or milestone")
    raw = item or {}
    if action == "add":
        assert kind is not None
        return _add(state, group, kind, raw, target, shaped, why)
    if action == "set":
        assert kind is not None
        return _set(state, group, kind, raw)
    if action == "move":
        assert kind is not None
        return _move(state, group, kind, raw, why, target)
    if action == "close":
        assert kind is not None
        return _close(state, group, kind, raw, why, target.history_file)
    if action == "reorder":
        assert kind is not None
        return _reorder(state, group, kind, target)
    return _pick_up(state, raw, why, target)


def _tag_refusal(conflicts: dict[str, str | None]) -> StrategyError:
    oldest = min((tag for tag in conflicts.values() if tag is not None and _activity.TAG_PATTERN.fullmatch(tag)), default=None)
    lines = [f"{path} (you saw {tag if tag is not None else 'no tag'})" for path, tag in sorted(conflicts.items())]
    hint = f"read the log from {oldest}" if oldest else "read fresh"
    return StrategyError("\n".join(["changed since you read it:", *lines, hint]))


def _check_tags(current: _activity.StrategySession, snapshot: Snapshot, change: Change, tags: dict[str, str]) -> None:
    files = snapshot.files
    existing = {path for path in files.rewritten | files.removed if snapshot.hashes[current.state / path] is not None}
    orders = {path for path in files.created | files.rewritten if path.name == "order.json"}
    guarded = {path for path in existing | orders if not path.is_relative_to("history")}
    current_tags = current.tags_for(path.as_posix() for path in guarded)
    roots = _trees(change)
    conflicts: dict[str, str | None] = {}
    missing: list[str] = []
    for path in sorted(guarded):
        name = path.as_posix()
        seen = tags.get(name)
        if seen is None:
            absolute = current.state / path
            if any(root != absolute and absolute.is_relative_to(root) for root in roots):
                conflicts[name] = None
            else:
                missing.append(name)
        elif path in existing:
            if seen == "none" or seen != current_tags[name]:
                conflicts[name] = seen
        elif seen != "none":
            conflicts[name] = seen
    if conflicts:
        raise _tag_refusal(conflicts)
    if missing:
        raise StrategyError(f"read {missing[0]} first")


def write(
    repo: Path,
    group: Literal["goals", "backlog"],
    action: BacklogAction,
    item: Optional[dict[str, object]] = None,
    why: Optional[str] = None,
    target: Optional[Target] = None,
    *,
    intent: Optional[str] = None,
    tags: dict[str, str],
    home: Path | None = None,
) -> dict[str, object]:
    home = legion_home(selected_home(home))
    with _activity.session(repo, home, operation="write") as current:
        if group == "goals" and action == "pick_up":
            raise StrategyError("pick_up is only used for backlog items")
        state = current.state
        try:
            outcome = plan_write(state, group, action, item, why, target, intent)
        except StrategyError as error:
            if tags and str(error) == STALE:
                # Planning stopped before there was a file list. Compare only supplied real tags.
                latest = current.tags_for(tags)
                conflicts: dict[str, str | None] = {path: tag for path, tag in tags.items() if _activity.TAG_PATTERN.fullmatch(tag) and tag != latest[path]}
                if conflicts:
                    raise _tag_refusal(conflicts) from None
            raise
        change = outcome.change
        if outcome.subject:
            snapshot = take_snapshot(state, change)
            _check_tags(current, snapshot, change, tags)
            check_saved(state, change, snapshot.files)
            tag, hashes = current.begin_write(outcome.subject, change, snapshot)
            apply_change(change, snapshot)
            _publish(state, change, snapshot, outcome.subject, outcome.why, tag)
            current.record_write(hashes)
            outcome.result["tags"] = dict.fromkeys(hashes, tag)
        if change.companions:
            outcome.result["markdown"] = str(next(iter(change.companions)))
        return outcome.result
