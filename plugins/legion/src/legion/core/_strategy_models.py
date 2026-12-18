# Work items under .legion/state: goals, milestones, tasks and backlog items, and what the read commands print.
# Stored files hold only the fields of the item itself; children and order fields are filled in when an item is read.

from datetime import UTC, datetime
from typing import (
    Annotated,
    Literal,
    Optional,
    Union,
)

from pydantic import (
    AfterValidator,
    BaseModel,
    ConfigDict,
    Field,
    model_validator,
)
from pydantic.alias_generators import to_camel

TITLE_LIMIT = 60
TIMESTAMP_ID_PATTERN = r"\d{8}-\d{6}-[0-9a-f]{4}"
TASK_NUMBER_PATTERN = r"[1-9][0-9]*(\.[1-9][0-9]*)*"


def _timestamp_id(value: str) -> str:
    try:
        datetime.strptime(value[:15], "%Y%m%d-%H%M%S").replace(tzinfo=UTC)
    except ValueError:
        raise ValueError("the id must start with a UTC date and time") from None
    return value


# Goals, milestones and backlog items: UTC YYYYMMDD-HHMMSS, a hyphen and four lowercase hex digits.
TimestampId = Annotated[str, Field(pattern=f"^{TIMESTAMP_ID_PATTERN}$"), AfterValidator(_timestamp_id)]
# A task keeps its plan number: 1, 2, 2.1.
TaskNumber = Annotated[str, Field(pattern=f"^{TASK_NUMBER_PATTERN}$")]
TaskKey = Annotated[str, Field(pattern=f"^{TIMESTAMP_ID_PATTERN}/{TASK_NUMBER_PATTERN}$"), AfterValidator(_timestamp_id)]
# One line with at least one visible character.
Title = Annotated[str, Field(min_length=1, max_length=TITLE_LIMIT, pattern=r"^[^\r\n]*[^\s][^\r\n]*$")]
Revision = Annotated[int, Field(ge=1)]
Words = Annotated[str, Field(min_length=1)]
# A change tag: 10 base36 characters, the local time in microseconds.
TAG_REGEX = r"[0-9a-z]{10}"
Tag = Annotated[str, Field(pattern=f"^{TAG_REGEX}$")]

WorkStatus = Literal["planned", "active", "waiting", "paused", "done", "dropped"]
MilestoneStage = Literal[
    "Research",
    "Design questions",
    "Spec",
    "Plan draft",
    "Plan dry-run",
    "Rulings",
    "Tasks",
    "Milestone gate",
    "Gate fixes",
    "Performance check",
    "Playground",
    "Rethink",
    "Simplify",
    "Judge",
    "Reflect",
    "Close-out",
]
TaskStatus = Literal["planned", "active", "waiting", "done", "dropped"]
BacklogStatus = Literal["open", "planned"]


class _Model(BaseModel):
    model_config = ConfigDict(extra="forbid", alias_generator=to_camel, populate_by_name=True)


class External(_Model):
    provider: Words
    id: Words
    url: Optional[Words] = None


class _Item(_Model):
    title: Title
    revision: Revision

    # Position is kept in the status; the reason exists exactly while the item waits.
    @model_validator(mode="after")
    def _waiting_reason(self) -> "_Item":
        waiting = getattr(self, "status", None) == "waiting"
        reason = getattr(self, "waiting_on", None)
        if waiting and not (reason and reason.strip()):
            raise ValueError("waitingOn is required while waiting")
        if not waiting and reason is not None:
            raise ValueError("waitingOn is only allowed while waiting")
        return self


class Task(_Item):
    id: TaskNumber
    status: TaskStatus
    waiting_on: Optional[Words] = None
    from_backlog: Optional[TimestampId] = None
    goal_id: TimestampId
    milestone_id: TimestampId


class _ItemWithExternal(_Item):
    external: Optional[External] = None


class Milestone(_ItemWithExternal):
    id: TimestampId
    status: WorkStatus
    stage: Optional[MilestoneStage] = None
    waiting_on: Optional[Words] = None
    from_backlog: Optional[TimestampId] = None
    goal_id: TimestampId
    # Filled in on read. None: not loaded here. []: loaded and empty.
    tasks: Optional[list[Task]] = None
    task_order: Optional[list[TaskNumber]] = None
    # Show only: done, current, 1, 2 for the order after the current one, or - when not ordered.
    queue: Optional[str] = None

    @model_validator(mode="after")
    def _stage_status(self) -> "Milestone":
        if self.stage is not None and self.status in ("planned", "done", "dropped"):
            raise ValueError("stage is only allowed on active, waiting or paused milestones")
        return self


class Goal(_ItemWithExternal):
    id: TimestampId
    status: WorkStatus
    waiting_on: Optional[Words] = None
    from_backlog: Optional[TimestampId] = None
    milestones: Optional[list[Milestone]] = None
    milestone_order: Optional[list[TimestampId]] = None


class BacklogItem(_ItemWithExternal):
    id: TimestampId
    status: BacklogStatus
    origin: Words
    reason: Words


# One row of the history index: what an item became when it left the active state.
class ClosedItem(_Model):
    id: str
    kind: Literal["goal", "milestone", "task", "backlog"]
    title: str
    date: Annotated[str, Field(pattern=r"^\d{4}-\d{2}-\d{2}$")]
    outcome: str
    why: str


# Reads of a tracked repository also say the tag of each state file read (`none`: the file does not exist) and whether
# an interrupted write blocks tags. Members and linked worktrees get no tags.
class _Tagged(_Model):
    tags: dict[str, Union[Tag, Literal["none"]]]
    interrupted: Optional[str]


class GoalList(_Tagged):
    goals: list[Goal]
    goal_order: list[TimestampId]
    counts: dict[str, int]
    closed: list[ClosedItem]
    problems: list[str]


class GoalShow(_Tagged):
    goal: Optional[Goal]
    closed: Optional[ClosedItem]
    counts: dict[str, int]
    problems: list[str]


class BacklogList(_Tagged):
    items: list[BacklogItem]
    order: list[TimestampId]
    counts: dict[str, int]
    closed: list[ClosedItem]
    problems: list[str]


# One change in the activity log; `by` is empty when no Guardian is known or the change was made outside Legion.
class ActivityEntry(BaseModel):
    tag: Tag
    by: str
    what: str
    files: list[str]


class ActivityLog(_Model):
    entries: list[ActivityEntry]
    interrupted: Optional[str]
