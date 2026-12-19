import hmac
import json
import re
import secrets
from collections.abc import Sequence
from contextlib import suppress
from dataclasses import dataclass
from pathlib import Path

from legion.core import _settings_io
from legion.core._atomic_write import atomic_write_bytes
from legion.core._home import owner_path_safe
from legion.core._settings_models import (
    Agent,
    PersonalisationSettings,
    ResolvedWorker,
    UnknownWorkerError,
    resolve_worker,
)
from legion.services.limits._binding import account_binding, matches_account_binding


@dataclass(frozen=True)
class Subscription:
    pool: list[str]
    plan: str | None


def _storage(home: Path) -> Path:
    return home / ".legion" / "temp" / "limits"


def _pool_path(home: Path, agent: Agent, worker: ResolvedWorker) -> Path:
    return _storage(home) / "pool" / account_binding(home, agent, worker)


def _identity_path(home: Path, agent: Agent, worker: ResolvedWorker) -> Path:
    return _storage(home) / "identity" / account_binding(home, agent, worker)


def forget(home: Path, agent: Agent, worker: ResolvedWorker) -> None:
    with suppress(OSError, ValueError):
        path = _pool_path(home, agent, worker)
        if owner_path_safe(path, home):
            path.unlink(missing_ok=True)


def forget_identity(home: Path, agent: Agent, worker: ResolvedWorker) -> None:
    path = _identity_path(home, agent, worker)
    if not owner_path_safe(path, home):
        raise ValueError("unsafe identity pin path")
    path.unlink(missing_ok=True)


def _fingerprint(home: Path, tool: str, identity: Sequence[str], *, create_key: bool = False) -> bytes:
    key_path = _storage(home) / "pool-key"
    if not owner_path_safe(key_path, home):
        raise PermissionError("unsafe identity key path")
    try:
        key = key_path.read_bytes()
    except FileNotFoundError:
        if not create_key:
            raise
        key = secrets.token_bytes(32)
        atomic_write_bytes(key_path, key, keep_mode=False)
    if len(key) != 32:
        raise ValueError("the quota pool key is malformed (limits/pool-key must contain 32 bytes)")
    message = json.dumps([tool, *identity]).encode("ascii")
    return hmac.digest(key, message, "sha256").hex()[:16].encode("ascii")


def enroll_identity(home: Path, agent: Agent, worker: ResolvedWorker, identity: tuple[str, ...] | None) -> bool:
    with suppress(OSError, UnknownWorkerError, _settings_io.SettingsError), _settings_io.writer(home):
        if not matches_account_binding(home, agent, worker.identity):
            return False
        path = _identity_path(home, agent, worker)
        if not owner_path_safe(path, home):
            return False
        if identity is None:
            path.unlink(missing_ok=True)
            return False
        atomic_write_bytes(path, _fingerprint(home, agent.tool, identity, create_key=True), keep_mode=False)
        return True
    return False


def pinned_identity_matches(home: Path, agent: Agent, worker: ResolvedWorker, identity: tuple[str, ...]) -> bool | None:
    path = _identity_path(home, agent, worker)
    if not owner_path_safe(path, home):
        raise ValueError("unsafe identity pin path")
    try:
        saved = path.read_bytes()
    except FileNotFoundError:
        return None
    if not re.fullmatch(rb"[0-9a-f]{16}", saved):
        raise ValueError("invalid identity pin")
    return hmac.compare_digest(saved, _fingerprint(home, agent.tool, identity))


def remember(home: Path, agent: Agent, worker: ResolvedWorker, identity: list[str], *, plan: str | None) -> None:
    # The existing settings lock serializes first key creation and protects the account binding.
    with suppress(OSError, ValueError, _settings_io.SettingsError), _settings_io.writer(home):
        if not matches_account_binding(home, agent, worker.identity):
            return
        path = _pool_path(home, agent, worker)
        if not owner_path_safe(path, home):
            return
        record = _fingerprint(home, agent.tool, identity, create_key=True)
        if plan:
            record += b"\n" + plan.encode("utf-8")
        with suppress(FileNotFoundError):
            if path.read_bytes() == record:
                return
        atomic_write_bytes(path, record, keep_mode=False)


def subscriptions(home: Path, settings: PersonalisationSettings) -> dict[str, Subscription]:
    groups: dict[bytes, list[str]] = {}
    plans: dict[str, str] = {}
    for agent in settings.agents:
        if agent.provider is not None:
            continue
        with suppress(OSError, ValueError):
            path = _pool_path(home, agent, resolve_worker(settings, agent.worker))
            if owner_path_safe(path, home):
                fingerprint, _, plan_bytes = path.read_bytes().partition(b"\n")
                if re.fullmatch(rb"[0-9a-f]{16}", fingerprint):
                    groups.setdefault(fingerprint, []).append(agent.id)
                    plan = plan_bytes.decode("utf-8")
                    if plan and plan.isprintable():
                        plans[agent.id] = plan
    return {account: Subscription(group, plans.get(account)) for group in groups.values() for account in group}
