import time
from collections.abc import Callable
from contextlib import suppress
from datetime import UTC, datetime, timedelta
from pathlib import Path

from legion.core._atomic_write import atomic_write_bytes
from legion.core._home import owner_path_safe
from legion.core._plugin import PackagedToolsError
from legion.core._settings_io import SettingsError
from legion.core._settings_models import Agent, ResolvedWorker
from legion.services.limits import LimitsError, check_account
from legion.services.limits._binding import account_binding
from legion.services.limits._models import LimitSnapshot, reset_label
from legion.services.limits.limit_probes import Measurement

CACHE_SECONDS = 5 * 60


def _reading_path(home: Path, agent: Agent, worker: ResolvedWorker) -> Path:
    return home / ".legion/temp/limits/readings" / f"{agent.id}-{account_binding(home, agent, worker)}.json"


def forget_reading(home: Path, agent: Agent, worker: ResolvedWorker) -> None:
    with suppress(OSError, RuntimeError, ValueError):
        path = _reading_path(home, agent, worker)
        if owner_path_safe(path, home):
            path.unlink(missing_ok=True)


def _reading(home: Path, agent: Agent, worker: ResolvedWorker, guest_probe: Callable[[float], Measurement] | None, progress: Callable[[str], None] | None) -> LimitSnapshot:
    path = _reading_path(home, agent, worker)
    if owner_path_safe(path, home):
        with suppress(OSError, ValueError):
            reading = LimitSnapshot.model_validate_json(path.read_bytes())
            if reading.observed_at is not None and 0 <= time.time() - reading.observed_at < CACHE_SECONDS:
                return reading

    if progress is not None:
        progress(agent.id)
    reading = check_account(home, agent, guest_probe=guest_probe, worker_identity=worker.identity, worker=worker)
    if reading.observed_at is not None and owner_path_safe(path, home):
        with suppress(OSError):
            atomic_write_bytes(path, reading.model_dump_json(round_trip=True).encode("utf-8"), keep_mode=False, verify=lambda: owner_path_safe(path, home))
    return reading


def limit_summary(home: Path, agent: Agent, worker: ResolvedWorker, *, guest_probe: Callable[[float], Measurement] | None = None, progress: Callable[[str], None] | None = None) -> str:
    try:
        reading = _reading(home, agent, worker, guest_probe, progress)
    except LimitsError:
        return f"{agent.id}: unknown (worker unreachable)"
    except PackagedToolsError as error:
        return f"{agent.id}: {error}"
    except (OSError, RuntimeError, SettingsError, ValueError):
        return f"{agent.id}: unknown (could not read limit status)"
    if reading.state == "unlimited":
        return f"{agent.id}: unlimited"

    now = datetime.fromtimestamp(time.time(), UTC)
    windows = []
    for row in reading.rows:
        if row.window in {"-", "paid"}:
            continue
        window = f"{row.limit_id}/{row.window}" if row.limit_id else row.window
        left = row.left
        percent = int(left.removesuffix("%")) if left.endswith("%") else None
        details = []
        if row.reset_at is not None:
            details.append(f"resets {reset_label(row.reset_at)}")
        if percent is not None and percent < 30:
            details.append("low")
        if percent is not None and percent > 50 and row.reset_at is not None and timedelta(0) < row.reset_at - now <= timedelta(hours=24):
            details.append("expiring unused")
        label = " ".join(window.split())
        capacity = "unlimited" if row.status == "unlimited" else "unknown"
        if percent is not None:
            capacity = f"{left} left"
        windows.append(f"{label} {capacity}" + (f" ({', '.join(details)})" if details else ""))
    if reading.reset_at is not None and reading.reset_at > now:
        windows.append(f"out until {reset_label(reading.reset_at)}")
    if not windows:
        reason = reading.display_reason or ("pay per use" if agent.provider else "no limit readout")
        windows.append(f"unknown ({reason})")
    return f"{agent.id}: {' | '.join(windows)}"
