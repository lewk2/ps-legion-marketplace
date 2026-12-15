import json
import time
from decimal import Decimal, DecimalException
from pathlib import Path

from legion.core import _run
from legion.core._settings_models import ToolDescriptor
from legion.services.accounts._account_command import AccountCommand
from legion.services.dispatch._security import SecurityError
from legion.services.dispatch._tool_version import require_local_member_version
from legion.services.limits._models import LimitRow
from legion.services.limits.limit_probes._shared import Measurement, identified, instant, number, object_fields
from legion.services.limits.limit_probes._stdio import MAX_REPLY, ProbeError


def _remaining(deadline: float) -> float:
    remaining = deadline - time.monotonic()
    if remaining <= 0:
        raise ProbeError("check timed out")
    return remaining


def read_usage(tool: ToolDescriptor, command: AccountCommand, environment: dict[str, str], cwd: Path, deadline: float) -> Measurement:
    try:
        with _run.bound_commands(_remaining(deadline)):
            require_local_member_version(tool, command.program)
        result = _run.run_command(str(command.program), [*command.prefix, "usage", "--json"], _remaining(deadline), environment, cwd, stdout_limit=MAX_REPLY)
        if result.timed_out:
            raise ProbeError("check timed out")
        if result.exit_code:
            raise ProbeError("check failed")
        rows = _rows(json.loads(result.output, parse_float=Decimal))
        _remaining(deadline)
    except _run.CommandTimeoutError:
        raise ProbeError("check timed out") from None
    except (SecurityError, OSError, ValueError, DecimalException, RecursionError):
        raise ProbeError("check failed") from None
    return Measurement(rows, time.time(), {})


def _rows(reply: object) -> list[LimitRow]:
    root = object_fields(reply)
    command = object_fields(root.get("command"))
    groups = object_fields(command.get("data")).get("groups")
    if root.get("status") != "SUCCESS" or not isinstance(groups, list):
        raise ProbeError("check failed")

    rows = []
    names = set()
    for group in groups:
        fields = object_fields(group)
        name = fields.get("name")
        buckets = fields.get("buckets")
        if not identified(name) or not name.isprintable() or name in names or not isinstance(buckets, list) or not buckets:
            raise ProbeError("check failed")
        names.add(name)
        windows = set()
        for bucket in buckets:
            fields = object_fields(bucket)
            window = fields.get("window")
            if not identified(window) or window in windows:
                raise ProbeError("check failed")
            if window not in ("5h", "weekly"):
                continue
            windows.add(window)
            fraction = number(fields.get("remaining_fraction"))
            if fraction is None or not 0 <= fraction <= 1:
                raise ProbeError("check failed")
            used = 100 - round(100 * fraction)
            rows.append(LimitRow(limit_id=name, window=window, used=f"{used}%", reset_at=instant(fields.get("reset_time"))))
    if not rows:
        raise ProbeError("check failed")
    return rows
