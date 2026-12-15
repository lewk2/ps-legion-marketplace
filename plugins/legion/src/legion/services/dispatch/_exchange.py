# Host-side dispatch inputs, sealed results and publication.

import errno
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import tarfile
import tempfile
import time
from collections.abc import Callable, Iterator, Mapping
from contextlib import contextmanager, suppress
from dataclasses import dataclass, replace
from datetime import datetime
from functools import partial
from pathlib import Path
from typing import IO, NotRequired, TypedDict

import psutil
from filelock import FileLock, Timeout

from legion.core import (
    _home,
    _process,
    _run,
    _stop_event,
)
from legion.core._attachment_inbox import DELIVERY_FAILED
from legion.core._exchange_archive import (
    ARTIFACT_KEYS,
    INPUT_BRIEF,
    INPUT_PACK,
    PROGRESS_BYTES,
    RESULT_BUNDLE,
    RESULT_KEYS,
    RESULT_LIMITS,
    RESULT_MANIFEST,
    RESULT_REPORTS,
    RESULT_STDERR,
    RESULT_STDOUT,
)
from legion.core._pack import build_member_pack
from legion.core._run import _native_command, hidden_creation_flags
from legion.core._session_id import valid_session_id
from legion.core._settings_models import worker_only_tools
from legion.services.accounts._accounts import get_tool
from legion.services.dispatch import _attachments, _target_git, _journal
from legion.services.dispatch._journal import DispatchError


class CollectError(DispatchError):
    def __init__(self, message: str, exit_code: int = 1) -> None:
        super().__init__(message)
        self.exit_code = exit_code


# One header and at most one padding block per named member, then the end marker and record padding.
RESULT_WIRE_LIMIT = sum(RESULT_LIMITS.values()) + tarfile.BLOCKSIZE * (2 * len(RESULT_LIMITS) + 2) + tarfile.RECORDSIZE
# Each invalid source byte can become a three-byte replacement character.
_PROGRESS_TEXT_LIMIT = 3 * PROGRESS_BYTES
_DIAGNOSTIC_BYTES = 4096
PROGRESS_WIRE_LIMIT = _PROGRESS_TEXT_LIMIT + len(b"skipped 18446744073709551615 bytes\n")
_MEMBER_ERROR_BYTES = 64 * 1024
_UNAVAILABLE_MODEL = {
    "codex": re.compile(rb"^ERROR: .*The '[^'\r\n]+' model is not supported when using Codex with a ChatGPT account\."),
    "copilot": re.compile(rb'^Execution failed: Model "[^"\r\n]+" is not available\b', re.MULTILINE),
}


def read_state(reply: bytes, location: str) -> str:
    reply = reply.rstrip(b"\r\n")
    if reply not in {b"absent", b"staged", b"finished", b"unknown"} and not re.fullmatch(rb"running [0-9]{1,32}", reply):
        raise CollectError(f"{location}: invalid state reply.")
    return reply.decode("ascii")


def read_progress(data: bytes, location: str) -> str:
    header, newline, body = data.partition(b"\n")
    if not newline or not re.fullmatch(rb"skipped [0-9]{1,20} bytes", header) or len(body) > _PROGRESS_TEXT_LIMIT:
        raise CollectError(f"{location}: invalid progress reply.")
    return data.decode("utf-8", errors="replace")


def receive_bytes(
    command: list[str],
    environment: Mapping[str, str],
    destination: IO[bytes],
    *,
    limit: int,
    timeout: float,
    label: str,
    stdin: bytes | None = None,
) -> tuple[int, bytes]:
    try:
        return _run.receive_bytes(command, environment, destination, limit=limit, timeout=timeout, label=label, stdin=stdin)
    except _run.TransferLimitError as error:
        raise CollectError(str(error)) from None


class Launch(TypedDict):
    launch_id: str
    args: list[str]
    stdin: bool
    commit: str
    ref: str | None
    fingerprint: list[str | None]
    session: NotRequired[str]
    attachment_directory: NotRequired[str]
    review_git_dir: NotRequired[str]


def local_run_base(home: Path) -> Path:
    return _home.run_folder(home) / "local"


# One logical worktree has one run at a time. A stable folder lets tools reopen sessions by path.
def run_token(worktree_key: str) -> str:
    return hashlib.sha256(worktree_key.encode()).hexdigest()[:32]


def stream_destinations(log: str, *, stdout_fallback: str | None = None) -> dict[str, str]:
    streams = {log + ".member-stdout": RESULT_STDOUT, log + ".member-stderr": RESULT_STDERR}
    if stdout_fallback is not None:
        streams[stdout_fallback] = RESULT_STDOUT
    return streams


def pack_objects(target: _target_git.Target, path: Path) -> None:
    revision_list, env = _target_git.git_command(target.worktree, "rev-list", "--objects", "--no-object-names", "-n", "1", target.commit, isolated=True)
    pack_command, _ = _target_git.git_command(target.worktree, "pack-objects", "--stdout", isolated=True)
    flags = hidden_creation_flags()
    failure = "could not pack the admitted commit"
    try:
        with (
            path.open("xb") as output,
            subprocess.Popen(revision_list, env=env, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, creationflags=flags) as objects,
        ):
            assert objects.stdout is not None
            try:
                result = subprocess.run(pack_command, env=env, stdin=objects.stdout, stdout=output, stderr=subprocess.DEVNULL, creationflags=flags, timeout=900, check=False)
                objects.stdout.close()
                if result.returncode or objects.wait(timeout=5):
                    raise DispatchError(failure)
            finally:
                if objects.poll() is None:
                    objects.kill()
    except (OSError, subprocess.TimeoutExpired):
        raise DispatchError(failure) from None


def pack(home: Path, archive: IO[bytes], brief: Path, objects: Path, *, inbox: Path | None = None, launch: Path | None = None) -> None:
    files = {INPUT_BRIEF: brief, INPUT_PACK: objects}
    if launch is not None:
        files["launch.json"] = launch
    with tarfile.open(fileobj=archive, mode="w") as outgoing:
        for name, path in files.items():
            with path.open("rb") as source:
                entry = tarfile.TarInfo(name)
                entry.mode = 0o444
                entry.size = os.fstat(source.fileno()).st_size
                outgoing.addfile(entry, source)
        if inbox is not None:
            _attachments.add_to_archive(home, inbox, outgoing)
    archive.seek(0)


@contextmanager
def input_archive(home: Path, request: Mapping[str, str], launch: Launch) -> Iterator[IO[bytes]]:
    root = _home.run_folder(home)
    if not _home.owner_path_safe(root, home):
        raise DispatchError(_home.link_refusal(root))
    target = _target_git.Target(Path(request["worktree"]), launch["commit"], launch["ref"])
    brief = Path(request["brief"])
    file_root = Path(request["repo"]) if "review_git_dir" in launch else target.worktree
    if not _home.owner_path_safe(brief, file_root):
        raise DispatchError(_home.link_refusal(brief))
    with tempfile.TemporaryDirectory(dir=root, prefix="input-") as scratch:
        directory = Path(scratch)
        staged_brief = directory / INPUT_BRIEF
        worker_only = request["tool"] in worker_only_tools()
        header = build_member_pack(request["tool"], worker_only=worker_only) + "\n---\n\n"
        if not worker_only:
            report_path = f"out/{RESULT_REPORTS[0]}"
            header += (
                "## Member report\n\n"
                f"Write the report to `../{report_path}` from the root of the private checkout. "
                f"This is the `{report_path}` file beside the staged brief named by `LEGION_TASK`. "
                "This destination takes precedence over any report path in the task below.\n\n---\n\n"
            )
        staged_brief.write_bytes(header.encode() + brief.read_bytes())
        spec = directory / "launch.json"
        spec_data = {"args": launch["args"], "stdin": launch["stdin"], "mode": request["mode"], "author": _target_git.author(target)}
        if "session" in launch:
            spec_data["session"] = launch["session"]
        spec.write_text(json.dumps(spec_data), encoding="utf-8")
        objects = directory / INPUT_PACK
        pack_objects(target, objects)
        inbox = _attachments.inbox_path(home, launch.get("attachment_directory"))
        with tempfile.TemporaryFile(dir=scratch) as archive:
            pack(home, archive, staged_brief, objects, inbox=inbox, launch=spec)
            yield archive


class AttachmentTransferStoppedError(_attachments.AttachmentError):
    def __init__(self) -> None:
        super().__init__("stop requested during input transfer")


def send_archive(
    home: Path,
    command: list[str],
    source: IO[bytes],
    *,
    environment: Mapping[str, str],
    label: str,
    idle_seconds: float = 30,
    finish_seconds: float = 900,
    explain: Callable[[int, bytes], str | None] | None = None,
) -> float:
    if _stop_event.stop_raised(home):
        raise AttachmentTransferStoppedError
    size = os.fstat(source.fileno()).st_size
    print(f"Sending {label}...", file=sys.stderr, flush=True)
    # The transport's own text may name private paths. Only the caller's short class for it is reported.
    reason: str | None = None
    try:
        with tempfile.TemporaryFile() as diagnostics:
            process = subprocess.Popen(
                _native_command(command[0], command[1:]),
                env=environment,
                stdin=source,
                stdout=subprocess.DEVNULL,
                stderr=diagnostics,
                creationflags=hidden_creation_flags(),
            )
            try:
                now = time.monotonic()
                deadline = now + (idle_seconds if size else finish_seconds)
                report_at = now + _attachments.PROGRESS_SECONDS
                offset = 0
                while True:
                    if _stop_event.stop_raised(home):
                        raise AttachmentTransferStoppedError
                    remaining = deadline - time.monotonic()
                    try:
                        code = process.wait(timeout=max(0, min(_stop_event.CHECK_SECONDS, remaining)))
                    except subprocess.TimeoutExpired:
                        pass
                    else:
                        break
                    now = time.monotonic()
                    if offset < size:
                        # The transport inherits the archive's file position, which advances as it reads.
                        position = os.lseek(source.fileno(), 0, os.SEEK_CUR)
                        if position > offset:
                            offset = position
                            deadline = now + (finish_seconds if position >= size else idle_seconds)
                    if now >= deadline:
                        raise _attachments.AttachmentError(DELIVERY_FAILED)
                    if now >= report_at:
                        print(f"Still sending {label}...", file=sys.stderr, flush=True)
                        report_at = now + _attachments.PROGRESS_SECONDS
                if code:
                    diagnostics.seek(max(0, diagnostics.seek(0, os.SEEK_END) - _DIAGNOSTIC_BYTES))
                    reason = explain(code, diagnostics.read()) if explain else None
            finally:
                # Popen's context manager waits without a timeout.
                if process.poll() is None:
                    with suppress(psutil.Error):
                        _process.end_tree(psutil.Process(process.pid))
                    with suppress(subprocess.TimeoutExpired):
                        process.wait(timeout=_stop_event.CHECK_SECONDS)
    except OSError:
        raise _attachments.AttachmentError(DELIVERY_FAILED) from None
    if _stop_event.stop_raised(home):
        raise AttachmentTransferStoppedError
    if code:
        raise _attachments.AttachmentError(f"Could not send {label}" + (f": {reason}." if reason else "."))
    return deadline if offset >= size else time.monotonic() + finish_seconds


@dataclass(frozen=True)
class Result:
    folder: Path
    metadata: dict[str, object] | None

    def publish_outputs(self, worktree: Path, *, report: str, fallback: str, stdout: str, streams: Mapping[str, str] | None = None, id: str | None = None) -> None:
        outputs = {report: "report.md"}
        if fallback not in (report, stdout):
            outputs[fallback] = "report.md.last.md"
        outputs.update(streams or {})
        for destination, name in outputs.items():
            source = self.folder / name
            if source.is_file():
                publish_file(source, Path(destination), root=worktree, id=id)


def remove_scratch(folder: Path, root: Path) -> None:
    if not _home.is_under(folder, root) or not _home.owner_path_safe(folder, root) or (folder.is_dir() and _home.tree_has_reparse(folder)):
        raise DispatchError(_home.link_refusal(folder))
    if folder.exists():
        shutil.rmtree(folder, onexc=partial(_home.unlink_readonly, folder))


@contextmanager
def _scratch(folder: Path) -> Iterator[None]:
    remove_scratch(folder, folder.parent)
    folder.mkdir(mode=0o700)
    try:
        yield
    finally:
        remove_scratch(folder, folder.parent)


@contextmanager
def read_result(
    folder: Path,
    archive: IO[bytes],
    *,
    limits: Mapping[str, int] = RESULT_LIMITS,
    require_manifest: bool = False,
) -> Iterator[Result]:
    with _scratch(folder):
        sizes: dict[str, int] = {}
        try:
            with tarfile.open(fileobj=archive, mode="r|") as incoming:
                for entry in incoming:
                    limit = limits.get(entry.name)
                    if entry.type not in (tarfile.REGTYPE, tarfile.AREGTYPE) or entry.sparse is not None or limit is None or not 0 <= entry.size <= limit or entry.name in sizes:
                        raise DispatchError("the result archive contains an unexpected or unbounded file")
                    source = incoming.extractfile(entry)
                    assert source is not None
                    with source, (folder / entry.name).open("xb") as target:
                        shutil.copyfileobj(source, target)
                    sizes[entry.name] = entry.size
        except (OSError, ValueError, tarfile.TarError, OverflowError):
            raise DispatchError("the result archive is unreadable") from None
        metadata = None
        if RESULT_MANIFEST in sizes:
            del sizes[RESULT_MANIFEST]
            metadata = _read_manifest(folder, sizes)
        elif require_manifest:
            raise DispatchError("the result archive is missing result.json")
        yield Result(folder, metadata)


def _read_manifest(folder: Path, sizes: dict[str, int]) -> dict[str, object]:
    failure = "the result archive does not match result.json"
    try:
        metadata = json.loads((folder / RESULT_MANIFEST).read_text(encoding="utf-8"))
        artifacts = metadata.get("artifacts") if isinstance(metadata, dict) else None
        if not isinstance(metadata, dict) or metadata.keys() != RESULT_KEYS or not isinstance(artifacts, dict) or artifacts.keys() != sizes.keys():
            raise DispatchError(failure)
        for name, size in sizes.items():
            artifact = artifacts[name]
            if not isinstance(artifact, dict) or artifact.keys() != ARTIFACT_KEYS or type(artifact["size"]) is not int or artifact["size"] != size:
                raise DispatchError(failure)
            with (folder / name).open("rb") as stream:
                if hashlib.file_digest(stream, "sha256").hexdigest() != artifact.get("sha256"):
                    raise DispatchError(failure)
    except (OSError, ValueError, RecursionError):
        raise DispatchError(failure) from None
    return metadata


def _clear_publication(staged: Path, root: Path) -> None:
    folder = staged.parent
    if not _home.owner_path_safe(staged, root):
        raise DispatchError(_home.link_refusal(staged))
    if not folder.exists():
        return
    if not folder.is_dir() or (staged.exists() and not staged.is_file()):
        raise DispatchError(f"publication staging path has unexpected contents: {folder}")
    staged.unlink(missing_ok=True)
    try:
        folder.rmdir()
    except OSError as error:
        if error.errno not in (errno.ENOTEMPTY, errno.EEXIST):
            raise
        raise DispatchError(f"publication staging path has unexpected contents: {folder}") from None


def publish_file(source: Path, destination: Path, *, root: Path, id: str | None = None) -> None:
    if not _home.owner_path_safe(destination, root):
        raise DispatchError(_home.link_refusal(destination))
    key = hashlib.sha256(os.fsencode(f"{id or ''}/{os.path.normcase(destination.name)}")).hexdigest()[:24]
    folder = destination.parent / f".publish-{key}"
    staged = folder / "file"
    _clear_publication(staged, root)
    if not destination.exists():
        folder.mkdir(mode=0o700)
        try:
            with source.open("rb") as incoming, staged.open("xb") as outgoing:
                shutil.copyfileobj(incoming, outgoing)
                outgoing.flush()
                os.fsync(outgoing.fileno())
            try:
                os.link(staged, destination)
            except FileExistsError:
                pass
            except OSError as error:
                if error.errno in (errno.ENOTSUP, errno.ENOSYS, errno.EXDEV) or getattr(error, "winerror", None) in (1, 50):
                    raise DispatchError(f"cannot publish {destination}: its filesystem does not support hard links") from None
                raise DispatchError(f"cannot publish {destination}: could not create its hard link") from None
            else:
                return
        finally:
            _clear_publication(staged, root)
    if _home.owner_path_safe(destination, root) and destination.is_file():
        with source.open("rb") as incoming, destination.open("rb") as existing:
            chunks = iter(partial(incoming.read, 65536), b"")
            if all(existing.read(len(chunk)) == chunk for chunk in chunks) and not existing.read(1):
                return
    retry = f", then legion collect {id}" if id is not None else ""
    raise DispatchError(f"{destination} already exists with other content; move it aside{retry}.")


def import_checked(target: _target_git.Target, bundle: Path, *, stop_requested: Callable[[], bool] | None = None, keep_as: str | None = None) -> str | None:
    # The bundle is a regular file in the private directory from read_result.
    if target.ref is None:
        raise DispatchError("reviews do not accept Git results")
    with tempfile.TemporaryDirectory(dir=bundle.parent, prefix="ix-") as directory:
        exchange = _target_git.Exchange(Path(directory))
        exchange.out.mkdir()
        staged = exchange.out / RESULT_BUNDLE
        try:
            shutil.copyfile(bundle, staged)
        except OSError:
            raise DispatchError("result needs a bounded regular Git bundle") from None
        return _target_git.import_result(target, exchange, stop_requested=stop_requested, keep_as=keep_as)


@dataclass(frozen=True)
class Outcome:
    exit_code: int | None
    stopped: bool
    session: str | None
    hit: bool
    reset_at: datetime | None
    failure_reason: str | None = None

    @property
    def succeeded(self) -> bool:
        return self.exit_code == 0 and not self.stopped and not self.hit


def _timestamp(value: object) -> datetime:
    if not isinstance(value, str):
        raise TypeError
    instant = datetime.fromisoformat(value)
    if instant.utcoffset() is None:
        raise ValueError
    return instant


def _read_outcome(result: Result) -> Outcome:
    metadata = result.metadata
    if metadata is None or metadata.keys() != RESULT_KEYS:
        raise DispatchError("the result has invalid outcome fields")
    code, stopped, session, hit = (metadata[key] for key in ("exit", "stopped", "session", "hit"))
    # SQLite INTEGER is signed 64-bit. A stop can occur before the member produces an exit code.
    if code is not None and (type(code) is not int or not -(2**63) <= code < 2**63):
        raise DispatchError("the result has invalid outcome fields")
    if type(stopped) is not bool or (code is None and not stopped) or (session is not None and not isinstance(session, str)) or (hit is not None and not isinstance(hit, str)):
        raise DispatchError("the result has invalid outcome fields")
    try:
        _timestamp(metadata["ended"])
        reset = _timestamp(hit) if hit is not None and hit != "unknown" else None
    except (OSError, OverflowError, TypeError, ValueError):
        raise DispatchError("the result has invalid outcome timestamps") from None
    return Outcome(code, stopped, session if session and valid_session_id(session) else None, hit is not None, reset)


def _failure_reason(result: Result, *, tool: str, model: str | None, account: str, log: str, streams: Mapping[str, str]) -> str | None:
    stderr = result.folder / RESULT_STDERR
    has_stderr = stderr.is_file()
    if has_stderr and tool in worker_only_tools():
        with stderr.open("rb") as stream:
            reason = stream.readline(_DIAGNOSTIC_BYTES).decode("utf-8", errors="replace").strip()
        if reason and reason.isprintable():
            return reason
    pattern = _UNAVAILABLE_MODEL.get(tool)
    if has_stderr and pattern is not None:
        with stderr.open("rb") as stream:
            size = stream.seek(0, os.SEEK_END)
            stream.seek(max(0, size - _MEMBER_ERROR_BYTES))
            tail = stream.read(_MEMBER_ERROR_BYTES)
        if size > _MEMBER_ERROR_BYTES:
            tail = tail.partition(b"\n")[2]
        if tool == "codex":
            # Codex can quote earlier diagnostics in its transcript.
            tail = tail.rstrip().rsplit(b"\n", 1)[-1]
        if pattern.search(tail):
            label = f"model {model}" if model and model.isprintable() else "the selected model"
            return f"{label} is not available for {account}; pick another model"
    if (result.folder / RESULT_REPORTS[0]).is_file():
        return None
    if has_stderr:
        for path, artifact in streams.items():
            if artifact == RESULT_STDERR:
                return f"member error output: {path}"
    return f"member error output was not saved; dispatch log: {log}"


@contextmanager
def settlement_lock(home: Path, id: str) -> Iterator[Path]:
    directory = _home.run_folder(home)
    key = hashlib.sha256(id.encode()).hexdigest()
    path = directory / f"collect-{key}.lock"
    if not _home.owner_path_safe(path, home):
        raise DispatchError(_home.link_refusal(path))
    lock = FileLock(path, timeout=0)
    try:
        lock.acquire()
    except Timeout:
        raise DispatchError(f"dispatch {id} is being collected; try again shortly.") from None
    try:
        yield path.with_suffix("")
    finally:
        lock.release()


def settlement_status(id: str, row: _journal.Row, *, collected_now: bool = False) -> str:
    launch = json.loads(row["launch"])
    outcome = launch.get("remote_outcome", row["state"])
    label = f"already {outcome}" if outcome in ("collected", "abandoned") else outcome
    status = f"collected: dispatch {id}" if collected_now else f"skip: dispatch {id} ({label})"
    if outcome == "collected" and row["state"] == "failed" and row["reason"]:
        return f"{status}: {row['reason']}"
    return status


def settle(
    home: Path,
    id: str,
    directory: Path,
    row: _journal.Row,
    *,
    receive: Callable[[IO[bytes]], None],
    record: Callable[[Outcome, bool], bool],
    discard: Callable[[], None],
    stop_requested: Callable[[], bool] = lambda: False,
) -> str:
    # The caller holds the dispatch settlement lock and repository takeover guard.
    launch = json.loads(row["launch"])
    phase = launch.get("remote")
    remove_scratch(directory, directory.parent)
    if phase is None:
        return settlement_status(id, row)
    if phase == "pending":
        request = json.loads(row["request"])
        streams = request["streams"]
        with tempfile.TemporaryFile(dir=directory.parent) as archive:
            receive(archive)
            archive.seek(0)
            with read_result(directory, archive, require_manifest=True) as result:
                outcome = _read_outcome(result)
                worktree = Path(request["worktree"])
                file_root = Path(request["repo"]) if "review_git_dir" in launch else worktree
                result.publish_outputs(file_root, report=request["report"], fallback=request["fallback"], stdout=request["stdout"], streams=streams, id=id)
                stopped = row["state"] == "stopped" or stop_requested()
                bundle = result.folder / RESULT_BUNDLE
                if row["mode"] == "build" and bundle.is_file():
                    if outcome.succeeded and not stopped:
                        tip = import_checked(_target_git.Target(worktree, launch["commit"], launch["ref"]), bundle, stop_requested=stop_requested, keep_as=id)
                        stopped = tip is None
                    if stopped or not outcome.succeeded:
                        publish_file(bundle, _journal.unimported_bundle(Path(request["report"]), id), root=worktree, id=id)
                if get_tool(request["tool"]).member_resume is not None and outcome.session != launch.get("session"):
                    outcome = replace(outcome, session=None)
                if outcome.exit_code and not (stopped or outcome.stopped):
                    reason = _failure_reason(result, tool=request["tool"], model=request.get("model"), account=request["account"], log=request["log"], streams=streams)
                    outcome = replace(outcome, failure_reason=reason)
                if not record(outcome, stopped):
                    raise DispatchError(f"dispatch {id} changed during collection")
        recorded = _journal.get(home, id)
        if recorded is None or json.loads(recorded["launch"]).get("remote") != "cleanup":
            raise DispatchError(f"dispatch {id} has no recorded outcome for cleanup")
        row = recorded
    elif phase != "cleanup":
        raise DispatchError(f"dispatch {id} has an invalid remote phase")
    # The outcome is durable before discard. Only clear cleanup after the transport confirms it.
    discard()
    if not _journal.clear_cleanup(home, id):
        raise DispatchError(f"dispatch {id} changed during cleanup")
    return settlement_status(id, row, collected_now=phase == "pending")
