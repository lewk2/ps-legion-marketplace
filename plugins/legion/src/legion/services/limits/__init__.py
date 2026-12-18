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
from typing import Literal, Optional

from legion.core import _stop_event
from legion.core._home import (
    home_path,
    legion_home,
    resolve_directory,
    settings_path,
)
from legion.core._plugin import PackagedToolsError
from legion.core._settings_io import SettingsError, load_or_empty, missing_settings_message
from legion.core._settings_models import (
    Agent,
    PersonalisationSettings,
    ResolvedWorker,
    UnknownWorkerError,
    resolve_worker,
)
from legion.core._skill_limits import load_limits, tool_label
from legion.core._validate import read_text
from legion.services.accounts._account_command import account_command
from legion.services.accounts._accounts import get_tool
from legion.services.accounts._launchers import LauncherError
from legion.services.limits import _pool
from legion.services.limits._bars import bars_lines
from legion.services.limits._binding import matches_account_binding
from legion.services.limits._models import (
    CheckFailure,
    LimitRow,
    LimitSnapshot,
    limit_reached_line,
)
from legion.services.limits._backoff import (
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
from legion.services.workers import _setup

__all__ = [
    "AccountLimits",
    "LoginStatus",
    "account_limits",
    "bars_lines",
    "check_account",
    "check_login",
    "configured_accounts",
    "login_refusal",
    "limit_reached_line",
    "limits",
    "report_lines",
]


class AccountLimits(LimitSnapshot):
    account: str
    tool: str
    running: int
    pool: list[str] | None = None
    plan: str | None = None


LoginStatus = Literal["pinned", "no pin", "signed out", "other identity", "failed"]


def login_refusal(agent: Agent, result: LoginStatus) -> str | None:
    if result == "pinned":
        return None
    account, tool = agent.id, tool_label(agent.tool)
    reason = {
        "no pin": f"account {account} has no verified {tool} sign-in",
        "signed out": f"account {account} is signed out of {tool}",
        "other identity": f"account {account} is signed in to {tool} as a different identity",
        "failed": f"could not verify {tool} sign-in for account {account}",
    }[result]
    return f"{reason}; run legion account signin {account}"


def check_login(
    home: Path,
    agent: Agent,
    worker: ResolvedWorker,
    login_probe: Callable[[float], tuple[str, ...] | None] | None,
    *,
    enroll: bool = False,
) -> LoginStatus:
    if login_probe is None:
        return "failed"
    deadline = time.monotonic() + PROBE_SECONDS
    try:
        identity = login_probe(deadline)
        if time.monotonic() >= deadline or (identity is not None and not (identity and all(part.strip() for part in identity))):
            return "failed"
        if enroll:
            if _pool.enroll_identity(home, agent, worker, identity):
                return "pinned"
            return "signed out" if identity is None else "failed"
        if not matches_account_binding(home, agent, worker.identity):
            return "failed"
        if identity is None:
            return "signed out"
        match = _pool.pinned_identity_matches(home, agent, worker, identity)
    except (LimitsError, PackagedToolsError, ProbeError, subprocess.TimeoutExpired, LauncherError, OSError, ValueError, SettingsError):
        return "failed"
    if match is None:
        return "no pin"
    return "pinned" if match else "other identity"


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
    # A worker alias or profile can change while a probe is running.
    subscriptions: dict[str, _pool.Subscription] = {}
    with suppress(LimitsError):
        subscriptions = _pool.subscriptions(home, _configured_settings(home))
    return [_account_report(agent, checked[agent.id], running[agent.tool, agent.id], subscriptions.get(agent.id)) for agent in selected]


def _foundry_snapshot() -> LimitSnapshot:
    return LimitSnapshot(state="unknown", rows=[LimitRow(used="-", status="pay per use · current deployment headroom unknown")])


def _local_provider_snapshot(observed_at: float) -> LimitSnapshot:
    return LimitSnapshot(state="unlimited", observed_at=observed_at, rows=[LimitRow(used="-", status="local · no limit")])


def _unknown(reason: CheckFailure) -> LimitSnapshot:
    return LimitSnapshot(state="unknown", rows=[LimitRow()], reason=reason)


def account_limits(home: Path, agent: Agent, reading: LimitSnapshot) -> AccountLimits:
    running = _stop_event.running_members(home)[agent.tool, agent.id]
    subscription = _pool.subscriptions(home, load_or_empty(home, references=False)).get(agent.id)
    return _account_report(agent, reading, running, subscription)


def _account_report(agent: Agent, reading: LimitSnapshot, running: int, subscription: _pool.Subscription | None) -> AccountLimits:
    if reading.state == "unlimited":
        subscription = None
    return AccountLimits(
        account=agent.id,
        tool=agent.tool,
        running=running,
        pool=subscription.pool if subscription else None,
        plan=subscription.plan if subscription else None,
        **reading.model_dump(),
    )


# Each check reports quota independently of the remembered subscription metadata.
def check_account(
    home: Path,
    agent: Agent,
    *,
    model: str | None = None,
    guest_probe: Callable[[float], Measurement] | None = None,
    guest_login: Callable[[float], tuple[str, ...] | None] | None = None,
    stop_requested: Callable[[], bool] | None = None,
    worker_identity: str | None = None,
    worker: ResolvedWorker | None = None,
) -> LimitSnapshot:
    if agent.provider:
        return _foundry_snapshot()
    try:
        worker = worker or resolve_worker(load_or_empty(home, references=False), agent.worker)
    except UnknownWorkerError:
        return _unknown("worker unreachable")
    destination = worker.kind
    local_provider = getattr(load_limits(agent.tool), "local_provider", None) if destination != "ssh" else None
    if local_provider:
        with suppress(OSError, RuntimeError):
            if local_provider(resolve_directory(home_path(agent.config_dir, home))):
                return _local_provider_snapshot(time.time())
    if destination != "local" and guest_probe is None:
        # Only the caller that holds the container or the pipe can probe.
        return _unknown("worker unreachable" if destination == "ssh" else "container check unavailable")
    if guest_probe is not None and not get_tool(agent.tool).presence_only:
        login = partial(_setup.probe_worker_login, worker, agent, stop_requested=stop_requested) if destination == "ssh" and worker_identity in (None, worker.identity) else guest_login
        status = check_login(home, agent, worker, login)
        if reason := login_refusal(agent, status):
            return LimitSnapshot(state="unknown", rows=[LimitRow(status=reason)], reason="sign-in verification failed")
    if retry_deadline(home, agent, worker=worker) is not None:
        return _unknown("check throttled")
    deadline = time.monotonic() + PROBE_SECONDS
    try:
        if guest_probe is not None:
            measurement = guest_probe(deadline)
        else:
            command = account_command(agent, home)
            # A sharing violation during cleanup must not replace the result of the probe.
            with tempfile.TemporaryDirectory(prefix="legion-limits-", ignore_cleanup_errors=True) as folder:
                measurement = probe(agent.tool, command, Path(folder), deadline)
        bound = worker_identity is None or matches_account_binding(home, agent, worker_identity)
    except ThrottledError as error:
        if error.retry_at is not None:
            save_retry_deadline(home, agent, error.retry_at, worker_identity=worker_identity)
        return _unknown(error.reason)
    except (ProbeError, subprocess.TimeoutExpired) as error:
        return _unknown(error.reason if isinstance(error, ProbeError) else "check timed out")
    except PackagedToolsError:
        raise
    except (KeyError, LauncherError, OSError, SettingsError, ValueError) as error:
        return _unknown("tool missing" if getattr(error, "program_missing", False) else "could not prepare the probe")
    return _measured_snapshot(home, agent, worker, model, measurement) if bound else _unknown("account changed during the check")


def _measured_snapshot(home: Path, agent: Agent, worker: ResolvedWorker, model: str | None, measurement: Measurement) -> LimitSnapshot:
    if measurement.unlimited:
        return _local_provider_snapshot(measurement.observed_at)
    reset = max((reset for scope, reset in measurement.blocks.items() if scope is None or scope == model), default=None)
    if reset is not None and reset.timestamp() <= time.time():
        reset = None
    rows = measurement.rows or [LimitRow()]
    has_reading = any(row.window != "paid" and (row.used != "unknown" or row.reset_at is not None or row.status == "unlimited") for row in rows)
    if has_reading and measurement.identity is not None:
        _pool.remember(home, agent, worker, measurement.identity, plan=measurement.plan)
    return LimitSnapshot(state="current" if has_reading else "unknown", observed_at=measurement.observed_at, rows=rows, reset_at=reset)


COLUMNS = ["Account", "Tool", "Running", "Plan", "Window", "Left", "Resets at", "Status"]


def _table_reset(reset_at: datetime) -> str:
    utc = reset_at.astimezone(UTC)
    minute = utc.replace(second=0, microsecond=0)
    if utc.second >= 30:
        # The last representable minute cannot round up.
        with suppress(OverflowError):
            minute += timedelta(minutes=1)
    return minute.replace(tzinfo=None).isoformat(sep=" ", timespec="minutes") + " UTC"


def row_display(reading: LimitSnapshot, row: LimitRow) -> list[str]:
    resets = _table_reset(row.reset_at) if row.reset_at is not None else row.resets
    status = row.status
    if reading.reset_at is not None and row.window != "paid":
        status = f"out until {_table_reset(reading.reset_at)}"
    if reading.reason:
        status = reading.reason if status == "-" else f"{status} · {reading.reason}"
    return [row.left, resets, status]


def _same_windows(first: AccountLimits, second: AccountLimits) -> bool:
    if len(first.rows) != len(second.rows):
        return False
    # Compare resets at table precision and preserve differences in the other quota fields.
    return all(
        row.model_copy(update={"reset_at": None}) == other.model_copy(update={"reset_at": None}) and row_display(first, row) == row_display(second, other)
        for row, other in zip(first.rows, second.rows, strict=True)
    )


def report_lines(reports: list[AccountLimits]) -> list[str]:
    rows = []
    shown: dict[str, AccountLimits] = {}
    selected = {item.account for item in reports}
    plan_rows: dict[str, int] = {}
    for index, item in enumerate(reports):
        if not item.rows:
            continue
        pool_id = item.pool[0] if item.pool else item.account
        first = plan_rows.setdefault(pool_id, index)
        if item.state == "current" and reports[first].state != "current":
            plan_rows[pool_id] = index
    show_plan = set(plan_rows.values())
    for index, item in enumerate(reports):
        prefix = [item.account, item.tool, str(item.running)]
        pool = item.pool or []
        if item.state == "current":
            earlier = next((name for name, prior in shown.items() if name != item.account and name in pool and _same_windows(prior, item)), None)
            if earlier is not None:
                rows.append([*prefix, "-", "-", "-", "-", f"same pool as {earlier}"])
                continue
            shown[item.account] = item
        outside = [name for name in pool if name not in selected]
        first_row = len(rows)
        plan = (item.plan or "-") if index in show_plan else "-"
        for row in item.rows:
            window = f"{row.limit_id}/{row.window}" if row.limit_id else row.window
            rows.append([*prefix, plan, window, *row_display(item, row)])
            plan = "-"
        if outside and len(rows) > first_row:
            note = f"pool: {', '.join(outside)}"
            status = rows[-1][-1]
            rows[-1][-1] = note if status == "-" else f"{status} · {note}"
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
