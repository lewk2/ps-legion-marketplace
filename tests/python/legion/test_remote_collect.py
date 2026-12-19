import asyncio
import hashlib
import json
import os
import tarfile
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import IO, Any

import anyio

import psutil
import pytest
from dispatch_fakes import reserve
from launch_fakes import authorize
from mcp.shared.memory import create_connected_server_and_client_session
from ssh_fake import SYSTEM, Workers

from legion.core import _home
from legion.core._exchange_archive import RESULT_LIMITS, write_output_archive
from legion.core._launch_record import launch_path
from legion.mcp.server import build
from legion.services.dispatch import (
    CollectResult,
    _exchange,
    _journal,
    _remote_run,
    _runner,
    collect,
)
from legion.core._lifetime import administrator
from legion.services.repository._repository import RepositoryError
from legion.services.workers import _ssh

pytestmark = pytest.mark.integration

ID = "task-1"
WORKER = "build-box"
IDENTITY = "a" * 32
TOKEN = "b" * 32
SESSION = "13131313-1313-1313-1313-131313131313"

# The fake Legion process reads state or sealed files from its own login's home.
WORKER_SCRIPT = """
import json, shutil, sys
from pathlib import Path
sys.path.pop(0)
from filelock import FileLock, Timeout
from legion.core._exchange_archive import EXCHANGE_PROTOCOL, RESULT_LIMITS, write_output_archive
from legion.services.dispatch import _journal
verb, protocol, identity, token = sys.argv[2:]
root = Path('.legion/run/remote')
assert protocol == str(EXCHANGE_PROTOCOL)
if identity != (root / 'identity').read_text().strip():
    print('worker identity does not match')
    sys.exit(2)
run = root / token
if verb == 'state':
    if (run / 'receipt-to-remove').exists():
        Path((run / 'receipt-to-remove').read_text()).unlink()
    if (run / 'collection-lock').exists():
        lock = FileLock((run / 'collection-lock').read_text())
        try:
            with lock.acquire(timeout=0):
                print('absent')
                sys.exit(0)
        except Timeout:
            pass
    print((run / 'fixture-state').read_text() if run.exists() else 'absent')
elif verb == 'result':
    write_output_archive(run / 'result', sys.stdout.buffer, RESULT_LIMITS)
elif verb == 'stop':
    print('sealed' if (run / 'result').is_dir() else 'unknown')
elif verb == 'discard':
    if run.exists():
        if (run / 'discard-journal').exists():
            home = Path((run / 'discard-journal').read_text())
            row = _journal.get(home, 'task-1')
            assert json.loads(row['launch'])['remote_outcome'] == 'abandoned'
            assert not _journal.unsettled(home)
        shutil.rmtree(run)
        print('discarded')
    else:
        print('skip: worker run (already done)')
else:
    raise AssertionError(verb)
"""


@dataclass(frozen=True)
class Bench:
    home: Path
    output: Path
    workers: Workers
    run: Path

    def verbs(self) -> list[str]:
        return [call[call.index("--") + 4] for call in self.workers.remote_calls() if "_remote" in call]

    def state(self, value: str) -> None:
        self.run.mkdir(parents=True, exist_ok=True)
        (self.run / "fixture-state").write_text(value, encoding="ascii")

    def seal(self, **outcome: object) -> None:
        self.state("finished")
        folder = self.run / "result"
        folder.mkdir()
        artifacts = {"report.md": b"sealed report", "report.md.last.md": b"fallback", "stdout.tail": b"out", "stderr.tail": b"err"}
        for name, data in artifacts.items():
            (folder / name).write_bytes(data)
        metadata: dict[str, object] = {
            "exit": 0,
            "stopped": False,
            "session": SESSION,
            "hit": None,
            "ended": datetime.now(UTC).isoformat(),
            "artifacts": {name: {"size": len(data), "sha256": hashlib.sha256(data).hexdigest()} for name, data in artifacts.items()},
        }
        (folder / "result.json").write_text(json.dumps(metadata | outcome), encoding="utf-8")

    def row(self) -> _journal.Row:
        row = _journal.get(self.home, ID)
        assert row is not None
        return row

    def claim(self, state: str) -> None:
        me = psutil.Process()
        assert _journal.claim(self.home, ID, me.pid, 1 if state == "lost" else me.create_time())
        if state == "lost":
            _journal.reconcile(self.home)
        elif state == "stopped":
            assert _journal.finish(self.home, ID, me.pid, "stopped", exit_code=None, reason="the member may still run")
        assert self.row()["state"] == state

    def collect(self, *, abandon: bool = False) -> CollectResult:
        return collect(self.home, ID, abandon=abandon)


@pytest.fixture
def bench(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Bench:
    home = tmp_path / "host"
    output = home / "wt/.legion/temp"
    output.mkdir(parents=True)
    authorize(home / "repo", monkeypatch)
    monkeypatch.delenv("LEGION_ROLE", raising=False)
    assert reserve(
        home,
        launch={"worker": WORKER, "identity": IDENTITY, "run_token": TOKEN, "remote": "pending", "fingerprint": ["claude", None, f"worker:{IDENTITY}:claude-a"]},
        streams=_exchange.stream_destinations(str(output / "report.md.log")),
    )
    settings = _home.settings_path(home)
    settings.parent.mkdir(parents=True, exist_ok=True)
    settings.write_text(json.dumps({"schemaVersion": 1, "agents": [], "channels": [], "workers": [{"id": WORKER, "identity": IDENTITY, "os": SYSTEM}]}), encoding="utf-8")
    workers = Workers(tmp_path)
    worker_home = workers.add(WORKER, legion=WORKER_SCRIPT)
    root = worker_home / ".legion/run/remote"
    root.mkdir(parents=True)
    (root / "identity").write_bytes(f"{IDENTITY}\n".encode("ascii"))
    workers.on_path(monkeypatch)
    return Bench(home, output, workers, root / TOKEN)


@pytest.mark.parametrize("worker", ["same", "down", "changed"])
def test_collect_legacy_row_without_a_recorded_system(bench: Bench, worker: str, monkeypatch: pytest.MonkeyPatch) -> None:
    if SYSTEM == "windows":
        monkeypatch.setattr(_ssh, "_PROBE_SECONDS", 90)
    path = _home.settings_path(bench.home)
    settings = json.loads(path.read_text(encoding="utf-8"))
    del settings["workers"][0]["os"]
    path.write_text(json.dumps(settings), encoding="utf-8")
    bench.claim("lost")
    if worker == "down":
        bench.workers.mark(f"down-{WORKER}")
        assert bench.collect(abandon=True).message == f"abandoned: dispatch {ID}; remote cleanup not confirmed"
    elif worker == "changed":
        (bench.run.parent / "identity").write_bytes(b"0" * 32 + b"\n")
        with pytest.raises(_exchange.CollectError, match="now reaches a different machine or login"):
            bench.collect()
        assert bench.verbs() == ["state"]
    else:
        bench.seal()
        assert bench.collect().message == f"collected: dispatch {ID}"
        assert (bench.output / "report.md").read_bytes() == b"sealed report"
        assert "state" in bench.verbs()


@pytest.mark.parametrize(("previous", "code", "expected"), [("lost", 0, "done"), ("lost", 7, "failed"), ("stopped", 0, "stopped")])
def test_late_collection_settles_a_sealed_result(bench: Bench, previous: str, code: int, expected: str) -> None:
    bench.claim(previous)
    bench.seal(exit=code)
    collected = bench.collect()
    row = bench.row()
    assert (row["state"], row["exit_code"], row["session_id"]) == (expected, code, None)
    assert row["reason"] == ("collected later" if previous == "lost" else "the member may still run")
    assert _journal.unsettled(bench.home) == []
    assert _journal.worktree_conflict(bench.home, "wt") is None
    assert (bench.output / "report.md").read_bytes() == b"sealed report"
    assert (bench.output / "report.md.last.md").read_bytes() == b"fallback"
    assert (bench.output / "report.md.log.member-stdout").read_bytes() == b"out"
    assert (bench.output / "report.md.log.member-stderr").read_bytes() == b"err"
    reason = f": {row['reason']}" if expected == "failed" else ""
    assert collected == CollectResult(state="settled", message=f"collected: dispatch {ID}{reason}")
    assert bench.collect() == CollectResult(state="settled", message=f"skip: dispatch {ID} (already collected){reason}")
    assert bench.verbs() == ["state", "result", "discard"]


def test_cleanup_retry_discards_even_after_the_first_discard_removed_the_run(bench: Bench) -> None:
    bench.claim("lost")
    bench.seal()
    bench.workers.mark("drop-reply-discard")
    retry = bench.collect()
    assert retry.state == "unreachable"
    assert "cannot be reached" in retry.message
    assert not bench.run.exists()
    assert bench.row()["state"] == "done"
    assert json.loads(bench.row()["launch"])["remote"] == "cleanup"

    (bench.workers.state / "drop-reply-discard").unlink()
    bench.workers.mark("drop-request-state")
    assert bench.collect() == CollectResult(state="settled", message=f"skip: dispatch {ID} (already collected)")
    assert bench.verbs() == ["state", "result", "discard", "discard"]
    assert _journal.unsettled(bench.home) == []


@pytest.mark.parametrize(
    ("reply", "state", "message"),
    [
        ("down", "unreachable", "worker build-box cannot be reached; try again later"),
        ("running 3", "active", "dispatch task-1 is still running on worker build-box; try again later"),
        ("absent", None, "the outcome of dispatch task-1 on worker build-box cannot be known"),
        ("staged", None, "the outcome of dispatch task-1 on worker build-box cannot be known"),
        ("unknown", None, "the outcome of dispatch task-1 on worker build-box cannot be known"),
    ],
)
def test_late_collection_waits_for_a_sealed_result(bench: Bench, reply: str, state: str | None, message: str) -> None:
    bench.claim("lost")
    if reply == "down":
        bench.workers.mark(f"down-{WORKER}")
    elif reply != "absent":
        bench.state(reply)
    if state is None:
        with pytest.raises(_exchange.CollectError, match=message):
            bench.collect()
    else:
        result = bench.collect()
        assert result.state == state
        assert message in result.message
    assert bench.verbs() == ["state"]
    assert _journal.worktree_conflict(bench.home, "wt") == (ID, "pending")


def test_abandon_preserves_the_result_when_stop_reports_sealed(bench: Bench) -> None:
    bench.claim("lost")
    bench.seal()
    with pytest.raises(_exchange.CollectError, match=rf"^dispatch {ID} has a result ready; run legion mcp dispatch -p action collect -p id {ID}$"):
        bench.collect(abandon=True)
    assert bench.verbs() == ["stop"]
    assert _journal.worktree_conflict(bench.home, "wt") == (ID, "pending")
    assert bench.collect().message == f"collected: dispatch {ID}"


def test_collect_outlives_ordinary_call_budget(bench: Bench, monkeypatch: pytest.MonkeyPatch) -> None:
    bench.claim("lost")
    bench.seal()

    async def check() -> None:
        loop = asyncio.get_running_loop()
        clock = loop.time
        elapsed = 0.0
        monkeypatch.setattr(loop, "time", lambda: clock() + elapsed)

        def advance() -> None:
            nonlocal elapsed
            elapsed += 26

        def receive(_command: list[str], _environment: object, archive: IO[bytes], *, timeout: float, **_kwargs: object) -> tuple[int, bytes]:
            assert timeout == 900
            anyio.from_thread.run_sync(advance)
            write_output_archive(bench.run / "result", archive, RESULT_LIMITS)
            return 0, b""

        monkeypatch.setattr(_exchange, "receive_bytes", receive)
        updates: list[str | None] = []

        async def on_progress(progress: float, total: float | None, message: str | None) -> None:
            del progress, total
            updates.append(message)

        async with create_connected_server_and_client_session(build(bench.home)) as session:
            result = await session.call_tool("dispatch", {"action": "collect", "id": ID}, progress_callback=on_progress)
            assert not result.isError, result.content
            assert result.structuredContent == {"result": {"state": "settled", "message": f"collected: dispatch {ID}"}}
            assert elapsed == 26
            assert updates == [f"Collecting dispatch {ID}..."]

            open_process = anyio.open_process

            async def slow_start(*args: Any, **kwargs: Any) -> anyio.abc.Process:
                process = await open_process(*args, **kwargs)
                advance()
                return process

            monkeypatch.setattr(anyio, "open_process", slow_start)
            status = await session.call_tool("status", {})
            assert status.isError
            assert "MCP call deadline exceeded" in str(status.content)

    anyio.run(check)
    assert not bench.run.exists()


@pytest.mark.parametrize("marker", ["drop-request-discard", "drop-reply-discard"])
def test_abandon_is_final_when_discard_is_unconfirmed(bench: Bench, marker: str) -> None:
    bench.claim("lost")
    bench.state("unknown")
    (bench.run / "discard-journal").write_text(str(bench.home), encoding="utf-8")
    bench.workers.mark(marker)
    assert bench.collect(abandon=True).message == f"abandoned: dispatch {ID}; remote cleanup not confirmed"
    assert _journal.worktree_conflict(bench.home, "wt") is None
    assert _journal.reserved_outputs(bench.home) == set()
    if marker == "drop-request-discard":
        bench.seal()
    else:
        assert not bench.run.exists()
    expected = CollectResult(state="abandoned", message=f"skip: dispatch {ID} (already abandoned)")
    assert bench.collect() == expected
    assert bench.collect(abandon=True) == expected
    assert bench.verbs() == ["stop", "discard"]
    assert not list(bench.output.iterdir())


def test_a_cleared_pre_staging_failure_reports_failed(bench: Bench) -> None:
    _journal.fail_unclaimed(bench.home, ID, "the host never staged the run")
    assert bench.collect() == CollectResult(state="settled", message=f"skip: dispatch {ID} (failed)")
    assert bench.verbs() == []


def test_collection_rechecks_the_receipt_after_worker_state(bench: Bench) -> None:
    bench.claim("lost")
    bench.seal()
    path = launch_path(bench.home, os.environ["LEGION_LAUNCH_ID"])
    (bench.run / "receipt-to-remove").write_text(str(path), encoding="utf-8")

    with pytest.raises(RepositoryError, match="no Guardian launch for"):
        bench.collect()

    assert bench.verbs() == ["state"]
    assert not list(bench.output.iterdir())
    assert _journal.worktree_conflict(bench.home, "wt") == (ID, "pending")


def test_worker_state_is_queried_with_the_dispatch_lock_held(bench: Bench) -> None:
    bench.claim("lost")
    bench.seal()
    lock = _home.run_folder(bench.home) / f"collect-{hashlib.sha256(ID.encode()).hexdigest()}.lock"
    (bench.run / "collection-lock").write_text(str(lock), encoding="utf-8")

    assert bench.collect().message == f"collected: dispatch {ID}"
    assert bench.verbs() == ["state", "result", "discard"]


def test_oversized_wire_result_leaves_the_run_pending(bench: Bench) -> None:
    bench.claim("lost")
    bench.seal()
    size = sum(RESULT_LIMITS.values()) + 2 * tarfile.RECORDSIZE
    (bench.workers.state / "extra-result-bytes").write_text(str(size), encoding="ascii")

    with pytest.raises(_journal.DispatchError, match="result archive exceeds the transfer limit"):
        bench.collect()

    assert bench.verbs() == ["state", "result"]
    assert not list(bench.output.iterdir())
    assert _journal.worktree_conflict(bench.home, "wt") == (ID, "pending")


@pytest.mark.parametrize("code", [-(2**63) - 1, 2**63, True, "0", None])
def test_invalid_result_exit_is_refused_before_publication(bench: Bench, code: object) -> None:
    bench.claim("lost")
    bench.seal(exit=code)

    with pytest.raises(_journal.DispatchError, match="the result has invalid outcome fields"):
        bench.collect()

    assert bench.verbs() == ["state", "result"]
    assert not list(bench.output.iterdir())
    assert _journal.worktree_conflict(bench.home, "wt") == (ID, "pending")


@pytest.mark.parametrize(
    ("marker", "cleanup", "verbs"),
    [
        (None, "remote cleanup done", ["stop", "discard"]),
        (f"down-{WORKER}", "remote cleanup not confirmed", ["stop"]),
    ],
)
def test_abandon_releases_the_worktree_even_when_cleanup_cannot_be_confirmed(bench: Bench, marker: str | None, cleanup: str, verbs: list[str]) -> None:
    bench.claim("lost")
    bench.state("unknown")
    if marker:
        bench.workers.mark(marker)
    assert bench.collect(abandon=True).message == f"abandoned: dispatch {ID}; {cleanup}"
    assert bench.verbs() == verbs
    row = bench.row()
    assert row["state"] == "lost"
    assert row["reason"].endswith(f"abandoned by the owner; {cleanup}")
    assert _journal.worktree_conflict(bench.home, "wt") is None
    assert _journal.reserved_outputs(bench.home) == set()


def test_a_late_quota_hit_is_a_run_event_and_saves_no_limits(bench: Bench) -> None:
    bench.claim("lost")
    reset = datetime.now(UTC) + timedelta(hours=1)
    bench.seal(hit=reset.isoformat())
    reason = f"collected later. limit reached on claude-a, resets {reset.isoformat(sep=' ')}"
    assert bench.collect().message == f"collected: dispatch {ID}: {reason}"
    assert bench.row()["state"] == "failed"
    assert bench.row()["reason"] == reason
    assert bench.collect().message == f"skip: dispatch {ID} (already collected): {reason}"
    assert not (bench.home / ".legion/temp/limits").exists()


def test_collect_refuses_other_repository_before_any_ssh(bench: Bench, monkeypatch: pytest.MonkeyPatch) -> None:
    authorize(bench.home / "other-repo", monkeypatch, home=bench.home)
    bench.claim("lost")
    for abandon in (False, True):
        with pytest.raises(RepositoryError, match="no Guardian launch for"):
            collect(bench.home, ID, abandon=abandon)
    assert bench.workers.calls() == []
    assert not list(bench.output.iterdir())


def test_collect_leaves_an_active_runner_in_charge(bench: Bench) -> None:
    bench.claim("running")
    for abandon in (False, True):
        result = bench.collect(abandon=abandon)
        assert result.state == "active"
        assert "is still running" in result.message
    assert bench.workers.calls() == []


@pytest.mark.parametrize("session", [SESSION, "invalid-session"])
def test_the_runner_can_collect_and_only_keeps_uuid_sessions(bench: Bench, session: str) -> None:
    bench.claim("running")
    bench.seal(session=session)
    assert _runner.collect_result(bench.home, ID, _remote_run.RemoteRun(WORKER, IDENTITY, TOKEN, SYSTEM), runner_pid=os.getpid()) == f"collected: dispatch {ID}"
    assert bench.row()["session_id"] == (SESSION if session == SESSION else None)
    assert bench.verbs() == ["result", "discard"]


def test_collection_over_ssh_reads_the_real_worker_entry(bench: Bench) -> None:
    if administrator():
        pytest.skip("the worker entry requires an unprivileged login")
    bench.claim("lost")
    bench.seal()
    worker_home = bench.run.parents[3]
    (worker_home.parent / "legion.py").write_text("import sys\nsys.path.pop(0)\nfrom legion.cli import main\nmain()\n", encoding="ascii")
    assert bench.collect().message == f"collected: dispatch {ID}"
    assert bench.row()["state"] == "done"
    assert not bench.run.exists()
    assert (bench.output / "report.md").read_bytes() == b"sealed report"
