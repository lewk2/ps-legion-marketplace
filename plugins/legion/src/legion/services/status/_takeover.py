import codecs
import os
import stat
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Literal

from pydantic import BaseModel

from legion.core._home import (
    find_repo_root,
    legion_home,
    owner_path_safe,
    resolve_directory,
    same_path,
)
from legion.core._launch_record import GuardianLaunch, read_guardian_launch
from legion.core._run import is_member
from legion.core._settings_models import placement, resolve_worker
from legion.services.channels._inbox import has_pending
from legion.services.limits._summary import limit_summary
from legion.services.repository import _lease
from legion.services.repository._repository import (
    PROJECT_FILE,
    RepositoryError,
    RepositoryMode,
    code_root,
    repository_mode,
)
from legion.services.status import (
    DispatchStatus,
    SettingsState,
    dispatch_status,
    read_settings_state,
)
from legion.services.strategy import StrategySummary, summary

FILE_BYTES = 16 * 1024
MAX_ITEMS = 50
FULL_STATUS = "legion status --json"
WORKFLOW = Path(".legion/configuration/workflow.md")


class BriefRepository(BaseModel):
    root: str
    mode: RepositoryMode


class BriefAccount(BaseModel):
    id: str
    tool: str


class BriefLaunch(BaseModel):
    guardian: str
    account: str
    tool: str
    channel: str


class BriefFile(BaseModel):
    path: str | None
    state: Literal["ok", "missing", "unreadable"] = "ok"
    text: str | None = None
    truncated: bool = False


class BriefCollection[Item](BaseModel):
    items: list[Item]
    partial: bool
    full_read: str | None


class BriefStrategy(StrategySummary):
    partial: bool
    full_read: str | None


class TakeoverBrief(BaseModel):
    repository: BriefRepository
    launch: BriefLaunch
    settings: SettingsState
    accounts: BriefCollection[BriefAccount]
    limits: list[str]
    files: dict[str, BriefFile]
    strategy: BriefStrategy
    dispatches: BriefCollection[DispatchStatus]
    inbox_pending: bool
    warnings: list[str]


def _read_file(path: Path, root: Path) -> BriefFile:
    try:
        if not owner_path_safe(path, root) or not stat.S_ISREG(path.stat().st_mode):
            return BriefFile(path=str(path), state="unreadable")
        with path.open("rb") as stream:
            data = stream.read(FILE_BYTES + 1)
        truncated = len(data) > FILE_BYTES
        # An incomplete code point at the preview boundary belongs to the omitted text.
        decoder = codecs.getincrementaldecoder("utf-8-sig")()
        return BriefFile(path=str(path), text=decoder.decode(data[:FILE_BYTES], final=not truncated), truncated=truncated)
    except FileNotFoundError:
        return BriefFile(path=str(path), state="missing")
    except (OSError, UnicodeError):
        return BriefFile(path=str(path), state="unreadable")


def _collection[T](items: list[T], *, read_failed: bool = False) -> BriefCollection[T]:
    partial = len(items) > MAX_ITEMS or read_failed
    return BriefCollection(items=items[:MAX_ITEMS], partial=partial, full_read=FULL_STATUS if partial else None)


def _strategy(repo: Path) -> BriefStrategy:
    current = summary(repo)
    partial = max(len(current.tasks), len(current.waiting)) > MAX_ITEMS
    return BriefStrategy(
        goal=current.goal,
        milestone=current.milestone,
        tasks=current.tasks[:MAX_ITEMS],
        waiting=current.waiting[:MAX_ITEMS],
        backlog=current.backlog,
        partial=partial,
        full_read=FULL_STATUS if partial else None,
    )


def overseer_repository(folder: Path, action: str) -> Path:
    if is_member(os.environ):
        raise _lease.LeaseError(f"Legion members cannot {action}.")
    try:
        return resolve_directory(code_root(folder))
    except (OSError, RepositoryError):
        return find_repo_root(resolve_directory(folder))


def overseer_authority(repo: Path, home: Path, operation: str, *, codex_thread: str | None = None) -> tuple[_lease.LeaseState, GuardianLaunch]:
    current = _lease.state(repo, codex_thread=codex_thread)
    lease = current.lease
    if current.state != "yours" or lease is None:
        raise _lease.LeaseError(f"{operation} requires the overseer lease ({current.state}). Run `legion lease take` from the appropriate session.")
    receipt = read_guardian_launch(home, lease.launch_id)
    if receipt is None or not same_path(receipt.repo, repo) or (receipt.lease.tool, receipt.lease.account) != (lease.tool, lease.account):
        raise _lease.LeaseError(f"{operation} requires the lease holder's launch receipt for this repository. Open it with Legion.")
    return current, receipt


def takeover_brief(folder: Path, home: Path | None, *, codex_thread: str | None = None, progress: Callable[[str], None] | None = None) -> TakeoverBrief:
    repo = overseer_repository(folder, "read a takeover brief")
    home = resolve_directory(legion_home(home))
    current, receipt = overseer_authority(repo, home, "Takeover brief", codex_thread=codex_thread)
    launch = BriefLaunch(guardian=receipt.guardian, account=receipt.lease.account, tool=receipt.lease.tool, channel=receipt.channel)
    settings_state, settings = read_settings_state(home)
    accounts = [BriefAccount(id=agent.id, tool=agent.tool) for agent in settings.agents] if settings else []
    limits: list[str] = []
    local_accounts = [(agent, resolve_worker(settings, agent.worker)) for agent in settings.agents if placement(agent) == "local"] if settings else []
    if local_accounts:
        with ThreadPoolExecutor(max_workers=len(local_accounts)) as executor:
            limits = list(executor.map(lambda account: limit_summary(home, *account, progress=progress), local_accounts))
    repo_files = {
        "project": PROJECT_FILE,
        "scripts": Path(".legion/scripts/index.md"),
        "handoff": Path(".legion/state/handoff.md"),
    }
    files = {key: _read_file(repo / path, repo) for key, path in repo_files.items()}
    dispatch_warnings: list[str] = []
    dispatches = dispatch_status(repo, home, dispatch_warnings)
    brief = TakeoverBrief(
        repository=BriefRepository(root=str(repo), mode=repository_mode(repo)),
        launch=launch,
        settings=settings_state,
        accounts=_collection(accounts),
        limits=limits,
        files=files,
        strategy=_strategy(repo),
        dispatches=_collection(dispatches, read_failed=bool(dispatch_warnings)),
        inbox_pending=has_pending(repo, home),
        warnings=dispatch_warnings,
    )
    if _lease.state(repo, codex_thread=codex_thread) != current:
        raise _lease.LeaseError("The overseer lease changed while reading the takeover brief. Check the lease before continuing.")
    return brief
