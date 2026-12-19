# The HTTP reader also runs in the Contained image with standard-library dependencies.
from __future__ import annotations

import hashlib
import http.client
import json
import os
import re
import ssl
import stat
import subprocess
import sys
import time
from contextlib import closing, suppress
from datetime import datetime
from decimal import Decimal
from pathlib import Path
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from collections.abc import Sequence

    from legion.services.accounts._account_command import AccountCommand
    from legion.services.limits._models import LimitRow
    from legion.services.limits.limit_probes._shared import Measurement
    from legion.services.limits.limit_probes._stdio import Stdio

CONFIG_ENV = "CLAUDE_CONFIG_DIR"
LABEL, TITLE, ICON = "Claude", "Claude Code", "🟠"
_SESSION = ("5h", "five_hour", "session")
_WEEKLY = ("7d", "seven_day", "weekly", "weekly_all")
BAR_WINDOWS = (_SESSION, _WEEKLY, None)
BAR_SCOPES = {"account": None, "session": _SESSION, "weekly": _WEEKLY}
ARGUMENTS = ("-I", __file__)
RENEWAL_ARGUMENTS = ("-p", "/usage", "--output-format", "json", "--no-session-persistence", "--strict-mcp-config")
AUTH_STATUS_ARGUMENTS = ("auth", "status")
FRAMED = False
OUTPUT_STREAM = "stream.py"
PROBE_IDENTITY_PREFIXES = ("CLAUDE_CODE_",)
MAX_BODY = 64 * 1024


def _credentials(config: str, deadline: float) -> object:
    if sys.platform == "darwin":
        suffix = hashlib.sha256(config.encode()).hexdigest()[:8]
        result = subprocess.run(  # noqa: S603 - A fixed Keychain command receives a service name.
            ["/usr/bin/security", "find-generic-password", "-s", f"Claude Code-credentials-{suffix}", "-w"],
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            timeout=max(0, deadline - time.monotonic()),
            check=False,
        )
        if result.returncode == 0:
            return json.loads(result.stdout) if len(result.stdout) <= MAX_BODY else None
    file = Path(config) / ".credentials.json"
    if not stat.S_ISREG(file.lstat().st_mode):
        return None
    with file.open("rb") as source:
        data = source.read(MAX_BODY + 1)
    return json.loads(data) if len(data) <= MAX_BODY else None


def _id(value: object) -> str | None:
    return value if isinstance(value, str) and not value.lower().startswith("sk-") and re.fullmatch(r"[a-zA-Z0-9][a-zA-Z0-9_.-]{0,79}", value) else None


def _scope_name(details: dict[str, object]) -> str | None:
    name = details.get("display_name")
    return _id(name.lower().replace(" ", "-")) if isinstance(name, str) else None


def _request(token: str, deadline: float) -> dict[str, object]:
    try:
        # Use certificate verification without inheriting TLS key logging. HTTPSConnection never follows redirects.
        context = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
        context.load_default_certs()
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            return {"error": "check timed out"}
        with closing(http.client.HTTPSConnection("api.anthropic.com", timeout=remaining, context=context)) as connection:
            connection.request(
                "GET",
                "/api/oauth/usage",
                headers={
                    "Authorization": f"Bearer {token}",
                    "Content-Type": "application/json",
                    "anthropic-beta": "oauth-2025-04-20",
                    "Cache-Control": "no-cache",
                },
            )
            with closing(connection.getresponse()) as response:
                if response.status == 429:
                    return {"status": 429, "retryAfter": response.getheader("Retry-After")}
                if response.status != 200:
                    return {"status": response.status}
                body = response.read(MAX_BODY + 1)
    except TimeoutError:
        return {"error": "check timed out"}
    except OSError:
        return {"error": "check offline"}
    except http.client.HTTPException:
        return {"error": "unreadable reply"}
    try:
        if len(body) <= MAX_BODY:
            return {"status": 200, "body": body.decode("utf-8")}
    except UnicodeDecodeError:
        return {"error": "unreadable reply"}
    return {"error": "no limit readout"}


def _login(config: str, deadline: float) -> dict[str, object]:
    credentials = _credentials(config, deadline)
    login = credentials.get("claudeAiOauth") if isinstance(credentials, dict) else None
    return login if isinstance(login, dict) else {}


def _token(login: dict[str, object]) -> str | None:
    token = login.get("accessToken")
    return token if isinstance(token, str) and re.fullmatch(r"[A-Za-z0-9._~+/-]+=*", token) else None


def _expired(login: dict[str, object]) -> bool:
    expiry = login.get("expiresAt")
    return isinstance(expiry, (int, float)) and not isinstance(expiry, bool) and expiry <= time.time() * 1000


def _renew_login(config: str, deadline: float, command: str | Sequence[str]) -> dict[str, object]:
    remaining = deadline - time.monotonic()
    if remaining <= 0:
        raise subprocess.TimeoutExpired(command, 0)
    try:
        result = subprocess.run(  # noqa: S603 - The caller selected the account program and fixed arguments.
            command,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            timeout=remaining,
            check=False,
            creationflags=subprocess.CREATE_NO_WINDOW if sys.platform == "win32" else 0,
        )
    except FileNotFoundError:
        raise
    except (OSError, RecursionError, ValueError):
        pass
    else:
        if result.returncode == 0:
            with suppress(OSError, RecursionError, ValueError):
                return _login(config, deadline)
    return {}


def read_usage(config: str, deadline: float, renewal_command: str | Sequence[str]) -> dict[str, object]:
    if not config:
        return {"error": "account identity unavailable"}
    try:
        login = _login(config, deadline)
        token = _token(login)
        if token is None:
            return {"error": "account identity unavailable"}
        if _expired(login):
            try:
                login = _renew_login(config, deadline, renewal_command)
            except FileNotFoundError:
                return {"error": "tool missing"}
            token = _token(login)
            if token is None or _expired(login):
                return {"error": "account login expired"}
    except subprocess.TimeoutExpired:
        return {"error": "check timed out"}
    except FileNotFoundError:
        return {"error": "not signed in"}
    except (OSError, RecursionError, ValueError):
        return {"error": "account identity unavailable"}
    scopes = login.get("scopes")
    if scopes is not None and (not isinstance(scopes, list) or "user:profile" not in scopes):
        return {"error": "check access denied"}
    return _request(token, deadline)


WINDOW_ALIASES = {"session": "five_hour", "weekly": "seven_day", "weekly_all": "seven_day"}
WINDOW_GROUPS = {"five_hour": "session", "seven_day": "weekly"}
CLAUDE_GROUPS = {"account", "model", "organization", "session", "subscription", "weekly", "workspace"}
CLAUDE_MODEL = re.compile(r"(?:claude-)?(?:opus|sonnet|haiku|fable)(?:-[0-9]{1,2}){0,2}(?:-[0-9]{8})?")


def read_identity(command: str | Sequence[str], deadline: float) -> dict[str, str] | None:
    remaining = deadline - time.monotonic()
    if remaining <= 0:
        return None
    try:
        result = subprocess.run(  # noqa: S603 - The caller selected the account program and fixed arguments.
            command,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            timeout=remaining,
            check=False,
            creationflags=subprocess.CREATE_NO_WINDOW if sys.platform == "win32" else 0,
        )
        if result.returncode != 0 or len(result.stdout) > MAX_BODY:
            return None
        data = json.loads(result.stdout)
    except (OSError, RecursionError, ValueError, subprocess.TimeoutExpired):
        return None
    if isinstance(data, dict) and data.get("loggedIn") is True:
        org, email = data.get("orgId"), data.get("email")
        if isinstance(org, str) and org.strip() and isinstance(email, str) and email.strip():
            identity = {"orgId": org.strip(), "email": email.strip().lower()}
            plan = data.get("subscriptionType")
            if isinstance(plan, str) and plan.strip():
                identity["subscriptionType"] = plan.strip()
            return identity
    return None


def probe_arguments(deadline: float, renewal_command: str | Sequence[str], status_command: str | Sequence[str]) -> list[str]:
    return [*ARGUMENTS, str(deadline), json.dumps(renewal_command), json.dumps(status_command)]


def probe_command(command: AccountCommand, deadline: float) -> list[str]:
    from legion.core._run import _native_command  # noqa: PLC0415

    renewal = _native_command(str(command.program), [*command.prefix, *RENEWAL_ARGUMENTS])
    status = _native_command(str(command.program), [*command.prefix, *AUTH_STATUS_ARGUMENTS])
    return [sys.executable, *probe_arguments(deadline, renewal, status)]


def probe_guest(program: str, seconds: float) -> None:
    from legion.core._skill_limits import CLEANUP_SECONDS  # noqa: PLC0415

    # Leave time to emit the reply before timeout kills the reader.
    arguments = probe_arguments(time.monotonic() + seconds - CLEANUP_SECONDS, [program, *RENEWAL_ARGUMENTS], [program, *AUTH_STATUS_ARGUMENTS])
    os.execv("/usr/bin/timeout", ["timeout", "--signal=KILL", f"{seconds:.6f}s", sys.executable, *arguments])  # noqa: S606 - The guest runs this packaged script.


def _usage(data: dict[str, object]) -> dict[str, object]:
    # The guest returns quota JSON without importing the host's Python dependencies.
    from legion.services.limits.limit_probes._shared import object_fields, response_error  # noqa: PLC0415
    from legion.services.limits.limit_probes._stdio import ProbeError  # noqa: PLC0415

    if "status" in data and data["status"] != 200:
        response_error(data)
    reason = data.get("error")
    if reason is not None:
        if isinstance(reason, str) and reason in (
            "account identity unavailable",
            "account login expired",
            "check access denied",
            "check offline",
            "check timed out",
            "no limit readout",
            "unreadable reply",
            "tool missing",
            "not signed in",
        ):
            raise ProbeError(reason)
        raise ProbeError("unreadable reply")
    body = data.get("body")
    if data.get("status") != 200 or not isinstance(body, str):
        raise ProbeError("unreadable reply")
    try:
        return object_fields(json.loads(body, parse_float=Decimal))
    except (ArithmeticError, RecursionError, ValueError):
        raise ProbeError("unreadable reply") from None


def _money(value: object) -> tuple[str, Decimal] | None:
    from legion.services.limits.limit_probes._shared import object_fields  # noqa: PLC0415

    money = object_fields(value)
    currency, exponent, minor = money.get("currency"), money.get("exponent"), money.get("amount_minor")
    if not isinstance(currency, str) or not re.fullmatch(r"[A-Z]{3}", currency):
        return None
    if type(exponent) is not int or not 0 <= exponent <= 9 or type(minor) is not int or minor < 0:
        return None
    return currency, Decimal(f"{minor}e-{exponent}")


def _paid_usage(usage: dict[str, object]) -> LimitRow:
    from legion.services.limits._models import LimitRow  # noqa: PLC0415
    from legion.services.limits.limit_probes._shared import budget_used_percent, object_fields, paid_row, percent  # noqa: PLC0415

    extra = object_fields(usage.get("extra_usage"))
    spend = object_fields(usage.get("spend"))
    switches = (spend.get("enabled"), extra.get("is_enabled"))
    if any(flag is False for flag in switches):
        if any(flag is True for flag in switches):
            return paid_row()
        return LimitRow(window="paid", used="-", status="paid usage off")
    if not any(flag is True for flag in switches):
        return paid_row()
    used = _money(spend.get("used"))
    cap = _money(spend.get("limit"))
    if used is not None and cap is not None and used[0] != cap[0]:
        cap = None
    money = used or cap
    used_amount = used[1] if used else None
    cap_amount = cap[1] if cap else None
    reported_percent = percent(spend.get("percent"))
    used_percent = budget_used_percent(used_amount, cap_amount)
    if reported_percent is None or used_percent is None or abs(used_percent - reported_percent) > 1:
        used_percent = None
    if extra.get("spend_limit_reached") is True:
        status = "spend limit reached"
    elif used is None:
        status = "paid usage unknown"
    elif not cap_amount:
        status = "limit unknown"
    else:
        status = "-" if used_percent is not None else "paid usage unknown"
    return paid_row(money[0] if money else None, used_amount, cap_amount, status=status, used_percent=used_percent)


def measurement(data: dict[str, object]) -> Measurement:
    from legion.services.limits.limit_probes._shared import Measurement, identified, keep_block, object_fields, percent, row_for  # noqa: PLC0415
    from legion.services.limits.limit_probes._stdio import ProbeError  # noqa: PLC0415

    usage = _usage(data)
    checked_at = time.time()
    identity = object_fields(data.get("identity"))
    org, email, plan = identity.get("orgId"), identity.get("email"), identity.get("subscriptionType")
    windows: dict[tuple[str, str | None, str | None, str | None], tuple[LimitRow, int | Decimal | None, bool]] = {}

    def add(name: str, used_value: object, reset: object, *, group: str | None = None, model: str | None = None, surface: str | None = None, account_wide: bool = False) -> None:
        if used_value is None and reset is None:
            return
        kind = WINDOW_ALIASES.get(name, name)
        # The provider's session and weekly groups can describe the period, without adding scope.
        scope_group = None if model is None and surface is None and group in ("account", WINDOW_GROUPS.get(kind)) else group
        key = (kind, scope_group, model, surface)
        valid_group = group if group in CLAUDE_GROUPS else None
        valid_model = model if model and CLAUDE_MODEL.fullmatch(model) else None
        scope = "/".join(part for part in (valid_group, valid_model, surface) if part) or None
        used = percent(used_value)
        row = row_for(name, used, reset if isinstance(reset, str) else None).model_copy(update={"limit_id": scope})
        if key in windows:
            first, first_used, first_account_wide = windows[key]
            # Top-level windows are read first. A duplicate can supply missing fields.
            row = first.model_copy(update={"used": first.used if first_used is not None else row.used, "reset_at": first.reset_at or row.reset_at})
            used = first_used if first_used is not None else used
            account_wide = first_account_wide or account_wide
        windows[key] = row, used, account_wide

    for name, value in usage.items():
        if re.fullmatch(r"(?:five_hour|seven_day)(?:_[a-z0-9_]{1,40})?", name):
            window = object_fields(value)
            add(name, window.get("utilization"), window.get("resets_at"), account_wide=name in ("five_hour", "seven_day"))

    limits = usage.get("limits")
    if isinstance(limits, list):
        for value in limits:
            window = object_fields(value)
            if kind := _id(window.get("kind")):
                row_scope = object_fields(window.get("scope"))
                model = _id(window.get("model") or window.get("model_scope")) or _scope_name(object_fields(row_scope.get("model")))
                surface = _scope_name(object_fields(row_scope.get("surface")))
                group = _id(window.get("group"))
                account_wide = group == "account" and model is None and surface is None
                add(kind, window.get("percent"), window.get("resets_at"), group=group, model=model, surface=surface, account_wide=account_wide)
    if not windows:
        raise ProbeError("no limit readout")
    rows = []
    blocks: dict[str | None, datetime] = {}
    for (name, _, model, _), (row, used, account_wide) in windows.items():
        rows.append(row)
        if used != 100:
            continue
        block_scope = None if account_wide else model or {"seven_day_sonnet": "sonnet", "seven_day_opus": "opus"}.get(name)
        if account_wide or block_scope is not None:
            keep_block(blocks, block_scope, row.reset_at)
    rows.append(_paid_usage(usage))
    return Measurement(
        rows,
        checked_at,
        blocks,
        identity=[org.strip(), email.strip().lower()] if identified(org) and identified(email) else None,
        plan=plan.strip() if identified(plan) else None,
    )


def read_pipe(pipe: Stdio) -> Measurement:
    return measurement(pipe.receive())


if __name__ == "__main__":
    _, deadline, renewal_command, status_command = sys.argv
    outcome = read_usage(os.environ.get(CONFIG_ENV, ""), float(deadline), json.loads(renewal_command))
    if outcome.get("status") == 200 and (identity := read_identity(json.loads(status_command), float(deadline))) is not None:
        outcome["identity"] = identity
    sys.stdout.buffer.write(json.dumps(outcome, ensure_ascii=False).encode("utf-8") + b"\n")
