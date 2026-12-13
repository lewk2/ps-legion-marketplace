# A server's retry deadline constrains the next check on that account.

import math
import time
from contextlib import suppress
from pathlib import Path

from legion.core import _settings_io
from legion.core._atomic_write import atomic_write_bytes
from legion.core._home import owner_path_safe
from legion.core._settings_models import Agent, ResolvedWorker, resolve_worker
from legion.services.limits._binding import account_binding, matches_account_binding


def _retry_path(home: Path, agent: Agent, worker: ResolvedWorker | None = None) -> Path:
    if worker is None:
        worker = resolve_worker(_settings_io.load_or_empty(home, references=False), agent.worker)
    return home / ".legion" / "temp" / "limits" / "retry" / account_binding(home, agent, worker)


def retry_deadline(home: Path, agent: Agent, *, worker: ResolvedWorker | None = None) -> float | None:
    path = _retry_path(home, agent, worker)
    if owner_path_safe(path, home):
        with suppress(OSError, ValueError):
            deadline = float(path.read_text(encoding="ascii"))
            if math.isfinite(deadline) and deadline > time.time():
                return deadline
    return None


def save_retry_deadline(home: Path, agent: Agent, deadline: float, *, worker_identity: str | None = None) -> None:
    with suppress(OSError, ValueError, _settings_io.SettingsError), _settings_io.writer(home):
        if not matches_account_binding(home, agent, worker_identity):
            return
        path = _retry_path(home, agent)
        if owner_path_safe(path, home) and deadline > (retry_deadline(home, agent) or time.time()):
            atomic_write_bytes(path, str(deadline).encode("ascii"), keep_mode=False)
