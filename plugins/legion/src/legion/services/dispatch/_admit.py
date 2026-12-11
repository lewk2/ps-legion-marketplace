# Plan a member run, then admit and start it under the dispatch and lease locks.

import hashlib
import json
import os
import re
import shutil
import stat
import subprocess
import sys
import time
from collections.abc import Callable, Iterator, Mapping
from contextlib import ExitStack, contextmanager, suppress
from dataclasses import dataclass
from pathlib import (
    Path,
    PurePosixPath,
    PureWindowsPath,
)
from typing import (
    Annotated,
    Literal,
    NotRequired,
    TypedDict,
)
from uuid import uuid4

from filelock import FileLock, Timeout
from pydantic import BaseModel, Field

from legion.core import (
    _exchange_archive,
    _home,
    _settings_io,
    _stop_event,
)
from legion.core._detach import DetachError, spawn_detached
from legion.core._launch_record import LAUNCH_ID, read_guardian_launch
from legion.core._plugin import PLUGIN_ROOT
from legion.core._run import hidden_creation_flags, is_member, launch_environment
from legion.core._settings_models import (
    NAME_PATTERN,
    Agent,
    Placement,
    ResolvedWorker,
    WorkerSystem,
    container_name,
    resolve_worker,
)
from legion.services import workers
from legion.core._session_id import valid_session_id
from legion.services.accounts._accounts import AccountError, get_tool
from legion.services.accounts._launchers import LauncherError, target
from legion.services.dispatch import (
    _attachments,
    _contained,
    _target_git,
    _exchange,
    _journal,
    _security,
    container_environments,
)
from legion.services.dispatch._container_base import BaseEngine
from legion.services.dispatch._attention import attention
from legion.services.dispatch._contained_engine import guest_layout, placement_directories
from legion.services.dispatch._journal import DispatchError
from legion.services.dispatch._security import SecurityError
from legion.services.repository import _lease
from legion.services.runs._entry import RunLayout, RunRefusalError, run_layout
from legion.services.workers._setup import DIFFERENT_MACHINE, read_hello
from legion.services.workers._ssh import FAILURES, require_system


DispatchId = Annotated[str, Field(pattern=f"^{NAME_PATTERN}$", max_length=64)]
AccountName = Annotated[str, Field(pattern=f"^{NAME_PATTERN}$")]
ExpectedMinutes = Annotated[int, Field(gt=0)]
ONE_LINE_PATTERN = r"^[^\r\n]+$"
TaskTitle = Annotated[str, Field(pattern=ONE_LINE_PATTERN)]
Intent = Annotated[
    str,
    Field(max_length=200, pattern=ONE_LINE_PATTERN, description="One or two plain sentences on why the run is needed and what it changes."),
]
REMOTE_ADMISSION_SECONDS = 30


class Request(BaseModel):
    id: DispatchId
    account: AccountName
    mode: Literal["build", "review"]
    brief: Path
    report: Path
    repo: Path
    worktree: Path
    intent: Intent
    model: str | None = None
    commit: str | None = None
    resume: DispatchId | None = None
    expected_minutes: ExpectedMinutes | None = None
    task: TaskTitle | None = None
    attachments: list[Path] = Field(default=[], description="Absolute host paths of files to supply in the member's inbox.")


class _AttentionPayload(TypedDict):
    wait: tuple[str, ...]
    collect: tuple[str, ...]
    error: NotRequired[str]


class Receipt(BaseModel):
    id: str
    state: str
    runner_pid: int | None
    account: str
    tool: str
    model: str | None
    report: str
    fallback: str
    stdout: str
    log: str
    guest_check_pending: bool
    skip: bool
    warning: str | None = None
    attention: _AttentionPayload = Field(default_factory=lambda: {"wait": (), "collect": ()})


class _Plan(BaseModel, extra="forbid", strict=True):
    args: list[str]
    stdin: Literal["brief", "none"]
    fallback: str


@dataclass(frozen=True)
class _RemoteRun:
    layout: RunLayout
    identity: str
    root: str
    system: WorkerSystem


class _RefusalError(DispatchError):
    pass


@contextmanager
def dispatch_lock(home: Path) -> Iterator[None]:
    path = _home.run_folder(home) / "dispatch.lock"
    if not _home.owner_path_safe(path, home):
        raise _RefusalError(_home.link_refusal(path))
    try:
        with FileLock(path, timeout=10):
            yield
    except Timeout:
        raise _RefusalError("another dispatch is being admitted; try again") from None


def selected_account(home: Path, id: str) -> Agent | None:
    return next((agent for agent in _settings_io.load(home).agents if agent.id == id), None)


def account_and_worker(home: Path, id: str) -> tuple[Agent, ResolvedWorker] | None:
    settings = _settings_io.load(home)
    agent = next((agent for agent in settings.agents if agent.id == id), None)
    return (agent, resolve_worker(settings, agent.worker)) if agent is not None else None


def _account_folder(home: Path, agent: Agent) -> Path:
    return _home.resolve_directory(_home.home_path(agent.config_dir, home))


def fingerprint(home: Path, agent: Agent, worker: ResolvedWorker | None = None) -> list[str | None]:
    if worker is None:
        worker = resolve_worker(_settings_io.load_unchecked(home), agent.worker)
    if worker.identity is not None:
        return [agent.tool, None, workers.binding(worker.identity, agent)]
    folder = _account_folder(home, agent)
    provider = hashlib.sha256(agent.provider.model_dump_json().encode("utf-8")).hexdigest() if agent.provider else None
    return [agent.tool, provider, os.path.normcase(str(folder))]


def member_environment(brief: Path, inbox: Path | None = None) -> dict[str, str]:
    environment = launch_environment()
    environment.pop(LAUNCH_ID, None)
    environment.pop("CODEX_THREAD_ID", None)
    environment.pop("LEGION_PRIVATE_CHECKOUT", None)
    environment.pop("LEGION_INBOX", None)
    environment.update(LEGION_ROLE="member", LEGION_TASK=str(brief))
    if inbox is not None:
        environment["LEGION_INBOX"] = str(inbox)
    return environment


def _normalize(request: Request) -> Request:
    lexical_root = _home.full_path(request.worktree)
    worktree = _home.resolve_directory(lexical_root)
    paths = {"repo": _home.resolve_directory(request.repo), "worktree": worktree}
    for name, path in (("brief", request.brief), ("report", request.report)):
        absolute = _home.full_path(path)
        # Resolve the worktree alias while keeping every component beneath it for the link check.
        paths[name] = worktree / absolute.relative_to(lexical_root) if _home.is_under(absolute, lexical_root) else absolute
    return request.model_copy(update=paths)


def _plan(agent: Agent, request: Request, session: str | None, layout: RunLayout) -> _Plan:
    script = PLUGIN_ROOT / "skills" / f"legion-{agent.tool}" / "plan.py"
    if not script.is_file():
        raise _RefusalError(f"{agent.tool} plan is missing")
    environment = {}
    if sys.platform == "win32" and "SYSTEMROOT" in os.environ:
        environment["SYSTEMROOT"] = os.environ["SYSTEMROOT"]
    payload = request.model_dump(mode="json", include={"brief", "report", "worktree", "model"})
    payload.update(brief=str(layout.brief), report=str(layout.report), worktree=str(layout.repo))
    payload["resume"] = session
    failure = f"{agent.tool} plan failed"
    try:
        result = subprocess.run(
            [sys.executable, "-I", "-X", "utf8", str(script)],
            input=json.dumps(payload).encode("ascii"),
            capture_output=True,
            cwd=request.worktree,
            env=environment,
            timeout=10,
            creationflags=hidden_creation_flags(),
            check=False,
        )
    except subprocess.TimeoutExpired:
        raise _RefusalError(f"{failure}: timed out") from None
    except OSError as error:
        raise _RefusalError(f"{failure}: {error}") from None
    if result.returncode:
        lines = result.stderr.decode("utf-8", errors="replace").splitlines()
        detail = "".join(char if char.isprintable() else " " for char in lines[0][:200]) if lines else f"exit {result.returncode}"
        raise _RefusalError(f"{failure}: {detail}")
    try:
        return _Plan.model_validate_json(result.stdout)
    except ValueError:
        raise _RefusalError(f"{failure}: invalid plan") from None


def _git(worktree: Path, *arguments: str) -> subprocess.CompletedProcess[str]:
    command = shutil.which("git")
    if command is None:
        raise _RefusalError("Git is needed to check the dispatch worktree")
    environment = os.environ.copy()
    for name in ("GIT_DIR", "GIT_WORK_TREE", "GIT_COMMON_DIR", "GIT_INDEX_FILE", "GIT_PREFIX"):
        environment.pop(name, None)
    try:
        return subprocess.run(
            [command, "-C", str(worktree), *arguments],
            stdin=subprocess.DEVNULL,
            capture_output=True,
            env=environment,
            encoding="utf-8",
            errors="surrogateescape",
            timeout=10,
            creationflags=hidden_creation_flags(),
            check=False,
        )
    except (OSError, subprocess.TimeoutExpired):
        raise _RefusalError(f"could not check Git worktree {worktree}") from None


def _git_dirs(worktree: Path) -> tuple[Path, Path, Path]:
    result = _git(worktree, "rev-parse", "--show-toplevel", "--git-common-dir", "--absolute-git-dir")
    lines = result.stdout.splitlines()
    if result.returncode or len(lines) != 3:
        raise _RefusalError(f"{worktree} is not a Git worktree")
    top, common, git_dir = (_home.resolve_directory(worktree / line) for line in lines)
    return top, common, git_dir


def review_unchanged(worktree: Path, commit: str) -> bool:
    if _git(worktree, "symbolic-ref", "-q", "HEAD").returncode != 1:
        return False
    head = _git(worktree, "rev-parse", "HEAD")
    status = _git(worktree, "status", "--porcelain", "--untracked-files=all")
    return head.returncode == 0 and head.stdout.strip() == commit and status.returncode == 0 and not status.stdout


def _check_worktree_identity(request: Request) -> None:
    top, common, git_dir = _git_dirs(request.worktree)
    if not _home.same_path(top, request.worktree):
        raise _RefusalError(f"{request.worktree} is not the Git worktree root")
    _, repo_common, _ = _git_dirs(request.repo)
    if not _home.same_path(common, repo_common):
        raise _RefusalError(f"{request.worktree} is not a worktree of {request.repo}")
    if request.mode == "build" and _home.same_path(git_dir, common):
        raise _RefusalError("builds run in a linked worktree; create one with git worktree add")


def _check_worktree(home: Path, request: Request, key: str, *, contained: bool) -> str | None:
    _check_worktree_identity(request)
    _journal.reconcile(home, recover_contained=contained)
    if conflict := _journal.worktree_conflict(home, key):
        id, _ = conflict
        raise _RefusalError(f"{request.worktree} has unsettled dispatch {id}")
    if request.mode == "build":
        if request.commit is not None:
            raise _RefusalError("build dispatches do not accept commit")
        return None
    if not request.commit:
        raise _RefusalError("review dispatches require commit")
    resolved = _git(request.worktree, "rev-parse", "--verify", "--end-of-options", f"{request.commit}^{{commit}}")
    commit = resolved.stdout.strip()
    if resolved.returncode or not review_unchanged(request.worktree, commit):
        raise _RefusalError("reviews need a clean, detached worktree at the requested commit")
    return commit


def _outputs(home: Path, request: Request, plan: _Plan, layout: RunLayout, destination: Placement) -> tuple[Path, Path, Path, Path, dict[str, str]]:
    temp = request.worktree / ".legion" / "temp"
    report = request.report
    stdout, log, last = (report.with_name(report.name + suffix) for suffix in (".stdout.md", ".log", ".last.md"))
    member_report = str(layout.report)
    guest_outputs = {member_report: report, member_report + ".stdout.md": stdout, member_report + ".last.md": last}
    if plan.fallback not in guest_outputs or any("\0" in arg for arg in plan.args):
        label = {"container": "Contained", "ssh": "remote", "local": "local"}[destination]
        raise _RefusalError(f"invalid {label} dispatch plan")
    fallback = guest_outputs[plan.fallback]
    streams = _exchange.stream_destinations(str(log), stdout_fallback=str(fallback) if fallback == stdout else None)
    outputs = (report, stdout, log, fallback, *(Path(path) for path in streams))
    if request.mode == "build":
        outputs += (_journal.unimported_bundle(report, request.id),)
    for path in dict.fromkeys((request.brief, *outputs)):
        if not _home.is_under(path, temp):
            raise _RefusalError(f"{path} must be inside {temp}")
        if not _home.owner_path_safe(path, request.worktree):
            raise _RefusalError(_home.link_refusal(path))
    if not request.brief.is_file():
        raise _RefusalError(f"brief is not a file: {request.brief}")
    reserved = _journal.reserved_outputs(home)
    for path in dict.fromkeys(outputs):
        if _home.same_path(path, request.brief) or path.exists():
            raise _RefusalError(f"output exists: {path}")
        if path in reserved:
            raise _RefusalError(f"output is reserved by an active dispatch: {path}")
    return report, stdout, log, fallback, streams


def _require_recorded_worker(launch: Mapping[str, object], id: str) -> None:
    if not launch.get("worker"):
        raise _RefusalError(f"dispatch {id} has no recorded worker. Start a fresh dispatch with a new id.")


def matches_launch_account(launch: Mapping[str, object], worker: ResolvedWorker, bound_account: list[str | None]) -> bool:
    if launch.get("identity") != worker.identity or launch.get("fingerprint") != bound_account:
        return False
    if worker.alias is not None:
        return _journal.recorded_ssh_alias(launch) == worker.alias
    return launch.get("worker") == worker.selector


def _repeat(home: Path, request: Request, row: _journal.Row) -> Receipt:
    previous = json.loads(row["request"])
    launch = json.loads(row["launch"])
    _require_recorded_worker(launch, request.id)
    selected = account_and_worker(home, request.account)
    if selected is None or not matches_launch_account(launch, selected[1], fingerprint(home, *selected)) or launch.get("attachment_identity") != _attachments.identity(request.attachments):
        raise _RefusalError(f"dispatch {request.id} exists with other inputs; choose a new id")
    previous["commit"] = launch.get("requested_commit", launch.get("commit"))
    previous["resume"] = launch.get("resume")
    for key, value in request.model_dump(exclude={"id", "attachments"}).items():
        stored = previous.get(key)
        if isinstance(value, Path) and isinstance(stored, str) and _home.same_path(value, Path(stored)):
            continue
        if value != stored:
            raise _RefusalError(f"dispatch {request.id} exists with other inputs; choose a new id")
    metadata = {key: previous[key] for key in ("account", "tool", "model", "report", "fallback", "stdout", "log")}
    return Receipt.model_validate(
        {
            **metadata,
            "id": row["id"],
            "state": row["state"],
            "runner_pid": row["runner_pid"],
            "guest_check_pending": launch.get("guest_check_pending", False),
            "skip": True,
            "warning": launch.get("attachment_warning"),
        }
    )


def _spawn(home: Path, request: Request, *, stdout: Path | None, log: Path) -> int | None:
    created: list[tuple[Path, os.stat_result]] = []
    opening: Path | None = None
    try:
        for opening in (stdout, log):
            if opening is None:
                continue
            with opening.open("xb") as stream:
                created.append((opening, os.fstat(stream.fileno())))
        opening = None
        runner = spawn_detached(
            [sys.executable, "-I", "-m", "legion.cli", "--home", str(home), "_dispatch-run", request.id],
            cwd=request.worktree,
            stdin=None,
            stdout=stdout,
            stderr=log,
            environment=member_environment(request.brief),
        )
    except (DetachError, OSError) as error:
        if opening is not None:
            reason = f"output exists: {opening}" if isinstance(error, FileExistsError) else f"runner did not start: could not open output {opening}: {error}"
        else:
            detail = str(error)
            reason = detail if detail.startswith("this host does not let a run outlive it:") else f"runner did not start: {detail}"
        for path, original in created:
            with suppress(OSError):
                current = path.stat(follow_symlinks=False)
                if stat.S_ISREG(current.st_mode) and current.st_size == 0 and os.path.samestat(original, current):
                    path.unlink()
        with suppress(DispatchError, OSError, ValueError):
            _journal.fail_unclaimed(home, request.id, reason)
        raise _RefusalError(reason) from None
    if runner is None:
        return None
    with suppress(DispatchError, OSError, ValueError):
        _journal.record_spawn_identity(home, request.id, runner.pid, runner.create_time())
    return runner.pid


def guest_account(home: Path, agent: Agent, repo: Path, worktree: Path) -> Path:
    _, common, _ = _git_dirs(repo)
    _, worktree_common, git_dir = _git_dirs(worktree)
    return _security.guest_folder(home, agent, _settings_io.load(home), (repo, worktree, common, worktree_common, git_dir))


def _check_resume(home: Path, request: Request, session: str | None, worker: ResolvedWorker, bound_account: list[str | None], remote: _RemoteRun | None = None) -> None:
    if not request.resume:
        return
    prior = _journal.get(home, request.resume)
    previous = json.loads(prior["launch"]) if prior else {}
    if prior is not None:
        _require_recorded_worker(previous, request.resume)
    if (
        prior is None
        or not session
        or not valid_session_id(session)
        or prior["session_id"] != session
        or prior["worktree_key"] != os.path.normcase(str(request.worktree))
        or not matches_launch_account(previous, worker, bound_account)
        or json.loads(prior["request"])["account"] != request.account
    ):
        raise _RefusalError(f"cannot resume {request.resume}; use a dispatch with a session on the same account, worker and worktree")
    if remote is not None:
        root = previous.get("root")
        token = previous.get("run_token")
        flavor = type(remote.layout.repo)
        if not isinstance(root, str) or not isinstance(token, str) or run_layout(flavor(root), token).repo != remote.layout.repo:
            raise _RefusalError(f"cannot resume {request.resume}; the worker checkout path changed. Start a fresh dispatch with a new id.")


def _reserve_and_spawn(
    home: Path,
    request: Request,
    agent: Agent,
    worker: ResolvedWorker,
    plan: _Plan,
    session: str | None,
    launch_id: str,
    caller: str,
    container: _contained.Container | None,
    layout: RunLayout,
    remote: _RemoteRun | None,
    bound_account: list[str | None],
    snapshot: _attachments.Snapshot,
) -> Receipt:
    key = os.path.normcase(str(request.worktree))
    commit = _check_worktree(home, request, key, contained=container is not None)
    destination = worker.kind
    folder = None
    if container is not None:
        folder = guest_account(home, agent, request.repo, request.worktree)
    elif remote is None:
        folder = _account_folder(home, agent)
        if busy := _journal.account_dispatch(home, agent.id, folder, contained_only=True):
            raise _RefusalError(f"account '{agent.id}' is already in use by dispatch {busy}")
    if destination == "local":
        directory = Path(layout.directory)
        if not _home.owner_path_safe(directory, home):
            raise _RefusalError(_home.link_refusal(directory))
        if directory.exists():
            raise _RefusalError(f"{directory} is left from an earlier run; remove it before dispatching again")
    _check_resume(home, request, session, worker, bound_account, remote)
    report, stdout, log, fallback, streams = _outputs(home, request, plan, layout, destination)
    captured = _target_git.capture(request.worktree, review_commit=commit)
    commit = captured.commit
    launch = {
        "args": plan.args,
        "fingerprint": bound_account,
        "commit": commit,
        "resume": request.resume,
        "worker": worker.selector,
        "guest_check_pending": True,
        "ref": captured.ref,
        "stdin": plan.stdin == "brief",
        "remote": "pending",
        "run_token": layout.directory.name,
    }
    if container is not None:
        assert folder is not None
        directories = placement_directories(request.repo, folder)
        if request.resume:
            prior = _journal.get(home, request.resume)
            previous = json.loads(prior["launch"]) if prior is not None else {}
            if previous.get("engine") != container.engine or previous.get("endpoint") != container.endpoint or previous.get("placement_directories") != directories:
                raise _RefusalError(f"cannot resume {request.resume}; the Contained placement changed")
        launch.update(
            image=container.image,
            container_owner=uuid4().hex,
            placement_directories=directories,
            docker=str(container.docker),
            devcontainer=str(container.devcontainer),
            endpoint=container.endpoint,
            engine=container.engine,
            runtime_secrets=list(container.runtime_secrets),
        )
    if remote is not None:
        launch.update(identity=remote.identity, root=remote.root, os=remote.system)
    if request.commit != commit:
        launch["requested_commit"] = request.commit
    launch.update(snapshot.metadata)
    # Bind the final decision and reservation against concurrent settings writes.
    with _settings_io.writer(home):
        if account_and_worker(home, request.account) != (agent, worker) or fingerprint(home, agent, worker) != bound_account:
            raise _RefusalError("the account changed during admission; dispatch again")
        if container is not None and (folder is None or not _home.same_path(guest_account(home, agent, request.repo, request.worktree), folder)):
            raise _RefusalError("the account folder changed during admission; dispatch again")
        _journal.reserve(
            home,
            request.id,
            repo=str(request.repo),
            worktree=str(request.worktree),
            worktree_key=key,
            brief=str(request.brief),
            task=request.task,
            intent=request.intent,
            report=str(report),
            stdout=str(stdout),
            log=str(log),
            fallback=str(fallback),
            streams=streams,
            temp=str(request.worktree / ".legion" / "temp"),
            account=request.account,
            tool=agent.tool,
            model=request.model,
            mode=request.mode,
            caller=caller,
            launch_id=launch_id,
            expected_minutes=request.expected_minutes,
            launch=launch,
        )
        snapshot.reserved = True
    pid = _spawn(home, request, stdout=None if str(stdout) in streams else stdout, log=log)
    return Receipt(
        id=request.id,
        state="starting",
        runner_pid=pid,
        account=agent.id,
        tool=agent.tool,
        model=request.model,
        report=str(report),
        fallback=str(fallback),
        stdout=str(stdout),
        log=str(log),
        guest_check_pending=True,
        skip=False,
        warning=snapshot.metadata.get("attachment_warning"),
    )


def _require_lease(repo: Path, codex_thread: str | None, action: str) -> None:
    lease = _lease.state(repo, codex_thread=codex_thread or "")
    if lease.lease is not None and lease.lease.tool == "codex" and not codex_thread:
        raise _RefusalError("the Codex thread of this call is unknown; retry from a Codex MCP client that sends threadId")
    if lease.state != "yours":
        raise _RefusalError(f"{action} requires the overseer lease for the repository")


def _require_active_dispatch(home: Path, repo: Path, codex_thread: str | None) -> None:
    _require_lease(repo, codex_thread, "dispatch")
    if _stop_event.stop_raised(home):
        raise _RefusalError("an update is running; try again after it")


def _require_repository(repo: Path) -> None:
    if not (repo / ".git").exists():
        raise _RefusalError(f"{repo} is not a Git repository")


def close_dispatch(home: Path, id: str, *, codex_thread: str | None) -> str:
    row = _journal.get(home, id)
    if row is None:
        raise DispatchError(f"unknown dispatch {id}")
    repo = _home.resolve_directory(Path(json.loads(row["request"])["repo"]))
    with _lease.guard(repo):
        _require_lease(repo, codex_thread, "dispatch_close")
        return _journal.close_dispatch(home, id)


def _preflight_contained(home: Path, request: Request, agent: Agent, selector: str, previous: Mapping[str, object] | None) -> _contained.Container:
    guest_account(home, agent, request.repo, request.worktree)
    name = container_name(selector)

    def open_engine(record: container_environments.LockRecord | None) -> BaseEngine:
        if record is not None:
            assert name is not None
            container_environments.runtime_grant_payload(name, record.runtime_secrets, member_environment(request.brief))
        if previous is None:
            return BaseEngine()
        endpoint = previous.get("endpoint")
        if not isinstance(endpoint, str) or not _contained.local_endpoint(endpoint):
            raise _RefusalError(f"cannot resume {request.resume}; the Contained placement changed")
        engine = BaseEngine(endpoint=endpoint)
        if engine.id != previous.get("engine"):
            raise _RefusalError(f"cannot resume {request.resume}; the Contained placement changed")
        return engine

    return _contained.preflight(home=home, tool=agent.tool, name=name, repo=request.repo, worktree=request.worktree, open_engine=open_engine)


def _worker_changed(worker: str) -> _RefusalError:
    return _RefusalError(DIFFERENT_MACHINE.format(w=worker) + " Dispatch again when it is fixed.")


def _remote_reply(worker: str, system: WorkerSystem, verb: str, *operands: str, deadline: float) -> dict[str, object]:
    try:
        reply = workers.run(worker, system, verb, str(_exchange_archive.EXCHANGE_PROTOCOL), *operands, timeout=REMOTE_ADMISSION_SECONDS, deadline=deadline)
    except workers.WorkerError as error:
        raise _RefusalError(f"{error} Dispatch again when it is fixed.") from None
    hint = "Dispatch again when it is fixed."
    if reply.failure:
        raise _RefusalError(f"{FAILURES[reply.failure].format(w=worker)} {hint}")
    if reply.code:
        line = reply.out.rstrip(b"\r\n")
        if line == b"worker identity does not match":
            raise _worker_changed(worker)
        detail = f"could not complete the {verb} request."
        if line == b"Legion does not run as an administrator on a worker; use a dedicated login.":
            detail = line.decode("ascii")
        elif line == b"this worker operating system is not supported":
            detail = "the worker operating system is not supported."
        elif re.fullmatch(rb"exchange protocol [0-9]{1,9} expected, worker speaks [0-9]{1,9}; update Legion on the side that is older\.", line):
            detail = line.decode("ascii")
        raise _RefusalError(f"worker {worker}: {detail} {hint}")
    try:
        data = read_hello(reply.out) if verb == "hello" else json.loads(reply.out)
    except ValueError:
        data = None
    if not isinstance(data, dict):
        raise _RefusalError(f"worker {worker}: invalid {verb} reply. {hint}")
    return data


def _preflight_remote(agent: Agent, worker: str, identity: str, system: WorkerSystem | None, token: str) -> _RemoteRun:
    try:
        system = require_system(worker, system)
    except workers.WorkerError as error:
        raise _RefusalError(str(error)) from None
    deadline = time.monotonic() + REMOTE_ADMISSION_SECONDS
    hello = _remote_reply(worker, system, "hello", deadline=deadline)
    if hello.get("identity") != identity:
        raise _worker_changed(worker)
    os_name, root = hello.get("os"), hello.get("root")
    if os_name not in ("windows", "linux", "macos"):
        raise _RefusalError(f"worker {worker}: the worker operating system is not supported. Dispatch again when it is fixed.")
    if os_name != system:
        raise _worker_changed(worker)
    if hello.get("protocol") != _exchange_archive.EXCHANGE_PROTOCOL or not isinstance(root, str) or not root.isprintable():
        raise _RefusalError(f"worker {worker}: invalid hello reply. Dispatch again when it is fixed.")
    path = PureWindowsPath(root) if os_name == "windows" else PurePosixPath(root)
    if not path.is_absolute() or ".." in path.parts:
        raise _RefusalError(f"worker {worker}: invalid hello reply. Dispatch again when it is fixed.")
    account = _remote_reply(worker, system, "account", identity, agent.id, deadline=deadline)
    if account.get("state") != "ok" or account.get("tool") != agent.tool:
        raise _RefusalError(f"account {agent.id} on {worker} is not ready; run legion account add {agent.tool} {agent.id} --remote {worker}.")
    return _RemoteRun(run_layout(path, token), identity, root, system)


def start(home: Path, request: Request, *, codex_thread: str | None, copy_progress: Callable[[str], None] | None = None) -> Receipt:
    request, receipt = _admit(home, request, codex_thread=codex_thread, copy_progress=copy_progress)
    found = attention(home, request.repo)
    payload: _AttentionPayload = {"wait": found.wait, "collect": found.collect}
    if found.error is not None:
        payload["error"] = found.error
    receipt.attention = payload
    return receipt


def _admit(home: Path, request: Request, *, codex_thread: str | None, copy_progress: Callable[[str], None] | None) -> tuple[Request, Receipt]:
    launch_id = os.environ.get(LAUNCH_ID, "")
    try:
        if is_member(os.environ):
            raise _RefusalError("a member cannot dispatch another member")
        request = _normalize(request)
        preflight_error: Exception | None = None
        plan, agent, session = None, None, None
        bound_account = worker = None
        container = None
        # A repeat checks the project and recorded account binding without contacting a worker.
        _security.project_settings(request.repo)
        if row := _journal.get(home, request.id):
            return request, _repeat(home, request, row)
        token = _exchange.run_token(os.path.normcase(str(request.worktree)))
        layout: RunLayout | None = None
        remote = None
        # Copy before taking either admission lock. Abandoned copies are cleaned up after both locks are released.
        with ExitStack() as staged:
            try:
                previous = None
                if request.resume and (prior := _journal.get(home, request.resume)):
                    previous = json.loads(prior["launch"])
                    _require_recorded_worker(previous, request.resume)
                    session = prior["session_id"]
                selected = account_and_worker(home, request.account)
                if selected is None:
                    raise _RefusalError(f"unknown account '{request.account}'")
                agent, worker = selected
                bound_account = fingerprint(home, agent, worker)
                destination = worker.kind
                _check_resume(home, request, session, worker, bound_account)
                if destination == "container":
                    layout = guest_layout(token)
                else:
                    _require_repository(request.repo)
                    _require_active_dispatch(home, request.repo, codex_thread)
                    _check_worktree_identity(request)
                    if destination == "ssh":
                        assert worker.alias is not None
                        assert worker.identity is not None
                        remote = _preflight_remote(agent, worker.alias, worker.identity, worker.system, token)
                        _check_resume(home, request, session, worker, bound_account, remote)
                        layout = remote.layout
                    else:
                        target(agent, get_tool(agent.tool), home, worker=worker)
                        layout = run_layout(_exchange.local_run_base(home), token)
                plan = _plan(agent, request, session, layout)
                if destination == "container":
                    _require_active_dispatch(home, request.repo, codex_thread)
                    selector = previous["worker"] if previous is not None else worker.selector
                    container = _preflight_contained(home, request, agent, selector, previous)
                snapshot = staged.enter_context(_attachments.stage(home, request.repo, request.worktree, request.attachments, progress=copy_progress))
            except (
                DispatchError,
                _attachments.AttachmentError,
                SecurityError,
                _lease.LeaseError,
                _settings_io.SettingsError,
                AccountError,
                LauncherError,
                RunRefusalError,
                OSError,
                ValueError,
            ) as error:
                preflight_error = error
                snapshot = None
            with dispatch_lock(home):
                _security.project_settings(request.repo)
                if row := _journal.get(home, request.id):
                    return request, _repeat(home, request, row)
                if preflight_error is not None:
                    raise preflight_error
                assert plan is not None
                assert agent is not None
                assert worker is not None
                assert bound_account is not None
                assert snapshot is not None
                assert layout is not None
                _require_repository(request.repo)
                with _lease.guard(request.repo):
                    _require_active_dispatch(home, request.repo, codex_thread)
                    if worker.kind == "local":
                        target(agent, get_tool(agent.tool), home, worker=worker)
                    launch = read_guardian_launch(home, launch_id)
                    return request, _reserve_and_spawn(
                        home,
                        request,
                        agent,
                        worker,
                        plan,
                        session,
                        launch_id,
                        launch.guardian if launch else "",
                        container,
                        layout,
                        remote,
                        bound_account,
                        snapshot,
                    )
    except (
        _RefusalError,
        _attachments.AttachmentError,
        SecurityError,
        _lease.LeaseError,
        _settings_io.SettingsError,
        AccountError,
        LauncherError,
        RunRefusalError,
        OSError,
        ValueError,
    ) as error:
        raise DispatchError(" ".join(str(error).split())) from None
