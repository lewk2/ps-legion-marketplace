# Plan a member run, then admit and start it under the dispatch lock and repository guard.

import hashlib
import json
import os
import shutil
import stat
import subprocess
import sys
import time
from collections.abc import Callable, Iterator, Mapping
from contextlib import ExitStack, contextmanager, suppress
from dataclasses import dataclass
from functools import partial
from pathlib import (
    Path,
    PurePosixPath,
    PureWindowsPath,
)
from typing import (
    Annotated,
    Literal,
    NotRequired,
    Self,
    TypedDict,
)
from uuid import uuid4

from filelock import FileLock, Timeout
from pydantic import BaseModel, Field, model_validator

from legion.core import (
    _exchange_archive,
    _home,
    _settings_io,
    _stop_event,
)
from legion.core._detach import DetachError, spawn_detached
from legion.core._launch_record import LAUNCH_ID, GuardianLaunch
from legion.core._plugin import PackagedToolsError, tool_file
from legion.core._run import hidden_creation_flags, is_member, launch_environment
from legion.core._session_id import valid_session_id
from legion.core._settings_models import (
    NAME_PATTERN,
    Agent,
    Placement,
    ResolvedWorker,
    WorkerSystem,
    container_name,
    resolve_worker,
)
from legion.core._strategy_models import TaskKey
from legion.core._validate import placement_refusal
from legion.services import workers
from legion.services.accounts._accounts import AccountError, get_tool
from legion.services.accounts._launchers import LauncherError, target
from legion.services.dispatch import (
    _attachments,
    _brief_paths,
    _contained,
    _exchange,
    _journal,
    _security,
    _target_git,
    container_environments,
)
from legion.services.dispatch._attention import attention
from legion.services.dispatch._contained_engine import guest_layout, placement_directories
from legion.services.dispatch._container_base import BaseEngine
from legion.services.dispatch._journal import DispatchError
from legion.services.dispatch._remote_run import probe_worker_account
from legion.services.dispatch._security import SecurityError
from legion.services.dispatch._tool_version import require_local_member_version, require_member_version
from legion.services.limits._summary import limit_summary
from legion.services.repository import _guard, _repository
from legion.services.runs._entry import RunLayout, RunRefusalError, run_layout
from legion.services.strategy import _activity
from legion.services.workers._setup import DIFFERENT_MACHINE, read_hello, refusal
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
    worktree: Path | None = None
    intent: Intent
    model: str | None = None
    commit: str | None = None
    resume: DispatchId | None = None
    expected_minutes: ExpectedMinutes | None = None
    task: TaskTitle | None = None
    task_key: TaskKey | None = None
    attachments: list[Path] = Field(default=[], description="Absolute host paths of files to supply in the member's inbox.")

    @model_validator(mode="after")
    def check_worktree_requirement(self) -> Self:
        if self.worktree is None:
            if self.mode == "build":
                raise ValueError("build dispatches require worktree")
            if self.resume is not None:
                raise ValueError("resuming a review requires worktree")
            if not self.commit:
                raise ValueError("review dispatches require commit")
        return self

    @property
    def _checkout(self) -> Path:
        # Automatic reviews prepare the plan against the repository before creating the checkout.
        return self.worktree or self.repo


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
    session: str | None = None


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
    environment.pop("LEGION_PRIVATE_CHECKOUT", None)
    environment.pop("LEGION_INBOX", None)
    environment.update(LEGION_ROLE="member", LEGION_TASK=str(brief))
    if inbox is not None:
        environment["LEGION_INBOX"] = str(inbox)
    return environment


def _normalize(request: Request) -> Request:
    lexical_root = _home.full_path(request._checkout)
    root = _home.resolve_directory(lexical_root)
    paths = {"repo": _home.resolve_directory(request.repo), "worktree": root if request.worktree is not None else None}
    for name, path in (("brief", request.brief), ("report", request.report)):
        absolute = _home.full_path(path)
        # Resolve the root alias while keeping every component beneath it for the link check.
        paths[name] = root / absolute.relative_to(lexical_root) if _home.is_under(absolute, lexical_root) else absolute
    return request.model_copy(update=paths)


def _plan(agent: Agent, request: Request, session: str | None, layout: RunLayout) -> _Plan:
    try:
        script = tool_file(agent.tool, "plan.py")
    except PackagedToolsError as error:
        raise _RefusalError(str(error)) from None
    environment = {}
    if sys.platform == "win32" and "SYSTEMROOT" in os.environ:
        environment["SYSTEMROOT"] = os.environ["SYSTEMROOT"]
    payload = request.model_dump(mode="json", include={"brief", "report", "worktree", "model"})
    payload.update(brief=str(layout.brief), report=str(layout.report), worktree=str(layout.repo), run=str(layout.directory))
    payload["resume"] = session
    failure = f"{agent.tool} plan failed"
    try:
        result = subprocess.run(
            [sys.executable, "-I", "-X", "utf8", str(script)],
            input=json.dumps(payload).encode("ascii"),
            capture_output=True,
            cwd=request._checkout,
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
        plan = _Plan.model_validate_json(result.stdout)
        resume = get_tool(agent.tool).member_resume
        if session is not None:
            argument = resume.argument_prefix + session if resume is not None else session
            if plan.session != session or argument not in plan.args:
                raise ValueError
        if resume is not None:
            if plan.session is None or not valid_session_id(plan.session):
                raise ValueError
        elif session is not None:
            plan.session = None  # The plan confirmed the resume. The result still comes from the tool.
        elif "session" in plan.model_fields_set:
            raise ValueError
    except ValueError:
        raise _RefusalError(f"{failure}: invalid plan") from None
    return plan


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


def review_unchanged(worktree: Path, commit: str, *, include_ignored: bool = False) -> bool:
    if _git(worktree, "symbolic-ref", "-q", "HEAD").returncode != 1:
        return False
    head = _git(worktree, "rev-parse", "HEAD")
    status = _git(worktree, "status", "--porcelain", "--untracked-files=all", *(("--ignored",) if include_ignored else ()))
    return head.returncode == 0 and head.stdout.strip() == commit and status.returncode == 0 and not status.stdout


def _check_worktree_identity(request: Request) -> None:
    worktree = request._checkout
    top, common, git_dir = _git_dirs(worktree)
    if not _home.same_path(top, worktree):
        raise _RefusalError(f"{worktree} is not the Git worktree root")
    _, repo_common, _ = _git_dirs(request.repo)
    if not _home.same_path(common, repo_common):
        raise _RefusalError(f"{worktree} is not a worktree of {request.repo}")
    if request.mode == "build" and _home.same_path(git_dir, common):
        raise _RefusalError("builds run in a linked worktree; create one with git worktree add")


def _check_worktree(home: Path, request: Request, key: str, *, contained: bool, pinned_commit: str | None) -> str | None:
    _check_worktree_identity(request)
    _journal.reconcile(home, recover_contained=contained)
    if request.task_key is not None:
        holding = _journal.task_dispatch(home, request.repo, request.task_key, skip=request.resume)
        if holding is not None:
            raise _RefusalError(f"active dispatch for this task: {holding}")
    if conflict := _journal.worktree_conflict(home, key):
        id, _ = conflict
        raise _RefusalError(f"{request.worktree} has unsettled dispatch {id}")
    if request.mode == "build":
        if request.commit is not None:
            raise _RefusalError("build dispatches do not accept commit")
        return None
    if not request.commit:
        raise _RefusalError("review dispatches require commit")
    commit = pinned_commit or _resolve_review_commit(request._checkout, request.commit)
    if not review_unchanged(request._checkout, commit):
        raise _RefusalError("reviews need a clean, detached worktree at the requested commit")
    return commit


def _resolve_review_commit(root: Path, revision: str) -> str:
    resolved = _git(root, "rev-parse", "--verify", "--end-of-options", f"{revision}^{{commit}}")
    if resolved.returncode:
        raise _RefusalError(f"review commit {revision!r} not found")
    return resolved.stdout.strip()


def _remove_review_checkout(repo: Path, worktree: Path, commit: str, git_dir: str) -> str:
    with suppress(DispatchError, OSError, ValueError):
        temp = repo / ".legion" / "temp"
        if _home.same_path(worktree.parent, temp) and _home.owner_path_safe(worktree / ".git", repo):
            if not worktree.exists():
                return ""
            top, common, actual = _git_dirs(worktree)
            _, repo_common, _ = _git_dirs(repo)
            if (
                _home.same_path(top, worktree)
                and _home.same_path(common, repo_common)
                and _home.same_path(actual.parent, common / "worktrees")
                and _home.same_path(actual, Path(git_dir))
                and review_unchanged(worktree, commit, include_ignored=True)
                and _git(repo, "worktree", "remove", "--", str(worktree)).returncode == 0
            ):
                return ""
    return f"Review checkout kept for inspection: {worktree}"


@contextmanager
def _prepare_review(request: Request, worktree: Path | None) -> Iterator[tuple[Request, str | None, str | None]]:
    if worktree is None:
        yield request, None, None
        return
    repo = request.repo
    if not _home.owner_path_safe(worktree, repo):
        raise _RefusalError(_home.link_refusal(worktree))
    if worktree.exists():
        raise _RefusalError(f"review checkout path already exists: {worktree}")
    assert request.commit
    commit = _resolve_review_commit(repo, request.commit)
    worktree.parent.mkdir(parents=True, exist_ok=True)
    _target_git.check_review_index(repo, commit, worktree.parent)
    git_dir = None
    try:
        if _git(repo, "worktree", "add", "--detach", "--no-checkout", "--", str(worktree), commit).returncode:
            raise _RefusalError("Git could not create the detached review checkout")
        _, _, directory = _git_dirs(worktree)
        git_dir = str(directory)
        _target_git.populate_review_checkout(worktree, commit)
        yield request.model_copy(update={"worktree": worktree}), commit, git_dir
    except Exception as error:
        warning = f"Inspect the review checkout path: {worktree}" if git_dir is None else _remove_review_checkout(repo, worktree, commit, git_dir)
        if warning:
            raise _RefusalError(f"{error}. {warning}") from None
        raise


def _outputs(home: Path, request: Request, plan: _Plan, layout: RunLayout, destination: Placement, root: Path) -> tuple[Path, Path, Path, Path, dict[str, str]]:
    temp = root / ".legion" / "temp"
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
        if not _home.owner_path_safe(path, root):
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
    if "review_git_dir" in launch:
        previous["worktree"] = None
    inputs = request.model_dump(exclude={"id", "attachments"})
    if previous["resume"] is not None and request.task_key is None:
        inputs["task_key"] = previous.get("task_key")
    for key, value in inputs.items():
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


def _spawn(home: Path, request: Request, *, stdout: Path | None, log: Path, cwd: Path) -> int | None:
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
            cwd=cwd,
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


def _resume_record(home: Path, request: Request, worker: ResolvedWorker, bound_account: list[str | None]) -> tuple[Request, str | None, dict | None]:
    if request.resume is None:
        return request, None, None
    prior = _journal.get(home, request.resume)
    if prior is not None:
        previous = json.loads(prior["launch"])
        _require_recorded_worker(previous, request.resume)
        session = prior["session_id"]
        original = json.loads(prior["request"])
        if (
            previous.get("remote_outcome") == "collected"
            and session
            and valid_session_id(session)
            and "review_git_dir" not in previous
            and _home.same_path(Path(original["repo"]), request.repo)
            and _home.same_path(Path(original["worktree"]), request._checkout)
            and matches_launch_account(previous, worker, bound_account)
            and original["account"] == request.account
        ):
            prior_key = original.get("task_key")
            if request.task_key is None:
                request = request.model_copy(update={"task_key": prior_key})
            elif prior_key is None:
                raise _RefusalError(f"resume cannot add task key {request.task_key}; start a fresh dispatch")
            elif request.task_key != prior_key:
                raise _RefusalError(f"resume keeps task key {prior_key}")
            return request, session, previous
    raise _RefusalError(f"cannot resume {request.resume}; use a settled dispatch with a session on the same account, worker and worktree")


def _check_brief(request: Request, target: _target_git.Target, *, root: Path) -> None:
    brief = request.brief.read_text(encoding="utf-8", errors="surrogateescape")
    if name := _brief_paths.unseen_path(brief, root, request.repo, partial(_target_git.commit_paths, target)):
        raise DispatchError(f"The member cannot see {name}. Add it to attachments and refer to it by inbox basename.")


def _reserve_and_spawn(
    home: Path,
    request: Request,
    agent: Agent,
    worker: ResolvedWorker,
    plan: _Plan,
    previous: Mapping[str, object] | None,
    guardian: GuardianLaunch,
    container: _contained.Container | None,
    layout: RunLayout,
    remote: _RemoteRun | None,
    bound_account: list[str | None],
    snapshot: _attachments.Snapshot,
    pinned_commit: str | None,
    review_git_dir: str | None,
) -> Receipt:
    worktree = request._checkout
    root = request.repo if review_git_dir is not None else worktree
    key = os.path.normcase(str(worktree))
    commit = _check_worktree(home, request, key, contained=container is not None, pinned_commit=pinned_commit)
    destination = worker.kind
    folder = None
    if container is not None:
        folder = guest_account(home, agent, request.repo, worktree)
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
    report, stdout, log, fallback, streams = _outputs(home, request, plan, layout, destination, root)
    captured = _target_git.capture(worktree, review_commit=commit, check_inputs=partial(_check_brief, request, root=root))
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
        **plan.model_dump(include={"session"}, exclude_none=True),
    }
    if container is not None:
        assert folder is not None
        directories = placement_directories(request.repo, folder)
        if previous is not None and (previous.get("engine") != container.engine or previous.get("endpoint") != container.endpoint or previous.get("placement_directories") != directories):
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
    if review_git_dir is not None:
        launch["review_git_dir"] = review_git_dir
    launch.update(snapshot.metadata)
    # Bind the final decision and reservation against concurrent settings writes.
    with _settings_io.writer(home):
        if account_and_worker(home, request.account) != (agent, worker) or fingerprint(home, agent, worker) != bound_account:
            raise _RefusalError("the account changed during admission; dispatch again")
        if container is not None and (folder is None or not _home.same_path(guest_account(home, agent, request.repo, worktree), folder)):
            raise _RefusalError("the account folder changed during admission; dispatch again")
        _journal.reserve(
            home,
            request.id,
            repo=str(request.repo),
            worktree=str(worktree),
            worktree_key=key,
            brief=str(request.brief),
            task=request.task,
            task_key=request.task_key,
            intent=request.intent,
            report=str(report),
            stdout=str(stdout),
            log=str(log),
            fallback=str(fallback),
            streams=streams,
            temp=str(root / ".legion" / "temp"),
            account=request.account,
            tool=agent.tool,
            model=request.model,
            mode=request.mode,
            caller=guardian.guardian,
            launch_id=guardian.launch_id,
            expected_minutes=request.expected_minutes,
            launch=launch,
        )
        snapshot.reserved = True
    pid = _spawn(home, request, stdout=None if str(stdout) in streams else stdout, log=log, cwd=root)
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


def _require_no_update(home: Path) -> None:
    if _stop_event.stop_raised(home):
        raise _RefusalError("an update is running; try again after it")


def _require_repository(repo: Path) -> None:
    if not (repo / ".git").exists():
        raise _RefusalError(f"{repo} is not a Git repository")


def _require_orchestrated(repo: Path) -> None:
    if _repository.repository_mode(repo) == "none":  # Dismiss can remove the scaffold while a caller waits for the guard.
        raise _RefusalError("this repository is not orchestrated")


def close_dispatch(
    home: Path,
    id: str,
    *,
    progress: Callable[[str], None] | None = None,
    warn: Callable[[str], None] | None = None,
) -> str:
    if is_member(os.environ):
        raise _RefusalError("a member cannot close a dispatch")
    row = _journal.get(home, id)
    if row is None:
        raise DispatchError(f"unknown dispatch {id}")
    request = json.loads(row["request"])
    launch = json.loads(row["launch"])
    repo = _home.resolve_directory(Path(request["repo"]))
    with _guard.guard(repo) as guard:
        caller = _repository.require_guardian(repo, home)
        result = _journal.close_dispatch(home, id)
        if result.startswith("closed:"):
            if git_dir := launch.get("review_git_dir"):
                # Settle ownership once. A repeated close must not remove a later checkout at this path.
                warning = _remove_review_checkout(repo, Path(request["worktree"]), launch["commit"], git_dir)
                if warning:
                    result += f"\n{warning}"
            warning = _activity.note(repo, home, guard, f"dispatch: closed {id}", caller.guardian)
            if warning and warn is not None:
                warn(warning)

    account = request["account"]
    # Closing is final even if the account was removed or its quota is unavailable.
    with suppress(OSError, ValueError, RuntimeError, _settings_io.SettingsError):
        home = _home.resolve_directory(home)
        settings = _settings_io.load_unchecked(home)
        agent = next((agent for agent in settings.agents if agent.id == account and agent.tool == request["tool"]), None)
        if agent is not None:
            worker = resolve_worker(settings, agent.worker)
            if "fingerprint" not in launch or matches_launch_account(launch, worker, fingerprint(home, agent, worker)):
                probe = partial(probe_worker_account, worker, agent) if worker.kind == "ssh" else None
                return f"{result}\n{limit_summary(home, agent, worker, guest_probe=probe, progress=progress)}"
    return f"{result}\n{account}: unknown (account unavailable)"


def _preflight_contained(home: Path, request: Request, agent: Agent, selector: str, previous: Mapping[str, object] | None) -> _contained.Container:
    guest_account(home, agent, request.repo, request._checkout)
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

    return _contained.preflight(home=home, tool=agent.tool, name=name, repo=request.repo, worktree=request._checkout, open_engine=open_engine)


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
        raise _RefusalError(f"{refusal(worker, reply.out)} {hint}")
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
    tool = get_tool(agent.tool)
    if reason := placement_refusal(tool, "ssh", system):
        raise _RefusalError(reason)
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
    if tool.minimum_member_version is not None:
        version = _remote_reply(worker, system, "versions", identity, deadline=deadline).get(tool.id)
        require_member_version(tool, version if isinstance(version, str) else None, f"worker {worker}")
    account = _remote_reply(worker, system, "account", identity, agent.id, deadline=deadline)
    if account.get("state") != "ok" or account.get("tool") != agent.tool:
        raise _RefusalError(f"account {agent.id} on {worker} is not ready; run legion account add {agent.tool} {agent.id} --remote {worker}.")
    return _RemoteRun(run_layout(path, token), identity, root, system)


def start(home: Path, request: Request, *, copy_progress: Callable[[str], None] | None = None) -> Receipt:
    request, receipt = _admit(home, request, copy_progress=copy_progress)
    found = attention(home, request.repo)
    payload: _AttentionPayload = {"wait": found.wait, "collect": found.collect}
    if found.error is not None:
        payload["error"] = found.error
    receipt.attention = payload
    return receipt


def _admit(home: Path, request: Request, *, copy_progress: Callable[[str], None] | None) -> tuple[Request, Receipt]:
    try:
        if is_member(os.environ):
            raise _RefusalError("a member cannot dispatch another member")
        request = _normalize(request)
        _repository.require_guardian(request.repo, home)
        preflight_error: Exception | None = None
        plan = agent = previous = None
        bound_account = worker = None
        container = None
        # A repeat checks the project and recorded account binding without contacting a worker.
        _security.project_settings(request.repo)
        if row := _journal.get(home, request.id):
            return request, _repeat(home, request, row)
        review_tree = request.repo / ".legion" / "temp" / f"review-{uuid4().hex}" if request.worktree is None else None
        token = _exchange.run_token(os.path.normcase(str(review_tree or request._checkout)))
        layout: RunLayout | None = None
        remote = None
        # Copy before taking either admission lock. Abandoned copies are cleaned up after both locks are released.
        with ExitStack() as staged:
            try:
                selected = account_and_worker(home, request.account)
                if selected is None:
                    raise _RefusalError(f"unknown account '{request.account}'")
                agent, worker = selected
                tool = get_tool(agent.tool)
                if "member" not in tool.roles:
                    raise _RefusalError(f"Tool {agent.tool} cannot run as a member. Choose a member account.")
                bound_account = fingerprint(home, agent, worker)
                destination = worker.kind
                request, session, previous = _resume_record(home, request, worker, bound_account)
                if destination == "container":
                    layout = guest_layout(token)
                else:
                    _require_repository(request.repo)
                    _require_no_update(home)
                    _check_worktree_identity(request)
                    if destination == "ssh":
                        assert worker.alias is not None
                        assert worker.identity is not None
                        remote = _preflight_remote(agent, worker.alias, worker.identity, worker.system, token)
                        layout = remote.layout
                        if previous is not None:
                            root, prior_token = previous.get("root"), previous.get("run_token")
                            if not isinstance(root, str) or not isinstance(prior_token, str) or run_layout(type(layout.repo)(root), prior_token).repo != layout.repo:
                                raise _RefusalError(f"cannot resume {request.resume}; the worker checkout path changed. Start a fresh dispatch with a new id.")
                    else:
                        program = target(agent, tool, home, worker=worker)
                        require_local_member_version(tool, program)
                        layout = run_layout(_exchange.local_run_base(home), token)
                plan = _plan(agent, request, session, layout)
                if destination == "container":
                    _require_no_update(home)
                    selector = previous["worker"] if previous is not None else worker.selector
                    container = _preflight_contained(home, request, agent, selector, previous)
                snapshot = staged.enter_context(_attachments.stage(home, request.repo, request._checkout, request.attachments, progress=copy_progress))
            except (
                DispatchError,
                _attachments.AttachmentError,
                SecurityError,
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
                with _guard.guard(request.repo) as guard, ExitStack() as preparing:
                    _require_orchestrated(request.repo)
                    guardian = _repository.require_guardian(request.repo, home)
                    _require_no_update(home)
                    if worker.kind == "local":
                        target(agent, get_tool(agent.tool), home, worker=worker)
                    prepared, commit, git_dir = preparing.enter_context(_prepare_review(request, review_tree))
                    receipt = _reserve_and_spawn(
                        home,
                        prepared,
                        agent,
                        worker,
                        plan,
                        previous,
                        guardian,
                        container,
                        layout,
                        remote,
                        bound_account,
                        snapshot,
                        commit,
                        git_dir,
                    )
                    suffix = f" for {request.task_key}" if request.task_key is not None else ""
                    _activity.note(request.repo, home, guard, f"dispatch: started {request.id}{suffix}", guardian.guardian)
                    return request, receipt
    except (
        _RefusalError,
        _attachments.AttachmentError,
        _repository.RepositoryError,
        SecurityError,
        _settings_io.SettingsError,
        AccountError,
        LauncherError,
        RunRefusalError,
        OSError,
        ValueError,
    ) as error:
        raise DispatchError(" ".join(str(error).split())) from None
