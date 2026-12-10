"""Read committed evidence and live facts for one host repository."""

import csv
import hashlib
import json
import os
import re
import stat
import subprocess
import sys
from collections import Counter
from collections.abc import Callable, Iterable, Iterator
from concurrent.futures import ThreadPoolExecutor
from contextvars import ContextVar
from dataclasses import dataclass
from datetime import UTC, datetime
from functools import lru_cache
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from time import monotonic, time
from typing import Any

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


PR_NUMBER = re.compile(r"\b(?:PRs?|pull requests?)\s*:?\s*#?\s*([1-9]\d*(?:\s*(?:[,/&]|and)\s*#?\s*[1-9]\d*)*)\b", re.IGNORECASE)
PR_URL = re.compile(r"https?://github\.com/([\w.-]+/[\w.-]+)/pull/([1-9]\d*)\b", re.IGNORECASE)


def pr_references(line: str) -> list[Record]:
    # A Markdown link's destination qualifies its number, even when its label says "PR #9".
    unlinked = re.sub(r"\[[^\]]*\]\(https?://[^)]+\)", "", line)
    numbers = [("pr", n) for group in PR_NUMBER.findall(unlinked) for n in re.findall(r"\d+", group)]
    return numbers + [("pr", f"{repo}#{n}") for repo, n in PR_URL.findall(line)]


def handoff_lines(body: str) -> Iterator[tuple[str, str]]:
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
            continue
        yield section, line


def handoff_records(body: str) -> list[Record]:
    result = []
    context = {"## Next action": [], "## Open decisions": []}
    for section, line in handoff_lines(body):
        if section in context:
            context[section].append(line)
        if section in {"## Branch", "## State"}:
            result.extend(pr_references(line))
        if section == "## State" and line.startswith("Milestone stage: "):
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
    for heading, field in (("## Next action", "nextAction"), ("## Open decisions", "openDecision")):
        value = "\n".join(context[heading]).strip()
        if value and value not in {"none", "<exact next action>"}:
            result.append((field, value))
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
        if kind in {"activity", "pr", "nextAction", "openDecision"} or (kind == "stage" and detail == "none" and not had_stage):
            continue
        for occurrence in range(inherited[record], count):
            identity = hashlib.sha256(f"{path}\0{kind}\0{detail}\0{occurrence}".encode()).hexdigest()
            events.append({"key": f"{commit}:{identity}", "source": commit, "type": kind, "time": time, "detail": detail})
    return events


# Composite reads (history, goals and PRs) share a deadline across their commands.
read_deadline: ContextVar[float | None] = ContextVar("read_deadline", default=None)


def bounded_read[T](seconds: float, reader: Callable[..., T], *args: Any, **kwargs: Any) -> T:
    token = read_deadline.set(monotonic() + seconds)
    try:
        return reader(*args, **kwargs)
    finally:
        read_deadline.reset(token)


def command(folder: Path, *args: str, timeout: float = 20) -> str:
    if (deadline := read_deadline.get()) is not None:
        timeout = min(timeout, deadline - monotonic())
        if timeout <= 0:
            raise TimeoutError("Source read timed out")
    return subprocess.run(  # noqa: S603 - fixed source executables, argv only
        list(args),
        env={**os.environ, "GH_HOST": "github.com", "GH_PROMPT_DISABLED": "1"} if args[0] == "gh" else None,
        cwd=folder,
        stdin=subprocess.DEVNULL,
        capture_output=True,
        check=True,
        encoding="utf-8",
        timeout=timeout,
    ).stdout


def git(folder: Path, *args: str) -> str:
    return command(folder, "git", *args)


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
    handoff: list[Record]
    changed_areas: set[str]
    gap: bool


def replay_range(folder: Path, cursor: str | None, head: str) -> tuple[str, bool]:
    if cursor is None or cursor == head:
        return head, False
    if not re.fullmatch(r"[0-9a-f]{40}|[0-9a-f]{64}", cursor):
        return head, True
    try:
        git(folder, "merge-base", "--is-ancestor", cursor, head)
    except subprocess.CalledProcessError as error:
        if error.returncode == 1:
            return head, True
        # A pruned commit is also a gap. Other Git failures keep the last observation.
        try:
            git(folder, "rev-parse", "--verify", "--quiet", f"{cursor}^{{commit}}")
        except subprocess.CalledProcessError as lookup:
            if lookup.returncode == 1:
                return head, True
        raise
    return f"{cursor}..{head}", False


def replay(repo: Path, cursor: str | None = None, *, listed_reports: dict[str, str] | None = None) -> Replay:
    folder, prefix = state_repository(repo)
    head = git(folder, "rev-parse", "--verify", "HEAD").strip()
    revision, gap = replay_range(folder, cursor, head)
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
    changed_areas = set()
    for line in log.splitlines():
        commit, seconds, *parents = line.split()
        time = datetime.fromtimestamp(int(seconds), UTC).isoformat()
        previous = [tree(parent) for parent in parents]
        current_tree = tree(commit)
        for path in set(current_tree).union(*previous):
            if STRATEGY.fullmatch(path) and all(parent.get(path) != current_tree.get(path) for parent in previous):
                changed_areas.add(path.split("/", 1)[0])
        for path, oid in current_tree.items():
            old = {files[path] for files in previous if path in files}
            if oid not in old:
                events.extend(transitions(commit, time, path, blob(path, oid), (blob(path, parent_oid) for parent_oid in old)))
    handoff = tree(head).get("handoff.md")
    current = blob("handoff.md", handoff) if handoff else []
    work = dict(current)
    events = receipt_events(repo, events, listed_reports or {})
    return Replay(head, work.get("stage"), work.get("activity"), events, events.copy() if cursor and not gap else [], current, changed_areas, gap)


SUMMARY_UNAVAILABLE = "summary unavailable"
TERMINAL = {"done", "failed", "stopped", "lost"}
# Use the dispatch exchange's published report size limit. Keep the body private.
MAX_REPORT_BYTES = 8 * 1024 * 1024
SECRET = re.compile(
    r"(?i)-----BEGIN |\bbearer\s+|(?:api[-_ ]?key|access[-_ ]?key|private[-_ ]?key|token|password|passwd|secret|authorization)[\"']?\s*[:=]"
    r"|\b(?:gh[pousr]_|github_pat_|sk-|xox[baprs]-|eyJ[\w-]+\.eyJ)"
)
LOCAL_PATH = re.compile(r"file:/|[a-zA-Z]:[/\\]|\\\\|(?<![\w.])[/\\]|~[/\\]")


def redact_summary(lines: list[str]) -> str:
    clean = []
    private_block = False
    for line in lines:
        private_block |= "-----BEGIN " in line
        if private_block or SECRET.search(line):
            clean.append("[redacted]")
        else:
            path = LOCAL_PATH.search(line)
            clean.append(line[: path.start()] + "[path]" if path else line)
        if "-----END " in line:
            private_block = False
    return "\n".join(clean).encode("utf-8")[:1024].decode("utf-8", "ignore")


def literal_summary(stream: Iterator[str]) -> str:
    if next(stream, "").rstrip("\n") != "## Summary":
        return SUMMARY_UNAVAILABLE
    summary = []
    for line in stream:
        if re.match(r"^#{1,6}\s", line):
            break
        if line.strip():
            summary.append(line.rstrip("\n"))
            if len(summary) > 2:
                return SUMMARY_UNAVAILABLE
    if not summary:
        return SUMMARY_UNAVAILABLE
    if any(re.match(r"^[\s*#>-]*decision:", line, re.IGNORECASE) for line in summary):
        verdict = summary[0]
        if verdict not in {"Decision: accepted", "Decision: not accepted"} or len(summary) != 2:
            return SUMMARY_UNAVAILABLE
        final = ""
        for line in stream:
            if line.strip():
                final = line.strip()
        decision = final.casefold().rstrip(".").removeprefix("decision: ").removeprefix("verdict: ")
        if decision != verdict.removeprefix("Decision: "):
            return SUMMARY_UNAVAILABLE
    return redact_summary(summary)


def report_summary(repo: Path, filename: str) -> str:
    """The caller has already attributed this exact path to a run."""
    path = repo / filename
    name = path.name.casefold()
    if name in {"stdout.tail", "stderr.tail"} or name.endswith((".member-stdout", ".member-stderr")):
        return SUMMARY_UNAVAILABLE
    try:
        refuse_links(Path(path.anchor), path)
        info = path.lstat()
        if stat.S_ISREG(info.st_mode) and info.st_size <= MAX_REPORT_BYTES:
            with path.open(encoding="utf-8") as stream:
                return literal_summary(stream)
    except (OSError, ValueError):
        return SUMMARY_UNAVAILABLE
    return SUMMARY_UNAVAILABLE


FALLBACK = re.compile(r"""(?:^collected (?:the )?fallback\b|\bfallback:)[ :]*(?:`([^`]+)`|"([^"]+)"|([^`"]+)$)""", re.IGNORECASE)


def dispatch_evidence(detail: str) -> tuple[str, str] | None:
    parts = detail.split(" | ")
    reference = parts[0]
    run = reference.removeprefix("dispatch ")
    if len(parts) < 2 or not re.fullmatch(r"[\w.-]+", run) or (reference == run and re.fullmatch(ITEM_ID, run)):
        return None
    return run, parts[1]


def named_fallback(outcome: str) -> str | None:
    matches = FALLBACK.findall(outcome)
    if len(matches) != 1:
        return None
    quoted, double_quoted, plain = matches[0]
    return quoted or double_quoted or plain.strip().rstrip(".,;")


def admitted_summary(repo: Path, report: str | None, fallbacks: set[str]) -> str:
    if len(fallbacks) == 1:
        summary = report_summary(repo, next(iter(fallbacks)))
        if summary != SUMMARY_UNAVAILABLE:
            return summary
    return report_summary(repo, report) if report else SUMMARY_UNAVAILABLE


def receipt_events(repo: Path, events: list[Event], listed_reports: dict[str, str]) -> list[Event]:
    for event in events:
        if event["type"] != "outcome" or not (dispatch := dispatch_evidence(event["detail"])):
            continue
        run, outcome = dispatch
        if re.match(r"collected\b", outcome, re.IGNORECASE):
            filename = named_fallback(outcome)
            event["dispatch"] = run
            event["summary"] = admitted_summary(repo, listed_reports.get(run), {filename} if filename else set())
    return events


@dataclass
class Status:
    identity: dict
    accounts: dict[str, dict]
    runs: dict[str, dict]
    reports: dict[str, str]
    active: int
    finished_open: int
    events: list[Event]


def rows(value: object) -> list[dict]:
    if not isinstance(value, list) or not all(isinstance(row, dict) for row in value):
        raise ValueError("Incomplete source rows")
    return value


def text_field(row: dict, key: str) -> str:
    value = row[key]
    if not isinstance(value, str) or not value:
        raise ValueError(f"Invalid {key}")
    return value


def run_event(run: dict, kind: str, time: str) -> Event:
    label = run["task"] or run["id"]
    detail = "left open list" if kind == "departure" else kind
    return {"source": run["id"], "key": f"{run['id']}:{kind}", "time": time, "type": kind, "detail": f"{label} · {detail}"}


def status_accounts(raw: list[dict]) -> dict[str, dict]:
    accounts = {}
    for account in raw:
        key = text_field(account, "id")
        if key in accounts:
            raise ValueError("Duplicate account")
        placement = text_field(account, "placement")
        login = account.get("config_dir") if placement == "local" else None
        accounts[key] = {"tool": text_field(account, "tool"), "placement": placement, "config_dir": login if isinstance(login, str) and login else None}
    return accounts


def read_status(repo: Path, previous: dict[str, dict] | None, time: str, *, handoff: Iterable[Record] = ()) -> Status:
    raw = json.loads(command(repo, "legion", "status", "--json"))
    if raw["warnings"] != [] or raw["settings"]["state"] != "ok":
        raise ValueError("Incomplete status")
    accounts = status_accounts(rows(raw["accounts"]))
    identity = {"repository": repo.name, "guardian": raw["repository"]["guardian"]}
    runs, reports, events = {}, {}, []
    for row in rows(raw["dispatches"]):
        run_id, state = text_field(row, "id"), text_field(row, "state")
        if run_id in runs or state not in TERMINAL | {"starting", "running"}:
            raise ValueError("Invalid dispatch")
        report = text_field(row, "report")
        started = row["started"]
        elapsed = None
        if started is not None and state == "running":
            elapsed = max(0, int((datetime.fromisoformat(time) - datetime.fromisoformat(started)).total_seconds()))
        run = {k: row[k] for k in ("id", "task", "account", "mode", "state")}
        run.update(startedAt=started, elapsedSeconds=elapsed)
        runs[run_id], reports[run_id] = run, report

    fallbacks: dict[str, set[str]] = {}
    for kind, detail in handoff:
        if kind == "outcome" and (dispatch := dispatch_evidence(detail)) and (path := named_fallback(dispatch[1])):
            fallbacks.setdefault(dispatch[0], set()).add(path)
    for run_id, run in runs.items():
        state = run["state"]
        before = (previous or {}).get(run_id)
        if previous is not None and before is None:
            events.append(run_event(run, "dispatched", time))
        if state in TERMINAL:
            summary = before.get("summary") if before and before["state"] == state else None
            if summary in (None, SUMMARY_UNAVAILABLE):
                summary = admitted_summary(repo, reports[run_id], fallbacks.get(run_id, set()))
            run["summary"] = summary
            if previous is not None and (before is None or before["state"] != state):
                events.append({**run_event(run, state, time), "summary": run["summary"]})
    for run_id, old in (previous or {}).items():
        if run_id not in runs:
            events.append(run_event(old, "departure", time))
    finished = sum(run["state"] in TERMINAL for run in runs.values())
    return Status(identity, accounts, runs, reports, len(runs) - finished, finished, events)


def strategy(repo: Path, *args: str) -> dict:
    data = json.loads(command(repo, "legion", *args, "--json"))
    if data["problems"] != []:
        raise ValueError("Incomplete strategy")
    return data


def roadmap_item(item: dict) -> dict:
    return {**{key: text_field(item, key) for key in ("id", "title", "status")}, "waitingOn": item.get("waitingOn")}


def read_goals(repo: Path) -> tuple[int, list[dict]]:
    data = strategy(repo, "goals", "list")
    roadmap = []
    for listed in rows(data["goals"]):
        goal = listed
        if goal.get("milestones") is None:
            key = text_field(goal, "id")
            goal = strategy(repo, "goals", "show", key)["goal"]
            if goal["id"] != key:
                raise ValueError("Goal detail does not match")
        milestones = [{**roadmap_item(m), "tasks": [roadmap_item(t) for t in rows(m["tasks"])]} for m in rows(goal["milestones"])]
        roadmap.append({**roadmap_item(goal), "milestones": milestones})
    if len(roadmap) != data["counts"]["goal"]:
        raise ValueError("Incomplete goal list")
    return len(roadmap), roadmap


def read_backlog(repo: Path) -> int:
    count = strategy(repo, "backlog", "list")["counts"]["backlog"]
    if type(count) is not int or count < 0:
        raise ValueError("Invalid backlog count")
    return count


def read_limits(repo: Path, accounts: list[str]) -> list[dict]:
    if not accounts:
        return []
    ids = [arg for account in accounts for arg in ("--id", account)]
    readings = rows(json.loads(command(repo, "legion", "limits", *ids, "--json", timeout=10 + 6 * len(accounts))))
    if [r["account"] for r in readings] != accounts:
        raise ValueError("Incomplete account limits")
    usage = []
    for reading in readings:
        observed = reading["observed_at"]
        windows = []
        for row in rows(reading["rows"]):
            percent = re.fullmatch(r"(\d+)%", row["used"])
            windows.append({"window": row["window"], "usedPercent": int(percent[1]) if percent else None, "resetAt": row["reset_at"]})
        item = {k: reading[k] for k in ("account", "running", "state", "reason")}
        usage.append({**item, "observedAt": datetime.fromtimestamp(observed, UTC).isoformat() if observed is not None else None, "resetAt": reading.get("reset_at"), "windows": windows})
    return usage


def github_target(repo: Path) -> str:
    remotes = git(repo, "remote").splitlines()
    targets = {}
    for remote in ("upstream", "origin"):
        if remote in remotes:
            url = git(repo, "remote", "get-url", "--all", remote).strip()
            match = re.fullmatch(r"(?:https?://github\.com/|ssh://git@github\.com/|git@github\.com:)([\w.-]+/[\w.-]+?)(?:\.git)?/?", url, re.IGNORECASE | re.ASCII)
            if not match or any(part in {".", ".."} for part in match[1].split("/")):
                raise ValueError("Unknown GitHub upstream")
            targets[remote] = match[1]
    if not targets:
        raise ValueError("Missing GitHub upstream")
    return next(iter(targets.values()))


def read_prs(repo: Path, references: list[Record]) -> tuple[list[dict], list[dict]]:
    refs = [value for kind, value in references if kind == "pr"]
    if not refs:
        return [], []
    target = github_target(repo)
    numbers = []
    for ref in refs:
        owner_repo, _, digits = ref.rpartition("#")
        if not owner_repo or owner_repo.casefold() == target.casefold():
            numbers.append(int(digits))
    prs, checks = [], []
    for number in sorted(set(numbers)):
        fields = "number,title,state,headRefOid,statusCheckRollup"
        raw = json.loads(command(repo, "gh", "pr", "view", str(number), "--repo", target, "--json", fields))
        head = text_field(raw, "headRefOid")
        if raw["number"] != number or not re.fullmatch(r"[a-fA-F0-9]{40}|[a-fA-F0-9]{64}", head):
            raise ValueError("Unconfirmed pull request head")
        prs.append({"number": number, "headRefOid": head, "state": text_field(raw, "state"), "title": raw["title"]})
        for check in rows(raw["statusCheckRollup"]):
            name = check.get("name") or check.get("context")
            state = check.get("conclusion") or check.get("status") or check.get("state")
            if not name or not state:
                raise ValueError("Incomplete check")
            checks.append({"pr": number, "headRefOid": head, "name": name, "state": state})
    return prs, checks


def route(path: str, page: Path, data: Path) -> tuple[Path, str] | None:
    """Select a public resource by its exact request target."""
    if path == "/":
        return page, "text/html; charset=utf-8"
    if path == "/data.json":
        return data, "application/json"
    return None


@dataclass
class Config:
    port: int = 8765
    account: str | None = None
    diagnostic: str | None = None


def read_config(repo: Path) -> Config:
    path = repo / ".legion/temp/narrator/config.json"
    port = 8765
    try:
        refuse_links(repo, path)
        config = json.loads(path.read_text(encoding="utf-8"))
        candidate = config.get("port", port)
        if type(candidate) is not int or not 0 <= candidate <= 65535:
            raise ValueError("Invalid port")
        port = candidate
        provider = config.get("provider", "claude" if "account" in config or "model" in config else "none")
        if provider == "none":
            return Config(port)
        account = config.get("account")
        if provider == "claude" and not account:
            return Config(port, diagnostic="Set account in the Narrator configuration to use Claude. Using metrics only.")
        if provider != "claude" or config.get("model", "haiku") != "haiku" or not isinstance(account, str) or not account.strip():
            raise ValueError("Invalid provider selection")
        return Config(port, account)
    except FileNotFoundError:
        return Config()
    except (ValueError, AttributeError, OSError, RecursionError):
        return Config(port, diagnostic="Invalid Narrator configuration. Using metrics only.")


def serve(repo: Path) -> None:
    from snapshot import Watcher  # noqa: PLC0415 - snapshot uses this module's source readers.

    page = Path(__file__).with_name("assets") / "index.html"
    data = repo / ".legion/temp/narrator/data.json"

    class Handler(BaseHTTPRequestHandler):
        def do_GET(self) -> None:
            resource = route(self.path, page, data)
            if resource is None:
                self.send_error(404)
                return
            path, content_type = resource
            try:
                if path == data:
                    refuse_links(repo, path)
                body = path.read_bytes()
            except (OSError, ValueError):
                self.send_error(503)
                return
            self.send_response(200)
            self.send_header("Content-Type", content_type)
            self.send_header("Cache-Control", "no-store")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, format: str, *args: object) -> None:
            pass  # Periodic browser refreshes should leave the operator's console quiet.

    config = read_config(repo)
    with ThreadingHTTPServer(("127.0.0.1", config.port), Handler) as server, ThreadPoolExecutor(max_workers=7) as pool:
        watcher = Watcher(repo, pool, config)
        server.timeout = 0.25
        mode = "narration requested" if config.account else "metrics only"
        print(f"Watching {repo.name} · {mode} · http://127.0.0.1:{server.server_port}/", flush=True)
        try:
            while True:
                watcher.step(time())
                server.handle_request()
        except KeyboardInterrupt:
            print("Stopping watcher. Finishing active reads.", flush=True)
    print("Watcher stopped.")


if __name__ == "__main__":
    try:
        serve(Path.cwd())
    except (OSError, ValueError) as error:
        sys.exit(f"Watcher could not start or publish ({type(error).__name__}).")
