import hmac
import json
import re
import secrets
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


def forget(home: Path, agent: Agent, worker: ResolvedWorker) -> None:
    with suppress(OSError, ValueError):
        path = _pool_path(home, agent, worker)
        if owner_path_safe(path, home):
            path.unlink(missing_ok=True)


def remember(home: Path, agent: Agent, worker: ResolvedWorker, identity: list[str], *, plan: str | None) -> None:
    # The existing settings lock serializes first key creation and protects the account binding.
    with suppress(OSError, ValueError, _settings_io.SettingsError), _settings_io.writer(home):
        if not matches_account_binding(home, agent, worker.identity):
            return
        path = _pool_path(home, agent, worker)
        key_path = _storage(home) / "pool-key"
        if not owner_path_safe(path, home) or not owner_path_safe(key_path, home):
            return
        try:
            key = key_path.read_bytes()
        except FileNotFoundError:
            key = secrets.token_bytes(32)
            atomic_write_bytes(key_path, key, keep_mode=False)
        if len(key) != 32:
            return
        message = json.dumps([agent.tool, *identity]).encode("ascii")
        fingerprint = hmac.digest(key, message, "sha256").hex()[:16].encode("ascii")
        record = fingerprint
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
