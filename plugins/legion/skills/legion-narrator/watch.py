"""Replay the committed state of one host repository."""

import csv
import hashlib
import json
import re
import stat
import subprocess
import sys
from collections import Counter
from collections.abc import Iterable
from dataclasses import dataclass
from datetime import UTC, datetime
from functools import lru_cache
from pathlib import Path

type Record = tuple[str, str]
type Event = dict[str, str]

ITEM_ID = r"\d{8}-\d{6}-[0-9a-f]{4}"
RECEIPT = re.compile(r"history/(goals|backlog)-\d{4}\.md")
MILESTONES = rf"goals/{ITEM_ID}/milestones"
TASKS = rf"{MILESTONES}/{ITEM_ID}/tasks"
STRATEGY = re.compile(
    rf"backlog/(?:{ITEM_ID}|order)\.json|goals/order\.json|goals/{ITEM_ID}/goal\.json|"
    rf"{MILESTONES}/order\.json|{MILESTONES}/{ITEM_ID}/milestone\.json|{TASKS}/(?:order|[1-9]\d*(?:\.[1-9]\d*)*)\.json"
)
STAGES = {
    "Research",
    "Design questions",
    "Spec",
    "Plan draft",
    "Plan dry-run",
    "Rulings",
    "Tasks",
    "Milestone gate",
    "Gate fixes",
    "Performance check",
    "Playground",
    "Rethink",
    "Simplify",
    "Judge",
    "Reflect",
    "Close-out",
}


def handoff_records(body: str) -> list[Record]:
    result = []
    section = ""
    fence = ""
    for raw in re.sub(r"<!--.*?(?:-->|$)", "", body, flags=re.DOTALL).splitlines():
        line = raw.rstrip()
        if fence:
            if line.startswith(fence) and not line.strip(fence[0]).strip():
                fence = ""
            continue
        opening = re.match(r"^(`{3,}|~{3,})", line)
        if opening:
            fence = opening[1]
            continue
        if line.startswith("#"):
            section = line
        elif section == "## State" and line.startswith("Milestone stage: "):
            value = line.removeprefix("Milestone stage: ").strip()
            milestone, _, stage = value.partition(" | ")
            if value == "none":
                result.append(("stage", value))
            elif re.fullmatch(ITEM_ID, milestone.strip()) and stage.strip() in STAGES:
                result.append(("stage", f"{milestone.strip()} | {stage.strip()}"))
        elif section == "## State" and line.startswith("Activity: "):
            result.append(("activity", line.removeprefix("Activity: ")))
        elif section == "## Recent evidence" and line.startswith("- "):
            parts = [part.strip() for part in line[2:].split(" | ")]
            if len(parts) in (2, 3) and all(parts) and (len(parts) == 2 or re.fullmatch(r"commit [0-9a-f]{4,64}", parts[2])):
                result.append(("outcome", " | ".join(parts)))
    for field in ("stage", "activity"):
        if sum(kind == field for kind, _ in result) > 1:
            result = [record for record in result if record[0] != field]
    return list(dict.fromkeys(result))


def receipt_records(area: str, body: str) -> list[Record]:
    result = []
    for raw in body.splitlines():
        line = raw.strip()
        if not line.startswith("|") or not line.endswith("|"):
            continue
        row = next(csv.reader([line], delimiter="|", escapechar="\\", quoting=csv.QUOTE_NONE))
        cells = [cell.strip() for cell in row[1:-1]]
        if area == "goals" and len(cells) == 8:
            item, kind, title, parent, date, outcome, why, _ = cells
        elif area == "backlog" and len(cells) == 5:
            item, title, date, outcome, why = cells
            parent, kind = "-", "backlog"
        else:
            continue
        if re.fullmatch(r"\d{4}-\d\d-\d\d", date) and kind in {"goal", "milestone", "task", "backlog"}:
            label = f"{kind} {item} ({title})"
            if parent != "-":
                label += f" in {parent}"
            result.append(("closure", f"{label} | {outcome} | {why}"))
    return result


def records(path: str, body: str) -> list[Record]:
    """Project displayable facts, independent of file formatting and revision counters."""
    if path == "handoff.md":
        return handoff_records(body)
    receipt = RECEIPT.fullmatch(path)
    if receipt:
        return receipt_records(receipt[1], body)
    if not STRATEGY.fullmatch(path):
        return []
    item = json.loads(body)
    if path.endswith("/order.json"):
        if not isinstance(item, list) or not all(isinstance(key, str) for key in item):
            raise ValueError("Invalid strategy order")
        return [("order", f"{path.removesuffix('/order.json')} order | {', '.join(item) or 'none'}")]
    if not isinstance(item, dict) or not all(isinstance(item.get(k), str) for k in ("id", "title", "status")):
        raise ValueError("Invalid strategy item")
    context = item.get("milestoneId") or item.get("goalId")
    label = f"{item['id']} ({item['title']})"
    if context:
        label = f"{context} / {label}"
    fields = [label, item["status"]]
    for name in ("waitingOn", "reason"):
        if item.get(name):
            fields.append(item[name])
    return [("strategy", " | ".join(fields))]


def transitions(commit: str, time: str, path: str, current: list[Record], parents: Iterable[list[Record]]) -> list[Event]:
    inherited = Counter()
    for parent in parents:
        inherited |= Counter(parent)
    had_stage = any(kind == "stage" for kind, _ in inherited)
    events = []
    for record, count in Counter(current).items():
        kind, detail = record
        if kind == "activity" or (kind == "stage" and detail == "none" and not had_stage):
            continue
        for occurrence in range(inherited[record], count):
            identity = hashlib.sha256(f"{path}\0{kind}\0{detail}\0{occurrence}".encode()).hexdigest()
            events.append({"key": f"{commit}:{identity}", "source": commit, "type": kind, "time": time, "detail": detail})
    return events


def git(folder: Path, *args: str) -> str:
    command = ["git", *args]
    return subprocess.run(  # noqa: S603 - fixed Git executable and read-only subcommands
        command,
        cwd=folder,
        stdin=subprocess.DEVNULL,
        capture_output=True,
        check=True,
        encoding="utf-8",
        timeout=20,
    ).stdout


def refuse_links(root: Path, path: Path) -> None:
    """Walk lexical components below the admitted root before following any of them."""
    current = root
    for part in path.relative_to(root).parts:
        if part == "..":
            raise ValueError("Path leaves the admitted folder")
        current /= part
        try:
            info = current.lstat()
        except FileNotFoundError:
            continue
        if stat.S_ISLNK(info.st_mode) or getattr(info, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT:
            raise ValueError("Narrator requires a real file and folder")


def state_repository(repo: Path) -> tuple[Path, str]:
    inner = repo / ".legion"
    marker = inner / ".git"
    refuse_links(repo, marker)
    if marker.is_file() or marker.is_dir():
        return inner, "state/"
    if git(repo, "ls-files", "-z", "--", ".legion"):
        return repo, ".legion/state/"
    raise ValueError("Legion repository setup is incomplete")


@dataclass
class Replay:
    cursor: str
    stage: str | None
    activity: str | None
    events: list[Event]
    pending: list[Event]


def replay(repo: Path, cursor: str | None = None) -> Replay:
    folder, prefix = state_repository(repo)
    head = git(folder, "rev-parse", "--verify", "HEAD").strip()
    revision = head
    if cursor is not None and cursor != head:
        if not re.fullmatch(r"[0-9a-f]{40}|[0-9a-f]{64}", cursor):
            raise ValueError("Invalid replay cursor")
        git(folder, "merge-base", "--is-ancestor", cursor, head)
        revision = f"{cursor}..{head}"
    paths = [prefix + name for name in ("handoff.md", "goals", "backlog", "history")]
    log = "" if cursor == head else git(folder, "log", "--full-history", "--reverse", "--topo-order", "--format=%H %ct %P", revision, "--", *paths)

    @lru_cache(maxsize=512)
    def blob(path: str, oid: str) -> list[Record]:
        return records(path, git(folder, "cat-file", "blob", oid))

    @lru_cache(maxsize=8)
    def tree(commit: str) -> dict[str, str]:
        files = {}
        for entry in git(folder, "ls-tree", "-rz", commit, "--", *paths).split("\0"):
            if entry:
                header, name = entry.split("\t", 1)
                mode, _, oid = header.split()
                path = name.removeprefix(prefix)
                if mode in ("100644", "100755") and (path == "handoff.md" or RECEIPT.fullmatch(path) or STRATEGY.fullmatch(path)):
                    files[path] = oid
        return files

    events = []
    for line in log.splitlines():
        commit, seconds, *parents = line.split()
        time = datetime.fromtimestamp(int(seconds), UTC).isoformat()
        previous = [tree(parent) for parent in parents]
        for path, oid in tree(commit).items():
            old = {files[path] for files in previous if path in files}
            if oid not in old:
                events.extend(transitions(commit, time, path, blob(path, oid), (blob(path, parent_oid) for parent_oid in old)))
    handoff = tree(head).get("handoff.md")
    work = dict(blob("handoff.md", handoff)) if handoff else {}
    return Replay(head, work.get("stage"), work.get("activity"), events, events.copy() if cursor else [])


if __name__ == "__main__":
    print("Reading committed Legion history...", flush=True)
    try:
        history = replay(Path.cwd())
    except (OSError, ValueError, subprocess.SubprocessError) as error:
        sys.exit(f"Replay unavailable ({type(error).__name__}).")
    for event in history.events:
        print(f"{event['time']}  {event['source'][:12]}  {event['detail']}")
    print(f"{history.cursor[:12]}  {history.stage or 'stage unknown'}  |  Activity: {history.activity or 'unknown'}")
