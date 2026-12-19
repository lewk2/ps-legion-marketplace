import codecs
import os
import stat
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Literal

from pydantic import BaseModel

from legion.core._home import (
    check_guardian_id,
    find_repo_root,
    handoff_path,
    is_reparse,
    legion_home,
    owner_path_safe,
    resolve_directory,
)
from legion.core._run import is_member
from legion.core._settings_models import placement, resolve_worker
from legion.services.channels import _queue
from legion.services.channels._inbox import has_pending
from legion.services.limits._summary import limit_summary
from legion.services.repository._repository import (
    PROJECT_FILE,
    RepositoryError,
    RepositoryMode,
    code_root,
    repository_mode,
    require_guardian,
)
from legion.services.status import (
    DispatchStatus,
    SettingsState,
    dispatch_status,
    read_settings_state,
)
from legion.services.strategy import StrategySummary, _activity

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
    tags: dict[str, str]
    interrupted: str | None


class TakeoverBrief(BaseModel):
    repository: BriefRepository
    launch: BriefLaunch
    settings: SettingsState
    accounts: BriefCollection[BriefAccount]
    limits: list[str]
    files: dict[str, BriefFile]
    strategy: BriefStrategy
    dispatches: BriefCollection[DispatchStatus]
    handoff_peers: list[str]
    inbox_pending: bool
    channel_pending: bool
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


# Other Guardians' handoffs: regular files named <guardian>.md, read only to learn their work.
def _handoff_peers(repo: Path, own: Path) -> list[str]:
    folder = own.parent
    if not folder.is_dir() or not owner_path_safe(folder, repo):
        return []
    try:
        paths = sorted(folder.iterdir())
    except OSError:
        return []
    peers = []
    for path in paths:
        if path.suffix != ".md" or path == own or is_reparse(path) or not path.is_file():
            continue
        try:
            check_guardian_id(path.stem)
        except ValueError:
            continue
        peers.append(path.relative_to(repo).as_posix())
    return peers


def _collection[T](items: list[T], *, read_failed: bool = False) -> BriefCollection[T]:
    partial = len(items) > MAX_ITEMS or read_failed
    return BriefCollection(items=items[:MAX_ITEMS], partial=partial, full_read=FULL_STATUS if partial else None)


def _strategy(repo: Path) -> BriefStrategy:
    current, tags, interrupted = _activity.strategy_brief(repo)
    partial = max(len(current.tasks), len(current.waiting)) > MAX_ITEMS
    return BriefStrategy(
        goal=current.goal,
        milestone=current.milestone,
        tasks=current.tasks[:MAX_ITEMS],
        waiting=current.waiting[:MAX_ITEMS],
        backlog=current.backlog,
        partial=partial,
        full_read=FULL_STATUS if partial else None,
        tags=tags,
        interrupted=interrupted,
    )


def overseer_repository(folder: Path, action: str) -> Path:
    if is_member(os.environ):
        raise RepositoryError(f"Legion members cannot {action}.")
    try:
        return resolve_directory(code_root(folder))
    except (OSError, RepositoryError):
        return find_repo_root(resolve_directory(folder))


def takeover_brief(folder: Path, home: Path | None, *, progress: Callable[[str], None] | None = None) -> TakeoverBrief:
    repo = overseer_repository(folder, "read a takeover brief")
    home = resolve_directory(legion_home(home))
    receipt = require_guardian(repo, home)
    launch = BriefLaunch(guardian=receipt.guardian, account=receipt.account, tool=receipt.tool, channel=receipt.channel)
    settings_state, settings = read_settings_state(home)
    accounts = [BriefAccount(id=agent.id, tool=agent.tool) for agent in settings.agents] if settings else []
    limits: list[str] = []
    local_accounts = [(agent, resolve_worker(settings, agent.worker)) for agent in settings.agents if placement(agent) == "local"] if settings else []
    if local_accounts:
        with ThreadPoolExecutor(max_workers=len(local_accounts)) as executor:
            limits = list(executor.map(lambda account: limit_summary(home, *account, progress=progress), local_accounts))
    own_handoff = handoff_path(repo, receipt.guardian)
    repo_files = {
        "project": repo / PROJECT_FILE,
        "scripts": repo / ".legion/scripts/index.md",
        "handoff": own_handoff,
    }
    files = {key: _read_file(path, repo) for key, path in repo_files.items()}
    dispatch_warnings: list[str] = []
    dispatches = dispatch_status(repo, home, dispatch_warnings)
    return TakeoverBrief(
        repository=BriefRepository(root=str(repo), mode=repository_mode(repo)),
        launch=launch,
        settings=settings_state,
        accounts=_collection(accounts),
        limits=limits,
        files=files,
        strategy=_strategy(repo),
        dispatches=_collection(dispatches, read_failed=bool(dispatch_warnings)),
        handoff_peers=_handoff_peers(repo, own_handoff),
        inbox_pending=has_pending(receipt.guardian, home),
        channel_pending=_queue.has_pending(home, receipt.guardian, receipt.channel),
        warnings=dispatch_warnings,
    )
