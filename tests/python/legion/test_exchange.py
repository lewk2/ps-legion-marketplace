import errno
import hashlib
import io
import json
import os
import stat
import sys
import tarfile
import threading
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any
from typing import IO

import psutil
import pytest
from dispatch_fakes import reserve
from lease_fakes import write_lease
from test_target_git import commit_result, git, stage
from test_target_git import worktree as worktree_fixture

from legion.core import _exchange_archive, _stop_event
from legion.core._home import repository_notes_path
from legion.core._pack import build_member_pack
from legion.services.dispatch._target_git import capture
from legion.core._launch_record import LAUNCH_ID
from legion.services.repository import _repository as repository
from legion.services.dispatch import (
    _attachments,
    _exchange,
    _journal,
    collect,
)
from legion.services.dispatch._local_run import LocalRun
from waiting import eventually

OUTCOME = {"exit": 0, "stopped": False, "session": None, "hit": None, "ended": "2026-01-01T00:00:00Z"}
worktree = worktree_fixture


def result_archive(**files: bytes) -> bytes:
    archive = io.BytesIO()
    with tarfile.open(fileobj=archive, mode="w") as outgoing:
        for name, content in files.items():
            entry = tarfile.TarInfo(name)
            entry.size = len(content)
            outgoing.addfile(entry, io.BytesIO(content))
    return archive.getvalue()


def sealed_result(**artifacts: bytes) -> bytes:
    manifest = {name: {"size": len(content), "sha256": hashlib.sha256(content).hexdigest()} for name, content in artifacts.items()}
    return result_archive(**artifacts, **{"result.json": json.dumps({**OUTCOME, "artifacts": manifest}).encode()})


@pytest.mark.skipif(sys.platform != "win32", reason="Windows read-only attribute")
@pytest.mark.parametrize("outside", [False, True])
def test_collect_removes_a_local_run_with_read_only_hardlinks(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, outside: bool) -> None:
    id, token, session = "task-1", "a" * 32, "13131313-1313-1313-1313-131313131313"
    write_lease(tmp_path / "repo", launchId="b" * 32, session=session)
    monkeypatch.setenv(LAUNCH_ID, "b" * 32)
    monkeypatch.setenv("CODEX_THREAD_ID", session)
    output = tmp_path / "wt/.legion/temp"
    output.mkdir(parents=True)
    assert reserve(tmp_path, id, launch={"worker": "local", "run_token": token, "remote": "pending"}, streams=_exchange.stream_destinations(str(output / "report.md.log")))
    assert _journal.claim(tmp_path, id, os.getpid(), 1)

    run = _exchange.local_run_base(tmp_path) / token
    result = run / "result"
    result.mkdir(parents=True)
    report = result / "report.md"
    content = b"sealed report"
    report.write_bytes(content)
    artifacts = {"report.md": {"size": len(content), "sha256": hashlib.sha256(content).hexdigest()}}
    (result / "result.json").write_text(json.dumps({**OUTCOME, "artifacts": artifacts}), encoding="utf-8")
    original = (tmp_path if outside else run) / "object"
    original.write_bytes(b"git object")
    linked = run / "linked-object"
    linked.hardlink_to(original)
    try:
        original.chmod(stat.S_IREAD)
        report.chmod(stat.S_IREAD)
        result.chmod(stat.S_IREAD)
        assert collect(tmp_path, id) == f"collected: dispatch {id}"
        assert (output / "report.md").read_bytes() == content
        assert not run.exists()
        if outside:
            assert original.read_bytes() == b"git object"
            assert not original.stat().st_mode & stat.S_IWRITE
    finally:
        for path in (result, report, original, linked):
            if path.exists():
                path.chmod(stat.S_IREAD | stat.S_IWRITE)


@pytest.mark.skipif(sys.platform != "win32", reason="Windows marker replacement can briefly deny reads")
@pytest.mark.parametrize("blocked_marker", ["heartbeat", "supervisor"])
def test_local_state_with_a_blocked_marker(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, blocked_marker: str) -> None:
    token = "a" * 32
    run = _exchange.local_run_base(tmp_path) / token
    run.mkdir(parents=True)
    (run / "started").touch()
    (run / "supervisor").write_text(json.dumps([os.getpid(), psutil.Process().create_time()]), encoding="ascii")
    (run / "heartbeat").write_bytes(b"3\n")
    blocked_path = run / blocked_marker
    original_open = Path.open
    denied = False

    def open_marker(path: Path, *args: Any, **kwargs: Any) -> IO[Any]:
        nonlocal denied
        if path == blocked_path and (not denied or blocked_marker == "supervisor"):
            denied = True
            raise PermissionError(errno.EACCES, "Permission denied", str(path))
        return original_open(path, *args, **kwargs)

    monkeypatch.setattr(Path, "open", open_marker)
    local = LocalRun(tmp_path, token)
    if blocked_marker == "supervisor":
        with pytest.raises(_exchange.CollectError) as failure:
            local.state()
        assert str(blocked_path) in str(failure.value)
    else:
        assert local.state() == "running 0"
        assert local.state() == "running 3"


def test_read_result_checks_artifact_hash_and_clears_its_private_folder(tmp_path: Path) -> None:
    report = b"result"
    folder = tmp_path / "result"
    manifest = json.dumps({**OUTCOME, "artifacts": {"report.md": {"size": len(report), "sha256": hashlib.sha256(report).hexdigest()}}}).encode()
    with (
        pytest.raises(_journal.DispatchError, match="does not match"),
        _exchange.read_result(folder, io.BytesIO(result_archive(**{"report.md": b"forged", "result.json": manifest})), require_manifest=True),
    ):
        pytest.fail("the changed report must not escape validation")
    archive = result_archive(**{"report.md": report, "result.json": manifest})
    folder.mkdir()
    (folder / "leftover").write_bytes(b"old result")
    with _exchange.read_result(folder, io.BytesIO(archive), require_manifest=True) as result:
        assert result.folder == folder
        assert sorted(path.name for path in folder.iterdir()) == ["report.md", "result.json"]
        assert (result.folder / "report.md").read_bytes() == report
        assert result.metadata == json.loads(manifest)
    assert not list(tmp_path.iterdir())


def test_read_result_refuses_a_sealed_result_without_outcome_fields(tmp_path: Path) -> None:
    partial = io.BytesIO(result_archive(**{"result.json": b'{"artifacts":{}}'}))
    with pytest.raises(_journal.DispatchError, match="does not match"), _exchange.read_result(tmp_path / "result", partial, require_manifest=True):
        pytest.fail("the sealed result must include the outcome fields")


def test_publish_file_creates_once_and_refuses_other_bytes(tmp_path: Path) -> None:
    source = tmp_path / "source"
    destination = tmp_path / "report.md"
    source.write_bytes(b"report")
    id = "test-result"
    key = hashlib.sha256(f"{id}/{destination.name}".encode()).hexdigest()[:24]
    leftover = tmp_path / f".publish-{key}"
    leftover.mkdir()
    (leftover / "file").write_bytes(b"partial")
    _exchange.publish_file(source, destination, root=tmp_path, id=id)
    assert not leftover.exists()
    before = destination.stat()
    _exchange.publish_file(source, destination, root=tmp_path, id=id)
    after = destination.stat()
    assert (after.st_ino, after.st_mtime_ns) == (before.st_ino, before.st_mtime_ns)
    source.write_bytes(b"other")
    with pytest.raises(_journal.DispatchError, match=f"already exists with other content; move it aside, then legion collect {id}"):
        _exchange.publish_file(source, destination, root=tmp_path, id=id)
    assert destination.read_bytes() == b"report"


@pytest.mark.parametrize("already_published", [False, True])
def test_publish_file_preserves_unexpected_staging_contents(tmp_path: Path, already_published: bool) -> None:
    source = tmp_path / "source"
    source.write_bytes(b"report")
    destination = tmp_path / "report.md"
    if already_published:
        destination.write_bytes(b"report")
    id = "test-result"
    key = hashlib.sha256(f"{id}/{destination.name}".encode()).hexdigest()[:24]
    leftover = tmp_path / f".publish-{key}"
    leftover.mkdir()
    (leftover / "file").write_bytes(b"partial")
    sibling = leftover / "keep"
    sibling.write_bytes(b"owner evidence")
    with pytest.raises(_journal.DispatchError, match="unexpected contents"):
        _exchange.publish_file(source, destination, root=tmp_path, id=id)
    assert sibling.read_bytes() == b"owner evidence"
    assert destination.exists() == already_published


def test_publish_file_explains_when_hard_links_are_unsupported(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    def unsupported_link(_source: Path, _destination: Path) -> None:
        raise OSError(errno.ENOTSUP, "filesystem error details")

    source = tmp_path / "source"
    source.write_bytes(b"report")
    destination = tmp_path / "report.md"
    monkeypatch.setattr(os, "link", unsupported_link)
    with pytest.raises(_journal.DispatchError, match=r"report\.md: its filesystem does not support hard links"):
        _exchange.publish_file(source, destination, root=tmp_path)
    assert list(tmp_path.iterdir()) == [source]


def settle_locked(home: Path, id: str, **callbacks: Any) -> str:
    with _exchange.settlement_lock(home, id) as directory:
        row = _journal.get(home, id)
        assert row is not None
        return _exchange.settle(home, id, directory, row, **callbacks)


def test_settle_retries_through_publication_and_discard(tmp_path: Path) -> None:
    id = "test-result"
    dest = tmp_path / "wt/.legion/temp"
    assert reserve(tmp_path, id, launch={"worker": "worker-a", "remote": "pending"}, streams=_exchange.stream_destinations(str(dest / "report.md.log")))
    assert _journal.claim(tmp_path, id, os.getpid(), 1)
    dest.mkdir(parents=True)
    archive = sealed_result(**{"report.md": b"report", "report.md.last.md": b"fallback", "stdout.tail": b"member stdout", "stderr.tail": b"member stderr"})
    calls = []

    def receive(stream: IO[bytes]) -> None:
        calls.append("receive")
        stream.write(archive)
        if calls == ["receive"]:
            raise ConnectionError("interrupted during receive")

    def record(outcome: _exchange.Outcome, stopped: bool) -> bool:
        assert outcome.succeeded
        assert not stopped
        calls.append("record")
        return _journal.finish(tmp_path, id, os.getpid(), "done", exit_code=0, settlement_cleanup=True)

    def discard() -> None:
        calls.append("discard")
        if calls.count("discard") == 1:
            raise ConnectionError("discard reply lost")

    def settle() -> str:
        return settle_locked(tmp_path, id, receive=receive, record=record, discard=discard)

    with pytest.raises(ConnectionError, match="interrupted during receive"):
        settle()
    assert not list(dest.iterdir())

    (dest / "report.md.last.md").write_bytes(b"owner's file")
    with pytest.raises(_journal.DispatchError, match="other content"):
        settle()
    assert calls == ["receive", "receive"]
    assert (dest / "report.md").read_bytes() == b"report"
    assert _journal.unsettled(tmp_path) == [id]

    (dest / "report.md.last.md").unlink()
    with pytest.raises(ConnectionError, match="discard reply lost"):
        settle()
    row = _journal.get(tmp_path, id)
    assert row is not None
    assert row["state"] == "done"
    assert json.loads(row["launch"])["remote"] == "cleanup"
    assert settle() == f"skip: dispatch {id} (already collected)"
    assert settle() == f"skip: dispatch {id} (already collected)"
    assert calls == ["receive", "receive", "receive", "record", "discard", "discard"]
    assert (dest / "report.md.last.md").read_bytes() == b"fallback"
    assert (dest / "report.md.log.member-stdout").read_bytes() == b"member stdout"
    assert (dest / "report.md.log.member-stderr").read_bytes() == b"member stderr"
    assert _journal.unsettled(tmp_path) == []


def test_settle_refuses_a_concurrent_attempt_before_accessing_the_result(tmp_path: Path) -> None:
    id = "test-result"
    streams = _exchange.stream_destinations(str(tmp_path / "wt/.legion/temp/report.md.log"))
    assert reserve(tmp_path, id, launch={"worker": "worker-a", "remote": "pending"}, streams=streams)
    receiving, release = threading.Event(), threading.Event()

    def receive(_stream: IO[bytes]) -> None:
        receiving.set()
        assert release.wait(10)
        raise ConnectionError("transfer interrupted")

    def settle() -> str:
        return settle_locked(tmp_path, id, receive=receive, record=lambda *_: pytest.fail("recorded"), discard=lambda: pytest.fail("discarded"))

    with ThreadPoolExecutor(max_workers=1) as executor:
        attempt = executor.submit(settle)
        try:
            assert receiving.wait(10)
            with pytest.raises(_journal.DispatchError, match=f"dispatch {id} is being collected"):
                settle()
        finally:
            release.set()
        with pytest.raises(ConnectionError, match="transfer interrupted"):
            attempt.result()


@pytest.mark.integration
def test_build_settlement_refuses_an_interrupted_checkout_and_reuses_a_recorded_tip(worktree: Path) -> None:
    home = worktree.parent
    repo = home / "source repo"
    dispatched = home / "wt"
    git(repo, "worktree", "move", str(worktree), str(dispatched))
    worktree = dispatched
    target, exchange, guest = stage(worktree)
    tip = commit_result(guest)
    bundle = exchange.out / "result.bundle"
    git(guest, *_exchange_archive.result_bundle_args(target.commit, str(bundle)))
    git(worktree, "fetch", "--no-write-fetch-head", str(bundle), _exchange_archive.RESULT_REF)

    id = "test-result"
    streams = _exchange.stream_destinations(str(worktree / ".legion/temp/report.md.log"))
    assert reserve(home, id, repo=repo, launch={"worker": "worker-a", "remote": "pending", "commit": target.commit, "ref": target.ref}, streams=streams)
    assert _journal.claim(home, id, os.getpid(), 1)
    archive = sealed_result(**{"result.bundle": bundle.read_bytes(), "report.md": b"report"})
    attempts, discards = [], []

    def receive(stream: IO[bytes]) -> None:
        stream.write(archive)

    def record(_outcome: _exchange.Outcome, _stopped: bool) -> bool:
        assert git(worktree, "rev-parse", "HEAD") == tip
        attempts.append(True)
        if len(attempts) == 1:
            raise ConnectionError("interrupted before recording")
        return _journal.finish(home, id, os.getpid(), "done", exit_code=0, settlement_cleanup=True)

    def settle() -> str:
        return settle_locked(home, id, receive=receive, record=record, discard=lambda: discards.append(True))

    # The old ref remains when the checkout write succeeds and its process dies before committing the ref.
    git(worktree, "read-tree", "-m", "-u", target.commit, tip)
    assert git(worktree, "rev-parse", "HEAD") == target.commit
    assert git(worktree, "status", "--porcelain") == "M  tracked.txt"

    (worktree / "owner.txt").write_bytes(b"owner edit")
    with pytest.raises(_journal.DispatchError, match="clean Git worktree") as refused:
        settle()
    assert "owner.txt" in str(refused.value)
    assert "tracked.txt" in str(refused.value)
    assert git(worktree, "rev-parse", "HEAD") == target.commit
    assert git(worktree, "diff", "--cached", "--name-only") == "tracked.txt"
    assert (worktree / "tracked.txt").read_bytes() == (guest / "tracked.txt").read_bytes()
    assert (worktree / "owner.txt").read_bytes() == b"owner edit"
    assert not attempts
    assert not discards
    (worktree / "owner.txt").unlink()
    git(worktree, "restore", "--source=HEAD", "--staged", "--worktree", "tracked.txt")

    # An earlier process can also have died with a partially copied bundle in its private directory.
    key = hashlib.sha256(id.encode()).hexdigest()
    stale = home / ".legion/run" / f"collect-{key}" / "ix-stale/out"
    stale.mkdir(parents=True)
    partial = stale / "result.bundle"
    partial.write_bytes(b"partial")
    with pytest.raises(ConnectionError, match="interrupted before recording"):
        settle()
    assert _journal.unsettled(home) == [id]
    assert not discards
    assert settle() == f"collected: dispatch {id}"
    assert len(discards) == 1
    assert not partial.exists()
    assert git(worktree, "rev-parse", "HEAD") == tip
    assert not git(worktree, "status", "--porcelain")


def test_pack_shared_inputs_for_remote(tmp_path: Path) -> None:
    brief, objects, launch = (tmp_path / name for name in ("host-brief", "host-pack", "host-launch"))
    for path in (brief, objects, launch):
        path.write_bytes(path.name.encode())
    root = tmp_path / "received"
    root.mkdir()
    with (tmp_path / "archive").open("w+b") as archive:
        _exchange.pack(tmp_path, archive, brief, objects, launch=launch)
        _exchange_archive.unpack_input(root, archive, launch=True)
    assert {path.name: path.read_bytes() for path in root.iterdir()} == {
        "brief.md": b"host-brief",
        "input.pack": b"host-pack",
        "launch.json": b"host-launch",
    }


@pytest.fixture
def transfer(tmp_path: Path) -> tuple[Path, Path, list[str]]:
    source = tmp_path / "archive"
    source.write_bytes(b"x" * 4096)
    started = tmp_path / "started"
    receiver = tmp_path / "receiver.py"
    receiver.write_text(
        "import os, sys, time\n"
        "from pathlib import Path\n"
        "started, reads, delay, finish = sys.argv[1:]\n"
        "Path(started).touch()\n"
        "for _ in range(int(reads)):\n"
        "    assert os.read(0, 1024) == b'x' * 1024\n"
        "    time.sleep(float(delay))\n"
        "if int(reads) == 4:\n"
        "    Path(started).with_name('read-all').touch()\n"
        "time.sleep(float(finish))\n",
        encoding="utf-8",
    )
    return source, started, [sys.executable, "-I", str(receiver), str(started)]


@pytest.mark.integration
def test_send_archive_stops_a_stalled_receiver(tmp_path: Path, transfer: tuple[Path, Path, list[str]]) -> None:
    source, started, command = transfer
    marker = _stop_event.stop_path(tmp_path)
    marker.parent.mkdir(parents=True)

    def stop_after_launch() -> None:
        eventually(started.exists, "exchange transport startup")
        marker.touch()

    with ThreadPoolExecutor(max_workers=1) as executor, source.open("rb") as archive:
        stopped = executor.submit(stop_after_launch)
        with pytest.raises(_exchange.AttachmentTransferStoppedError):
            _exchange.send_archive(tmp_path, [*command, "0", "0", "10"], archive, environment=os.environ, label="fixture input", idle_seconds=6)
        stopped.result()


def test_send_archive_names_the_failed_transfer_and_keeps_only_the_reason_it_is_given(tmp_path: Path, transfer: tuple[Path, Path, list[str]]) -> None:
    source, _, _ = transfer
    command = [sys.executable, "-I", "-c", "import sys; sys.stderr.write('private-path'); sys.exit(3)"]

    def failure(explain: Callable[[int, bytes], str | None] | None) -> str:
        with source.open("rb") as archive, pytest.raises(_attachments.AttachmentError) as raised:
            _exchange.send_archive(tmp_path, command, archive, environment=os.environ, label="fixture input", explain=explain)
        return str(raised.value)

    assert failure(None) == "Could not send fixture input."
    assert failure(lambda code, _stderr: "cannot connect" if code == 3 else None) == "Could not send fixture input: cannot connect."


@pytest.mark.parametrize(("reads", "idle", "finish"), [(0, 1.5, 5), (4, 5, 0.5)])
@pytest.mark.integration
def test_send_archive_expires_on_idle_or_slow_finish(tmp_path: Path, transfer: tuple[Path, Path, list[str]], reads: int, idle: float, finish: float) -> None:
    source, started, command = transfer
    with source.open("rb") as archive, pytest.raises(_attachments.AttachmentError, match="Could not deliver"):
        _exchange.send_archive(tmp_path, [*command, str(reads), "0", "10"], archive, environment=os.environ, label="fixture input", idle_seconds=idle, finish_seconds=finish)
    assert started.exists()
    assert (tmp_path / "read-all").exists() == (reads == 4)


@pytest.mark.integration
def test_send_archive_renews_idle_and_allows_finish(tmp_path: Path, transfer: tuple[Path, Path, list[str]], capsys: pytest.CaptureFixture[str]) -> None:
    source, _, command = transfer
    with source.open("rb") as archive:
        _exchange.send_archive(tmp_path, [*command, "4", "0.6", "2"], archive, environment=os.environ, label="fixture input", idle_seconds=1.5, finish_seconds=5)
    assert (tmp_path / "read-all").exists()
    assert capsys.readouterr().err.startswith("Sending fixture input...\n")


def test_staged_brief_starts_with_the_member_pack_and_no_owner_text(worktree: Path, tmp_path: Path) -> None:
    home = tmp_path / "home"
    notes = home / ".legion/configuration/notes.md"
    notes.parent.mkdir(parents=True)
    (home / ".legion/run").mkdir()
    (worktree / "AGENTS.md").write_text("Team rules\n", encoding="utf-8")
    git(worktree, "add", "AGENTS.md")
    git(worktree, "commit", "-qm", "rules")
    repository.setup(worktree, "shared", None, "AGENTS.md")
    personal = repository_notes_path(home, worktree)
    personal.parent.mkdir(parents=True)
    personal.write_text("## Overrides\nPersonal override marker\n## For every agent\nPersonal habit marker\n", encoding="utf-8")
    notes.write_text(f"## Overrides\nGlobal override marker in {home}\n## For every agent\nGlobal habit marker\n", encoding="utf-8")
    workflow = worktree / ".legion/configuration/workflow.md"
    workflow.write_text(workflow.read_text(encoding="utf-8") + "\n## Task\nWorkflow marker\n", encoding="utf-8")
    git(worktree, "commit", "-aqm", "workflow")
    brief = worktree / ".legion/temp/task.md"
    brief.parent.mkdir(parents=True, exist_ok=True)
    brief.write_text("# The task\n", encoding="utf-8")
    request = {"repo": str(worktree), "worktree": str(worktree), "brief": str(brief), "mode": "build", "tool": "claude"}
    launch: _exchange.Launch = {"launch_id": "x", "args": [], "stdin": False, "commit": capture(worktree).commit, "ref": None, "fingerprint": []}

    with _exchange.input_archive(home, request, launch) as archive:
        with tarfile.open(fileobj=archive) as opened:
            assert opened.getnames() == ["brief.md", "input.pack", "launch.json"]
        archive.seek(0)
        received = tmp_path / "received"
        received.mkdir()
        _exchange_archive.unpack_input(received, archive, launch=True)
    text = (received / "brief.md").read_text(encoding="utf-8")

    assert text.startswith(build_member_pack("claude"))
    assert text.index("## Member report") < text.index("# The task")
    markers = ("Personal override marker", "Personal habit marker", "Global override marker", "Global habit marker", "Workflow marker", "Team rules")
    assert all(marker not in text for marker in markers)
    assert all(path not in text for path in (str(home), home.as_posix(), str(worktree), worktree.as_posix()))
