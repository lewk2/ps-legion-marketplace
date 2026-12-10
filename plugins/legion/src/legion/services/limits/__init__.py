import subprocess
import tempfile
import time
from collections.abc import Callable, Sequence
from contextlib import suppress
from datetime import (
    UTC,
    datetime,
    timedelta,
)
from functools import partial
from pathlib import Path
from typing import Optional

from legion.core import _stop_event
from legion.core._home import legion_home, settings_path
from legion.core._settings_io import SettingsError, load_or_empty, missing_settings_message
from legion.core._settings_models import (
    Agent,
    PersonalisationSettings,
    ResolvedWorker,
    UnknownWorkerError,
    resolve_worker,
)
from legion.core._validate import read_text
from legion.services.accounts._account_command import account_command
from legion.services.accounts._launchers import LauncherError
from legion.services.limits._models import (
    CheckFailure,
    LimitRow,
    LimitSnapshot,
    limit_reached_line,
)
from legion.services.limits._backoff import (
    matches_account_binding,
    retry_deadline,
    save_retry_deadline,
)
from legion.services.limits.limit_probes import (
    PROBE_SECONDS,
    LimitsError,
    Measurement,
    ProbeError,
    ThrottledError,
    probe,
)

__all__ = [
    "AccountLimits",
    "account_limits",
    "check_account",
    "configured_accounts",
    "limit_reached_line",
    "limits",
    "report_lines",
]


class AccountLimits(LimitSnapshot):
    account: str
    tool: str
    running: int


def _configured_settings(home: Optional[Path]) -> PersonalisationSettings:
    home = legion_home(home)
    file = settings_path(home)
    if not file.is_file():
        raise LimitsError(missing_settings_message(file))
    try:
        settings = PersonalisationSettings.model_validate_json(read_text(file))
    except (OSError, ValueError) as error:
        raise LimitsError("legion settings are not valid: " + str(error).splitlines()[0]) from None
    seen: set[str] = set()
    for agent in settings.agents:
        if agent.id in seen:
            raise LimitsError(f"duplicate account id '{agent.id}' in legion settings")
        seen.add(agent.id)
    return settings


def configured_accounts(home: Optional[Path]) -> list[Agent]:
    return _configured_settings(home).agents


def limits(
    home: Optional[Path],
    accounts: Sequence[str],
    *,
    progress: Callable[[str], None] | None = None,
    remote_probe: Callable[[ResolvedWorker, Agent, float], Measurement] | None = None,
) -> list[AccountLimits]:
    if isinstance(accounts, (str, bytes)):
        raise LimitsError("pass account ids as a list or tuple")
    if not accounts:
        raise LimitsError("name at least one account")
    home = legion_home(home)
    settings = _configured_settings(home)
    agents = {agent.id: agent for agent in settings.agents}
    # Validate the complete selection before contacting an account.
    selected = []
    for account in accounts:
        if not isinstance(account, str) or account not in agents:
            raise LimitsError(f"unknown account '{account}'")
        selected.append(agents[account])

    running = _stop_event.running_members(home)
    reports = []
    checked: dict[str, LimitSnapshot] = {}
    for agent in selected:
        if agent.id not in checked:
            if progress is not None:
                progress(agent.id)
            try:
                worker = resolve_worker(settings, agent.worker)
            except UnknownWorkerError:
                checked[agent.id] = _unknown("worker unreachable")
            else:
                guest_probe = partial(remote_probe, worker, agent) if worker.identity is not None and remote_probe is not None else None
                checked[agent.id] = check_account(home, agent, guest_probe=guest_probe, worker_identity=worker.identity, worker=worker)
        reading = checked[agent.id]
        reports.append(AccountLimits(account=agent.id, tool=agent.tool, running=running[agent.tool, agent.id], **reading.model_dump()))
    return reports


def _foundry_snapshot() -> LimitSnapshot:
    return LimitSnapshot(state="unknown", rows=[LimitRow(used="-", status="pay per use · current deployment headroom unknown")])


def _unknown(reason: CheckFailure) -> LimitSnapshot:
    return LimitSnapshot(state="unknown", rows=[LimitRow()], reason=reason)


def account_limits(home: Path, agent: Agent, reading: LimitSnapshot) -> AccountLimits:
    running = _stop_event.running_members(home)[agent.tool, agent.id]
    return AccountLimits(account=agent.id, tool=agent.tool, running=running, **reading.model_dump())


def _still_bound(home: Path, agent: Agent, worker_identity: str) -> bool:
    try:
        return matches_account_binding(home, agent, worker_identity)
    except (OSError, ValueError, SettingsError):
        return False


# One live check of one account: the answer of this call, or unknown with the reason. Nothing is read back from an earlier check.
def check_account(
    home: Path,
    agent: Agent,
    *,
    model: str | None = None,
    guest_probe: Callable[[float], Measurement] | None = None,
    worker_identity: str | None = None,
    worker: ResolvedWorker | None = None,
) -> LimitSnapshot:
    if agent.provider:
        return _foundry_snapshot()
    if worker is None:
        try:
            worker = resolve_worker(load_or_empty(home, references=False), agent.worker)
        except UnknownWorkerError:
            return _unknown("worker unreachable")
    destination = worker.kind
    if destination != "local" and guest_probe is None:
        # Only the caller that holds the container or the pipe can probe.
        return _unknown("worker unreachable" if destination == "ssh" else "container check unavailable")
    if retry_deadline(home, agent, worker=worker) is not None:
        return _unknown("check throttled")
    deadline = time.monotonic() + PROBE_SECONDS
    try:
        if guest_probe is not None:
            measurement = guest_probe(deadline)
        else:
            command = account_command(agent, home)
            with tempfile.TemporaryDirectory(prefix="legion-limits-") as folder:
                measurement = probe(agent.tool, command, Path(folder), deadline)
    except ThrottledError as error:
        if error.retry_at is not None:
            save_retry_deadline(home, agent, error.retry_at, worker_identity=worker_identity)
        return _unknown(error.reason)
    except ProbeError as error:
        return _unknown(error.reason)
    except subprocess.TimeoutExpired:
        return _unknown("check timed out")
    except (KeyError, LauncherError, OSError, ValueError):
        return _unknown("check failed")
    if worker_identity is not None and not _still_bound(home, agent, worker_identity):
        # An alias pointed at another machine during the check: the answer belongs to the old one.
        return _unknown("check failed")
    reset = max((reset for scope, reset in measurement.blocks.items() if scope is None or scope == model), default=None)
    if reset is not None and reset.timestamp() <= time.time():
        reset = None
    rows = measurement.rows or [LimitRow()]
    has_reading = any(row.window != "paid" and (row.used != "unknown" or row.reset_at is not None or row.status == "unlimited") for row in rows)
    return LimitSnapshot(state="current" if has_reading else "unknown", observed_at=measurement.observed_at, rows=rows, reset_at=reset)


COLUMNS = ["Account", "Tool", "Running", "Window", "Left", "Resets at", "Status"]


def _table_reset(reset_at: datetime) -> str:
    utc = reset_at.astimezone(UTC)
    minute = utc.replace(second=0, microsecond=0)
    if utc.second >= 30:
        # The last representable minute cannot round up.
        with suppress(OverflowError):
            minute += timedelta(minutes=1)
    return minute.replace(tzinfo=None).isoformat(sep=" ", timespec="minutes") + " UTC"


def row_display(reading: LimitSnapshot, row: LimitRow) -> tuple[str, str, str]:
    resets = _table_reset(row.reset_at) if row.reset_at is not None else row.resets
    status = row.status
    if reading.reset_at is not None and row.window != "paid":
        status = f"out until {_table_reset(reading.reset_at)}"
    if reading.reason:
        status = reading.reason if status == "-" else f"{status} · {reading.reason}"
    return row.left, resets, status


def report_lines(reports: list[AccountLimits]) -> list[str]:
    rows = []
    for item in reports:
        for row in item.rows:
            window = f"{row.limit_id}/{row.window}" if row.limit_id else row.window
            rows.append([item.account, item.tool, str(item.running), window, *row_display(item, row)])
    if not rows:
        return ["No accounts yet; run legion account add."]
    return table_lines(rows)


# As PowerShell's Format-Table -AutoSize: a blank line, the header, dashes, then the rows;
# columns as wide as their longest text, one space apart, the last one not padded.
def table_lines(rows: list[list[str]]) -> list[str]:
    table = [COLUMNS, ["-" * len(name) for name in COLUMNS], *rows]
    widths = [max(len(row[column]) for row in table) for column in range(len(COLUMNS))]
    lines = [""]
    for row in table:
        cells = [cell.ljust(width) for cell, width in zip(row, widths, strict=True)]
        lines.append(" ".join([*cells[:-1], row[-1]]))
    return lines
