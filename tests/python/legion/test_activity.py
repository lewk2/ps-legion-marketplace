import json
import os
import time
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import Any

import pytest
import test_dispatch
from app_fakes import make_link
from click.testing import CliRunner
from launch_fakes import authorize
from strategy_fixtures import (
    DOCS,
    GOAL,
    ITEM_ONE,
    OTHER,
    POLISH,
    REVIEW,
    SIDE,
    seed,
    write_json,
    write_scaffold,
)
from test_strategy_writes import (
    IDEA,
    call,
    git,
    init_repo,
    make_repo,
    mcp_write,
    review_move,
)

from legion.cli import main
from legion.core._run import RunResult
from legion.services.dispatch import DispatchError, _admit, close_dispatch
from legion.services.repository import _guard, _repository
from legion.services.repository._repository import RepositoryError
from legion.services.status._remember import remember
from legion.services.strategy import (
    StrategyError,
    Target,
    activity as read_log,
    backlog_list,
    backlog_show,
    goals_list,
    goals_show,
    write,
)
from legion.services.strategy import _activity as activity, _read, _write

TAG = "hp5ydxf1da"
LATER = "hp5ydxf1db"
HEAD = ".git/legion/head.json"
LOG = ".legion/temp/activity.json"
STATE = ".legion/state"

dispatch = test_dispatch.dispatch
orchestrated_repo = test_dispatch.orchestrated_repo


@pytest.fixture
def local(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    repo = tmp_path / "repo"
    repo.mkdir()
    (repo / ".git").mkdir()
    (repo / STATE).mkdir(parents=True)
    write_scaffold(repo)
    authorize(repo, monkeypatch)

    def git_boundary(command: str, arguments: list[str], **_options: object) -> RunResult:
        assert Path(command).stem == "git"
        operation = next(arg for arg in arguments if arg in ("rev-parse", "ls-files", "log", "status", "add", "commit"))
        output = str(repo) if "--show-toplevel" in arguments else "fixture-commit" if operation == "rev-parse" else ""
        return RunResult(exit_code=0, output=output, error="", timed_out=False)

    monkeypatch.setattr(_repository, "run_command", git_boundary)
    monkeypatch.setattr(_write, "run_command", git_boundary)
    return repo


def scan(repo: Path) -> None:
    goals_list(repo)


def store(repo: Path, name: str = LOG) -> dict:
    return json.loads((repo / name).read_bytes())


def entries(repo: Path) -> list[dict]:
    return store(repo)["entries"]


def files(repo: Path) -> dict:
    return store(repo)["files"]


def set_head(repo: Path, *, last: str = TAG, pending: dict | None = None) -> None:
    path = repo / HEAD
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps({"last": last, "pending": pending}), encoding="utf-8")


def pend(repo: Path, *, tag: str = LATER, what: str = "goals: update") -> None:
    set_head(repo, last=tag, pending={"tag": tag, "by": "codex-a", "what": what, "files": ["a.md", "gone.md"]})


def add_note(repo: Path) -> str | None:
    with _guard.guard(repo) as guard:
        return activity.note(repo, repo.parent / "home", guard, "dispatch: started run-1", "codex-a")


def test_note_appends_entry_with_empty_files(local: Path) -> None:
    scan(local)
    previous = entries(local)[-1]["tag"]
    assert add_note(local) is None
    entry = entries(local)[-1]
    assert entry["tag"] > previous
    assert entry == {"tag": store(local, HEAD)["last"], "by": "codex-a", "what": "dispatch: started run-1", "files": []}


def test_note_scans_outside_edits_first(local: Path) -> None:
    scan(local)
    (local / STATE / "a.md").write_bytes(b"hand edit")
    assert add_note(local) is None
    assert [entry["what"] for entry in entries(local)] == ["log started", "changed outside Legion", "dispatch: started run-1"]
    assert entries(local)[-2]["files"] == ["a.md"]


def test_note_is_skipped_while_write_is_pending(local: Path) -> None:
    scan(local)
    recorded = entries(local)[-1]
    set_head(local, last=recorded["tag"], pending=recorded)
    before = (local / LOG).read_bytes()
    assert add_note(local) is None
    assert (local / LOG).read_bytes() == before
    assert activity.repair(local, local.parent) == f"repaired: write {recorded['tag']} was already complete"


@pytest.mark.parametrize("linked", [True, False])
def test_note_skips_linked_and_unorchestrated(local: Path, linked: bool) -> None:
    target = local / ".git"
    if linked:
        target.rmdir()
        target = local.parent / "gitdir"
        target.mkdir()
        (target / "commondir").write_text("..\n", encoding="utf-8")
        (local / ".git").write_text("gitdir: ../gitdir\n", encoding="utf-8")
    else:
        (local / ".legion/scripts/index.md").unlink()
    assert add_note(local) is None
    assert not (local / LOG).exists()
    assert not (target / "legion/head.json").exists()


def test_note_returns_warning_when_git_trailer_lookup_fails(local: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    scan(local)
    original = _repository.run_command

    def git_boundary(command: str, arguments: list[str], **options: Any) -> RunResult:
        if "log" in arguments or "symbolic-ref" in arguments:
            return RunResult(exit_code=128, output="", error="fixture Git failure", timed_out=False)
        return original(command, arguments, **options)

    monkeypatch.setattr(_repository, "run_command", git_boundary)
    assert add_note(local) == "activity log not updated: could not read strategy tags from Git"


def test_note_returns_warning_when_log_replace_is_busy(local: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    scan(local)
    before = (local / LOG).read_bytes()
    original = Path.replace

    def held(path: Path, target: Path) -> Path:
        if target == local / LOG:
            raise PermissionError("held")
        return original(path, target)

    monkeypatch.setattr(Path, "replace", held)
    assert add_note(local) == "activity log not updated: activity log busy; try again"
    assert (local / LOG).read_bytes() == before


def test_dispatch_start_logs_guardian_and_id(orchestrated_repo: test_dispatch.DispatchBench, monkeypatch: pytest.MonkeyPatch) -> None:
    bench = orchestrated_repo
    monkeypatch.setattr(_admit, "spawn_detached", lambda *_args, **_kwargs: None)
    before = entries(bench.repo)[-1]["tag"]
    assert not bench.admit("run-1").skip
    latest = entries(bench.repo)[-1]
    assert (latest["what"], latest["by"], latest["files"]) == ("dispatch: started run-1", "guardian-a", [])
    assert latest["tag"] > before
    assert bench.admit("run-1").skip
    assert entries(bench.repo)[-1] == latest


def test_member_public_calls_append_nothing(orchestrated_repo: test_dispatch.DispatchBench, monkeypatch: pytest.MonkeyPatch) -> None:
    bench = orchestrated_repo
    before = (bench.repo / LOG).read_bytes()
    monkeypatch.setenv("LEGION_ROLE", "member")
    monkeypatch.setenv("LEGION_TASK", str(bench.temp / "brief-é.md"))
    with pytest.raises(DispatchError, match="a member cannot dispatch another member"):
        bench.admit("run-1")
    with pytest.raises(DispatchError, match="a member cannot close a dispatch"):
        close_dispatch(bench.home, "run-1")
    with pytest.raises(RepositoryError, match="Legion members cannot save shared memory"):
        remember(bench.repo, bench.home, "Use short summaries", "team")
    assert (bench.repo / LOG).read_bytes() == before


def test_issue_tag_rises_when_clock_goes_back(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(time, "time_ns", lambda: 0)
    assert activity.issue_tag(TAG) == LATER


def test_tag_is_base36_microseconds(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(time, "time_ns", lambda: 1797499800000000123)
    tag = activity.issue_tag("")
    assert len(tag) == 10
    assert int(tag, 36) == 1797499800000000


def test_missing_log_bootstraps_log_started(local: Path) -> None:
    (local / STATE / "a.md").write_bytes(b"a")
    scan(local)
    tag = store(local, HEAD)["last"]
    assert entries(local) == [{"tag": tag, "by": "", "what": "log started", "files": ["a.md"]}]
    assert files(local) == {"a.md": {"tag": tag, "hash": "b2:27c35e6e9373877f29e562464e46497e"}}


@pytest.mark.parametrize("raw", [b"{", b'{"files": [], "entries": []}', b'{"files": {}, "entries": [{}]}'])
def test_corrupt_activity_file_is_set_aside_and_every_file_retagged(local: Path, raw: bytes) -> None:
    (local / STATE / "a.md").write_bytes(b"a")
    scan(local)
    old_tag = files(local)["a.md"]["tag"]
    (local / LOG).write_bytes(raw)
    scan(local)
    assert (local / (LOG + ".bad")).read_bytes() == raw
    assert entries(local)[0]["what"] == "log started"
    assert files(local)["a.md"]["tag"] > old_tag


def test_log_keeps_last_1000_entries(local: Path) -> None:
    path = local / STATE / "a.md"
    path.write_bytes(b"a")
    scan(local)
    old = entries(local)[0]
    (local / LOG).write_text(json.dumps({"files": files(local), "entries": [old] * 1000}), encoding="utf-8")
    path.write_bytes(b"b")
    scan(local)
    assert len(entries(local)) == 1000
    assert entries(local)[-1]["tag"] > old["tag"]


def test_busy_activity_read_fails_with_try_again(local: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    scan(local)
    original = Path.read_bytes

    def held(path: Path) -> bytes:
        if path == local / LOG:
            raise PermissionError("held")
        return original(path)

    monkeypatch.setattr(Path, "read_bytes", held)
    with pytest.raises(StrategyError, match="activity log busy; try again"):
        scan(local)
    assert not (local / (LOG + ".bad")).exists()


def test_busy_activity_replace_fails_with_try_again(local: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    scan(local)
    before = (local / LOG).read_bytes()
    (local / STATE / "a.md").write_bytes(b"a")
    original = Path.replace

    def held(path: Path, target: Path) -> Path:
        if target == local / LOG:
            raise PermissionError("held")
        return original(path, target)

    monkeypatch.setattr(Path, "replace", held)
    with pytest.raises(StrategyError, match="activity log busy; try again"):
        scan(local)
    assert (local / LOG).read_bytes() == before
    assert not (local / (LOG + ".bad")).exists()


def test_unchanged_read_writes_no_file(local: Path) -> None:
    scan(local)
    paths = [local / HEAD, local / LOG]
    for path in paths:
        os.utime(path, ns=(1_000_000_000, 1_000_000_000))
    scan(local)
    assert [path.stat().st_mtime_ns for path in paths] == [1_000_000_000] * 2


def test_hand_edit_gets_one_outside_entry(local: Path) -> None:
    a = local / STATE / "a.md"
    a.write_bytes(b"a")
    scan(local)
    old = a.stat()
    a.write_bytes(b"b")
    os.utime(a, ns=(old.st_atime_ns, old.st_mtime_ns))
    (local / STATE / "b.md").write_bytes(b"c")
    scan(local)
    assert len(entries(local)) == 2
    tag = files(local)["a.md"]["tag"]
    assert files(local)["b.md"]["tag"] == tag
    assert entries(local)[-1] == {"tag": tag, "by": "", "what": "changed outside Legion", "files": ["a.md", "b.md"]}


def test_first_handoff_creation_is_logged_as_outside_edit(local: Path) -> None:
    scan(local)
    (local / STATE / "handoff").mkdir()
    (local / STATE / "handoff" / "codex-a.md").write_bytes(b"first")
    scan(local)
    assert entries(local)[-1]["what"] == "changed outside Legion"
    assert entries(local)[-1]["files"] == ["handoff/codex-a.md"]
    assert entries(local)[-1]["by"] == ""


def test_removed_file_leaves_table_in_outside_entry(local: Path) -> None:
    path = local / STATE / "a.md"
    path.write_bytes(b"a")
    scan(local)
    path.unlink()
    scan(local)
    assert files(local) == {}
    assert entries(local)[-1]["files"] == ["a.md"]


def test_scan_does_not_follow_nested_links(local: Path) -> None:
    outside = local.parent / "outside"
    outside.mkdir()
    (outside / "note.md").write_bytes(b"outside the state")
    make_link(local / STATE / "linked", outside)
    scan(local)
    assert files(local) == {}
    assert entries(local)[0]["files"] == []


def test_write_logs_entry_with_commit_subject_and_guardian(local: Path) -> None:
    result = write(local, "backlog", "add", IDEA["item"], intent=IDEA["intent"], tags={}, home=local.parent)
    item = result["item"]
    assert isinstance(item, dict)
    identifier = item["id"]
    entry = entries(local)[-1]
    assert entry["what"] == 'backlog: add "Idea"'
    assert entry["by"] == "guardian-a"
    assert entry["files"] == [f"backlog/{identifier}.json", f"backlog/{identifier}.md"]
    assert all(row["tag"] == entry["tag"] for row in files(local).values())
    assert store(local, HEAD) == {"last": entry["tag"], "pending": None}


def test_skip_write_appends_nothing(local: Path) -> None:
    scan(local)
    before = store(local, HEAD), store(local)
    assert write(local, "goals", "reorder", target=Target(kind="goal", order=[]), tags={}, home=local.parent)["skip"] == "already done"
    assert (store(local, HEAD), store(local)) == before


def test_repair_retags_listed_files_and_keeps_other_tags(local: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    for name in ("a.md", "b.md", "gone.md"):
        (local / STATE / name).write_bytes(b"old")
    scan(local)
    before = files(local)
    pend(local, tag=activity.issue_tag(store(local, HEAD)["last"]))
    (local / STATE / "a.md").write_bytes(b"reconciled")
    (local / STATE / "gone.md").unlink()
    authorize(local, monkeypatch, "b")  # Another Guardian than the interrupted writer repairs.
    assert activity.repair(local, local.parent) == "repaired: 2 files retagged"
    assert entries(local)[-1]["what"] == "repaired by hand"
    assert entries(local)[-1]["by"] == "guardian-b"
    assert files(local)["a.md"]["tag"] > before["a.md"]["tag"]
    assert files(local)["b.md"] == before["b.md"]
    assert "gone.md" not in files(local)
    assert store(local, HEAD)["pending"] is None


def test_repair_after_log_saved_only_clears_pending(local: Path) -> None:
    scan(local)
    before = (local / LOG).read_bytes()
    tag = entries(local)[-1]["tag"]
    pend(local, tag=tag)
    assert activity.repair(local, local.parent) == f"repaired: write {tag} was already complete"
    assert (local / LOG).read_bytes() == before
    assert store(local, HEAD) == {"last": tag, "pending": None}


def test_repair_with_temp_lost_during_pending_restarts_log(local: Path) -> None:
    (local / STATE / "b.md").write_bytes(b"b")
    pend(local)
    activity.repair(local, local.parent)
    assert entries(local)[0]["what"] == "log started"
    assert files(local)["b.md"]["tag"] > LATER
    assert store(local, HEAD)["pending"] is None


def test_repair_without_pending_skips(local: Path) -> None:
    assert activity.repair(local, local.parent) == "skip: repair (already done)"
    assert not (local / HEAD).exists()
    scan(local)
    before = store(local, HEAD), store(local)
    assert activity.repair(local, local.parent) == "skip: repair (already done)"
    assert (store(local, HEAD), store(local)) == before


def test_repair_cli_reports_one_result(local: Path) -> None:
    result = CliRunner().invoke(main, ["--home", str(local.parent), "repair", "--repo", str(local)])
    assert (result.exit_code, result.output) == (0, "skip: repair (already done)\n")


def test_readable_head_behind_log_still_allows_a_new_tag(local: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    scan(local)
    tag = entries(local)[-1]["tag"]
    set_head(local, last="")
    monkeypatch.setattr(time, "time_ns", lambda: 0)
    write(local, "backlog", "add", IDEA["item"], intent=IDEA["intent"], tags={}, home=local.parent)
    assert entries(local)[-1]["tag"] > tag


@pytest.mark.parametrize("releases", [False, True])
def test_busy_head_reads_are_retried(local: Path, monkeypatch: pytest.MonkeyPatch, releases: bool) -> None:
    scan(local)
    original = Path.read_bytes
    attempts = 0

    def held(path: Path) -> bytes:
        nonlocal attempts
        if path == local / HEAD:
            attempts += 1
            if attempts == 1 or not releases:
                raise PermissionError("held")
        return original(path)

    monkeypatch.setattr(Path, "read_bytes", held)
    if releases:
        scan(local)
    else:
        with pytest.raises(StrategyError, match="activity log busy; try again"):
            scan(local)
    assert attempts > 1


def test_repair_explains_which_evidence_to_restore_or_remove(local: Path) -> None:
    scan(local)
    (local / HEAD).unlink()
    (local / LOG).write_bytes(b"{")
    with pytest.raises(StrategyError, match=r"restore head\.json.*remove.*activity\.json"):
        activity.repair(local, local.parent)
    assert not (local / HEAD).exists()
    assert (local / LOG).read_bytes() == b"{"


def test_unreadable_head_refuses_writes_and_repair_uses_its_date(local: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    head = local / HEAD
    head.parent.mkdir()
    head.write_bytes(b"bad")
    date = 1797499800000000000
    os.utime(head, ns=(date, date))
    monkeypatch.setattr(time, "time_ns", lambda: 0)
    with pytest.raises(StrategyError, match="tag record is missing or unreadable; run legion repair"):
        write(local, "backlog", "add", IDEA["item"], intent=IDEA["intent"], tags={}, home=local.parent)
    activity.repair(local, local.parent)
    assert int(store(local, HEAD)["last"], 36) > 1797499801000000


def test_repair_refuses_member_and_caller_without_a_guardian_launch(local: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("LEGION_ROLE", "member")
    with pytest.raises(StrategyError, match="Legion members cannot repair"):
        activity.repair(local, local.parent)
    monkeypatch.delenv("LEGION_ROLE")
    monkeypatch.setenv("LEGION_LAUNCH_ID", "b" * 32)
    with pytest.raises(StrategyError, match="no Guardian launch for"):
        activity.repair(local, local.parent)
    assert not (local / HEAD).exists()
    assert not (local / LOG).exists()


@pytest.mark.parametrize("root", [STATE, ".legion/temp"])
def test_activity_refuses_linked_roots(local: Path, root: str) -> None:
    target = local.parent / "outside"
    target.mkdir()
    path = local / root
    if path.exists():
        path.rmdir()
    make_link(path, target)
    with pytest.raises(StrategyError, match="links are not followed"):
        scan(local)
    assert list(target.iterdir()) == []
    assert not (local / HEAD).exists()


@pytest.mark.integration
def test_repair_refuses_linked_worktree(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    repo = make_repo(tmp_path, "shared", monkeypatch)
    linked = tmp_path / "linked"
    git(repo, "worktree", "add", "--quiet", str(linked))
    with pytest.raises(StrategyError, match="repair runs only in the main checkout"):
        activity.repair(linked, tmp_path)
    assert not (linked / LOG).exists()
    assert not (repo / HEAD).exists()


@pytest.mark.integration
def test_milestone_move_retags_moved_files(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    repo = make_repo(tmp_path, "shared", monkeypatch)
    scan(repo)
    old = f"goals/{GOAL}/milestones/{REVIEW}/"
    new = f"goals/{SIDE}/milestones/{REVIEW}/"
    before = {name.removeprefix(old): row for name, row in files(repo).items() if name.startswith(old)}
    mcp_write(repo, "goals_write", **review_move(repo, "planned", goalId=SIDE))
    after = files(repo)
    tag = entries(repo)[-1]["tag"]
    for name in before:
        assert old + name not in after
        assert after[new + name]["tag"] == tag
    assert tag > before["tasks/order.json"]["tag"]
    assert after[new + "tasks/order.json"]["hash"] == before["tasks/order.json"]["hash"]
    assert old + "tasks/order.json" in entries(repo)[-1]["files"]


@pytest.mark.integration
def test_snapshot_mismatch_stops_before_pending(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    repo = make_repo(tmp_path, "shared", monkeypatch)
    source = f"goals/{GOAL}/milestones/{REVIEW}/milestone.json"
    path = repo / STATE / source
    original = Path.replace

    def edit_after_scan(self: Path, target: Path) -> Path:
        result = original(self, target)
        if target == repo / LOG:
            path.write_bytes(path.read_bytes() + b"\n")
        return result

    seen = goals_show(repo, GOAL).tags
    (repo / STATE / "history/late.md").write_text("Saved after the read\n", encoding="utf-8")  # the write's scan logs it
    monkeypatch.setattr(Path, "replace", edit_after_scan)
    # A simple set has no destructive paths, so it reaches the scan comparison.
    data = json.loads(path.read_bytes())
    data["title"] = "Updated"
    with pytest.raises(StrategyError, match="changed between scan and write; try again"):
        write(repo, "goals", "set", data, target=Target(kind="milestone"), tags=seen, home=tmp_path)
    assert store(repo, HEAD)["pending"] is None
    assert path.read_bytes().endswith(b"\n")


@pytest.mark.integration
@pytest.mark.parametrize("log_lost", [False, True])
def test_missing_head_rebuilds_from_clean_checkout(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, log_lost: bool) -> None:
    repo = make_repo(tmp_path, "shared", monkeypatch)
    mcp_write(repo, "backlog_write", **IDEA)
    tag = store(repo, HEAD)["last"]
    assert git(repo, "log", "-1", "--format=%(trailers:key=Legion-Tag,valueonly)") == tag
    (repo / HEAD).unlink()
    if log_lost:
        (repo / LOG).unlink()
    monkeypatch.setattr(time, "time_ns", lambda: 0)
    assert write(repo, "backlog", "add", IDEA["item"], intent=IDEA["intent"], tags={}, home=tmp_path)["item"]
    assert store(repo, HEAD)["last"] > tag


@pytest.mark.integration
def test_pulled_trailer_is_a_floor_in_existing_and_fresh_clones(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    repo = make_repo(tmp_path, "shared", monkeypatch)
    other, fresh = tmp_path / "other", tmp_path / "fresh"
    git(tmp_path, "clone", "--quiet", str(repo), str(other))
    monkeypatch.setattr(time, "time_ns", lambda: 1797499800000000000)
    scan(other)
    old_tag = store(other, HEAD)["last"]

    monkeypatch.setattr(time, "time_ns", lambda: 1797499801000000000)
    mcp_write(repo, "backlog_write", **IDEA)
    incoming = git(repo, "log", "-1", "--format=%(trailers:key=Legion-Tag,valueonly)")
    assert incoming > old_tag
    git(other, "pull", "--ff-only")
    git(tmp_path, "clone", "--quiet", str(repo), str(fresh))
    monkeypatch.setattr(time, "time_ns", lambda: 0)

    for clone, letter, scan_reason in ((other, "b", "changed outside Legion"), (fresh, "c", "log started")):
        authorize(clone, monkeypatch, letter)
        git(clone, "config", "user.name", "Fixture Owner")
        git(clone, "config", "user.email", "fixture@example.invalid")
        mcp_write(clone, "backlog_write", **IDEA)
        observed, written = entries(clone)[-2:]
        assert observed["what"] == scan_reason
        assert incoming < observed["tag"] < written["tag"]
        assert git(clone, "log", "-1", "--format=%(trailers:key=Legion-Tag,valueonly)") == written["tag"]


@pytest.mark.integration
def test_lost_head_repair_requires_a_clean_state_checkout(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    repo = make_repo(tmp_path, "private", monkeypatch)
    mcp_write(repo, "backlog_write", **IDEA)
    (repo / HEAD).unlink()
    (repo / STATE / "owner.md").write_text("owner text", encoding="utf-8")
    with pytest.raises(StrategyError, match="tag record is missing or unreadable; run legion repair"):
        write(repo, "backlog", "add", IDEA["item"], intent=IDEA["intent"], tags={}, home=tmp_path)
    with pytest.raises(StrategyError, match=r"commit or restore .*owner\.md first"):
        activity.repair(repo, tmp_path)
    assert not (repo / HEAD).exists()


@pytest.mark.integration
def test_write_hash_is_from_written_bytes(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    repo = make_repo(tmp_path, "shared", monkeypatch)
    hook = repo / ".git/hooks/post-commit"
    hook.write_text('#!/bin/sh\nfor file in .legion/state/backlog/*.md; do printf hook >> "$file"; done\n', encoding="utf-8")
    hook.chmod(0o755)
    mcp_write(repo, "backlog_write", **IDEA)
    written = entries(repo)[-1]
    scan(repo)
    assert entries(repo)[-1]["what"] == "changed outside Legion"
    assert entries(repo)[-1]["files"] == [name for name in written["files"] if name.endswith(".md")]


def seeded(repo: Path) -> Path:
    seed(repo)
    scan(repo)
    return repo


def tag_of(repo: Path) -> str:
    return store(repo, HEAD)["last"]


def test_goals_list_tags_cover_items_and_orders(local: Path) -> None:
    seeded(local)
    tag = tag_of(local)
    report = goals_list(local)
    milestones = f"goals/{GOAL}/milestones"
    expected = {
        "goals/order.json": tag,
        f"goals/{GOAL}/goal.json": tag,
        f"goals/{SIDE}/goal.json": tag,
        f"{milestones}/order.json": tag,
        f"goals/{SIDE}/milestones/order.json": "none",
        f"{milestones}/{DOCS}/milestone.json": tag,
        f"{milestones}/{DOCS}/tasks/order.json": tag,
        f"{milestones}/{REVIEW}/tasks/order.json": tag,
        f"{milestones}/{POLISH}/tasks/order.json": "none",
        f"goals/{SIDE}/milestones/{OTHER}/milestone.json": tag,
        f"goals/{SIDE}/milestones/{OTHER}/tasks/order.json": "none",
    }
    expected.update({f"{milestones}/{DOCS}/tasks/{number}.json": tag for number in ("1", "2", "2.1", "3")})
    expected[f"{milestones}/{REVIEW}/milestone.json"] = expected[f"{milestones}/{REVIEW}/tasks/1.json"] = tag
    expected[f"{milestones}/{POLISH}/milestone.json"] = tag
    assert report.tags == expected
    assert report.interrupted is None


def test_goal_show_tags_cover_folder_including_hidden_tasks(local: Path) -> None:
    seeded(local)
    (local / STATE / "goals" / GOAL / "notes.md").write_text("owner notes\n", encoding="utf-8")
    report = goals_show(local, GOAL)
    assert report.goal is not None
    hidden = next(milestone for milestone in report.goal.milestones or [] if milestone.id == REVIEW)
    assert hidden.tasks is None
    folder = f"goals/{GOAL}/"
    assert {name for name in report.tags if name.startswith(folder + "milestones/" + REVIEW)} == {
        f"{folder}milestones/{REVIEW}/milestone.json",
        f"{folder}milestones/{REVIEW}/tasks/1.json",
        f"{folder}milestones/{REVIEW}/tasks/order.json",
    }
    assert report.tags[folder + "notes.md"] == tag_of(local) != report.tags[folder + "goal.json"]
    assert report.tags[f"{folder}milestones/{POLISH}/tasks/order.json"] == "none"
    assert all(name.startswith(folder) for name in report.tags)


def test_backlog_show_tags_item_and_companion(local: Path) -> None:
    seeded(local)
    first = backlog_show(local, ITEM_ONE)
    assert list(first.tags) == [f"backlog/{ITEM_ONE}.json"]
    (local / STATE / "backlog" / f"{ITEM_ONE}.md").write_text("details\n", encoding="utf-8")
    shown = backlog_show(local, ITEM_ONE)
    assert list(shown.tags) == [f"backlog/{ITEM_ONE}.json", f"backlog/{ITEM_ONE}.md"]
    assert shown.tags[f"backlog/{ITEM_ONE}.md"] > shown.tags[f"backlog/{ITEM_ONE}.json"]


def test_missing_order_file_is_none(local: Path) -> None:
    seeded(local)
    assert backlog_list(local).tags["backlog/order.json"] != "none"
    (local / STATE / "backlog/order.json").unlink()
    assert backlog_list(local).tags["backlog/order.json"] == "none"


def test_read_during_pending_returns_no_tags_and_message(local: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    seeded(local)
    pend(local)
    report = goals_list(local)
    assert report.tags == {}
    assert report.interrupted == "an earlier write was interrupted: hp5ydxf1db codex-a goals: update\nfiles: a.md, gone.md\nrepair these files from the state Git history, then run legion repair"
    assert report.goals
    monkeypatch.chdir(local)
    result = CliRunner().invoke(main, ["goals", "list"])
    assert result.exit_code == 0
    assert result.output.endswith(f"{report.interrupted}\n")
    assert json.loads(CliRunner().invoke(main, ["backlog", "list", "--json"]).stdout)["data"]["tags"] == {}


@pytest.mark.parametrize("marker", [("LEGION_ROLE", "member"), ("LEGION_TASK", "task.md")])
def test_member_read_writes_nothing(local: Path, monkeypatch: pytest.MonkeyPatch, marker: tuple[str, str]) -> None:
    seed(local)
    monkeypatch.setenv(*marker)
    for read in (lambda: goals_list(local), lambda: goals_show(local, "build"), lambda: backlog_list(local), lambda: backlog_show(local, ITEM_ONE)):
        with pytest.raises(StrategyError, match="Legion members cannot read strategy items"):
            read()
    assert not (local / HEAD).exists()
    assert not (local / LOG).exists()
    # The same read as an overseer starts the record.
    monkeypatch.delenv(marker[0])
    assert goals_list(local).tags
    assert (local / HEAD).exists()
    assert (local / LOG).exists()


def test_write_result_returns_changed_file_tags(local: Path) -> None:
    scan(local)
    result = write(local, "backlog", "add", IDEA["item"], intent=IDEA["intent"], tags={}, home=local.parent)
    item = result["item"]
    assert isinstance(item, dict)
    identifier = item["id"]
    tag = entries(local)[-1]["tag"]
    assert result["tags"] == {f"backlog/{identifier}.json": tag, f"backlog/{identifier}.md": tag}
    assert backlog_show(local, identifier).tags == result["tags"]


@pytest.mark.integration
def test_write_result_omits_removed_files(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    repo = make_repo(tmp_path, "shared", monkeypatch)
    item = backlog_show(repo, ITEM_ONE).items[0].model_dump(by_alias=True, exclude_none=True)
    written = write(repo, "backlog", "close", item, why="done", tags=backlog_show(repo, ITEM_ONE).tags | backlog_list(repo).tags, home=tmp_path)
    tags = written["tags"]
    assert isinstance(tags, dict)
    assert f"backlog/{ITEM_ONE}.json" not in tags
    assert set(tags.values()) == {entries(repo)[-1]["tag"]}


def test_activity_from_tag_is_inclusive(local: Path) -> None:
    path = local / STATE / "a.md"
    path.write_bytes(b"a")
    scan(local)
    path.write_bytes(b"b")
    scan(local)
    first, second = (entry["tag"] for entry in entries(local))
    log = read_log(local, first)
    assert [entry.tag for entry in log.entries] == [first, second]
    assert (log.entries[1].by, log.entries[1].what, log.entries[1].files) == ("", "changed outside Legion", ["a.md"])
    assert [entry.tag for entry in read_log(local, second).entries] == [second]
    assert read_log(local, "zzzzzzzzzz").entries == []


@pytest.mark.parametrize("since", ["0000000001", "none"])
def test_activity_older_than_log_says_read_fresh(local: Path, since: str) -> None:
    scan(local)
    with pytest.raises(StrategyError, match=f"read fresh: {since} is no longer in the activity log"):
        read_log(local, since)
    with pytest.raises(StrategyError, match="since must be a tag or none"):
        read_log(local, "Not-a-tag")


def test_activity_page_uses_log_snapshot(local: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    scan(local)
    for _ in range(24):
        assert add_note(local) is None
    original = entries(local)[1:]
    since = original[0]["tag"]
    monkeypatch.chdir(local)
    home = local.parent
    runner = CliRunner()
    command = ["--home", str(home), "mcp", "activity", "-p", "max_tokens", "1000"]
    words = [*command, "-p", "since", since]
    result = runner.invoke(main, words)
    assert result.exit_code == 0, result.output
    first = json.loads(result.stdout)["data"]
    tag = first["tag"]
    assert first["page"] == 1
    assert first["pages"] > 1
    assert tag != since
    assert tag in first["next"]

    assert add_note(local) is None
    assert len(entries(local)[1:]) == len(original) + 1
    continuation = ["-p", "tag", tag, "-p", "page"]
    parts = [first["text"]]
    for number in range(2, first["pages"] + 1):
        result = runner.invoke(main, [*words, *continuation, str(number)])
        assert result.exit_code == 0, result.output
        page = json.loads(result.stdout)["data"]
        assert (page["page"], page["tag"]) == (number, tag)
        assert bool(page["next"]) == (number < first["pages"])
        parts.append(page["text"])
    assert "".join(parts) == json.dumps({"entries": original, "interrupted": None}, ensure_ascii=False, indent=2)


def test_activity_bridge_returns_entries_and_errors(local: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    (local / STATE / "a.md").write_bytes(b"a")
    scan(local)
    tag = entries(local)[0]["tag"]
    monkeypatch.chdir(local)
    words = ["--home", str(local.parent), "mcp", "activity", "-p", "since"]
    result = CliRunner().invoke(main, [*words, tag])
    assert result.exit_code == 0
    assert json.loads(result.stdout) == {"ok": True, "data": {"entries": entries(local), "interrupted": None}, "warnings": [], "error": None}
    assert result.stderr == ""
    result = CliRunner().invoke(main, [*words, "zzzzzzzzzz"])
    assert result.exit_code == 0
    assert json.loads(result.stdout)["data"] == {"entries": [], "interrupted": None}
    pend(local)
    result = CliRunner().invoke(main, [*words, tag])
    assert result.exit_code == 0
    assert json.loads(result.stdout)["data"]["interrupted"].endswith("then run legion repair")
    result = CliRunner().invoke(main, [*words, "0000000001"])
    assert result.exit_code == 1
    assert result.stderr == ""
    assert json.loads(result.stdout) == {
        "ok": False,
        "data": None,
        "warnings": [],
        "error": {"code": "failed", "message": "read fresh: 0000000001 is no longer in the activity log"},
    }
    removed = CliRunner().invoke(main, ["activity", tag])
    assert removed.exit_code == 2
    assert "No such command 'activity'" in removed.stderr


@pytest.mark.integration
def test_linked_worktree_read_has_no_tags_and_no_io(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    repo = make_repo(tmp_path, "shared", monkeypatch)
    linked = tmp_path / "linked"
    git(repo, "worktree", "add", "--quiet", str(linked))
    assert goals_list(linked).tags == {}
    assert goals_show(linked, GOAL).tags == {}
    assert backlog_list(linked).interrupted is None
    assert not (linked / ".legion/temp").exists()
    assert not (repo / HEAD).exists()


@pytest.mark.integration
def test_activity_refuses_member_and_linked_worktree(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    repo = make_repo(tmp_path, "shared", monkeypatch)
    linked = tmp_path / "linked"
    git(repo, "worktree", "add", "--quiet", str(linked))
    with pytest.raises(StrategyError, match="activity runs only in the main checkout"):
        read_log(linked, "none")
    assert not (linked / ".legion/temp").exists()
    monkeypatch.setenv("LEGION_ROLE", "member")
    with pytest.raises(StrategyError, match="Legion members cannot read the activity log"):
        read_log(repo, "none")
    assert not (repo / HEAD).exists()


@pytest.mark.integration
def test_activity_tool_returns_the_log_through_mcp(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    repo = make_repo(tmp_path, "shared", monkeypatch)
    scan(repo)
    tag = entries(repo)[0]["tag"]
    failed, value = call(repo, "activity", {"since": tag})
    assert not failed
    assert value == {"result": {"entries": entries(repo), "interrupted": None}}
    failed, message = call(repo, "activity", {"since": "none"})
    assert failed
    assert "read fresh: none is no longer in the activity log" in message
    failed, message = call(repo, "activity", {"since": "--unknown"})
    assert failed
    assert "since must be a tag or none" in message


@pytest.fixture
def busy(local: Path) -> Iterator[Path]:
    # Another process holds the repository guard; this call gives up quickly.
    with _guard.guard(local):
        yield local


def test_busy_guard_gives_a_plain_cli_error_for_reads(busy: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.chdir(busy)
    for words in (["goals", "list"], ["backlog", "show", ITEM_ONE]):
        result = CliRunner().invoke(main, words)
        assert (result.exit_code, result.output) == (1, "Error: strategy is busy; try again\n")
        assert isinstance(result.exception, SystemExit)
    result = CliRunner().invoke(main, ["--home", str(busy.parent), "mcp", "activity", "-p", "since", TAG])
    assert result.exit_code == 1
    assert json.loads(result.stdout)["error"] == {"code": "failed", "message": "strategy is busy; try again"}


def test_ordinary_git_repository_never_waits_for_the_guard(busy: Path) -> None:
    (busy / ".legion/configuration/project.json").unlink()
    report = goals_list(busy)
    assert (report.tags, report.interrupted) == ({}, None)


def test_read_during_a_failed_save_pairs_each_tag_with_the_bytes_returned(local: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    seeded(local)
    first_tag = tag_of(local)
    goal = local / STATE / f"goals/{GOAL}/goal.json"
    original, saved = Path.read_bytes, []

    def save_after_the_scan_reads(path: Path) -> bytes:
        data = original(path)
        if path == goal and not saved:
            saved.append(True)
            write_json(goal, {**json.loads(data), "title": "Edited by hand"})
        return data

    with monkeypatch.context() as patch:
        patch.setattr(Path, "read_bytes", save_after_the_scan_reads)
        report = goals_list(local)
    assert report.goals[0].title == "Build docs"
    assert report.tags[f"goals/{GOAL}/goal.json"] == first_tag
    later = goals_list(local)
    assert later.goals[0].title == "Edited by hand"
    assert later.tags[f"goals/{GOAL}/goal.json"] > first_tag
    assert entries(local)[-1]["what"] == "changed outside Legion"


def test_unborn_branch_is_not_a_failure(tmp_path: Path) -> None:
    repo = tmp_path / "repo"
    init_repo(repo)
    write_scaffold(repo)
    (repo / STATE).mkdir(parents=True, exist_ok=True)
    git(repo, "add", "--", ".legion/configuration", ".legion/scripts")
    report = goals_list(repo)
    assert (report.tags, report.interrupted) == ({"goals/order.json": "none"}, None)
    assert store(repo, HEAD) == {"last": entries(repo)[0]["tag"], "pending": None}
    # Unsaved state files keep a lost head from being rebuilt, but the read still answers.
    seed(repo)
    (repo / HEAD).unlink()
    answered = goals_list(repo)
    assert (answered.tags, len(answered.goals)) == ({}, 2)
    assert answered.interrupted == activity.LOST


@pytest.mark.parametrize(("ref_exit", "fails"), [(1, False), (128, True), (0, True)])
def test_only_a_confirmed_missing_branch_ref_means_no_trailers(local: Path, monkeypatch: pytest.MonkeyPatch, ref_exit: int, fails: bool) -> None:
    def git_that_cannot_log(_command: str, arguments: list[str], **_options: object) -> RunResult:
        outputs = {"--show-toplevel": str(local), "symbolic-ref": "refs/heads/main"}
        output = next((text for word, text in outputs.items() if word in arguments), "")
        exit_code = 128 if "log" in arguments else ref_exit if "show-ref" in arguments else 0
        return RunResult(exit_code=exit_code, output=output, error="", timed_out=False)

    monkeypatch.setattr(_repository, "run_command", git_that_cannot_log)
    if fails:
        with pytest.raises(StrategyError, match="could not read strategy tags from Git"):
            goals_list(local)
    else:
        assert goals_list(local).tags == {"goals/order.json": "none"}


def test_scaffold_files_that_git_does_not_track_never_enter_the_guard(busy: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    def untracked(_command: str, arguments: list[str], **_options: object) -> RunResult:
        output = str(busy) if "--show-toplevel" in arguments else ""
        return RunResult(exit_code=1 if "ls-files" in arguments else 0, output=output, error="", timed_out=False)

    monkeypatch.setattr(_repository, "run_command", untracked)
    seed(busy)
    report = goals_list(busy)
    assert (report.tags, len(report.goals), report.interrupted) == ({}, 2, None)
    assert not (busy / HEAD).exists()
    assert not (busy / LOG).exists()


@pytest.fixture
def dismissed_while_waiting(local: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    # Dismiss removes the scaffold after a caller passed the preflight and while it waits for the guard.
    real_guard = _guard.guard

    @contextmanager
    def guard_then_dismiss(repo: Path, **options: Any) -> Iterator[Path]:
        with real_guard(repo, **options) as held:
            (repo / ".legion/configuration/project.json").unlink()
            yield held

    monkeypatch.setattr(_guard, "guard", guard_then_dismiss)
    seed(local)
    return local


def test_read_that_waited_through_a_dismiss_stays_untagged_and_writes_nothing(dismissed_while_waiting: Path) -> None:
    report = goals_list(dismissed_while_waiting)
    assert (report.tags, len(report.goals), report.interrupted) == ({}, 2, None)
    assert not (dismissed_while_waiting / HEAD).exists()
    assert not (dismissed_while_waiting / LOG).exists()


def test_activity_that_waited_through_a_dismiss_is_refused_and_writes_nothing(dismissed_while_waiting: Path) -> None:
    with pytest.raises(StrategyError, match="this repository is not orchestrated"):
        read_log(dismissed_while_waiting, TAG)
    assert not (dismissed_while_waiting / HEAD).exists()
    assert not (dismissed_while_waiting / LOG).exists()


def test_empty_folders_keep_their_missing_record_diagnostics(local: Path) -> None:
    seed(local)
    (local / STATE / "goals/20261101-100900-e001").mkdir()
    (local / STATE / f"goals/{GOAL}/milestones/20261101-100900-e002").mkdir()
    tracked = goals_list(local)
    assert tracked.interrupted is None
    assert "goals/20261101-100900-e001/goal.json: the file is missing" in tracked.problems
    # The same folders read straight from disk in an unorchestrated repository.
    assert tracked.problems == _read.goals_list(local).problems


def test_activity_checks_the_cursor_before_looking_at_the_log(local: Path) -> None:
    pend(local)
    for since in ("Not-a-tag", "none"):
        message = "since must be a tag or none" if since != "none" else "read fresh: none is no longer in the activity log"
        with pytest.raises(StrategyError, match=message):
            read_log(local, since)
    # A valid tag with no log yet reports the interruption instead.
    log = read_log(local, LATER)
    assert log.entries == []
    assert log.interrupted is not None
    assert log.interrupted.startswith("an earlier write was interrupted")
