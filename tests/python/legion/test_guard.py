from pathlib import Path

from legion.core._home import resolve_directory
from legion.services.repository import _guard


def test_gitdir_file_without_commondir_counts_as_main(tmp_path: Path) -> None:
    git_dir = tmp_path / "modules" / "inner"
    git_dir.mkdir(parents=True)
    checkout = tmp_path / "checkout"
    checkout.mkdir()
    (checkout / ".git").write_text(f"gitdir: {git_dir}\n", encoding="utf-8")
    expected = resolve_directory(git_dir) / "overseer.lock.takeover"
    before = sorted(tmp_path.rglob("*"))

    assert not _guard.linked_worktree(checkout)
    assert _guard.guard_path(checkout) == expected
    assert sorted(tmp_path.rglob("*")) == before

    (git_dir / "commondir").write_text("../..\n", encoding="utf-8")
    before = sorted(tmp_path.rglob("*"))
    assert _guard.linked_worktree(checkout)
    assert _guard.guard_path(checkout) == expected
    assert sorted(tmp_path.rglob("*")) == before
    assert not _guard.linked_worktree(tmp_path)
