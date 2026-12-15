from textwrap import wrap
from typing import TYPE_CHECKING

from legion.services.limits._models import LimitRow

if TYPE_CHECKING:
    from legion.services.limits import AccountLimits


_ICONS = {"claude": "🟠", "codex": "🔵", "copilot": "⚫", "agy": "🟢"}
_COLUMN_WIDTH = 9  # Five cells, a space and up to three digits.
_CLAUDE_SESSION = ["5h", "five_hour", "session"]
_CLAUDE_WEEKLY = ["7d", "seven_day", "weekly", "weekly_all"]
_CLAUDE_SCOPES = {"session": _CLAUDE_SESSION, "weekly": _CLAUDE_WEEKLY}
_WINDOWS: dict[str, list[list[str] | None]] = {
    "claude": [_CLAUDE_SESSION, _CLAUDE_WEEKLY, None],
    "codex": [["5h"], ["7d"], None],
    "copilot": [["session"], ["weekly"], ["included"]],
    "agy": [["5h"], ["weekly"], None],
}


def _least_remaining_group(rows: list[LimitRow]) -> str | None:
    # Each group's rows arrive together. Keep the first group on a tie.
    group = None
    lowest = 101
    for row in rows:
        if row.left.endswith("%") and (left := int(row.left.removesuffix("%"))) < lowest:
            lowest = left
            group = row.limit_id
    return group


def _is_shared_window(tool: str, row: LimitRow, group: str | None) -> bool:
    if tool == "agy":
        return row.limit_id == group
    if row.limit_id is None:
        return True
    if tool == "codex":
        return row.limit_id == "codex"
    return row.limit_id == "account" or (tool == "claude" and row.window in _CLAUDE_SCOPES.get(row.limit_id, []))


def _window_cells(report: "AccountLimits") -> list[str]:
    windows: dict[str, LimitRow] = {}
    group = _least_remaining_group(report.rows) if report.tool == "agy" else None
    for row in report.rows:
        if _is_shared_window(report.tool, row, group):
            windows.setdefault(row.window, row)

    cells = []
    for names in _WINDOWS.get(report.tool, []):
        if names is None:
            cells.append("")
            continue
        row = next((windows[name] for name in names if name in windows), None)
        if row is not None:
            cells.append(_bar(row) or "  ?")
        else:
            cells.append("  ?" if report.state == "unknown" else "  —")
    return cells


def _bar(row: LimitRow) -> str:
    left = row.left
    if not left.endswith("%"):
        return ""
    percent = int(left.removesuffix("%"))
    filled = max(1, (percent + 10) // 20) if percent else 0
    return f"{'█' * filled}{'░' * (5 - filled)} {percent}"


def bars_lines(reports: list["AccountLimits"]) -> list[str]:
    pools: dict[str, dict[str, AccountLimits]] = {}
    for report in reports:
        pool_id = report.pool[0] if report.pool else report.account
        # Repeated --id values must count each account's live members only once.
        pools.setdefault(pool_id, {}).setdefault(report.account, report)

    name_width = 8
    lines = [" " * (name_width + 4) + f"{'5 hours':<{_COLUMN_WIDTH}} {'week':<{_COLUMN_WIDTH}} month"]
    for accounts in pools.values():
        first = next(iter(accounts.values()))
        report = next((item for item in accounts.values() if item.state == "current"), first)
        mates = [account for account in report.pool or [] if account != report.account]
        name, *mate_names = [account.removeprefix(f"{report.tool}-") for account in [report.account, *mates]]
        icon = _ICONS.get(report.tool, " ")
        label = f"{icon} {name:<{name_width}}"
        if len(name) > name_width:
            lines.append(label)
            label = " " * (name_width + 3)
        cells = report.rows[0].status if report.state == "unlimited" else " ".join(cell.ljust(_COLUMN_WIDTH) for cell in _window_cells(report))
        line = f"{label} {cells}".rstrip()
        running = sum(item.running for item in accounts.values())
        lines.append(f"{line} ▶{running}" if running > 0 else line)

        if mate_names:
            lines.extend(wrap(", ".join(mate_names), width=45, initial_indent="   ↳ shared by ", subsequent_indent="     ", break_on_hyphens=False, break_long_words=False))
        if report.state == "unknown":
            reason = report.reason
            if reason is None:
                reason = "deployment headroom unknown" if any(row.status.startswith("pay per use") for row in report.rows) else "no limit readout"
            lines.append(f"   ↳ {reason}")
        if report.reset_at is not None:
            lines.append(f"   ↳ out until {report.reset_at.astimezone():%H:%M}")
        for row in report.rows:
            if row.window == "paid" and (paid := _bar(row)):
                lines.append(f"   ↳ paid: {paid}")
                break
    return lines
