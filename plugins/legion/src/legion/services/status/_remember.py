import os
import re
import stat
from collections.abc import Callable
from contextlib import nullcontext, suppress
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Literal

from filelock import FileLock, Timeout
from pydantic import BaseModel

from legion.core._atomic_write import atomic_write_bytes
from legion.core._context import ContextFiles, ContextState, overseer_pack
from legion.core._home import (
    is_under,
    legion_home,
    link_refusal,
    owner_path_safe,
    repository_notes_path,
    resolve_directory,
    run_folder,
    settings_path,
)
from legion.core._knowledge_index import knowledge_hub
from legion.core._launch_record import (
    PAIRING,
    PAIRING_KIND,
    GuardianLaunch,
    read_guardian_launch,
)
from legion.core._pack import KNOWLEDGE_CANDIDATES, memory_fingerprints
from legion.core._text import (
    OVERRIDES_HEADING,
    markdown_headings,
    outside_fences,
)
from legion.services.repository import _guard
from legion.services.repository._lease import require_guardian
from legion.services.installation._update import stale_skills
from legion.services.repository._repository import RepositoryError, repository_mode
from legion.services.status._takeover import WORKFLOW, overseer_repository
from legion.services.strategy import _activity

MemoryScope = Literal["repo", "global", "team", "knowledge"]
LOCK_SECONDS = 5


class MemoryReceipt(BaseModel):
    status: Literal["saved", "skipped"]
    scope: MemoryScope
    path: str


@dataclass(frozen=True)
class _Destination:
    path: Path
    root: Path
    heading: str | None
    lock: Path | None = None
    may_create: bool = False


def _destination(repo: Path, home: Path, scope: MemoryScope) -> _Destination:
    if scope in ("repo", "team"):
        mode = repository_mode(repo)
        if scope == "team" and mode != "Shared":
            raise RepositoryError("The team scope requires a repository in Shared mode.")
        if mode == "none":
            raise RepositoryError("Repository mode is unknown; run setup or check git, then retry")
        if scope == "team" or mode == "Private":
            return _Destination(repo / WORKFLOW, repo, "Repository choices")
        return _Destination(repository_notes_path(home, repo), home, "Repository choices", may_create=True)
    if scope == "global":
        notes = settings_path(home).with_name("notes.md")
        return _Destination(notes, home, "Working preferences and lessons", run_folder(home) / "remember-notes.lock")

    path = home / KNOWLEDGE_CANDIDATES
    hub = knowledge_hub(str(home))
    if hub is not None and is_under(path, resolve_directory(hub)):
        raise RepositoryError("The lesson-candidates file must be outside the knowledge hub.")
    return _Destination(path, home, None, run_folder(home) / "remember-knowledge.lock", may_create=True)


def _with_memory(source: str, heading: str | None, text: str) -> str | None:
    lines = source.splitlines(keepends=True)
    newline = "\r\n" if "\r\n" in source else "\n"
    entry = f"- {datetime.now(UTC).date()} — {text}{newline}"
    start, end = 0, len(lines)
    visible = outside_fences(lines)
    headings = markdown_headings(visible)
    if heading is not None:
        matches = [index for index, (level, title) in headings.items() if level == 2 and title == heading]
        if len(matches) > 1:
            raise RepositoryError(f'More than one "{heading}" section exists. Keep one section and retry.')
        if not matches:
            separator = "" if not source else newline if source.endswith(("\n", "\r")) else newline * 2
            return f"{source}{separator}## {heading}{newline}{newline}{entry}"
        start = matches[0] + 1
        end = next((index for index in headings if index >= start), len(lines))

    for index, line in visible.items():
        if not start <= index < end:
            continue
        bullet = re.match(r"^ {0,3}[-+*][ \t]+(?:\d{4}-\d{2}-\d{2} — )?(.*)$", line)
        if bullet and bullet[1].strip() == text:
            return None
    while end > start and not lines[end - 1].strip():
        end -= 1
    prefix = "".join(lines[:end])
    if prefix and (end == start or not prefix.endswith(("\n", "\r"))):
        prefix += newline
    suffix = "".join(lines[end:])
    if end in headings:
        suffix = newline + suffix
    return prefix + entry + suffix


def _read_destination(path: Path, root: Path, *, may_create: bool) -> bytes | None:
    if not owner_path_safe(path, root):
        raise RepositoryError(link_refusal(path))
    try:
        if not stat.S_ISREG(path.stat().st_mode):
            raise RepositoryError(f"{path} must be a regular file.")
        return path.read_bytes()
    except FileNotFoundError:
        if may_create:
            return None
        raise RepositoryError(f"{path} is missing. Restore the file and retry.") from None


def _refresh_context(home: Path, receipt: GuardianLaunch, scope: MemoryScope, original: bytes, saved: bytes) -> None:
    if scope == "knowledge":
        return

    pairing, kind = os.environ.get(PAIRING, ""), os.environ.get(PAIRING_KIND, "")
    # A pack refresh is secondary to saving the owner's line.
    with suppress(OSError, RuntimeError, ValueError):
        files = ContextFiles(home, receipt)
        prior = files.read_state()
        pack = overseer_pack(home, receipt, pairing, kind, stale_skills=stale_skills(receipt.lease.tool, os.environ))
        files.write_pack(pack)
        if prior is None:
            return
        before = memory_fingerprints(scope, original)
        after = memory_fingerprints(scope, saved)
        owner = prior.owner.copy()
        # Use only the save's bytes and preserve any changes that were already pending.
        for key in before.keys() | after.keys():
            if prior.owner.get(key) != before.get(key):
                continue
            if key in after:
                owner[key] = after[key]
            else:
                owner.pop(key, None)
        files.write_state(ContextState(prior.read_at, owner))


def remember(folder: Path, home: Path | None, text: str, scope: MemoryScope, *, override: bool = False, warn: Callable[[str], None] | None = None) -> MemoryReceipt:
    repo = overseer_repository(folder, "save shared memory")
    home = resolve_directory(legion_home(home))
    receipt = require_guardian(repo, home)
    if text.splitlines() != [text] or not text.strip() or "\0" in text:
        raise RepositoryError("Remember requires one non-empty line of text.")
    if override and scope in ("team", "knowledge"):
        raise RepositoryError("Overrides can only be saved to personal notes (repo or global).")

    destination = _destination(repo, home, scope)
    path, root, lock = destination.path, destination.root, destination.lock
    heading = OVERRIDES_HEADING if override else destination.heading

    def authorized() -> bool:
        return read_guardian_launch(home, receipt.lease.launch_id) == receipt

    try:
        if lock is not None and not owner_path_safe(lock, root):
            raise RepositoryError(link_refusal(lock))
        home_lock = FileLock(lock, timeout=LOCK_SECONDS) if lock is not None else nullcontext()
        with home_lock, _guard.guard(repo) as guard:
            if not authorized():
                raise RepositoryError("The Guardian launch receipt changed while waiting to save shared memory.")
            original = _read_destination(path, root, may_create=destination.may_create)
            source = (original or b"").decode("utf-8-sig")
            updated = _with_memory(source, heading, text.strip())
            if updated is None:
                return MemoryReceipt(status="skipped", scope=scope, path=str(path))

            def unchanged() -> bool:
                try:
                    return authorized() and _read_destination(path, root, may_create=destination.may_create) == original
                except RepositoryError:
                    return False

            encoding = "utf-8-sig" if original and original.startswith(b"\xef\xbb\xbf") else "utf-8"
            saved = updated.encode(encoding)
            atomic_write_bytes(path, saved, verify=unchanged)
            _refresh_context(home, receipt, scope, original or b"", saved)
            warning = _activity.note(repo, home, guard, f"notes: saved to {scope}", receipt.guardian)
            if warning and warn is not None:
                warn(warning)
    except Timeout:
        raise RepositoryError("The shared memory file is busy. Retry shortly.") from None
    except _guard.GuardBusyError:
        raise
    except (OSError, UnicodeError) as error:
        raise RepositoryError(f"Could not save shared memory: {error}") from None
    return MemoryReceipt(status="saved", scope=scope, path=str(path))
