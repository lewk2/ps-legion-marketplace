from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path

from filelock import FileLock, Timeout

from legion.core._home import resolve_directory
from legion.core._lease_record import lease_path


class GuardBusyError(TimeoutError):
    pass


def _gitdir_target(repo: Path) -> Path | None:
    # A linked worktree or submodule has a `.git` file that names its Git directory.
    marker_file = repo / ".git"
    if marker_file.is_file():
        marker = marker_file.read_text(encoding="utf-8").strip()
        if marker.startswith("gitdir: "):
            return resolve_directory(repo / marker.removeprefix("gitdir: "))
    return None


def linked_worktree(repo: Path) -> bool:
    # A submodule's Git directory has no `commondir`, so it counts as a main checkout.
    target = _gitdir_target(repo)
    return target is not None and (target / "commondir").exists()


@contextmanager
def guard(repo: Path, *, timeout: float = 5) -> Iterator[Path]:
    # Git keeps the guard available while dismiss removes .legion, including in a linked worktree.
    git_dir = _gitdir_target(repo) or repo / ".git"
    guard_path = (git_dir if git_dir.is_dir() else lease_path(repo).parent) / "overseer.lock.takeover"
    lock = FileLock(guard_path, timeout=timeout)
    try:
        guard_path.parent.mkdir(parents=True, exist_ok=True)
        lock.acquire()
    except Timeout:
        raise GuardBusyError("repository is busy in another session; try again") from None
    try:
        yield guard_path
    finally:
        lock.release()
