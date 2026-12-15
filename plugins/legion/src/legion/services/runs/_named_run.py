# The destination-side operations for one named run.

import hashlib
import json
import os
import shutil
import stat
import subprocess
import sys
import time
from collections.abc import Callable
from contextlib import suppress
from dataclasses import dataclass, field
from datetime import UTC, datetime, tzinfo
from functools import partial
from pathlib import Path
from typing import IO, Literal

import psutil
from pydantic import BaseModel, ConfigDict

from legion.core import _exchange_archive as exchange
from legion.core import _home, _lifetime
from legion.core._attachment_inbox import INBOX
from legion.core._atomic_write import AtomicWriteError, atomic_write_bytes
from legion.core._session_id import reported_session_id, valid_session_id
from legion.core._settings_models import ToolDescriptor
from legion.core._validate import load_tool_descriptor
from legion.core._limit_hit import ClaudeStream, Hit, stderr_hit

STAGED = "staged"
STARTED = "started"
SUPERVISOR = "supervisor"
HEARTBEAT = "heartbeat"
STOP = "stop"
RESULT = "result"
PROGRESS = "progress.log"
POLL_SECONDS = 0.1
_BEAT_SECONDS = 60
_UNKNOWN = "unknown"
_LIMIT = exchange.MAX_REPORT_BYTES


class Launch(BaseModel):
    model_config = ConfigDict(strict=True, extra="forbid")
    args: list[str]
    stdin: bool
    mode: Literal["build", "review"]
    author: tuple[str, str]
    session: str | None = None


@dataclass(frozen=True)
class MemberCommand:
    tool: str
    command: str | list[str]
    env: dict[str, str]
    # Provider-backed accounts print no subscription limits. The zone is the member's own clock for stated times.
    eligible: bool = True
    zone: tzinfo | None = UTC


class RunRefusalError(Exception):
    pass


def require_session(folder: Path, account: str, tool: ToolDescriptor, session: str) -> None:
    resume = tool.member_resume
    if resume is not None and valid_session_id(session):
        path = folder / resume.directory / session
        if _home.owner_path_safe(path, folder) and path.is_dir():
            return
    raise RunRefusalError(f"{tool.id.capitalize()} session {session} is missing from account {account}; start a fresh dispatch")


def require_member_reopen(folder: Path, account: str, tool: ToolDescriptor, launch: Launch) -> None:
    resume = tool.member_resume
    if resume is None:
        return
    link_file = tool.login_files.get("link")
    if link_file is not None and _home.is_reparse(folder / link_file):
        raise RunRefusalError("The login file is linked; move the link out of the account folder")
    if launch.session and resume.argument_prefix + launch.session in launch.args:
        require_session(folder, account, tool, launch.session)


def _checked_path(boundary: Path, path: Path) -> Path:
    if not _home.owner_path_safe(path, boundary):
        raise RunRefusalError("run path contains a link")
    return path


class NamedRun:
    def __init__(self, root: Path, *, within: Path) -> None:
        self._root = _home.full_path(root)
        self._within = _home.full_path(within)
        if not _home.is_under(self._root, self._within):
            raise RunRefusalError("run path must be inside its run boundary")

    def _path(self) -> Path:
        return _checked_path(self._within, self._root)

    def _directory(self) -> Path:
        root = self._path()
        if root.exists() and not root.is_dir():
            raise RunRefusalError("run path is not a directory")
        return root

    def stage(self, commit: str, source: IO[bytes]) -> None:
        self.stage_inputs(source)
        self.checkout(commit)

    def stage_inputs(self, source: IO[bytes]) -> None:
        root = self._path()
        root.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        try:
            root.mkdir(mode=0o700)
        except FileExistsError:
            raise RunRefusalError("run folder already exists") from None
        try:
            exchange.unpack_input(root, source, launch=True)
        except (OSError, ValueError):
            raise RunRefusalError("could not stage the run") from None

    def checkout(self, commit: str) -> None:
        root = self._directory()
        try:
            stage_checkout(root, commit)
        except (OSError, ValueError, subprocess.CalledProcessError):
            raise RunRefusalError("could not stage the run") from None

    def start(self, supervisor: Callable[[], tuple[list[str], dict[str, str]]]) -> None:
        root = self._directory()
        marker = _checked_path(root, root / STARTED)
        if marker.exists():
            raise RunRefusalError("already started")
        if not _checked_path(root, root / STAGED).is_file():
            raise RunRefusalError("run is not staged")
        command, env = supervisor()
        try:
            marker.touch(mode=0o600, exist_ok=False)
        except FileExistsError:
            raise RunRefusalError("already started") from None
        try:
            _lifetime.start_detached(command, env=env)
        except _lifetime.BreakawayDeniedError as error:
            self.seal_failure(str(error))
            raise RunRefusalError(str(error)) from None
        except OSError:
            reason = "could not start the supervisor"
            self.seal_failure(reason)
            raise RunRefusalError(reason) from None

    def state(self) -> str:
        return _state(self._directory())

    def stop(self) -> Literal["sealed", "unknown"]:
        root = self._directory()
        state = _state(root)
        if state not in {"absent", "finished"}:
            _checked_path(root, root / STOP).touch(mode=0o600, exist_ok=True)
            deadline = time.monotonic() + 30
            while time.monotonic() < deadline:
                state = _state(root)
                if state in {"absent", "finished", "staged"} or (state == "unknown" and (root / SUPERVISOR).exists()):
                    break
                time.sleep(POLL_SECONDS)
        return "sealed" if state == "finished" else "unknown"

    def result(self, target: IO[bytes]) -> None:
        root = self._directory()
        if _state(root) != "finished":
            raise RunRefusalError("result is not sealed")
        exchange.write_output_archive(root / RESULT, target, exchange.RESULT_LIMITS)

    def progress(self, target: IO[bytes]) -> None:
        root = self._directory()
        path = root / PROGRESS
        skipped, data = _tail(path, exchange.PROGRESS_BYTES) if _regular(root, path) else (0, b"")
        target.write(f"skipped {skipped} bytes\n".encode("ascii"))
        target.write(data.decode("utf-8", errors="replace").encode("utf-8"))

    def discard(self) -> bool:
        root = self._directory()
        if not root.is_dir():
            return False
        if _state(root).startswith("running "):
            raise RunRefusalError("the member is still running; stop it first")
        inbox = root / INBOX
        if inbox.is_dir() and not _home.is_reparse(inbox):
            inbox.chmod(0o700)
        shutil.rmtree(root, onexc=partial(_home.unlink_readonly, root))
        return True

    def seal_failure(self, reason: str) -> None:
        _seal(self._path(), code=1, failure=reason)

    def supervise(self, prepare: Callable[[Launch], MemberCommand]) -> None:
        root = self._directory()
        try:
            _run(root, prepare)
        except (OSError, ValueError, psutil.Error):
            with suppress(OSError):
                atomic_write_bytes(root / _UNKNOWN, b"supervision did not complete\n")


def _read_launch(root: Path) -> Launch:
    data = _read(root, exchange.INPUT_LAUNCH, _LIMIT + 1)
    if len(data) > _LIMIT:
        raise ValueError("launch exceeds the exchange limit")
    launch = Launch.model_validate_json(data)
    if any("\0" in argument for argument in launch.args):
        raise ValueError("invalid launch argument")
    if launch.session is not None and not valid_session_id(launch.session):
        raise ValueError("invalid launch session")
    return launch


def stage_checkout(root: Path, commit: str) -> None:
    # Contained stages the protected inputs as root and creates the checkout as the guest UID.
    name, email = _read_launch(root).author
    exchange.build_repository(root, commit, stderr=subprocess.DEVNULL)
    exchange.git(root / "repo", "config", "--local", "user.name", name, stderr=subprocess.DEVNULL)
    exchange.git(root / "repo", "config", "--local", "user.email", email, stderr=subprocess.DEVNULL)
    if sys.platform == "win32":
        exchange.git(root / "repo", "config", "--local", "core.longpaths", "true", stderr=subprocess.DEVNULL)
    (root / "out").mkdir(mode=0o700)
    atomic_write_bytes(root / STAGED, f"{commit}\n".encode("ascii"))


def _regular(root: Path, path: Path) -> bool:
    if not _home.owner_path_safe(path, root):
        return False
    try:
        info = path.lstat()
    except FileNotFoundError:
        return False
    return stat.S_ISREG(info.st_mode) and info.st_nlink == 1


def _read(root: Path, name: str, size: int) -> bytes:
    path = root / name
    if not _regular(root, path):
        return b""
    with path.open("rb") as source:
        return source.read(size)


def _state(root: Path) -> str:
    sealed = root / RESULT
    if _regular(root, sealed / exchange.RESULT_MANIFEST):
        return "finished"
    if not (root / STARTED).exists():
        return "staged" if root.is_dir() else "absent"
    try:
        pid, started = json.loads(_read(root, SUPERVISOR, 128))
        if type(pid) is int and pid > 0 and type(started) in (float, int):
            process = psutil.Process(pid)
            if process.create_time() == started and process.is_running() and process.status() != psutil.STATUS_ZOMBIE:
                counter = _read(root, HEARTBEAT, 32).strip()
                return f"running {int(counter) if counter.isdigit() else 0}"
    except (ValueError, TypeError, psutil.Error):
        pass
    return "finished" if _regular(root, sealed / exchange.RESULT_MANIFEST) else "unknown"


def _tail(path: Path, limit: int) -> tuple[int, bytes]:
    with path.open("rb") as source:
        size = os.fstat(source.fileno()).st_size
        skipped = max(0, size - limit)
        source.seek(skipped)
        return skipped, source.read(size - skipped)


@dataclass
class _Stream:
    source: IO[bytes]
    consume: Callable[[bytes], None] | None
    line: bytearray = field(default_factory=bytearray)
    truncated: bool = False

    def copy(self, progress: IO[bytes], *, final: bool = False) -> bool:
        while data := self.source.read(exchange.PROGRESS_BYTES):
            progress.write(data)
            if self.consume is not None:
                *lines, last = data.split(b"\n")
                for part in lines:
                    self._append(part)
                    self._finish_line()
                self._append(last)
            # During the run, give the other stream and the lifetime poll a turn.
            if not final:
                return True
        if final and (self.line or self.truncated):
            self._finish_line()
        return False

    def _append(self, data: bytes) -> None:
        if not self.truncated:
            if len(self.line) + len(data) > _LIMIT:
                self.line.clear()
                self.truncated = True
            else:
                self.line.extend(data)

    def _finish_line(self) -> None:
        assert self.consume is not None
        self.consume(bytes(self.line) if not self.truncated else b"[line exceeds stream limit]")
        self.line.clear()
        self.truncated = False


def _bundle(repo: Path, admitted: str, destination: Path) -> None:
    if not _home.owner_path_safe(repo, repo.parent):
        raise ValueError("repository path contains a link")
    # Every local branch with commits beyond the admitted commit, by full ref name, one per line.
    listing = exchange.git(repo, "for-each-ref", f"--no-merged={admitted}", "--format=%(refname)", "refs/heads/", stdout=subprocess.PIPE).stdout
    refs = [ref for ref in listing.decode("utf-8").split("\n") if ref]
    if not refs:
        return
    exchange.git(repo, *exchange.result_bundle_args(admitted, str(destination), refs), stderr=subprocess.DEVNULL)
    if destination.stat().st_size > exchange.RESULT_LIMITS[exchange.RESULT_BUNDLE]:
        raise ValueError("result bundle exceeds the exchange limit")


def _seal(root: Path, *, code: int | None, stopped: bool = False, session: str | None = None, hit: str | None = None, admitted: str | None = None, failure: str | None = None) -> None:
    partial = root / "result.partial"
    partial.mkdir(0o700)
    if failure:
        (partial / exchange.RESULT_STDERR).write_bytes(f"{failure}\n".encode())
    else:
        for name in exchange.RESULT_REPORTS:
            source = root / "out" / name
            if _regular(root, source) and source.stat().st_size <= exchange.RESULT_LIMITS[name]:
                shutil.copyfile(source, partial / name)
        for name in (exchange.RESULT_STDOUT, exchange.RESULT_STDERR):
            source = root / name
            if _regular(root, source):
                (partial / name).write_bytes(_tail(source, exchange.RESULT_LIMITS[name])[1])
    if admitted is not None:
        try:
            _bundle(root / "repo", admitted, partial / exchange.RESULT_BUNDLE)
        except (OSError, ValueError, subprocess.CalledProcessError):
            (partial / exchange.RESULT_BUNDLE).unlink(missing_ok=True)
            stderr = partial / exchange.RESULT_STDERR
            with stderr.open("ab") as errors:
                errors.write(b"could not package the result commits\n")
            error_tail = _tail(stderr, exchange.RESULT_LIMITS[exchange.RESULT_STDERR])[1]
            stderr.write_bytes(error_tail)
            if code == 0 and not stopped and hit is None:
                code = 1
    artifacts = {}
    for name in exchange.RESULT_LIMITS:
        if name == exchange.RESULT_MANIFEST:
            continue
        artifact = partial / name
        if artifact.is_file():
            with artifact.open("rb") as source:
                artifacts[name] = {"size": artifact.stat().st_size, "sha256": hashlib.file_digest(source, "sha256").hexdigest()}
    metadata = {"exit": code, "stopped": stopped, "session": session, "hit": hit, "ended": datetime.now(UTC).isoformat(), "artifacts": artifacts}
    (partial / exchange.RESULT_MANIFEST).write_text(json.dumps(metadata), encoding="utf-8")
    partial.rename(root / RESULT)


def _watch(root: Path, owned: _lifetime.OwnedProcess, out: _Stream, err: _Stream, progress: IO[bytes]) -> tuple[int | None, bool]:
    next_beat = time.monotonic()
    counter = 0
    while (code := owned.poll()) is None and not (root / STOP).exists():
        now = time.monotonic()
        if now >= next_beat:
            try:
                atomic_write_bytes(root / HEARTBEAT, f"{counter + 1}\n".encode("ascii"))
            except AtomicWriteError as error:
                # A simultaneous state read can briefly block replacement on Windows.
                if sys.platform != "win32" or not error.replacing or not isinstance(error.failure, PermissionError):
                    raise
                next_beat = now + POLL_SECONDS
            else:
                counter += 1
                next_beat = now + _BEAT_SECONDS
        copied_output = out.copy(progress)
        copied_error = err.copy(progress)
        if not copied_output and not copied_error:
            time.sleep(POLL_SECONDS)
    return code, (root / STOP).exists()


def _empty_output(root: Path) -> Path:
    cwd = _checked_path(root, root / "out")
    if any(cwd.iterdir()):
        raise ValueError("output directory is not empty")
    return cwd


def _invalid_constant(value: str) -> None:
    # Python's JSON decoder otherwise accepts NaN and infinities.
    raise ValueError(value)


def _collect_agy_report(root: Path, code: int | None) -> str | None:
    missing = "agy returned no report"
    stdout = root / exchange.RESULT_STDOUT
    try:
        if not _regular(root, root / exchange.RESULT_STDERR):
            return missing
        errors = _read(root, exchange.RESULT_STDERR, 4096).decode("utf-8", errors="replace")
        if errors:
            if "permission" in errors and "auto-denied" in errors:
                return "agy denied a tool it needed"
            line = "".join(char if char.isprintable() else " " for char in errors.splitlines()[0][:200])
            return f"agy printed a warning: {line.strip()}"
        if code != 0 or not _regular(root, stdout) or stdout.stat().st_size > _LIMIT:
            return missing
        data = json.loads(stdout.read_text(encoding="utf-8"), parse_constant=_invalid_constant)
        if not isinstance(data, dict) or data.get("status") != "SUCCESS":
            return missing
        response = data.get("response")
        if not isinstance(response, str) or not response.strip():
            return missing
        report = _checked_path(root, root / "out" / exchange.RESULT_REPORTS[0])
        with report.open("xb") as target:
            target.write(response.encode("utf-8"))
    except (OSError, ValueError, RecursionError, RunRefusalError):
        return missing
    return None


def _run(root: Path, prepare: Callable[[Launch], MemberCommand]) -> None:
    atomic_write_bytes(root / SUPERVISOR, json.dumps([os.getpid(), psutil.Process().create_time()]).encode("ascii"))
    if (root / STOP).exists():
        _seal(root, code=None, stopped=True)
        return
    try:
        brief_path = root / exchange.INPUT_BRIEF
        repo = root / "repo"
        if not _regular(root, brief_path) or not _home.owner_path_safe(repo, root) or not repo.is_dir():
            raise ValueError("inputs are missing or linked")
        launch = _read_launch(root)
        admitted = _read(root, STAGED, 65).decode("ascii").strip()
        member = prepare(launch)
        descriptor = load_tool_descriptor(member.tool)
        worker_only = descriptor is not None and descriptor.plugin is None
        cwd = _empty_output(root) if worker_only else repo
    except RunRefusalError as error:
        _seal(root, code=1, failure=str(error))
        return
    except (OSError, ValueError):
        _seal(root, code=1, failure="could not prepare the member")
        return
    uses_admitted_session = descriptor is not None and descriptor.member_resume is not None
    session = launch.session if uses_admitted_session else None
    hit: Hit | None = None

    def on_hit(value: Hit) -> None:
        nonlocal hit
        if value.terminal:
            hit = value

    claude = ClaudeStream(on_hit if member.eligible else None) if member.tool == "claude" else None

    def read_line(line: bytes, *, stderr: bool = False) -> None:
        nonlocal hit, session
        text = line.decode("utf-8", errors="replace")
        if not uses_admitted_session:
            session = session or reported_session_id(text)
        if claude is not None and not stderr:
            claude.read((line,))
        if member.eligible and stderr:
            hit = stderr_hit(member.tool, text, datetime.now(UTC), member.zone, hit)

    with (
        (brief_path if launch.stdin else Path(os.devnull)).open("rb") as brief,
        (root / exchange.RESULT_STDOUT).open("xb", buffering=0) as output,
        (root / exchange.RESULT_STDERR).open("xb", buffering=0) as errors,
        (root / exchange.RESULT_STDOUT).open("rb", buffering=0) as stdout,
        (root / exchange.RESULT_STDERR).open("rb", buffering=0) as stderr,
        (root / PROGRESS).open("xb", buffering=0) as progress,
        _lifetime.own(member.command, cwd=cwd, env=member.env, stdin=brief, stdout=output, stderr=errors) as owned,
    ):
        out = _Stream(stdout, None if worker_only else read_line)
        err = _Stream(stderr, None if worker_only else lambda line: read_line(line, stderr=True))
        code, stopped = _watch(root, owned, out, err, progress)
        if not _lifetime.end_and_confirm(owned):
            (root / _UNKNOWN).write_text("writer shutdown could not be confirmed\n", encoding="utf-8")
            return
        out.copy(progress, final=True)
        err.copy(progress, final=True)
    if worker_only and not stopped:
        failure = _collect_agy_report(root, code)
        if failure:
            _seal(root, code=code or 1, failure=failure)
            return
    if not uses_admitted_session and claude is not None and claude.session_id and valid_session_id(claude.session_id):
        session = claude.session_id
    reset = (hit.reset_at.isoformat() if hit.reset_at else "unknown") if hit else None
    _seal(root, code=code, stopped=stopped, session=session, hit=reset, admitted=admitted if launch.mode == "build" else None)
