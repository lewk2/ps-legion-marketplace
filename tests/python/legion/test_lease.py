import json
import multiprocessing
import os
from multiprocessing.synchronize import Barrier
from pathlib import Path

import pytest
from filelock import FileLock

from cli_runner import run
from lease_fakes import register_launch, write_lease
from legion.core._lease_record import lease_path
from legion.services.repository import _guard


def racer(repo: str, account: str, start: Barrier, results: "multiprocessing.Queue[int]") -> None:
    os.environ["LEGION_HOME"] = repo
    os.environ["LEGION_LAUNCH_ID"] = register_launch(Path(repo), account=account)
    start.wait()
    results.put(run(["lease", "take", "--repo", repo]))


def test_concurrent_takes_leave_one_complete_record(tmp_path: Path) -> None:
    context = multiprocessing.get_context("spawn")
    count = 3
    start, results = context.Barrier(count), context.Queue()
    processes = [context.Process(target=racer, args=(str(tmp_path), f"racer{index}", start, results)) for index in range(count)]
    for process in processes:
        process.start()
    try:
        assert [results.get(timeout=60) for _ in processes] == [0] * count
        saved = json.loads(lease_path(tmp_path).read_text(encoding="utf-8"))
        receipt = json.loads((tmp_path / ".legion/run" / f"{saved['launchId']}.launch").read_text(encoding="utf-8"))
        assert saved == {key: receipt[key] for key in ("tool", "account", "launchId")}
    finally:
        for process in processes:
            process.join(5)
            if process.is_alive():
                process.kill()
                process.join(5)


def test_release_retries_while_another_session_holds_the_guard(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    path = write_lease(tmp_path)
    with FileLock(f"{path}.takeover", timeout=0):
        assert run(["lease", "release", "--repo", str(tmp_path)]) == 1
    assert "repository is busy in another session; try again" in capsys.readouterr().err
    assert json.loads(path.read_text(encoding="utf-8"))["account"] == "owner"


@pytest.mark.parametrize(
    ("tool", "expected"),
    [("codex", "fixture-thread"), ("claude", None)],
)
def test_only_codex_records_the_conversation(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, tool: str, expected: str | None) -> None:
    monkeypatch.setenv("LEGION_HOME", str(tmp_path))
    monkeypatch.setenv("CODEX_THREAD_ID", "fixture-thread")
    monkeypatch.setenv("LEGION_LAUNCH_ID", register_launch(tmp_path, tool, f"{tool}-a"))
    assert run(["lease", "take", "--repo", str(tmp_path)]) == 0
    data = json.loads(lease_path(tmp_path).read_text(encoding="utf-8"))
    assert data.get("session") == expected
    assert ("session" in data) == (expected is not None)


def test_guardian_launch_cannot_take_another_repos_lease(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]) -> None:
    repo = tmp_path / "first"
    other = tmp_path / "second"
    repo.mkdir()
    other.mkdir()
    existing = write_lease(other)
    original = existing.read_bytes()
    monkeypatch.setenv("LEGION_HOME", str(tmp_path))
    monkeypatch.setenv("LEGION_LAUNCH_ID", register_launch(tmp_path, repo=repo))
    assert run(["lease", "take", "--repo", str(other)]) == 1
    assert capsys.readouterr().err == f"this session was started for {repo.resolve()}\n"
    assert existing.read_bytes() == original


def test_older_launch_can_repeat_take_only_as_the_holder(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]) -> None:
    monkeypatch.setenv("LEGION_HOME", str(tmp_path))
    launch_id = register_launch(tmp_path, "codex", guardian="")
    monkeypatch.setenv("LEGION_LAUNCH_ID", launch_id)
    monkeypatch.setenv("CODEX_THREAD_ID", "fixture-thread")
    take = ["lease", "take", "--repo", str(tmp_path)]
    assert run(take) == 1
    assert capsys.readouterr().err == "open this repository with legion\n"
    assert not lease_path(tmp_path).exists()
    existing = write_lease(tmp_path, launchId=launch_id, session="fixture-thread")
    original = existing.read_bytes()
    assert run(take) == 0
    assert capsys.readouterr().out.splitlines() == ["skip: lease take (already done)", "context pack not built: no matching Guardian launch receipt"]
    assert existing.read_bytes() == original


def test_member_cannot_take_using_a_guardian_receipt(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]) -> None:
    monkeypatch.setenv("LEGION_HOME", str(tmp_path))
    monkeypatch.setenv("LEGION_LAUNCH_ID", register_launch(tmp_path))
    monkeypatch.setenv("LEGION_ROLE", "member")
    assert run(["lease", "take", "--repo", str(tmp_path)]) == 1
    assert capsys.readouterr().err == "open this repository with legion\n"
    assert not lease_path(tmp_path).exists()


def test_gitdir_file_without_commondir_counts_as_main(tmp_path: Path) -> None:
    git_dir = tmp_path / "modules" / "inner"
    git_dir.mkdir(parents=True)
    checkout = tmp_path / "checkout"
    checkout.mkdir()
    (checkout / ".git").write_text(f"gitdir: {git_dir}\n", encoding="utf-8")
    assert not _guard.linked_worktree(checkout)

    (git_dir / "commondir").write_text("../..\n", encoding="utf-8")
    assert _guard.linked_worktree(checkout)
    assert not _guard.linked_worktree(tmp_path)
