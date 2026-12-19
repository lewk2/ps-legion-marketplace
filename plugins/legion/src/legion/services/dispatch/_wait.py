# `legion wait`: reconcile and read one row until it is terminal, the timeout passes, or the expected end passes.
import json
import time
from dataclasses import dataclass
from pathlib import Path

from legion.services.dispatch import _journal

POLL_SECONDS = 1.0
EXIT_CODES = {"done": 0, "failed": 1, "stopped": 3, "lost": 4}
PENDING_EXIT = 5
UNKNOWN_EXIT = 2


@dataclass(frozen=True)
class WaitResult:
    code: int
    lines: list[str]


def wait(home: Path, id: str, timeout: float | None) -> WaitResult:
    began = time.time()
    began_clock = time.monotonic()
    first = _read(home, id)
    if first is None:
        return WaitResult(UNKNOWN_EXIT, [f"unknown dispatch {id}"])
    # An end still ahead when the wait began stops this wait once; a later wait blocks until the run ends.
    stop_at_end = _expected_end(first) is not None and (_expected_end(first) or 0) > began
    row = first
    while True:
        if row["state"] in _journal.TERMINAL and not _journal.cleaning(row):
            break
        now = time.time()
        end = _expected_end(row)
        elapsed = time.monotonic() - began_clock
        if timeout is not None and elapsed >= timeout:
            break
        if stop_at_end and end is not None and now >= end:
            break
        time.sleep(POLL_SECONDS if timeout is None else max(0.0, min(POLL_SECONDS, timeout - elapsed)))
        row = _read(home, id) or row
    return _result(row, time.time())


def _read(home: Path, id: str) -> _journal.Row | None:
    _journal.reconcile(home, dispatch_id=id)
    return _journal.get(home, id)


def _expected_end(row: _journal.Row) -> float | None:
    minutes = json.loads(row["request"]).get("expected_minutes")
    if not minutes:
        return None
    return (row["started_at"] or row["requested_at"]) + 60 * minutes


def _minutes(seconds: float) -> int:
    return max(0, round(seconds / 60))


def _result(row: _journal.Row, now: float) -> WaitResult:
    id, state = row["id"], row["state"]
    request = json.loads(row["request"])
    launch = json.loads(row["launch"])
    began = row["started_at"] or row["requested_at"]
    reason = row["reason"]
    if state == "done":
        lines = [f"done: {id} exit {row['exit_code']} after {_minutes(row['ended_at'] - began)} min"]
        if reason:
            lines.append(reason)
    elif state == "failed":
        took = f" exit {row['exit_code']} after {_minutes(row['ended_at'] - began)} min" if row["exit_code"] is not None else ""
        lines = [f"failed: {id}{took}: {reason}" if reason else f"failed: {id}{took}"]
    elif state == "stopped":
        lines = [f"stopped: {id}: {reason}"]
    elif state == "lost":
        lines = [f"lost: {id}: {reason or 'runner ended without a finish'}"]
    else:
        end = _expected_end(row)
        minutes = request.get("expected_minutes")
        label = "overdue" if end is not None and now > end else "pending"
        activity = f"running {_minutes(now - began)} min" if state == "running" else "starting"
        lines = [f"{label}: {id} {activity}" + (f" (expected {minutes})" if minutes else "")]
        if reason:
            lines.append(reason)
    lines.append(f"report: {_presence(request['report'])}")
    lines.append(f"fallback: {_presence(request['fallback'])}")
    if state in ("failed", "stopped") and row["mode"] == "build" and launch.get("remote_outcome") == "collected":
        bundle = _journal.unimported_bundle(Path(request["report"]), id)
        if bundle.is_file():
            lines.append(f"bundle: {bundle}")
    lines.append(f"log: {request['log']}")
    if row["session_id"]:
        lines.append(f"session: {row['session_id']}")
    if row["checkout"]:
        lines.append(f"checkout: {row['checkout']}")
    if launch.get("remote") == "cleanup" and state in _journal.TERMINAL:
        lines.append(f"cleanup: run {_journal.COLLECT_COMMAND} {id} to finish.")
    return WaitResult(EXIT_CODES.get(state, PENDING_EXIT), lines)


def _presence(path: str) -> str:
    return f"{path} ({'present' if Path(path).exists() else 'missing'})"
