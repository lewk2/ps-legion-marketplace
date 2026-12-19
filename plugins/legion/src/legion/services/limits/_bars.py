from textwrap import wrap
from types import ModuleType
from typing import TYPE_CHECKING

from legion.core._plugin import packaged_skills
from legion.core._skill_limits import load_limits
from legion.services.limits._models import LimitRow

if TYPE_CHECKING:
    from legion.services.limits import AccountLimits


_COLUMN_WIDTH = 9  # Five cells, a space and up to three digits.


def _window_cells(report: "AccountLimits", display: ModuleType) -> list[str]:
    windows: dict[str, LimitRow] = {}
    scopes = display.BAR_SCOPES
    for row in report.rows:
        if row.limit_id is None or (row.limit_id in scopes and (scopes[row.limit_id] is None or row.window in scopes[row.limit_id])):
            windows.setdefault(row.window, row)

    cells = []
    for names in display.BAR_WINDOWS:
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
    displays = {tool: load_limits(tool, "LABEL", "ICON", "BAR_WINDOWS", "BAR_SCOPES") for tool in packaged_skills()}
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
        display = displays.get(report.tool)
        icon = display.ICON if display else " "
        label = f"{icon} {name:<{name_width}}"
        if len(name) > name_width:
            lines.append(label)
            label = " " * (name_width + 3)
        cells = ""
        if report.state == "unlimited":
            cells = report.rows[0].status
        elif display is not None:
            cells = " ".join(cell.ljust(_COLUMN_WIDTH) for cell in _window_cells(report, display))
        line = f"{label} {cells}".rstrip()
        running = sum(item.running for item in accounts.values())
        lines.append(f"{line} ▶{running}" if running > 0 else line)

        if mate_names:
            lines.extend(wrap(", ".join(mate_names), width=45, initial_indent="   ↳ shared by ", subsequent_indent="     ", break_on_hyphens=False, break_long_words=False))
        if report.state == "unknown":
            reason = report.display_reason
            if reason is None:
                reason = "deployment headroom unknown" if any(row.status.startswith("pay per use") for row in report.rows) else "no limit readout"
            lines.append(f"   ↳ {reason}")
        if report.reset_at is not None:
            lines.append(f"   ↳ out until {report.reset_at.astimezone():%H:%M}")
        for row in report.rows:
            if row.window == "paid" and (paid := _bar(row)):
                lines.append(f"   ↳ paid: {paid}")
                break
    return [*lines, " · ".join(f"{display.ICON} {display.LABEL}" for display in displays.values())]
