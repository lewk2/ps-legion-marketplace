# The dispatch journal and `legion wait`, with real SQLite files and real processes as runners.
import json
import os
import sqlite3
import subprocess
import sys
import threading
import time
from pathlib import Path

import psutil
import pytest

from cli_runner import run
from dispatch_fakes import JOURNAL_INTENT, reserve
from legion.core import _home, _stop_event
from legion.services.dispatch import _journal, wait
from legion.services.dispatch._runner import run_dispatch
from waiting import eventually

pytestmark = pytest.mark.integration

RUNNER = """
import sys, time
from pathlib import Path
from legion.services.dispatch import _journal
home, id, flag = Path(sys.argv[1]), sys.argv[2], Path(sys.argv[3])
import psutil
me = psutil.Process()
assert _journal.claim(home, id, me.pid, me.create_time())
Path(str(flag) + ".claimed").write_text(str(me.pid))
while not flag.exists():
    time.sleep(0.05)
_journal.finish(home, id, me.pid, "done", exit_code=0, session_id="s-1")
"""

RESERVER = """
import sys
from pathlib import Path
from dispatch_fakes import reserve
print(reserve(Path(sys.argv[1]), "same-id"))
"""

HERE = str(Path(__file__).parent)


def test_unsettled_filters_remote_runs_and_keeps_cleanup_until_cleared(tmp_path: Path) -> None:
    assert _journal.unsettled(tmp_path) == []
    assert reserve(tmp_path, "first", account="claude-a", launch={"worker": "worker-a", "remote": "pending"})
    assert reserve(tmp_path, "second", account="claude-b", launch={"worker": "worker-a", "remote": "pending"})
    assert reserve(tmp_path, "third", account="claude-b", launch={"worker": "worker-b", "remote": "pending"})
    assert reserve(tmp_path, "local", account="claude-a")
    pid = os.getpid()
    assert _journal.claim(tmp_path, "first", pid, 1)
    assert not _journal.clear_cleanup(tmp_path, "first")
    assert not _journal.finish(tmp_path, "first", pid + 1, "done", exit_code=0, settlement_cleanup=True)
    assert _journal.unsettled(tmp_path, account="claude-a") == ["first"]
    assert _journal.unsettled(tmp_path, account="claude-b") == ["second", "third"]
    assert _journal.unsettled(tmp_path, worker="worker-a") == ["first", "second"]
    assert _journal.unsettled(tmp_path, account="claude-b", worker="worker-a") == ["second"]
    assert _journal.finish(tmp_path, "first", pid, "done", exit_code=0, settlement_cleanup=True)
    assert _journal.unsettled(tmp_path, worker="worker-a") == ["first", "second"]
    assert _journal.clear_cleanup(tmp_path, "first")
    assert not _journal.clear_cleanup(tmp_path, "first")
    assert _journal.unsettled(tmp_path, worker="worker-a") == ["second"]


def temp_file(home: Path, name: str) -> Path:
    return home / "wt" / ".legion" / "temp" / name


def start_runner(home: Path, id: str, flag: Path) -> subprocess.Popen[bytes]:
    runner = subprocess.Popen([sys.executable, "-c", RUNNER, str(home), id, str(flag)])

    def claimed() -> bool:
        if Path(str(flag) + ".claimed").exists():
            return True
        assert runner.poll() is None, "runner exited before claiming"
        return False

    eventually(claimed, f"runner to claim {id}")
    return runner


def collect(home: Path, id: str, capsys: pytest.CaptureFixture[str], *extra: str) -> tuple[int, list[str]]:
    capsys.readouterr()
    code = run(["--home", str(home), "wait", id, *extra])
    captured = capsys.readouterr()
    return code, (captured.out + captured.err).splitlines()


def test_remote_worktree_and_close_wait_for_cleanup(tmp_path: Path) -> None:
    assert reserve(tmp_path, launch={"worker": "worker-a", "remote": "pending"})
    assert _journal.worktree_conflict(tmp_path, "wt") == ("task-1", "pending")
    assert _journal.account_dispatch(tmp_path, "claude-a", tmp_path / "account") is None
    message = r"dispatch task-1 still has a result to settle on worker worker-a; run legion mcp dispatch -p action collect -p id task-1\."
    with pytest.raises(_journal.DispatchError, match="dispatch task-1 is still starting"):
        _journal.close_dispatch(tmp_path, "task-1")
    me = psutil.Process()
    assert _journal.claim(tmp_path, "task-1", me.pid, me.create_time())
    assert _journal.finish(tmp_path, "task-1", me.pid, "done", exit_code=0, settlement_cleanup=True)
    assert _journal.worktree_conflict(tmp_path, "wt") == ("task-1", "cleanup")
    with pytest.raises(_journal.DispatchError, match=message):
        _journal.close_dispatch(tmp_path, "task-1")
    assert _journal.clear_cleanup(tmp_path, "task-1")
    assert _journal.worktree_conflict(tmp_path, "wt") is None
    assert _journal.close_dispatch(tmp_path, "task-1") == "closed: dispatch task-1"


def reserve_task_key(home: Path, repo: Path, key: str, *, remote: bool = False) -> None:
    assert reserve(home, repo=repo, launch={"remote": "pending"} if remote else None)
    # Seed a format-1 request record using the existing journal fixture.
    with sqlite3.connect(_home.dispatch_journal(home)) as db:
        db.execute("UPDATE dispatches SET request = json_set(request, '$.task_key', ?) WHERE id = 'task-1'", (key,))


def test_task_key_lookup_skips_its_own_prior_row_in_cleanup(tmp_path: Path) -> None:
    key = "20261217-094500-c3d4/2"
    repo = tmp_path / "repo"
    repo.mkdir()
    reserve_task_key(tmp_path, repo, key, remote=True)
    assert _journal.claim(tmp_path, "task-1", os.getpid(), 1)
    assert _journal.finish(tmp_path, "task-1", os.getpid(), "done", exit_code=0, settlement_cleanup=True)
    assert _journal.task_dispatch(tmp_path, repo, key, skip=None) == "task-1"
    assert _journal.task_dispatch(tmp_path, repo, key, skip="task-1") is None


def test_task_key_in_other_repository_is_not_refused(tmp_path: Path) -> None:
    key = "20261217-094500-c3d4/2"
    repo = tmp_path / "repo"
    other = tmp_path / "other"
    repo.mkdir()
    other.mkdir()
    reserve_task_key(tmp_path, repo, key)
    assert _journal.task_dispatch(tmp_path, other / ".." / "repo", key, skip=None) == "task-1"
    assert _journal.task_dispatch(tmp_path, other, key, skip=None) is None


@pytest.mark.parametrize(
    ("worker", "holds_folder", "contained"),
    [("local", True, False), ("container", True, True), ("container:analysis", True, True), ("build-box", False, False), ("ssh:local", False, False)],
)
def test_account_folder_hold_uses_the_recorded_worker(tmp_path: Path, worker: str, holds_folder: bool, contained: bool) -> None:
    folder = tmp_path / "profile"
    launch = {"worker": worker, "fingerprint": ["claude", None, str(folder)], "remote": "pending"}
    assert reserve(tmp_path, launch=launch)
    assert _journal.account_dispatch(tmp_path, "claude-a", folder) == ("task-1" if holds_folder else None)
    assert _journal.account_dispatch(tmp_path, "renamed", folder / "nested") == ("task-1" if holds_folder else None)
    assert _journal.account_dispatch(tmp_path, "claude-a", folder, contained_only=True) == ("task-1" if contained else None)
    assert _journal.worktree_conflict(tmp_path, "wt") == ("task-1", "pending")


def test_unstarted_dispatch_without_a_worker_releases_its_reservation(tmp_path: Path) -> None:
    assert reserve(tmp_path, launch={"run_token": "a" * 32, "remote": "pending"})
    assert run_dispatch(tmp_path, "task-1") == 1
    assert (row := _journal.get(tmp_path, "task-1")) is not None
    assert row["state"] == "failed"
    assert _journal.worktree_conflict(tmp_path, "wt") is None


def test_wait_for_a_lost_remote_runner_works_without_ssh(tmp_path: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("PATH", str(tmp_path))
    assert reserve(tmp_path, launch={"worker": "worker-a", "remote": "pending"})
    assert _journal.claim(tmp_path, "task-1", os.getpid(), 1)
    code, lines = collect(tmp_path, "task-1", capsys, "--timeout", "0")
    assert code == 4
    assert lines[0] == "lost: task-1: the host runner ended; legion mcp dispatch -p action collect -p id task-1"
    assert all("retired" not in line for line in lines)
    assert _journal.worktree_conflict(tmp_path, "wt") == ("task-1", "pending")


def test_remote_outputs_stay_reserved_until_the_phase_clears(tmp_path: Path) -> None:
    streams = {
        str(temp_file(tmp_path, "report.md.log.member-stdout")): "stdout.tail",
        str(temp_file(tmp_path, "report.md.log.member-stderr")): "stderr.tail",
    }
    assert reserve(tmp_path, launch={"worker": "worker-a", "remote": "pending"}, streams=streams)
    outputs = {temp_file(tmp_path, name) for name in ("report.md", "report.md.stdout.md", "report.md.log", "report.md.last.md", "report.md.task-1.unimported.bundle")}
    outputs.update(Path(path) for path in streams)
    assert _journal.claim(tmp_path, "task-1", os.getpid(), 1)
    assert _journal.finish_late(tmp_path, "task-1", "lost", succeeded=True, exit_code=0) is None
    _journal.reconcile(tmp_path)
    row = _journal.get(tmp_path, "task-1")
    assert row is not None
    assert row["state"] == "lost"
    assert _journal.reserved_outputs(tmp_path) == outputs
    assert _journal.finish_late(tmp_path, "task-1", "lost", succeeded=True, exit_code=0) == "done"
    assert _journal.reserved_outputs(tmp_path) == outputs
    assert _journal.clear_cleanup(tmp_path, "task-1")
    assert _journal.reserved_outputs(tmp_path) == set()


@pytest.mark.parametrize("expired", [False, True])
def test_a_remote_runner_that_never_claims_releases_the_worktree(tmp_path: Path, expired: bool) -> None:
    assert reserve(tmp_path, launch={"worker": "worker-a", "remote": "pending"}, claim_seconds=-1 if expired else 60)
    if expired:
        _journal.reconcile(tmp_path)
    else:
        _journal.fail_unclaimed(tmp_path, "task-1", "runner did not start")
    assert _journal.worktree_conflict(tmp_path, "wt") is None
    assert _journal.close_dispatch(tmp_path, "task-1") == "closed: dispatch task-1"


def test_wait_names_only_the_bundle_its_own_run_published(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    pid = os.getpid()
    for id in ("first", "second"):
        assert reserve(tmp_path, id, launch={"worker": "worker-a", "remote": "pending"})
        assert _journal.claim(tmp_path, id, pid, 1)
        assert _journal.finish(tmp_path, id, pid, "failed", exit_code=1, settlement_cleanup=True, result_collected=True)
        assert _journal.clear_cleanup(tmp_path, id)
        assert _journal.close_dispatch(tmp_path, id) == f"closed: dispatch {id}"
        if id == "first":
            assert not any(temp_file(tmp_path, "report.md").parent.glob("*.bundle"))
    bundle = _journal.unimported_bundle(temp_file(tmp_path, "report.md"), "second")
    bundle.parent.mkdir(parents=True, exist_ok=True)
    bundle.write_bytes(b"bundle")
    assert bundle.name == "report.md.second.unimported.bundle"
    assert not any(line.startswith("bundle:") for line in collect(tmp_path, "first", capsys, "--timeout", "0")[1])
    assert f"bundle: {bundle}" in collect(tmp_path, "second", capsys, "--timeout", "0")[1]


def test_wait_for_an_unknown_id_exits_2_and_creates_no_journal(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    code, lines = collect(tmp_path, "missing-id", capsys, "--timeout", "0")
    assert (code, lines) == (2, ["unknown dispatch missing-id"])
    assert not (tmp_path / ".legion" / "dispatch.sqlite3").exists()


def test_concurrent_reservations_of_one_id_make_one_row(tmp_path: Path) -> None:
    environment = {**os.environ, "PYTHONPATH": HERE}
    runners = [subprocess.Popen([sys.executable, "-c", RESERVER, str(tmp_path)], stdout=subprocess.PIPE, text=True, env=environment) for _ in range(4)]
    answers = [process.communicate(timeout=60)[0].strip() for process in runners]
    assert sorted(answers) == ["False", "False", "False", "True"]
    with sqlite3.connect(tmp_path / ".legion" / "dispatch.sqlite3") as connection:
        assert connection.execute("SELECT count(*) FROM dispatches").fetchone() == (1,)


def test_the_request_record_carries_the_fields_a_dashboard_shows(tmp_path: Path) -> None:
    assert reserve(tmp_path, launch_id="launch-a", expected=30)
    saved = _journal.get(tmp_path, "task-1")
    assert saved is not None
    request = json.loads(saved["request"])
    temp = temp_file(tmp_path, "")
    assert request == {
        "repo": str(tmp_path / "repo"),
        "worktree": str(tmp_path / "wt"),
        "brief": str(temp_file(tmp_path, "brief.md")),
        "task": "Task 4 · Journal",
        "intent": JOURNAL_INTENT,
        "report": str(temp_file(tmp_path, "report.md")),
        "stdout": str(temp_file(tmp_path, "report.md.stdout.md")),
        "log": str(temp_file(tmp_path, "report.md.log")),
        "fallback": str(temp_file(tmp_path, "report.md.last.md")),
        "temp": str(temp),
        "account": "claude-a",
        "tool": "claude",
        "model": None,
        "mode": "build",
        "caller": "guardian-a",
        "expected_minutes": 30,
    }
    assert json.loads(saved["launch"])["launch_id"] == "launch-a"
    assert saved["requested_at"] > 0
    assert saved["claim_by"] > saved["requested_at"]


def test_a_reserved_dispatch_waits_as_pending_with_exit_5(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    reserve(tmp_path, expected=30)
    code, lines = collect(tmp_path, "task-1", capsys, "--timeout", "0")
    assert code == 5
    assert lines[0] == "pending: task-1 starting (expected 30)"
    assert lines[1] == f"report: {temp_file(tmp_path, 'report.md')} (missing)"
    assert lines[2] == f"fallback: {temp_file(tmp_path, 'report.md.last.md')} (missing)"
    assert lines[3] == f"log: {temp_file(tmp_path, 'report.md.log')}"


@pytest.mark.parametrize("recorded_spawn", [False, True], ids=["no-identity", "live-spawn-identity"])
def test_an_unclaimed_row_past_its_deadline_fails_and_a_late_claim_fails(tmp_path: Path, capsys: pytest.CaptureFixture[str], recorded_spawn: bool) -> None:
    reserve(tmp_path, claim_seconds=-1)
    me = psutil.Process()
    if recorded_spawn:
        _journal.record_spawn_identity(tmp_path, "task-1", me.pid, me.create_time())
    assert not _journal.claim(tmp_path, "task-1", me.pid, me.create_time())
    row = _journal.get(tmp_path, "task-1")
    assert row is not None
    assert row["state"] == "starting"
    code, lines = collect(tmp_path, "task-1", capsys, "--timeout", "0")
    assert code == 1
    assert lines[0] == "failed: task-1: runner did not claim in time"
    assert not _journal.claim(tmp_path, "task-1", me.pid, me.create_time())
    assert (row := _journal.get(tmp_path, "task-1")) is not None
    assert row["state"] == "failed"
    assert _journal.worktree_conflict(tmp_path, "wt") is None


def test_wait_leaves_an_expired_identified_reservation_to_an_active_update(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    reserve(tmp_path, claim_seconds=-1)
    me = psutil.Process()
    _journal.record_spawn_identity(tmp_path, "task-1", me.pid, me.create_time())
    _stop_event.raise_stop(tmp_path)

    code, lines = collect(tmp_path, "task-1", capsys, "--timeout", "0")
    assert (code, lines[0]) == (5, "pending: task-1 starting")


def test_a_claim_before_the_deadline_runs_and_the_runner_finish_reads_done(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    reserve(tmp_path)
    flag = tmp_path / "release"
    runner = start_runner(tmp_path, "task-1", flag)
    try:
        code, lines = collect(tmp_path, "task-1", capsys, "--timeout", "0")
        assert (code, lines[0]) == (5, "pending: task-1 running 0 min")
        flag.touch()
        runner.wait(timeout=30)
    finally:
        runner.kill()
    report = temp_file(tmp_path, "report.md")
    report.parent.mkdir(parents=True)
    report.write_text("done", encoding="utf-8")
    code, lines = collect(tmp_path, "task-1", capsys)
    assert code == 0
    assert lines[0] == "done: task-1 exit 0 after 0 min"
    assert lines[1] == f"report: {report} (present)"
    assert "session: s-1" in lines


def test_a_killed_claimed_runner_makes_the_dispatch_lost(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    reserve(tmp_path)
    release = tmp_path / "never"
    runner = start_runner(tmp_path, "task-1", release)
    try:
        row = _journal.get(tmp_path, "task-1")
        assert row is not None
        # On Windows the Popen PID can belong to the virtual environment's launcher.
        claimed = psutil.Process(row["runner_pid"])
        assert claimed.create_time() == row["runner_started"]
        claimed.kill()
        claimed.wait(timeout=30)
    finally:
        release.touch()
        runner.wait(timeout=30)
    code, lines = collect(tmp_path, "task-1", capsys, "--timeout", "0")
    assert code == 4
    assert lines[0] == "lost: task-1: runner ended without a finish"
    assert _journal.worktree_conflict(tmp_path, "wt") is None
    assert not _journal.finish(tmp_path, "task-1", claimed.pid, "done", exit_code=0)


@pytest.mark.parametrize("offset", [3600, 0.1])
def test_a_live_process_with_another_start_time_reads_as_a_gone_runner(tmp_path: Path, capsys: pytest.CaptureFixture[str], offset: float) -> None:
    reserve(tmp_path)
    me = psutil.Process()
    assert _journal.claim(tmp_path, "task-1", me.pid, me.create_time() - offset)
    assert collect(tmp_path, "task-1", capsys, "--timeout", "0")[0] == 4


def test_a_live_runner_with_the_recorded_start_time_stays_running(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    reserve(tmp_path)
    me = psutil.Process()
    assert _journal.claim(tmp_path, "task-1", me.pid, me.create_time())
    assert collect(tmp_path, "task-1", capsys, "--timeout", "0")[0] == 5


@pytest.mark.parametrize(("status", "code"), [(psutil.STATUS_ZOMBIE, 4), ("denied", 5)])
def test_wait_treats_zombie_runners_as_gone_and_keeps_unreadable_runners_active(tmp_path: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch, status: str, code: int) -> None:
    reserve(tmp_path)
    me = psutil.Process()
    assert _journal.claim(tmp_path, "task-1", me.pid, me.create_time())

    def probe(process: psutil.Process) -> str:
        assert process.pid == me.pid
        if status == "denied":
            raise psutil.AccessDenied(process.pid)
        return status

    monkeypatch.setattr(psutil.Process, "status", probe)
    assert collect(tmp_path, "task-1", capsys, "--timeout", "0")[0] == code


@pytest.mark.parametrize(
    ("state", "reason", "code", "first"),
    [
        ("failed", "tool exited", 1, "failed: task-1 exit 3 after 0 min: tool exited"),
        ("stopped", "stopped by an update", 3, "stopped: task-1: stopped by an update"),
    ],
)
def test_failed_and_stopped_runs_read_with_their_reason_and_exit_code(tmp_path: Path, capsys: pytest.CaptureFixture[str], state: str, reason: str, code: int, first: str) -> None:
    reserve(tmp_path)
    me = psutil.Process()
    assert _journal.claim(tmp_path, "task-1", me.pid, me.create_time())
    assert _journal.finish(tmp_path, "task-1", me.pid, state, exit_code=3 if state == "failed" else None, reason=reason, checkout="changed")
    result_code, lines = collect(tmp_path, "task-1", capsys)
    assert (result_code, lines[0]) == (code, first)
    assert lines[-1] == "checkout: changed"


def test_a_first_wait_returns_overdue_at_the_expected_end_then_a_fresh_wait_blocks(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    reserve(tmp_path, expected=1, requested_at=time.time() - 59, claim_seconds=3600)
    began = time.monotonic()
    code, lines = collect(tmp_path, "task-1", capsys, "--timeout", "30")
    assert (code, lines[0]) == (5, "overdue: task-1 starting (expected 1)")
    assert time.monotonic() - began < 30
    began = time.monotonic()
    code, lines = collect(tmp_path, "task-1", capsys, "--timeout", "2")
    assert (code, lines[0]) == (5, "overdue: task-1 starting (expected 1)")
    assert time.monotonic() - began >= 1.5


def test_a_journal_with_another_format_is_refused_untouched(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    path = tmp_path / ".legion" / "dispatch.sqlite3"
    path.parent.mkdir()
    with sqlite3.connect(path) as connection:
        connection.execute("PRAGMA user_version = 7")
    connection.close()
    before = path.read_bytes()
    code, lines = collect(tmp_path, "task-1", capsys, "--timeout", "0")
    assert (code, lines) == (2, [f"{path} has another format; move it aside"])
    assert path.read_bytes() == before


def test_a_journal_locked_past_the_busy_wait_reads_busy(tmp_path: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(_journal, "BUSY_SECONDS", 0.2)
    reserve(tmp_path)
    holder = sqlite3.connect(tmp_path / ".legion" / "dispatch.sqlite3", isolation_level=None)
    holder.execute("BEGIN IMMEDIATE")
    try:
        code, lines = collect(tmp_path, "task-1", capsys, "--timeout", "0")
    finally:
        holder.close()
    assert (code, lines) == (2, ["dispatch journal is busy; try again"])


def test_a_claim_waiting_on_a_lock_past_its_deadline_fails(tmp_path: Path) -> None:
    reserve(tmp_path, claim_seconds=1)
    me = psutil.Process()
    holder = sqlite3.connect(tmp_path / ".legion" / "dispatch.sqlite3", isolation_level=None, check_same_thread=False)
    holder.execute("BEGIN IMMEDIATE")
    releaser = threading.Timer(2, lambda: holder.execute("COMMIT"))
    releaser.start()
    try:
        assert not _journal.claim(tmp_path, "task-1", me.pid, me.create_time())
    finally:
        releaser.join()
        holder.close()
    row = _journal.get(tmp_path, "task-1")
    assert row is not None
    assert row["state"] == "starting"


def test_a_corrupt_journal_is_one_distinct_line(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    path = tmp_path / ".legion" / "dispatch.sqlite3"
    path.parent.mkdir()
    path.write_bytes(b"this is not a database" * 100)
    code, lines = collect(tmp_path, "task-1", capsys, "--timeout", "0")
    assert (code, lines) == (2, [f"{path} is not a readable journal; move it aside"])


def test_a_folder_at_the_journal_path_is_not_a_busy_journal(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    path = tmp_path / ".legion" / "dispatch.sqlite3"
    path.mkdir(parents=True)
    code, lines = collect(tmp_path, "task-1", capsys, "--timeout", "0")
    assert (code, lines) == (2, [f"{path} is not a readable journal; move it aside"])


@pytest.mark.skipif(os.name != "posix", reason="POSIX permission bits")
def test_the_journal_and_its_rollback_file_are_owner_only_from_creation(tmp_path: Path) -> None:
    previous = os.umask(0)
    try:
        reserve(tmp_path)
    finally:
        os.umask(previous)
    journal = tmp_path / ".legion" / "dispatch.sqlite3"
    for path in (journal, journal.with_name(journal.name + "-journal")):
        assert path.stat().st_mode & 0o077 == 0


def test_a_linked_rollback_file_is_refused_and_nothing_is_written_through_it(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    reserve(tmp_path)
    journal = tmp_path / ".legion" / "dispatch.sqlite3"
    rollback = journal.with_name(journal.name + "-journal")
    target = tmp_path / "elsewhere"
    rollback.unlink(missing_ok=True)
    try:
        rollback.symlink_to(target)
    except OSError:
        pytest.skip("symbolic links need a privilege here")
    code, lines = collect(tmp_path, "task-1", capsys, "--timeout", "0")
    assert (code, lines) == (2, [f"{rollback} contains a link; use a real path"])
    assert not target.exists()


def test_a_file_where_the_journal_folder_should_be_is_one_unreadable_line(tmp_path: Path) -> None:
    (tmp_path / ".legion").write_text("not a folder", encoding="utf-8")
    expected = f"{tmp_path / '.legion' / 'dispatch.sqlite3'} is not a readable journal; move it aside"
    with pytest.raises(_journal.DispatchError) as failure:
        reserve(tmp_path)
    assert str(failure.value) == expected


@pytest.mark.parametrize("started", [None, float("nan"), float("inf"), 0.0, -1.0])
def test_a_claim_without_a_usable_start_time_is_refused_before_any_change(tmp_path: Path, started: float | None) -> None:
    reserve(tmp_path)
    with pytest.raises(_journal.DispatchError, match="start time is unreadable"):
        _journal.claim(tmp_path, "task-1", os.getpid(), started)
    row = _journal.get(tmp_path, "task-1")
    assert row is not None
    assert row["state"] == "starting"


def test_a_running_row_with_no_recorded_identity_reads_as_lost(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    reserve(tmp_path)
    with sqlite3.connect(tmp_path / ".legion" / "dispatch.sqlite3") as connection:
        connection.execute("UPDATE dispatches SET state = 'running', started_at = ?", (time.time(),))
    connection.close()
    assert collect(tmp_path, "task-1", capsys, "--timeout", "0")[0] == 4


@pytest.mark.skipif(os.name != "posix", reason="POSIX permission bits")
def test_an_accessible_journal_is_tightened_on_the_next_use(tmp_path: Path) -> None:
    reserve(tmp_path)
    journal = tmp_path / ".legion" / "dispatch.sqlite3"
    journal.chmod(0o644)
    assert wait(tmp_path, "task-1", 0).code == 5
    assert journal.stat().st_mode & 0o077 == 0


def test_the_journal_stores_no_brief_text_and_is_a_real_file_under_the_home(tmp_path: Path) -> None:
    reserve(tmp_path)
    with sqlite3.connect(tmp_path / ".legion" / "dispatch.sqlite3") as connection:
        columns = [row[1] for row in connection.execute("PRAGMA table_info(dispatches)")]
        assert connection.execute("PRAGMA user_version").fetchone() == (1,)
    assert "brief" not in columns
    assert "closed_at" in columns
    assert wait(tmp_path, "task-1", 0).code == 5


def test_journal_without_closure_column_refuses_without_migrating(tmp_path: Path) -> None:
    reserve(tmp_path)
    path = tmp_path / ".legion" / "dispatch.sqlite3"
    with sqlite3.connect(path) as connection:
        connection.execute("ALTER TABLE dispatches DROP COLUMN closed_at")
    with pytest.raises(_journal.DispatchError, match="has another format"):
        wait(tmp_path, "task-1", 0)
