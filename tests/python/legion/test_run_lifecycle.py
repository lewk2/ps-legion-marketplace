# One run lifecycle: the same cases run over Standard, Contained (Docker fake) and SSH (fake worker).
# The placement-specific boundaries stay in test_dispatch, test_contained, test_remote_dispatch and test_exchange.

import errno
import json
import os
import shutil
import sqlite3
from concurrent.futures import ThreadPoolExecutor
from contextlib import ExitStack, suppress
from dataclasses import dataclass
from pathlib import Path
from time import monotonic, sleep
from typing import Any, Literal

import psutil
import pytest
from click.testing import CliRunner
from container_fakes import Containers
from filelock import FileLock
from test_contained import CONTAINED_WAIT, configure_guest
from test_contained import containers as containers_fixture
from test_dispatch import (
    DispatchBench,
    admit_without_running,
    finish_for_resume,
    git,
)
from test_dispatch import dispatch as dispatch_fixture
from test_remote_dispatch import ACCOUNT, Bench
from test_remote_dispatch import bench as ssh_bench_fixture

from legion.cli import main
from legion.core import _home, _stop_event
from legion.services.dispatch import (
    CollectResult,
    DispatchError,
    Request,
    _exchange,
    _journal,
    close_dispatch,
    collect,
    run_dispatch,
    start,
)
from legion.services.dispatch._exchange import CollectError
from legion.services.repository import _guard
from legion.services.status import dispatch_status
from waiting import WaitTimeoutError, eventually

pytestmark = pytest.mark.integration

dispatch = dispatch_fixture
containers = containers_fixture
ssh_bench = ssh_bench_fixture

ID = "task-1"
NEXT = "task-2"
Mode = Literal["build", "review"]


@dataclass(frozen=True)
class Waited:
    code: int
    text: str


class Placement:
    # The member writes a report and one commit. A hold keeps it running until released; a failure exits non-zero.
    name: str
    home: Path
    worktree: Path
    launcher_pid: int | None = None

    @property
    def temp(self) -> Path:
        return self.worktree / ".legion" / "temp"

    @property
    def report(self) -> Path:
        return self.temp / f"{ID}.md"

    def admit(self, mode: Mode, *, hold: bool = False, fail: bool = False, id: str = ID) -> None:
        raise NotImplementedError

    def member_running(self) -> None:
        raise NotImplementedError

    def release(self) -> None:
        raise NotImplementedError

    def run_folder(self) -> Path:
        raise NotImplementedError

    def detach(self) -> str:
        git(self.worktree, "switch", "--detach")
        return git(self.worktree, "rev-parse", "HEAD")

    def row(self, id: str = ID) -> _journal.Row:
        row = _journal.get(self.home, id)
        assert row is not None
        return row

    def phase(self, id: str = ID) -> str | None:
        return json.loads(self.row(id)["launch"]).get("remote")

    def sealed(self) -> bool:
        return (self.run_folder() / "result" / "result.json").is_file()

    def kill_runner(self) -> None:
        runner = psutil.Process(self.row()["runner_pid"])
        runner.kill()
        runner.wait(20)

    def kill_supervisor(self) -> None:
        pid, _ = json.loads((self.run_folder() / "supervisor").read_text(encoding="ascii"))
        supervisor = psutil.Process(pid)
        # On Windows the supervisor's job can still be terminating the member after the supervisor exits.
        members = supervisor.children(recursive=True) if os.name == "nt" and self.name == "standard" else []
        supervisor.kill()
        supervisor.wait(timeout=20)
        _, alive = psutil.wait_procs(members, timeout=20)
        assert not alive, f"Held member processes did not exit: {alive}"

    def wait(self, id: str = ID) -> Waited:
        result = CliRunner().invoke(main, ["--home", str(self.home), "wait", id, "--timeout", CONTAINED_WAIT])
        with suppress(WaitTimeoutError):
            eventually(lambda: self.phase(id) != "cleanup", f"dispatch {id} to finish cleaning up", timeout=30)
        return Waited(result.exit_code, result.output)

    def collect(self, *, abandon: bool = False) -> CollectResult:
        return collect(self.home, ID, abandon=abandon)

    def collect_when_sealed(self) -> str:
        def collect() -> str:
            result = self.collect()
            if result.state == "active":
                return ""
            assert result.state == "settled", result.message
            return result.message

        return eventually(collect, "dispatch to seal its result")

    def imported(self) -> bool:
        return git(self.worktree, "log", "-1", "--format=%s") != self.baseline

    baseline = "initial"

    def assert_released(self, mode: Mode = "build") -> None:
        row = self.row()
        assert self.phase() is None
        assert _journal.worktree_conflict(self.home, row["worktree_key"]) is None
        assert _journal.reserved_outputs(self.home) == set()
        assert _journal.unsettled(self.home) == []
        assert not git(self.worktree, "status", "--porcelain", "--untracked-files=all")
        close_result, limits = close_dispatch(self.home, ID).splitlines()
        assert close_result == f"closed: dispatch {ID}"
        assert limits.strip()
        if os.name == "nt":
            # Settlement precedes the runner's last log write. The Python launcher can also hold the inherited log handle.
            for pid in {self.launcher_pid, row["runner_pid"]}:
                if pid is not None:
                    with suppress(psutil.NoSuchProcess):
                        if (process := psutil.Process(pid)).create_time() <= row["ended_at"]:
                            process.wait(timeout=20)
        # The runner and launcher have released their Windows log handles. Clear the old outputs and verify a new dispatch can use the same paths.
        for output in self.temp.glob(f"{ID}.md*"):
            output.unlink()
        self.admit(mode, id=NEXT)
        waited = self.wait(NEXT)
        assert waited.code in (0, 1), waited.text
        assert "legion mcp dispatch -p action collect -p id" not in waited.text
        assert self.phase(NEXT) is None

    def assert_held(self) -> None:
        row = self.row()
        assert _journal.worktree_conflict(self.home, row["worktree_key"]) is not None
        assert _journal.reserved_outputs(self.home)
        with pytest.raises(DispatchError, match=f"legion mcp dispatch -p action collect -p id {ID}"):
            close_dispatch(self.home, ID)


class Standard(Placement):
    name = "standard"

    def __init__(self, bench: DispatchBench) -> None:
        self.bench, self.home, self.worktree = bench, bench.home, bench.worktree

    def admit(self, mode: Mode, *, hold: bool = False, fail: bool = False, id: str = ID) -> None:
        for flag, wanted in (("commit", True), ("report", True), ("hold", hold), ("fail", fail)):
            if wanted:
                (self.temp / flag).touch()
        options = {"commit": self.detach()} if mode == "review" else {}
        self.launcher_pid = self.bench.admit(id, mode=mode, report=str(self.report), **options).runner_pid

    def member_running(self) -> None:
        self.bench.wait_for_start()

    def release(self) -> None:
        (self.temp / "hold").unlink(missing_ok=True)

    def run_folder(self) -> Path:
        return _exchange.local_run_base(self.home) / json.loads(self.row()["launch"])["run_token"]


class Contained(Placement):
    name = "contained"

    def __init__(self, bench: DispatchBench, fakes: Containers) -> None:
        self.bench, self.fakes, self.home, self.worktree = bench, fakes, bench.home, bench.worktree
        configure_guest(bench)

    def admit(self, mode: Mode, *, hold: bool = False, fail: bool = False, id: str = ID) -> None:
        for flag, wanted in (("hold-member", hold), ("fail-member", fail)):
            if wanted:
                (self.fakes.state / flag).touch()
        options = {"commit": self.detach()} if mode == "review" else {}
        self.launcher_pid = self.bench.admit(id, mode=mode, account="claude-g", report=str(self.report), **options).runner_pid

    def member_running(self) -> None:
        self.bench.wait_for_file(self.fakes.state / "member-entered")

    def release(self) -> None:
        (self.fakes.state / "hold-member").unlink(missing_ok=True)

    def run_folder(self) -> Path:
        (container,) = self.fakes.state.glob("*.container")
        return self.fakes.state / container.stem[:8] / json.loads(self.row()["launch"])["run_token"][:8]


class Ssh(Placement):
    name = "ssh"
    baseline = "admitted commit"

    def __init__(self, bench: Bench) -> None:
        self.bench, self.home, self.worktree = bench, bench.home, bench.home / "wt"
        self.account = bench.worker_home / ".legion/agents" / ACCOUNT

    def admit(self, mode: Mode, *, hold: bool = False, fail: bool = False, id: str = ID) -> None:
        for flag, wanted in (("hold", hold), ("fail", fail)):
            if wanted:
                (self.account / flag).touch()
        attachment = self.home / "attachment.txt"
        attachment.write_text("attachment contents", encoding="utf-8")
        commit = self.detach() if mode == "review" else None
        request = Request(
            id=id,
            account=ACCOUNT,
            mode=mode,
            intent="Verify dispatch through the run lifecycle.",
            commit=commit,
            brief=self.temp / "brief.md",
            report=self.report,
            repo=self.home / "repo",
            worktree=self.worktree,
            attachments=[attachment],
        )
        self.launcher_pid = start(self.home, request).runner_pid

    def member_running(self) -> None:
        self.bench.wait_for(self.run_folder() / "progress.log", "member output")

    def release(self) -> None:
        (self.account / "hold").unlink(missing_ok=True)
        # A stopped or abandoned run may already have been discarded.
        with suppress(FileNotFoundError):
            (self.run_folder() / "release").touch()

    def run_folder(self) -> Path:
        return _home.run_folder(self.bench.worker_home) / "remote" / json.loads(self.row()["launch"])["run_token"]


@pytest.fixture(params=["standard", "contained", "ssh"])
def placement(request: pytest.FixtureRequest) -> Placement:
    if request.param == "standard":
        return Standard(request.getfixturevalue("dispatch"))
    if request.param == "contained":
        return Contained(request.getfixturevalue("dispatch"), request.getfixturevalue("containers"))
    return Ssh(request.getfixturevalue("ssh_bench"))


def held_build(placement: Placement) -> None:
    placement.admit("build", hold=True)
    placement.member_running()


def test_a_successful_build_returns_its_report_and_commit(placement: Placement) -> None:
    placement.admit("build")
    waited = placement.wait()
    assert (waited.code, placement.row()["state"]) == (0, "done")
    assert f"report: {placement.report} (present)" in waited.text
    assert "legion mcp dispatch -p action collect -p id" not in waited.text
    assert placement.imported()
    placement.assert_released()


def test_a_failed_build_returns_evidence_and_keeps_its_commit_for_review(placement: Placement) -> None:
    admitted = git(placement.worktree, "rev-parse", "HEAD")
    placement.admit("build", fail=True)
    waited = placement.wait()
    assert (waited.code, placement.row()["state"]) == (1, "failed")
    assert f"report: {placement.report} (present)" in waited.text
    assert "legion mcp dispatch -p action collect -p id" not in waited.text
    assert git(placement.worktree, "rev-parse", "HEAD") == admitted

    bundle = placement.report.with_name(f"{placement.report.name}.{ID}.unimported.bundle")
    assert bundle.is_file()
    assert str(bundle) not in waited.text.splitlines()[0]
    assert f"bundle: {bundle}" in waited.text.splitlines()
    git(placement.worktree, "fetch", "--no-tags", str(bundle), "refs/heads/legion-result")
    assert git(placement.worktree, "rev-parse", "FETCH_HEAD^") == admitted
    placement.assert_released()


def test_a_stopped_build_returns_no_commit(placement: Placement) -> None:
    held_build(placement)
    _stop_event.raise_stop(placement.home)
    try:
        waited = placement.wait()
    finally:
        _stop_event.clear_stop(placement.home)
        placement.release()
    assert (waited.code, placement.row()["state"]) == (3, "stopped")
    assert not placement.imported()
    placement.assert_released()


def test_a_review_returns_evidence_and_never_its_commits(placement: Placement) -> None:
    placement.admit("review")
    waited = placement.wait()
    assert (waited.code, placement.row()["state"]) == (0, "done")
    assert f"report: {placement.report} (present)" in waited.text
    assert "checkout: unchanged" in waited.text
    assert not placement.imported()
    placement.assert_released("review")


def test_a_lost_runner_keeps_the_target_until_the_result_is_collected(placement: Placement) -> None:
    held_build(placement)
    placement.kill_runner()
    try:
        waited = placement.wait()
        assert (waited.code, placement.row()["state"]) == (4, "lost")
        assert f"legion mcp dispatch -p action collect -p id {ID}" in waited.text
        placement.assert_held()
        active = placement.collect()
        assert active.state == "active"
        assert "still running" in active.message
    finally:
        placement.release()
    placement.collect_when_sealed()
    placement.assert_released()


def test_a_late_collect_settles_the_run_like_the_runner_would(placement: Placement, monkeypatch: pytest.MonkeyPatch) -> None:
    held_build(placement)
    row = placement.row()
    launch = json.loads(row["launch"])
    assert launch["worker"] == {"standard": "local", "contained": "container", "ssh": "build-box"}[placement.name]
    placement.kill_runner()
    if placement.name != "ssh":
        # A format-1 host launch can owe settlement even though it never recorded a worker.
        with sqlite3.connect(_home.dispatch_journal(placement.home)) as db:
            assert db.execute("PRAGMA user_version").fetchone() == (1,)
            db.execute("UPDATE dispatches SET launch = json_remove(launch, '$.worker') WHERE id = ?", (ID,))
    assert placement.wait().code == 4
    assert _journal.worktree_conflict(placement.home, row["worktree_key"]) == (ID, "pending")
    warnings: list[str] = []
    repo = Path(json.loads(row["request"])["repo"])
    assert [(run.id, run.state) for run in dispatch_status(repo, placement.home, warnings)] == [(ID, "lost")]
    assert warnings == []
    placement.release()
    if placement.name == "standard":
        run_folder = placement.run_folder()
        progress = run_folder / "progress.log"
        remove = shutil.rmtree

        def refuse_discard(path: Path, *args: Any, **kwargs: Any) -> None:
            if path == run_folder:
                raise PermissionError(errno.EACCES, "fixture could not discard the run", progress)
            remove(path, *args, **kwargs)

        with ExitStack() as stack:
            if os.name == "nt":
                stack.enter_context(progress.open("rb"))
            else:
                patch = stack.enter_context(monkeypatch.context())
                patch.setattr(shutil, "rmtree", refuse_discard)
            with pytest.raises(CollectError) as refused:
                placement.collect_when_sealed()
            assert str(progress) in str(refused.value)
            assert placement.row()["state"] == "done"
            assert _journal.worktree_conflict(placement.home, row["worktree_key"]) == (ID, "cleanup")
        assert placement.collect().message == f"skip: dispatch {ID} (already collected)"
    else:
        assert placement.collect_when_sealed() == f"collected: dispatch {ID}"
    assert placement.row()["state"] == "done"
    assert placement.row()["session_id"] is None
    assert placement.imported()
    assert placement.collect().message == f"skip: dispatch {ID} (already collected)"
    placement.assert_released()


def test_a_build_stopped_after_its_commit_keeps_the_commit_in_a_bundle(dispatch: DispatchBench) -> None:
    placement = Standard(dispatch)
    admitted = git(placement.worktree, "rev-parse", "HEAD")
    for flag in ("commit", "hold-after-commit"):
        (placement.temp / flag).touch()
    placement.bench.admit(ID, mode="build", report=str(placement.report))
    dispatch.wait_for_file(placement.temp / "committed")
    _stop_event.raise_stop(placement.home)
    try:
        waited = placement.wait()
    finally:
        _stop_event.clear_stop(placement.home)
        (placement.temp / "hold-after-commit").unlink(missing_ok=True)
    row = placement.row()
    assert (waited.code, row["state"]) == (3, "stopped")
    assert row["reason"]
    assert f"stopped: {ID}: {row['reason']}" in waited.text
    assert not placement.imported()
    assert git(placement.worktree, "rev-parse", "HEAD") == admitted
    bundle = placement.report.with_name(f"{placement.report.name}.{ID}.unimported.bundle")
    assert f"bundle: {bundle}" in waited.text.splitlines()
    git(placement.worktree, "fetch", "--no-tags", str(bundle), "refs/heads/legion-result")
    assert git(placement.worktree, "log", "-1", "--format=%s", "FETCH_HEAD") == "member result"


def test_runner_settles_a_sealed_run_after_the_interactive_guard_wait(dispatch: DispatchBench) -> None:
    placement = Standard(dispatch)
    for flag in ("commit", "report", "hold"):
        (placement.temp / flag).touch()
    admit_without_running(dispatch, ID, mode="build", report=str(placement.report))
    with ThreadPoolExecutor() as executor:
        runner = executor.submit(run_dispatch, placement.home, ID)
        try:
            placement.member_running()
            run_folder = placement.run_folder()
            with _guard.guard(dispatch.repo):
                placement.release()
                eventually(placement.sealed, "dispatch to seal its result")
                sleep(7)  # wait-ok: keep the real guard held past the interactive deadline
                assert placement.row()["state"] == "running"
        finally:
            placement.release()
        assert runner.result(timeout=30) == 0
    assert placement.row()["state"] == "done"
    assert placement.imported()
    assert not run_folder.exists()


@pytest.mark.parametrize("release", [True, False], ids=["released", "busy"])
def test_close_waits_for_the_repository_guard(dispatch: DispatchBench, release: bool) -> None:
    finish_for_resume(dispatch, cleanup=False)
    command = ["--home", str(dispatch.home), "mcp", "dispatch", "-p", "action", "close", "-p", "id", "run-1"]
    if release:
        with ThreadPoolExecutor() as executor:
            with _guard.guard(dispatch.repo):
                closed = executor.submit(CliRunner().invoke, main, command)
                with pytest.raises(TimeoutError):  # wait-ok: close must wait while the guard is held
                    closed.result(timeout=0.5)
                assert not closed.done()
            result = closed.result(timeout=30)
            assert result.exit_code == 0, result.output
            assert json.loads(result.stdout)["data"].startswith("closed: dispatch run-1")
    else:
        with _guard.guard(dispatch.repo):
            started = monotonic()
            result = CliRunner().invoke(main, command)
            assert result.exit_code == 1
            assert json.loads(result.stdout)["error"] == {"code": "failed", "message": "repository is busy in another session; try again"}
            assert monotonic() - started >= 5


def test_close_reports_repository_guard_io_failure(dispatch: DispatchBench, monkeypatch: pytest.MonkeyPatch) -> None:
    finish_for_resume(dispatch, cleanup=False)

    def denied(lock: FileLock) -> None:
        raise PermissionError(errno.EACCES, "fixture cannot open the repository guard", lock.lock_file)

    monkeypatch.setattr(FileLock, "acquire", denied)
    result = CliRunner().invoke(main, ["--home", str(dispatch.home), "mcp", "dispatch", "-p", "action", "close", "-p", "id", "run-1"])
    assert result.exit_code == 1
    error = json.loads(result.stdout)["error"]
    assert error["code"] == "failed"
    assert "fixture cannot open the repository guard" in error["message"]


def test_a_stop_racing_a_successful_seal_wins(placement: Placement) -> None:
    held_build(placement)
    repo = _home.resolve_directory(Path(json.loads(placement.row()["request"])["repo"]))
    with _guard.guard(repo, timeout=30):
        placement.release()
        eventually(placement.sealed, "dispatch to seal before requesting stop")
        _stop_event.raise_stop(placement.home)
    try:
        waited = placement.wait()
    finally:
        _stop_event.clear_stop(placement.home)
    assert (waited.code, placement.row()["state"], placement.row()["exit_code"]) == (3, "stopped", 0)
    assert f"report: {placement.report} (present)" in waited.text
    bundle = placement.report.with_name(f"{placement.report.name}.{ID}.unimported.bundle")
    assert bundle.is_file()
    assert str(bundle) not in waited.text.splitlines()[0]
    assert f"bundle: {bundle}" in waited.text.splitlines()
    assert not placement.imported()
    placement.assert_released()


def test_abandoning_an_unreachable_run_is_final_and_releases_the_target(placement: Placement) -> None:
    held_build(placement)
    try:
        placement.kill_runner()
        placement.kill_supervisor()
        assert placement.wait().code == 4
        assert placement.collect(abandon=True).state == "abandoned"
    finally:
        placement.release()
    assert placement.row()["state"] == "lost"
    assert placement.collect() == CollectResult(state="abandoned", message=f"skip: dispatch {ID} (already abandoned)")
    assert not placement.imported()
    placement.assert_released()
