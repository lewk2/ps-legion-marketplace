# Releasing a repository: remove what repository setup added outside .legion/, then .legion/ itself.

import os
import re
import shutil
import stat
from functools import partial
from collections.abc import Callable
from pathlib import Path

import click
from filelock import FileLock

from legion.core._apply import (
    Plan,
    Say,
    Step,
    apply_steps,
    approve_plan,
)
from legion.core._atomic_write import atomic_write_bytes
from legion.core._home import guardians_lock, repo_key
from legion.core._launch_record import LAUNCH_ID
from legion.core._run import is_member, run_command
from legion.core._stop_event import awake_launches
from legion.core._text import RULES_FILE_CHOICE, decode_text, encode_text
from legion.services.repository._guard import guard
from legion.services.repository._lease import require_guardian
from legion.services.repository._repository import (
    EXCLUDE_LINE,
    SHARED_IGNORE_LINES,
    ExternalEdit,
    RepositoryError,
    _no_links,
    code_root,
    contained_file,
    exclude_path,
    git,
    read_optional,
    reference,
    repository_edits,
    rules_files,
    write_text,
)
from legion.services.strategy._activity import clear_dismissed_pending
from legion.services.strategy._read import StrategyError


def _undo_edits(path: Path, edits: list[ExternalEdit]) -> None:
    original = read_optional(path).replace("\r\n", "\n")
    text = original
    created = False
    for edit in reversed(edits):
        start = text.find(edit.appended)
        if start < 0 or not edit.appended or (start and not edit.appended.startswith("\n") and text[start - 1] != "\n"):
            continue
        before, after = text[:start], text[start + len(edit.appended) :]
        separator = "\n" if before and after and not before.endswith("\n") else ""
        text = before + separator + after
        created |= edit.created
    if text != original:
        if created and not text:
            path.unlink()
        else:
            write_text(path, text)


def _rules_files(repo: Path) -> set[Path]:
    workflow = repo / ".legion/configuration/workflow.md"
    _no_links(repo, workflow)
    paths = {repo / name for name, _ in rules_files()}
    for line in read_optional(workflow).splitlines():
        choice = line.removeprefix(RULES_FILE_CHOICE)
        if choice != line and choice.startswith("`") and choice.endswith("`"):
            paths.add(contained_file(repo, choice[1:-1]))
    return paths


def _remove_rules(path: Path, section: re.Pattern[str], history: list[ExternalEdit]) -> None:
    if history:
        _undo_edits(path, history)
    if not path.is_file():
        return
    original, format = decode_text(path.read_bytes())
    text = section.sub("", original)
    if text != original:
        atomic_write_bytes(path, encode_text(text, format))


def _ignore_step(path: Path, target: str, edits: list[ExternalEdit], lines: tuple[str, ...]) -> Step | None:
    def present() -> list[str]:
        existing = read_optional(path).splitlines()
        return [line for line in lines if line in existing]

    kept = present()
    if not edits and not kept:
        return None

    def run(_say: Say) -> str:
        if edits:
            _undo_edits(path, edits)
        remaining = present()
        return f"left in place: {', '.join(remaining)}" if remaining else "removed"

    action = f"Remove recorded setup edits from {target}" if edits else f"Keep {', '.join(kept)} in {target}"
    return Step(action, target, path, run, stop_on_failure=True)


def _lane_worktrees(repo: Path) -> list[Path]:
    listing = git(repo, "worktree", "list", "--porcelain", failure="Cannot list the Git worktrees")
    lanes = []
    for line in listing.splitlines():
        if line.startswith("worktree "):
            path = Path(line.removeprefix("worktree "))
            if path.is_relative_to(repo / ".legion" / "temp"):
                lanes.append(path)
    return lanes


def _remove_worktree(repo: Path, lane: Path) -> None:
    result = run_command("git", ["-C", str(repo), "worktree", "remove", "--force", "--force", str(lane)])
    if result.exit_code:
        raise RepositoryError(f"Cannot remove the lane worktree {lane}")


def _prune(repo: Path) -> None:
    git(repo, "worktree", "prune", failure="Cannot prune the Git worktrees")


# A read-only file (Git objects on Windows) blocks the delete until it is made writable.
def _force_remove(function: Callable[[str], object], path: str, _error: BaseException) -> None:
    Path(path).chmod(stat.S_IWRITE)
    function(path)


def _step(line: str, target: str, path: Path, change: Callable[[], None], *, result: str = "removed") -> Step:
    def run(_say: Say) -> str:
        change()
        return result

    return Step(line, target, path, run, stop_on_failure=True)


def _steps(repo: Path, guard_path: Path | None = None) -> list[Step]:
    steps: list[Step] = []
    edits = repository_edits(repo)
    ignore = repo / ".gitignore"
    _no_links(repo, ignore)
    histories = {contained_file(repo, name): history for name, history in edits.files.items()}
    if step := _ignore_step(exclude_path(repo), "Git exclude file", edits.exclude, (EXCLUDE_LINE,)):
        steps.append(step)
    if step := _ignore_step(ignore, ".gitignore", histories.pop(ignore, []), SHARED_IGNORE_LINES):
        steps.append(step)

    rules_files = _rules_files(repo)
    # Setup appends the template as complete lines, preceded by a blank separator when the file has content.
    template = r"\r?\n".join(re.escape(line) for line in reference("rules-file-lines.md").rstrip().splitlines())
    section = re.compile(r"^(?:\r?\n)?" + template + r"(?:\r?\n|\Z)", re.MULTILINE)
    for path in sorted(rules_files | histories.keys()):
        _no_links(repo, path)
        name = path.relative_to(repo).as_posix()
        history = histories.get(path, [])
        if path.is_file() and section.search(read_optional(path)):
            steps.append(_step(f"Remove the legion orchestration section from {name}", name, path, partial(_remove_rules, path, section, history)))
        elif history:
            steps.append(_step(f"Remove recorded setup edits from {name}", name, path, partial(_undo_edits, path, history)))
    for lane in _lane_worktrees(repo):
        steps.append(_step(f"Remove the lane worktree {lane}", "lane", lane, partial(_remove_worktree, repo, lane)))
    steps.append(_step("Run git worktree prune", "worktrees", repo, partial(_prune, repo), result="pruned"))
    legion = repo / ".legion"

    def remove_legion() -> None:
        shutil.rmtree(legion, onexc=_force_remove)
        if guard_path is not None:
            try:
                clear_dismissed_pending(guard_path)  # A failed removal keeps the interrupted-write mark.
            except StrategyError as error:
                raise RepositoryError(str(error)) from None

    steps.append(_step("Remove .legion/", "legion", legion, remove_legion))
    return steps


def _still_orchestrated(legion: Path) -> bool:
    if not legion.exists() and not legion.is_symlink():
        click.echo("skip: legion in this repository (already dismissed)")
        return False
    if legion.is_symlink() or legion.is_junction() or not legion.is_dir():
        raise RepositoryError(".legion is a link or not a folder; remove it by hand")
    return True


def _require_no_peers(home: Path, key: str, caller: str) -> None:
    peers = sorted({guardian for guardian, repository, launch in awake_launches(home) if repository == key and launch != caller})
    if peers:
        raise RepositoryError(f"close {', '.join(peers)} first, then run dismiss again")


def dismiss(repo: Path, home: Path, yes: bool) -> int:
    if is_member(os.environ):
        raise RepositoryError("a member session cannot dismiss the repository; ask the overseer")
    repo = code_root(repo)
    caller = require_guardian(repo, home).lease.launch_id if LAUNCH_ID in os.environ else ""
    legion = repo / ".legion"
    if not _still_orchestrated(legion):
        return 0

    key = repo_key(repo)
    _require_no_peers(home, key, caller)
    if (legion / ".git").exists():
        click.echo("Warning: this repository's legion history in .legion/ is deleted with it.")
    else:
        click.echo("The file changes stay uncommitted for you to review.")
    changes = Plan("dismiss", _steps(repo), summary="Dismissed: legion is released from this repository.")
    if not approve_plan(changes, yes=yes):
        return 0

    with FileLock(guardians_lock(home)), guard(repo, timeout=0) as guard_path:
        _require_no_peers(home, key, caller)
        if not _still_orchestrated(legion):
            return 0
        changes.steps = _steps(repo, guard_path)
        return apply_steps(changes, errors=(RepositoryError, OSError)).exit_code
