from __future__ import annotations

import math
import os
import re
import time
from collections.abc import Callable, Mapping, Sequence
from contextlib import suppress
from datetime import UTC, datetime
from pathlib import Path
from typing import TYPE_CHECKING
from uuid import uuid4

if TYPE_CHECKING:
    from datetime import tzinfo

    from legion.core._limit_hit import Hit
    from legion.services.limits._models import LimitRow
    from legion.services.limits.limit_probes._shared import Measurement
    from legion.services.limits.limit_probes._stdio import Stdio

CONFIG_ENV = "COPILOT_HOME"
LABEL, TITLE, ICON = "Copilot", "Copilot CLI", "⚫"
BAR_WINDOWS = (("session",), ("weekly",), ("included",))
BAR_SCOPES = {"account": None}
ARGUMENTS = ("--headless", "--no-auto-update", "--stdio")
FRAMED = True
COPILOT_BUDGETS = {"chat", "completions", "premium_interactions", "session", "weekly"}
UNAVAILABLE_MODEL = re.compile(rb'^Execution failed: Model "[^"\r\n]+" is not available\b', re.MULTILINE)


def unavailable_model(stderr: bytes) -> bool:
    return UNAVAILABLE_MODEL.search(stderr) is not None


def probe_guest(program: str, seconds: float) -> None:
    os.execv("/usr/bin/timeout", ["timeout", "--signal=KILL", f"{seconds:.6f}s", program, *ARGUMENTS])  # noqa: S606 - The guest selects the stock tool.


# The guest carries native stdio. Only the host needs the login and quota readers.
def _read_login(pipe: Stdio) -> tuple[str, str] | None:
    from legion.services.limits.limit_probes._shared import identified, rpc  # noqa: PLC0415
    from legion.services.limits.limit_probes._stdio import ProbeError  # noqa: PLC0415

    identity = rpc(pipe, 1, "auth.getStatus", {})
    authenticated = identity.get("isAuthenticated")
    if authenticated is False:
        return None
    login, host = identity.get("login"), identity.get("host", "github.com")
    if authenticated is not True or identity.get("authType") not in ("oauth", "user") or not identified(login):
        raise ProbeError("account identity unavailable")
    hostname = host.strip().lower().removeprefix("https://").rstrip("/") if identified(host) else ""
    return hostname, login.strip().lower()


def check_login_stdio(
    words: Sequence[str],
    environment: Mapping[str, str],
    cwd: Path,
    deadline: float,
    *,
    stop_requested: Callable[[], bool] | None = None,
) -> tuple[str, str] | None:
    from legion.services.limits.limit_probes._stdio import open_stdio  # noqa: PLC0415

    with open_stdio(words, environment, cwd, deadline, framed=FRAMED, stop_requested=stop_requested) as pipe:
        return _read_login(pipe)


def read_pipe(pipe: Stdio) -> Measurement:
    from legion.services.limits.limit_probes._shared import rpc  # noqa: PLC0415
    from legion.services.limits.limit_probes._stdio import ProbeError  # noqa: PLC0415

    identity = _read_login(pipe)
    if identity is None:
        raise ProbeError("not signed in")
    session_id = str(uuid4())
    session: dict[str, object] = {"sessionId": session_id}
    created = rpc(
        pipe,
        2,
        "session.create",
        {
            **session,
            "enableConfigDiscovery": False,
            "hooks": {"enableRepositoryHooks": False, "enableHostHooks": False},
        },
    )
    if created.get("sessionId") != session_id:
        raise ProbeError("unreadable reply")
    try:
        requested_at = datetime.now(UTC).timestamp()
        data = rpc(pipe, 3, "session.quota.refresh", session)
        return _copilot_measurement(data, requested_at, time.time(), list(identity) if identity[0] else None)
    finally:
        # An empty session is safe to discard on a best-effort basis.
        with suppress(ProbeError, OSError):
            rpc(pipe, 4, "session.delete", session)


def _copilot_measurement(data: dict[str, object], requested_at: float, checked_at: float, identity: list[str] | None) -> Measurement:
    from legion.services.limits.limit_probes._shared import Measurement, amount_text, instant, keep_block, nonnegative_amount, object_fields, paid_row, row_for  # noqa: PLC0415

    rows = []
    paid_budgets = []
    blocks: dict[str | None, datetime] = {}
    snapshots = object_fields(data.get("snapshots"))
    provider_quotas = data.get("providerQuotas")
    rolling_windows = dict.fromkeys(name for name in snapshots if name in ("session", "weekly"))
    # Copilot serializes refresh timestamps to milliseconds.
    refresh_start = math.floor(requested_at * 1000) / 1000
    for index, value in enumerate(provider_quotas if isinstance(provider_quotas, list) else [], 1):
        quota = object_fields(value)
        if object_fields(quota.get("provider")).get("kind") != "copilot":
            continue
        compatibility_key = quota.get("compatibilityKey")
        quota_id = quota.get("quotaId")
        name = quota_id if quota_id in ("session", "weekly") else compatibility_key or quota_id
        if not isinstance(name, str) or not re.fullmatch(r"[a-zA-Z0-9][a-zA-Z0-9_.-]{0,79}", name):
            continue
        if name in ("session", "weekly"):
            rolling_windows.setdefault(name)
        observed = instant(quota.get("observedAt"))
        unit = quota.get("unit")
        if (
            quota.get("observationKind") != "account_snapshot"
            or quota.get("acquisitionStatus") != "succeeded"
            or observed is None
            or not refresh_start <= observed.timestamp() <= checked_at
            or quota.get("quantityKind") != "authoritative_budget"
            or not isinstance(unit, str)
            or unit not in ("requests", "ai_credits", "tokens")
        ):
            continue
        snapshot = object_fields(snapshots.get(name)) if compatibility_key == name else {}
        label = name if name in COPILOT_BUDGETS else f"budget {index}"
        budget = object_fields(quota.get("budgetMetadata"))
        row, block = _copilot_budget(label, budget, snapshot)
        if name == "premium_interactions":
            used = nonnegative_amount(budget.get("consumed") if budget else snapshot.get("usedRequests"))
            cap = nonnegative_amount(budget.get("entitlement") if budget else snapshot.get("entitlementRequests"))
            row = row.model_copy(
                update={
                    "window": "included",
                    "unit": unit,
                    "used_amount": amount_text(used),
                    "limit_amount": amount_text(cap) if cap and row.status != "unlimited" else None,
                }
            )
            paid_budgets.append(_copilot_paid(unit, budget, snapshot))
        rows.append(row)
        if block:
            keep_block(blocks, None, row.reset_at)
    present = {row.window for row in rows}
    rows.extend(row_for(name, None, None) for name in rolling_windows if name not in present)
    if rows:
        rows.append(paid_budgets[0] if len(paid_budgets) == 1 else paid_row())
    return Measurement(rows, checked_at, blocks, identity=identity)


def _copilot_paid(unit: str, budget: dict[str, object], snapshot: dict[str, object]) -> LimitRow:
    from legion.services.limits._models import LimitRow  # noqa: PLC0415
    from legion.services.limits.limit_probes._shared import budget_used_percent, nonnegative_amount, paid_row  # noqa: PLC0415

    allowed = budget.get("overageAllowedWhenExhausted") if budget else snapshot.get("overageAllowedWithExhaustedQuota")
    if allowed is False:
        return LimitRow(window="paid", used="-", status="paid usage off")
    used = nonnegative_amount((budget or snapshot).get("overage"))
    cap = nonnegative_amount(budget.get("overageLimit") if budget else snapshot.get("overageEntitlement"))
    used_percent = 100 if used is not None and cap and used >= cap else budget_used_percent(used, cap)
    status = "paid usage unknown"
    if used_percent is not None:
        status = "-"
    elif allowed is True and cap == 0:
        status = "no budget set"
    return paid_row(unit if used is not None or cap else None, used, cap, status=status, used_percent=used_percent)


def _copilot_budget(name: str, budget: dict[str, object], snapshot: dict[str, object]) -> tuple[LimitRow, bool]:
    from legion.services.limits.limit_probes._shared import number, percent, row_for  # noqa: PLC0415

    # In Copilot 1.0.121, session.quota.refresh returns SessionQuotaProjection. Its schema and native serializer
    # expose ProviderQuotaState.budgetMetadata and keyed SessionQuotaSnapshot entries with different entitlement fields.
    # The caller supplies a matching snapshot only after confirming the provider observation belongs to this refresh.
    if budget:
        entitlement = number(budget.get("entitlement"))
        unlimited = budget.get("unlimited") is True
        overage = budget.get("overageAllowedWhenExhausted")
        permitted = budget.get("usageAllowedWhenExhausted")
        remaining = percent(budget.get("remainingPercentage"))
        reset = number(budget.get("resetAtEpochMs"))
        estimated = budget.get("resetEstimated")
    else:
        entitlement = number(snapshot.get("entitlementRequests"))
        unlimited = snapshot.get("isUnlimitedEntitlement") is True
        overage = snapshot.get("overageAllowedWithExhaustedQuota")
        permitted = snapshot.get("usageAllowedWithExhaustedQuota")
        remaining = percent(snapshot.get("remainingPercentage"))
        reset = number(snapshot.get("resetDateEpochMs"))
        estimated = snapshot.get("resetDateEstimated")
    if unlimited or entitlement == -1:
        return row_for(name, None, None, status="unlimited"), False
    known_entitlement = entitlement is not None and entitlement > 0
    status = "-"
    if overage is True:
        status = "overage enabled"
    elif permitted is True:
        status = "usage allowed"
    elif not known_entitlement:
        status = "entitlement unknown"
    elif estimated is True:
        status = "reset estimated"
    used = 100 - remaining if known_entitlement and remaining is not None else None
    row = row_for(name, used, reset / 1000 if reset is not None and estimated is not True else None, status=status)
    return row, used == 100 and overage is False and permitted is False


def stderr_hit(line: str, _now: datetime, _zone: tzinfo | None, previous: Hit | None) -> Hit | None:
    from legion.core._limit_hit import Hit  # noqa: PLC0415

    return Hit(None) if line.strip() == "Error: You have exceeded your monthly quota." else previous
