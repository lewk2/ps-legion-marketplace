from __future__ import annotations

import os
import re
import stat
import time
import tomllib
from datetime import datetime
from decimal import Decimal
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from pathlib import Path

    from legion.services.limits._models import LimitRow
    from legion.services.limits.limit_probes._shared import Measurement
    from legion.services.limits.limit_probes._stdio import Stdio


CONFIG_ENV = "CODEX_HOME"
ARGUMENTS = ("app-server", "--listen", "stdio://")
FRAMED = False
CODEX_BUCKET = re.compile(r"codex|fast|gpt[-_][0-9]{1,2}(?:[._][0-9]{1,2})?(?:[-_](?:codex|mini|nano|pro|spark)){0,3}")
LOCAL_PROVIDER_REPLY = "legionLocalProvider"


def local_provider(profile: Path) -> bool:
    config = profile / "config.toml"
    try:
        if not stat.S_ISREG(config.lstat().st_mode):
            return False
        with config.open("rb") as source:
            settings = tomllib.load(source)
    except (OSError, ValueError):
        return False
    selected = settings.get("model_provider")
    profile_name = settings.get("profile")
    profiles = settings.get("profiles")
    if isinstance(profile_name, str) and isinstance(profiles, dict):
        active = profiles.get(profile_name)
        if isinstance(active, dict):
            selected = active.get("model_provider", selected)
    providers = settings.get("model_providers")
    if not isinstance(selected, str) or not isinstance(providers, dict):
        return False
    # Config overrides for these built-in providers retain their authentication.
    if selected in ("openai", "amazon-bedrock", "amazon-bedrock-runtime", "gcp"):
        return False
    provider = providers.get(selected)
    if not isinstance(provider, dict) or provider.get("requires_openai_auth", False) is not False:
        return False
    base_url = provider.get("base_url")
    if not isinstance(base_url, str) or not base_url.strip():
        return False
    if any(key in provider for key in ("env_key", "auth", "experimental_bearer_token", "gateway_oauth", "aws", "credential_file")):
        return False
    # Providers can put credentials in headers or query parameters with arbitrary names.
    return not (provider.get("http_headers") or provider.get("env_http_headers") or provider.get("query_params"))


def probe_guest(program: str, seconds: float) -> None:
    os.execv("/usr/bin/timeout", ["timeout", "--signal=KILL", f"{seconds:.6f}s", program, *ARGUMENTS])  # noqa: S606 - The guest selects the stock tool.


def _window_name(minutes: int | None, fallback: str) -> str:
    if minutes is None:
        return fallback
    if minutes % 1440 == 0:
        return f"{minutes // 1440}d"
    if minutes % 60 == 0:
        return f"{minutes // 60}h"
    return f"{minutes}m"


def _paid_usage(bucket: object) -> LimitRow:
    from legion.services.limits._models import LimitRow  # noqa: PLC0415
    from legion.services.limits.limit_probes._shared import amount_text, object_fields, paid_row  # noqa: PLC0415

    fields = object_fields(bucket)
    if fields.get("spendControlReached") is True:
        return paid_row(status="spend limit reached", used_percent=100)
    credits = object_fields(fields.get("credits"))
    has_credits, unlimited, balance = credits.get("hasCredits"), credits.get("unlimited"), credits.get("balance")
    if unlimited is True:
        return LimitRow(window="paid", used="-", status="unlimited")
    amount = None
    if isinstance(balance, str) and re.fullmatch(r"[0-9]+(?:\.[0-9]+)?", balance):
        amount = Decimal(balance)
    if has_credits is False and (balance is None or amount == 0):
        return LimitRow(window="paid", used="-", status="no credits")
    if has_credits is True and amount is not None and amount > 0:
        return LimitRow(window="paid", used="-", status="no cap", unit="credits", left_amount=amount_text(amount))
    return paid_row()


def read_pipe(pipe: Stdio) -> Measurement:
    # The worker can also answer initialize directly for a local provider.
    from legion.services.limits.limit_probes._shared import Measurement, identified, keep_block, object_fields, percent, row_for, rpc  # noqa: PLC0415
    from legion.services.limits.limit_probes._stdio import ProbeError  # noqa: PLC0415

    hello = rpc(pipe, 1, "initialize", {"clientInfo": {"name": "legion", "version": "1"}, "capabilities": {"experimentalApi": True}})
    if hello.get(LOCAL_PROVIDER_REPLY) is True:
        return Measurement([], time.time(), {}, unlimited=True)
    pipe.send({"method": "initialized"})
    response = rpc(pipe, 2, "account/read", {"refreshToken": False})
    account = object_fields(response.get("account"))
    email, plan = account.get("email"), account.get("planType")
    if account.get("type") != "chatgpt" or not identified(email):
        raise ProbeError("account identity unavailable")
    plan = plan.strip() if identified(plan) else None
    identity = [email.strip().lower(), plan] if plan else None
    workspace_id = object_fields(response.get("workspaceRouting")).get("chatgptAccountId")
    if identity is not None and identified(workspace_id):
        identity.append(workspace_id.strip())
    data = rpc(pipe, 3, "account/rateLimits/read", {"excludeResetCreditDetails": True})
    checked_at = time.time()
    if data.get("cached") is True:
        raise ProbeError("no limit readout")
    buckets = object_fields(data.get("rateLimitsByLimitId")) or {"": data.get("rateLimits")}
    rows = []
    blocks: dict[str | None, datetime] = {}
    for index, (key, value) in enumerate(buckets.items(), 1):
        bucket = object_fields(value)
        limit_id = key or bucket.get("limitId")
        model = limit_id if isinstance(limit_id, str) else None
        label = model if model is None or CODEX_BUCKET.fullmatch(model) else f"bucket {index}"
        for name in ("primary", "secondary"):
            window = object_fields(bucket.get(name))
            if not window:
                continue
            used = percent(window.get("usedPercent"))
            duration = window.get("windowDurationMins")
            minutes = duration if isinstance(duration, int) and not isinstance(duration, bool) and duration > 0 else None
            row = row_for(_window_name(minutes, name), used, window.get("resetsAt")).model_copy(
                update={"limit_id": label, "window_role": name, "window_minutes": minutes},
            )
            rows.append(row)
            if used == 100 and (limit_id is None or model):
                keep_block(blocks, None if limit_id == "codex" else model, row.reset_at)
    if rows:
        rows.append(_paid_usage(buckets.get("codex", data.get("rateLimits"))))
    return Measurement(rows, checked_at, blocks, identity=identity, plan=plan)
