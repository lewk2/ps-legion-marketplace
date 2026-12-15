# The overseer lease names the session allowed to orchestrate a repository.

import os
import time
from collections.abc import Callable, Iterator, Mapping
from contextlib import contextmanager, suppress
from dataclasses import dataclass, replace
from pathlib import Path
from typing import Literal

from filelock import FileLock, Timeout

from legion.core._atomic_write import atomic_write_bytes
from legion.core._context import deliver_pack
from legion.core._home import resolve_directory, same_path
from legion.core._launch_record import (
    LAUNCH_ID,
    PAIRING,
    PAIRING_KIND,
    GuardianLaunch,
    read_guardian_launch,
)
from legion.core._lease_record import (
    Lease,
    LeaseUnreadableError,
    conversation_id,
    hook_rules,
    lease_path,
    read_lease,
)
from legion.core._plugin import PackagedToolsError
from legion.core._run import is_member
from legion.services.installation._update import stale_skills

State = Literal["free", "yours", "other", "unreadable"]
Conversation = Mapping[str, object] | None  # MCP metadata or the local shell.


class LeaseError(Exception):
    pass


@dataclass(frozen=True)
class LeaseState:
    state: State
    lease: Lease | None = None


def requesting_launch_id() -> str:
    return "" if is_member(os.environ) else os.environ.get(LAUNCH_ID, "")


def conversation_evidence(tool: str, conversation: Conversation, *, allow_missing: bool = False) -> tuple[str, str]:
    try:
        thread_env, thread_meta, _ = hook_rules(tool)
    except PackagedToolsError as error:
        raise LeaseError(str(error)) from None
    thread = conversation_id(conversation or {}, thread_meta)
    return thread_env, conversation_id(os.environ, thread_env) if conversation is None or (allow_missing and not thread) else thread


def request_environment(home: Path, metadata: Mapping[str, object]) -> dict[str, str]:
    launch = read_guardian_launch(home, requesting_launch_id())
    field, thread = conversation_evidence(launch.lease.tool, metadata) if launch else ("", "")
    return {field: thread} if field else {}


def state(repo: Path, *, conversation: Conversation = None, allow_missing: bool = False) -> LeaseState:
    try:
        lease = read_lease(repo)
    except LeaseUnreadableError:
        return LeaseState("unreadable")
    if lease is None:
        return LeaseState("free")
    thread_env, thread = conversation_evidence(lease.tool, conversation, allow_missing=allow_missing)
    yours = lease.launch_id == requesting_launch_id() and (lease.matches_conversation(thread_env, thread) or (allow_missing and not thread))
    return LeaseState("yours" if yours else "other", lease)


@contextmanager
def guard_write(repo: Path, *, conversation: Conversation = None) -> Iterator[None]:
    # Keep takeover out until the strategy write and its Git commit have finished.
    with guard(repo):
        current = state(repo, conversation=conversation, allow_missing=True)
        if current.state == "unreadable":
            raise LeaseError("overseer lease is unreadable. Run `legion lease take`.")
        if current.state == "other" and current.lease is not None:
            holder = " ".join(f"{current.lease.tool} {current.lease.account}".split())
            raise LeaseError(f"lease belongs to another session: {holder}. Stop overseer work.")
        yield


def take(repo: Path, home: Path) -> str:
    launch_id = requesting_launch_id()
    if not launch_id:
        raise LeaseError("open this repository with legion")
    path = lease_path(repo)
    with guard(repo, timeout=-1):
        current = state(repo)
        launch = read_guardian_launch(home, launch_id)
        if current.state == "yours" and current.lease is not None:
            result = "skip: lease take (already done)"
            if launch is None or not same_path(launch.repo, resolve_directory(repo)) or not current.lease.matches_launch(launch.lease):
                return f"{result}\ncontext pack not built: no matching Guardian launch receipt"
            return _with_context(result, home, launch)
        if launch is None:
            raise LeaseError("open this repository with legion")
        if not same_path(launch.repo, resolve_directory(repo)):
            raise LeaseError(f"this session was started for {launch.repo}")
        field, thread = conversation_evidence(launch.lease.tool, None)
        if field and not thread:
            raise LeaseError(f"Start or resume this {launch.lease.tool.title()} conversation through Legion to take the lease.")
        data = replace(launch.lease, session=thread or None).to_json().encode("utf-8")
        _write_change(lambda: atomic_write_bytes(path, data, keep_mode=False))
        if current.lease is not None:
            result = f"lease taken, replacing {current.lease.tool} {current.lease.account}"
        elif current.state == "unreadable":
            result = "lease taken, replacing an unreadable lease"
        else:
            result = "lease taken"
        return _with_context(result, home, launch)


def _with_context(result: str, home: Path, launch: GuardianLaunch) -> str:
    try:
        line = deliver_pack(home, launch, os.environ.get(PAIRING, ""), os.environ.get(PAIRING_KIND, ""), stale_skills=stale_skills(launch.lease.tool, os.environ))
    except Exception as error:
        reason = " ".join(str(error).split()) or type(error).__name__
        line = f"context pack not built: {reason}"
    return f"{result}\n{line}"


def release(repo: Path) -> str:
    path = lease_path(repo)
    if not path.exists():
        return "skip: lease release (already done)"
    with guard(repo) as guard_path:
        current = state(repo)
        if current.state == "free":
            return "skip: lease release (already done)"
        if current.state != "yours":
            raise LeaseError("lease belongs to another session; cannot release it")
        _write_change(lambda: path.unlink(missing_ok=True))
        if os.name == "posix":
            # FileLock rejects the unlinked inode if a contender already had it open.
            with suppress(OSError):
                guard_path.unlink(missing_ok=True)
        return "lease released"


@contextmanager
def guard(repo: Path, *, timeout: float = 0) -> Iterator[Path]:
    # Git keeps the guard available while dismiss removes .legion, including in a linked worktree.
    git_dir = repo / ".git"
    if git_dir.is_file():
        marker = git_dir.read_text(encoding="utf-8").strip()
        if marker.startswith("gitdir: "):
            git_dir = resolve_directory(repo / marker.removeprefix("gitdir: "))
    guard_path = (git_dir if git_dir.is_dir() else lease_path(repo).parent) / "overseer.lock.takeover"
    lock = FileLock(guard_path, timeout=timeout)
    try:
        guard_path.parent.mkdir(parents=True, exist_ok=True)
        lock.acquire()
    except (Timeout, OSError):
        raise LeaseError("lease change in progress in another session; retry") from None
    try:
        yield guard_path
    finally:
        lock.release()


# A Windows reader can briefly prevent replacement or removal.
def _write_change(operation: Callable[[], None]) -> None:
    for _ in range(4):
        try:
            operation()
            return
        except OSError:
            time.sleep(0.025)
    try:
        operation()
    except OSError as error:
        raise LeaseError(f"could not change the overseer lease: {error}") from None


def other_holder(repo: Path) -> str | None:
    current = state(repo)
    if current.state == "unreadable":
        return "an unreadable lease"
    if current.state == "other" and current.lease is not None:
        return f"{current.lease.tool} {current.lease.account}"
    return None
