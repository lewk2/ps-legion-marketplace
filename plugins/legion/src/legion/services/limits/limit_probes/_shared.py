import math
import subprocess
import sys
import time
from collections.abc import Mapping, Sequence
from contextlib import suppress
from dataclasses import dataclass
from datetime import UTC, datetime
from decimal import Decimal, DecimalException
from email.utils import parsedate_to_datetime
from pathlib import Path, PurePath
from typing import TypeGuard

from legion.core._run import _native_command
from legion.core._settings_models import ToolDescriptor, worker_only_tools
from legion.core._validate import load_descriptors
from legion.core._skill_limits import CLEANUP_SECONDS, load_limits
from legion.services.accounts._account_command import AccountCommand
from legion.services.accounts._accounts import get_tool
from legion.core._limit_hit import epoch_reset
from legion.services.limits._models import LimitRow
from legion.services.limits.limit_probes._stdio import (
    MAX_REPLY,
    ProbeError,
    Stdio,
    open_stdio,
)


AUTH_PREFIXES = ("ANTHROPIC_", "CLAUDE_CODE_", "CODEX_", "OPENAI_", "AZURE_OPENAI_")
AMBIENT_HOOKS = {"BASH_ENV", "ENV", "NODE_OPTIONS", "GIT_DIR", "GIT_WORK_TREE", "GIT_ASKPASS", "SSH_ASKPASS", "CLAUDE_ENV_FILE"}


@dataclass(frozen=True)
class Measurement:
    rows: list[LimitRow]
    observed_at: float
    # None is the account-wide scope. Other keys are explicit model IDs.
    blocks: dict[str | None, datetime]
    identity: list[str] | None = None
    plan: str | None = None
    unlimited: bool = False


def keep_block(blocks: dict[str | None, datetime], model: str | None, reset: datetime | None) -> None:
    if reset is not None and (model not in blocks or reset > blocks[model]):
        blocks[model] = reset


class ThrottledError(ProbeError):
    def __init__(self, retry_at: float | None) -> None:
        super().__init__("check throttled")
        self.retry_at = retry_at


def object_fields(value: object) -> dict[str, object]:
    return value if isinstance(value, dict) else {}


def number(value: object) -> int | Decimal | None:
    if type(value) is int:
        return value
    if type(value) is float and math.isfinite(value):
        return Decimal(str(value))
    if isinstance(value, Decimal) and value.is_finite():
        return value
    return None


def instant(value: object) -> datetime | None:
    try:
        if (numeric := number(value)) is not None:
            return epoch_reset(float(numeric))
        if isinstance(value, str):
            parsed = datetime.fromisoformat(value)
            return parsed.astimezone(UTC) if parsed.tzinfo is not None else None
    except (OverflowError, OSError, ValueError):
        pass
    return None


def _retry_deadline(error: dict[str, object], now: float) -> float | None:
    if (at := instant(error.get("retryAt"))) is not None:
        return at.timestamp()
    headers = object_fields(error.get("headers"))
    retry_after = next((value for name, value in headers.items() if name.lower() == "retry-after"), error.get("retryAfter"))
    if isinstance(retry_after, str):
        if retry_after.isascii() and retry_after.isdecimal() and len(retry_after) < 12:
            seconds = int(retry_after)
            return now + seconds if seconds else None
        with suppress(OverflowError, OSError, ValueError):
            parsed = parsedate_to_datetime(retry_after)
            if parsed.tzinfo is not None and (at_time := parsed.timestamp()) > now:
                return at_time
        return None
    for value, divisor in ((retry_after, 1), (error.get("retryAfterSeconds"), 1), (error.get("retryAfterMs"), 1000)):
        if (numeric := number(value)) is not None:
            delay = float(numeric) / divisor
            if math.isfinite(delay) and delay > 0:
                return now + delay
    return None


def response_error(error: object) -> None:
    details = object_fields(error)
    fields = details | object_fields(details.get("data"))
    codes = [fields.get(key) for key in ("status", "statusCode", "httpStatus", "code")]
    if 403 in codes:
        raise ProbeError("check access denied")
    if 401 in codes:
        raise ProbeError("check unauthorized")
    if 429 in codes:
        raise ThrottledError(_retry_deadline(fields, time.time()))
    if -32601 in codes:
        raise ProbeError("no limit readout")
    raise ProbeError("check failed")


def rpc(pipe: Stdio, id: int, method: str, params: dict[str, object] | None = None) -> dict[str, object]:
    request: dict[str, object] = {"id": id, "method": method}
    if pipe.framed:
        request["jsonrpc"] = "2.0"
    if params is not None:
        request["params"] = params
    pipe.send(request)
    while True:
        response = pipe.receive()
        if type(response.get("id")) is int and response["id"] == id and "method" not in response:
            if "error" in response:
                response_error(response["error"])
            if isinstance(result := response.get("result"), dict):
                return result
        elif "id" not in response and isinstance(response.get("method"), str):
            continue
        raise ProbeError("check failed")


def identified(value: object) -> TypeGuard[str]:
    return isinstance(value, str) and bool(value.strip())


def percent(value: object) -> int | Decimal | None:
    numeric = number(value)
    return numeric if numeric is not None and 0 <= numeric <= 100 else None


def row_for(name: str, used: int | Decimal | None, reset: object, *, status: str = "-") -> LimitRow:
    return LimitRow(window=name, used="unknown" if used is None else f"{round(used)}%", reset_at=instant(reset), status=status)


def nonnegative_amount(value: object) -> int | Decimal | None:
    amount = number(value)
    return amount if amount is not None and amount >= 0 else None


def amount_text(value: int | Decimal | None) -> str | None:
    if value is None:
        return None
    if isinstance(value, int):
        return str(value)
    if value == 0:
        return "0"
    # A short wire exponent can expand past the entire reply size.
    if abs(value.adjusted()) >= MAX_REPLY:
        return None
    plain = format(value, "f")
    return plain.rstrip("0").rstrip(".") if "." in plain else plain


def budget_used_percent(used: int | Decimal | None, cap: int | Decimal | None) -> Decimal | None:
    if used is not None and cap:
        with suppress(DecimalException):
            return Decimal(used) / cap * 100
    return None


def paid_row(
    unit: str | None = None,
    used: int | Decimal | None = None,
    cap: int | Decimal | None = None,
    *,
    status: str = "paid usage unknown",
    used_percent: int | Decimal | None = None,
) -> LimitRow:
    return LimitRow(
        window="paid",
        used="unknown" if used_percent is None else f"{round(min(100, used_percent))}%",
        status=status,
        unit=unit,
        used_amount=amount_text(used),
        limit_amount=amount_text(cap) if cap else None,
    )


# Run one exchange with an already selected command and account environment.
def probe(tool: str, command: AccountCommand, cwd: Path, deadline: float) -> Measurement:
    reader = load_limits(tool)
    if tool in worker_only_tools():
        environment = probe_account_environment(command, None, cwd)
        return reader.read_usage(get_tool(tool), command, environment, cwd, deadline)
    environment = probe_account_environment(command, reader.CONFIG_ENV, cwd)
    return probe_stdio(tool, probe_words(tool, command, deadline), environment, cwd, deadline)


def probe_words(tool: str, command: AccountCommand, deadline: float) -> list[str]:
    reader = load_limits(tool)
    if tool == "claude":
        renewal = _native_command(str(command.program), [*command.prefix, *reader.RENEWAL_ARGUMENTS])
        status = _native_command(str(command.program), [*command.prefix, *reader.AUTH_STATUS_ARGUMENTS])
        # The reader needs time to return its own failure reason before the outer exchange expires.
        return [sys.executable, *reader.probe_arguments(deadline - 2 * CLEANUP_SECONDS, renewal, status)]
    return command.words(reader.ARGUMENTS)


def probe_account_environment(command: AccountCommand, config_variable: str | None, cwd: Path) -> dict[str, str]:
    tools = load_descriptors(ToolDescriptor, "tool.json")
    prefixes = AUTH_PREFIXES + tuple(prefix for tool in tools if tool.identity_environment is not None for prefix in tool.identity_environment.prefixes)

    def keep(name: str) -> bool:
        upper = name.upper()
        if name == config_variable:
            return command.identity_environment is None or name in command.set_env
        return not upper.startswith(prefixes) and upper not in AMBIENT_HOOKS

    return command.environment(empty_config_dir=cwd, keep=keep) | probe_environment(cwd)


def probe_environment(cwd: PurePath) -> dict[str, str]:
    return {
        "CI": "1",
        "GIT_TERMINAL_PROMPT": "0",
        "GH_PROMPT_DISABLED": "1",
        "GH_CONFIG_DIR": str(cwd),
        "GIT_CEILING_DIRECTORIES": str(cwd.parent),
        "GIT_CONFIG_NOSYSTEM": "1",
        "DISABLE_AUTOUPDATER": "1",
        "CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC": "1",
    }


def probe_stdio(
    tool: str,
    words: Sequence[str],
    environment: Mapping[str, str],
    cwd: Path,
    deadline: float,
    *,
    wait_for_exit: bool = False,
    unreachable_exit_code: int | None = None,
) -> Measurement:
    reader = load_limits(tool)
    measurement: Measurement | None = None
    try:
        with open_stdio(
            words,
            environment,
            cwd,
            deadline,
            framed=reader.FRAMED,
            wait_for_exit=wait_for_exit,
            unreachable_exit_code=unreachable_exit_code,
        ) as pipe:
            measurement = reader.read_pipe(pipe)
    except subprocess.TimeoutExpired:
        if measurement is None:
            raise ProbeError("check timed out") from None
    except OSError:
        if measurement is None:
            raise ProbeError("check failed") from None
    except ProbeError:
        if measurement is None:
            raise
    if measurement is None or (not measurement.rows and not measurement.unlimited):
        raise ProbeError("no limit readout")
    return measurement
