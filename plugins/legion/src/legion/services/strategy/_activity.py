# The strategy activity store, held under the repository guard.

import hashlib
import os
import re
import time
from collections.abc import Iterable, Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path
from typing import Annotated, Literal, TYPE_CHECKING

from pydantic import BaseModel, Field, ValidationError

from legion.core._atomic_write import atomic_write_bytes, retry_busy
from legion.core._home import (
    is_reparse,
    legion_home,
    resolve_directory,
)
from legion.core._run import RunResult, is_member
from legion.core._strategy_models import (
    ActivityEntry,
    ActivityLog,
    BacklogList,
    GoalList,
    GoalShow,
    TAG_REGEX,
    Tag,
)
from legion.services.repository import _guard, _repository
from legion.services.repository._repository import (
    RepositoryError,
    code_root,
    git,
    repository_mode,
)
from legion.services.strategy import _read
from legion.services.strategy._read import StrategyError, StrategySummary

if TYPE_CHECKING:
    from legion.services.strategy._write import Change, Snapshot

LOG_SIZE = 1000
LOST = "Legion's tag record is missing or unreadable; run legion repair"
NO_EVIDENCE = "no usable tag evidence; restore head.json or an intact activity.json, or remove damaged activity.json and activity.json.bad"
BUSY = "activity log busy; try again"
TAG_PATTERN = re.compile(TAG_REGEX)
TRAILER = "Legion-Tag"
TRAILER_LINE = rf"{TRAILER}: [0-9a-z]{{10}}"
TRAILER_FORMAT = f"--format=%(trailers:key={TRAILER},valueonly)"
DIGITS = "0123456789abcdefghijklmnopqrstuvwxyz"


def issue_tag(last: str) -> str:
    return _encode_tag(max(time.time_ns() // 1000, int(last or "0", 36) + 1))


def _encode_tag(number: int) -> str:
    digits = ""
    while number:
        number, digit = divmod(number, 36)
        digits = DIGITS[digit] + digits
    return digits.zfill(10)


class Pending(ActivityEntry):
    def message(self) -> str:
        by = f" {self.by}" if self.by else ""
        return f"an earlier write was interrupted: {self.tag}{by} {self.what}\nfiles: {', '.join(self.files)}\nrepair these files from the state Git history, then run legion repair"


class Head(BaseModel):
    last: Literal[""] | Tag
    pending: Pending | None


class FileRow(BaseModel):
    tag: Tag
    hash: Annotated[str, Field(pattern=r"^b2:[0-9a-f]{32}$")]


class Activity(BaseModel):
    files: dict[str, FileRow]
    entries: list[ActivityEntry]

    def newest(self) -> str:
        return self.entries[-1].tag if self.entries else ""

    def append(self, entry: ActivityEntry, hashes: dict[str, str]) -> None:
        for name in entry.files:
            if name in hashes:
                self.files[name] = FileRow(tag=entry.tag, hash=hashes[name])
            else:
                self.files.pop(name, None)
        self.entries = [*self.entries[-(LOG_SIZE - 1) :], entry]


def bytes_digest(data: bytes) -> str:
    return f"b2:{hashlib.blake2b(data, digest_size=16).hexdigest()}"


def file_digest(state: Path, path: Path) -> str | None:
    try:
        return bytes_digest(path.read_bytes())
    except FileNotFoundError:
        return None
    except OSError:
        raise StrategyError(f"could not read {path.relative_to(state).as_posix()}") from None


def _read_state(state: Path) -> _read.StateFiles:
    # Every state file's bytes (and every folder), read once; hashes, tags and parsed data all come from these.
    def unreadable(error: OSError) -> None:
        name = Path(error.filename or state).relative_to(state).as_posix()
        raise StrategyError(f"could not read {name}")

    files: dict[str, bytes] = {}
    folders: set[str] = set()
    for root, dirs, names in os.walk(state, followlinks=False, onerror=unreadable):
        folder = Path(root)
        prefix = "" if folder == state else folder.relative_to(state).as_posix() + "/"
        dirs[:] = [name for name in dirs if name != ".git" and not is_reparse(folder / name)]
        folders.update(prefix + name for name in dirs)
        for name in names:
            path = folder / name
            if name == ".git" or is_reparse(path):
                continue
            try:
                files[prefix + name] = path.read_bytes()
            except FileNotFoundError:
                continue
            except OSError:
                raise StrategyError(f"could not read {prefix + name}") from None
    return files, folders


def _hashes(files: dict[str, bytes]) -> dict[str, str]:
    return {name: bytes_digest(data) for name, data in files.items()}


def _no_links(*paths: Path) -> None:
    if any(is_reparse(path) for path in paths):
        raise StrategyError("links are not followed")


def _head_path(guard: Path) -> Path:
    path = guard.parent / "legion/head.json"
    _no_links(path.parent, path)
    return path


def _read_head(path: Path) -> Head | None:
    try:
        return Head.model_validate_json(retry_busy(path.read_bytes, _busy_error))
    except FileNotFoundError:
        return None


def _busy_error(error: OSError) -> OSError | StrategyError:
    if isinstance(error, FileNotFoundError):
        return error
    if isinstance(error, PermissionError):
        return StrategyError(BUSY)
    return StrategyError(f"could not access the activity store: {error}")


def _save(path: Path, value: BaseModel) -> None:
    retry_busy(lambda: atomic_write_bytes(path, value.model_dump_json().encode()), _busy_error)


def newest_tag(repo: Path) -> str | None:
    # A read-only look at the head record: it creates no folder and takes no guard.
    try:
        head = _read_head(_head_path(_guard.guard_path(repo)))
    except ValidationError:
        raise StrategyError(LOST) from None
    return head.last if head is not None and head.pending is None and head.last else None


def clear_dismissed_pending(guard: Path) -> None:
    path = _head_path(guard)
    try:
        head = _read_head(path)
    except (OSError, ValidationError):
        return  # Preserve the lost head and its date for repair.
    if head is not None and head.pending:
        _save(path, Head(last=head.last, pending=None))


def _trailer_tags(state: Path, *, latest: bool = False) -> Iterator[str]:
    limit = ["-1", f"--grep=^{TRAILER_LINE}$", "--extended-regexp"] if latest else []
    try:
        output = git(state, "log", *limit, TRAILER_FORMAT, "--", ".", failure="could not read strategy tags from Git")
    except RepositoryError:
        if not _unborn(state):
            raise
        return iter(())  # A branch with no commit has no trailers.
    return (line for line in output.split() if len(line) == 10 and all(digit in DIGITS for digit in line))


def _unborn(state: Path) -> bool:
    # HEAD names a branch, and Git confirms that branch ref is missing (exit 1). Any other failure is not "unborn".
    def run(*arguments: str) -> RunResult:
        return _repository.run_command("git", ["--literal-pathspecs", "-C", str(state), *arguments])

    head = run("symbolic-ref", "--quiet", "HEAD")
    return head.exit_code == 0 and run("show-ref", "--verify", "--quiet", head.output.strip()).exit_code == 1


def _dirty_path(state: Path) -> str:
    status = git(state, "status", "--porcelain=v1", "-z", "--untracked-files=all", "--", ".", failure="could not check the state checkout")
    return status[3:].partition("\0")[0]


@dataclass
class StrategySession:
    state: Path
    head_path: Path
    log_path: Path
    head: Head
    activity: Activity | None
    interrupted: str = ""
    corrupt_log: bool = False
    state_files: _read.StateFiles | None = None  # What the last scan read and hashed.
    author: str = ""  # The Guardian whose receipt authorized this write.

    def save_head(self, last: str, pending: Pending | None = None) -> None:
        head = Head(last=last, pending=pending)
        _save(self.head_path, head)
        self.head = head

    def recovery_floor(self) -> str:
        trailer = max(_trailer_tags(self.state), default="")
        if self.activity is None:
            return trailer
        row_tag = max((row.tag for row in self.activity.files.values()), default="")
        return max(trailer, self.activity.newest(), row_tag)

    def next_tag(self) -> str:
        trailer = max(_trailer_tags(self.state, latest=True), default="")
        logged = self.activity.newest() if self.activity is not None else ""
        return issue_tag(max(self.head.last, trailer, logged))

    def tags_for(self, names: Iterable[str]) -> dict[str, str]:
        # An interrupted write blocks every tag; a file the table does not know has no tag yet.
        if self.interrupted:
            return {}
        rows = {os.path.normcase(name): row.tag for name, row in self.activity.files.items()} if self.activity is not None else {}
        return {name: rows.get(os.path.normcase(name), "none") for name in names}

    def entries_from(self, since: str) -> list[ActivityEntry]:
        if not (since == "none" or TAG_PATTERN.fullmatch(since)):
            raise StrategyError("since must be a tag or none")
        entries = self.activity.entries if self.activity is not None else []
        # An interrupted store can still lack a log; any other missing or older log means the cursor is stale.
        if since == "none" or (entries and since < entries[0].tag) or not (entries or self.interrupted):
            raise StrategyError(f"read fresh: {since} is no longer in the activity log")
        return [entry for entry in entries if entry.tag >= since]

    def begin_write(self, what: str, change: "Change", snapshot: "Snapshot") -> tuple[str, dict[str, str]]:
        assert self.activity is not None
        hashes = {path.relative_to(self.state).as_posix(): bytes_digest(data) for path, data in (change.companions | change.writes).items()}
        removed = snapshot.files.removed
        for path in sorted(snapshot.files.rewritten | removed):
            name = path.as_posix()
            digest = snapshot.hashes[self.state / path]
            row = self.activity.files.get(name)
            if digest != (row.hash if row else None):
                raise StrategyError(f"{name} changed between scan and write; try again")
            if change.move and path in removed and digest is not None:
                source, destination = change.move
                absolute = self.state / path
                if absolute.is_relative_to(source):
                    moved = (destination / absolute.relative_to(source)).relative_to(self.state).as_posix()
                    hashes.setdefault(moved, digest)
        files = sorted(hashes.keys() | {path.as_posix() for path in removed})
        tag = self.next_tag()
        self.save_head(tag, Pending(tag=tag, by=self.author, what=what, files=files))
        return tag, hashes

    def record_write(self, hashes: dict[str, str]) -> None:
        assert self.head.pending is not None
        self.append(ActivityEntry.model_validate(self.head.pending.model_dump()), hashes)
        self.save_head(self.head.last)

    def append(self, entry: ActivityEntry, hashes: dict[str, str]) -> None:
        if self.activity is None:
            self.activity = Activity(files={}, entries=[])
        self.activity.append(entry, hashes)
        _save(self.log_path, self.activity)

    def scan(self) -> None:
        self.state_files = _read_state(self.state)
        hashes = _hashes(self.state_files[0])
        rows = self.activity.files if self.activity is not None else {}
        missing = self.activity is None
        changed = sorted(name for name in hashes.keys() | rows.keys() if name not in rows or hashes.get(name) != rows[name].hash)
        if not (missing or changed):
            return
        tag = self.next_tag()
        if self.corrupt_log:
            bad = self.log_path.with_suffix(".json.bad")
            # Windows rename requires an absent destination.
            retry_busy(lambda: bad.unlink(missing_ok=True), _busy_error)
            retry_busy(lambda: self.log_path.rename(bad), _busy_error)
            self.corrupt_log = False
        self.save_head(tag, self.head.pending)
        self.append(ActivityEntry(tag=tag, by="", what="log started" if missing else "changed outside Legion", files=changed), hashes)


def _load_session(state: Path, guard: Path, temp: Path, *, repair: bool) -> StrategySession:
    head_path, log_path = _head_path(guard), temp / "activity.json"
    _no_links(log_path)
    try:
        head = _read_head(head_path)
        unreadable = False
    except ValidationError:
        head, unreadable = None, True
    activity, corrupt = None, False
    try:
        activity = Activity.model_validate_json(retry_busy(log_path.read_bytes, _busy_error))
    except FileNotFoundError:
        pass
    except ValidationError:
        corrupt = True
    current = StrategySession(state, head_path, log_path, head or Head(last="", pending=None), activity, corrupt_log=corrupt)
    if unreadable:
        current.interrupted = LOST
    elif current.head.pending is not None:
        current.interrupted = current.head.pending.message()
    elif head is None:
        last = current.recovery_floor()
        damaged_log = corrupt or os.path.lexists(log_path.with_suffix(".json.bad"))
        if _dirty_path(state) or (not last and damaged_log) or (repair and last):
            current.interrupted = LOST
        elif not repair:
            current.save_head(last)
    return current


class UntrackedError(StrategyError):
    # A read outside a tracked main checkout: it stays untagged and unguarded.
    pass


MEMBER_REFUSAL = {"write": "write strategy items", "repair": "repair", "read": "read strategy items", "activity": "read the activity log"}
LINKED_REFUSAL = {
    "write": "roadmap writes run only in the main checkout",
    "repair": "repair runs only in the main checkout",
    "activity": "activity runs only in the main checkout",
}


def _open(
    repo: Path,
    home: Path | None,
    guard: Path,
    operation: Literal["write", "repair", "read", "activity", "note"],
) -> StrategySession:
    legion = repo / ".legion"
    state, temp = legion / "state", legion / "temp"
    _no_links(legion, state, temp)
    if repository_mode(repo) == "none":  # Dismiss can remove the scaffold while a caller waits for the guard.
        error = UntrackedError if operation in ("read", "note") else StrategyError
        raise error("this repository is not orchestrated")
    author = _repository.require_guardian(repo, legion_home(home)).guardian if operation in ("write", "repair") else ""
    current = _load_session(state, guard, temp, repair=operation == "repair")
    current.author = author
    if operation != "repair" and not current.interrupted:
        current.scan()
    if operation == "write" and current.interrupted:
        raise StrategyError(current.interrupted)
    return current


def note(repo: Path, home: Path, guard: Path, what: str, by: str) -> str | None:
    # The caller already holds the repository guard.
    try:
        if _guard.linked_worktree(repo):
            return None
        current = _open(repo, home, guard, "note")
        if current.interrupted:
            return None
        tag = current.next_tag()
        current.save_head(tag)
        current.append(ActivityEntry(tag=tag, by=by, what=what, files=[]), {})
    except UntrackedError:
        return None
    except (StrategyError, OSError, RepositoryError) as error:
        return f"activity log not updated: {error}"
    return None


@contextmanager
def session(
    repo: Path,
    home: Path | None,
    *,
    operation: Literal["write", "repair", "read", "activity"],
    resolved: bool = False,
) -> Iterator[StrategySession]:
    if is_member(os.environ):
        raise StrategyError(f"Legion members cannot {MEMBER_REFUSAL[operation]}")

    # `resolved`: the caller already holds the checkout's code root.
    quiet = operation == "read"

    def refuse(message: str) -> StrategyError:
        return UntrackedError(message) if quiet else StrategyError(message)

    try:
        repo = repo if resolved else code_root(resolve_directory(repo))
    except (OSError, RepositoryError, RuntimeError):
        raise refuse("this repository is not orchestrated") from None
    try:
        if _guard.linked_worktree(repo):
            raise refuse(LINKED_REFUSAL.get(operation, ""))
        # An ordinary Git repository, or one with copied or ignored scaffold files, never reaches the guard.
        if repository_mode(repo) == "none":
            raise refuse("this repository is not orchestrated")
        with _guard.guard(repo) as guard:
            yield _open(repo, home, guard, operation)
    except _guard.GuardBusyError:
        raise StrategyError("strategy is busy; try again") from None
    except UntrackedError:
        raise
    except (OSError, RepositoryError) as error:
        raise StrategyError(str(error)) from None


def repair(repo: Path, home: Path) -> str:
    with session(repo, home, operation="repair") as current:
        # Both recoveries need the state folder reconciled with Git first: commit or restore what the write left.
        if (current.interrupted == LOST or current.head.pending is not None) and (dirty := _dirty_path(current.state)):
            raise StrategyError(f"commit or restore {dirty} first")
        if current.interrupted == LOST:
            try:
                date = current.head_path.stat().st_mtime_ns // 1000 + 1_000_000
            except FileNotFoundError:
                date = 0
            last = current.recovery_floor()
            if date > 0:
                last = max(last, _encode_tag(date))
            if not last:
                raise StrategyError(NO_EVIDENCE)
            current.save_head(last)
            current.scan()
            return "repaired: rebuilt the tag record"

        pending = current.head.pending
        if pending is None:
            return "skip: repair (already done)"
        if current.activity is not None and current.activity.entries and current.activity.entries[-1].tag == pending.tag:
            current.save_head(current.head.last)
            return f"repaired: write {pending.tag} was already complete"
        restart_log = current.activity is None
        if restart_log:
            current.scan()
            count = len(current.activity.files) if current.activity is not None else 0
        else:
            tag = current.next_tag()
            current.save_head(tag, pending)
            current.append(ActivityEntry(tag=tag, by=current.author, what="repaired by hand", files=pending.files), _hashes(_read_state(current.state)[0]))
            count = len(pending.files)
        current.save_head(current.head.last)
        if not restart_log:
            current.scan()
        return f"repaired: {count} files retagged"


# Reads. The reader and its tags come from one session and one set of bytes, so a tag is always the version of
# exactly what the caller got.
@contextmanager
def _read_session(repo: Path, *, resolved: bool = False) -> Iterator[StrategySession | None]:
    # Linked worktrees and unorchestrated folders read without a guard or tags.
    try:
        with session(repo, None, operation="read", resolved=resolved) as current:
            yield current
    except UntrackedError:
        yield None


def _tagged[Tagged: (GoalList, GoalShow, BacklogList)](report: Tagged, current: StrategySession | None, files: Iterable[str]) -> Tagged:
    if current is None:
        return report
    return report.model_copy(update={"tags": current.tags_for(files), "interrupted": current.interrupted or None})


def _state_of(current: StrategySession | None) -> _read.StateFiles | None:
    return current.state_files if current is not None else None


def _repo_of(repo: Path, current: StrategySession | None) -> Path:
    return current.state.parents[1] if current is not None else repo


def goals_list_files(report: GoalList) -> list[str]:
    files = ["goals/order.json"]
    for goal in report.goals:
        base = f"goals/{goal.id}"
        files += [f"{base}/goal.json", f"{base}/milestones/order.json"]
        for milestone in goal.milestones or []:
            folder = f"{base}/milestones/{milestone.id}"
            files += [f"{folder}/milestone.json", f"{folder}/tasks/order.json"]
            files += [f"{folder}/tasks/{task.id}.json" for task in milestone.tasks or []]
    return files


def backlog_list_files(report: BacklogList) -> list[str]:
    return ["backlog/order.json", *(f"backlog/{item.id}.json" for item in report.items)]


def goal_show_files(current: StrategySession, report: GoalShow) -> list[str]:
    # Every scanned file under the goal, including tasks the output hides, plus the order files a write would need.
    if report.goal is None or current.state_files is None:
        return []
    base = f"goals/{report.goal.id}"
    files = sorted(name for name in current.state_files[0] if os.path.normcase(name).startswith(os.path.normcase(base + "/")))
    files.append(f"{base}/milestones/order.json")
    files += [f"{base}/milestones/{milestone.id}/tasks/order.json" for milestone in report.goal.milestones or []]
    return files


def goals_list(repo: Path, all_items: bool = False) -> GoalList:
    with _read_session(repo) as current:
        report = _read.goals_list(_repo_of(repo, current), all_items, _state_of(current))
        return _tagged(report, current, goals_list_files(report))


def goals_show(repo: Path, reference: str, all_items: bool = False) -> GoalShow:
    with _read_session(repo) as current:
        report = _read.goals_show(_repo_of(repo, current), reference, all_items, _state_of(current))
        return _tagged(report, current, goal_show_files(current, report) if current else [])


def backlog_list(repo: Path, all_items: bool = False) -> BacklogList:
    with _read_session(repo) as current:
        report = _read.backlog_list(_repo_of(repo, current), all_items, _state_of(current))
        return _tagged(report, current, backlog_list_files(report))


def backlog_show(repo: Path, identifier: str, all_items: bool = False) -> BacklogList:
    with _read_session(repo) as current:
        report = _read.backlog_show(_repo_of(repo, current), identifier, all_items, _state_of(current))
        companion = f"backlog/{identifier}.md"
        has_companion = current is not None and current.tags_for([companion]).get(companion, "none") != "none"
        return _tagged(report, current, [f"backlog/{item.id}.json" for item in report.items] + ([companion] if has_companion and report.items else []))


def strategy_brief(root: Path) -> tuple[StrategySummary, dict[str, str], str | None]:
    # The brief's summary and the union of the list tags, from one snapshot. A strategy error never fails the brief:
    # it reads without tags and carries the message.
    try:
        with _read_session(root, resolved=True) as current:
            state = _state_of(current)
            goals, backlog = _read.goals_list(root, state=state), _read.backlog_list(root, state=state)
            summary = _read.summarize(goals.goals, len(backlog.items))
            if current is None:
                return summary, {}, None
            return summary, current.tags_for([*goals_list_files(goals), *backlog_list_files(backlog)]), current.interrupted or None
    except (OSError, StrategyError) as error:
        try:
            return _read.summary(root), {}, str(error)
        except OSError:
            return StrategySummary(), {}, str(error)


def activity(repo: Path, since: str) -> ActivityLog:
    with session(repo, None, operation="activity") as current:
        return ActivityLog(entries=current.entries_from(since), interrupted=current.interrupted or None)
