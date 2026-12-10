"""Read committed evidence and live facts for one host repository."""

import hashlib
import json
import os
import re
import stat
import subprocess
from collections.abc import Iterable, Iterator
from dataclasses import dataclass
from datetime import UTC, datetime
from functools import lru_cache
from pathlib import Path

type Record = tuple[str, str]
type Event = dict[str, str]

ITEM_ID = r"\d{8}-\d{6}-[0-9a-f]{4}"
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
            elif re.fullmatch(ITEM_ID, milestone.strip()) and stage.strip():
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


def transitions(commit: str, time: str, current: list[Record], parents: Iterable[list[Record]]) -> list[Event]:
    inherited = {record for parent in parents for record in parent}
    events = []
    for kind, detail in current:
        if kind not in {"stage", "outcome"} or (kind, detail) in inherited:
            continue
        if kind == "stage" and detail == "none" and not any(k == "stage" for k, _ in inherited):
            continue
        identity = hashlib.sha256(f"{kind}\0{detail}".encode()).hexdigest()
        events.append({"key": f"{commit}:{identity}", "source": commit, "type": kind, "time": time, "detail": detail})
    return events


def command(folder: Path, *args: str, timeout: float = 20) -> str:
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
    handoff: list[Record]
    events: list[Event]
    rebuild: bool
    state_changed: bool


def replay_range(folder: Path, cursor: str | None, head: str) -> tuple[str, bool]:
    if cursor is None:
        return head, True
    try:
        git(folder, "merge-base", "--is-ancestor", cursor, head)
    except subprocess.CalledProcessError as error:
        if error.returncode == 1:
            return head, True
        # A pruned cursor needs a rebuild too. Propagate other Git failures.
        try:
            git(folder, "rev-parse", "--verify", "--quiet", f"{cursor}^{{commit}}")
        except subprocess.CalledProcessError as lookup:
            if lookup.returncode == 1:
                return head, True
        raise
    return f"{cursor}..{head}", False


def read_handoff_history(repo: Path, cursor: str | None = None) -> Replay | None:
    folder, prefix = state_repository(repo)
    head = git(folder, "rev-parse", "--verify", "HEAD").strip()
    if cursor == head:
        return None
    revision, rebuild = replay_range(folder, cursor, head)
    path = prefix + "handoff.md"
    log = git(folder, "log", "--full-history", "--reverse", "--topo-order", "--format=%H %ct %P", revision, "--", path)

    @lru_cache(maxsize=512)
    def blob(oid: str) -> list[Record]:
        return handoff_records(git(folder, "cat-file", "blob", oid))

    @lru_cache(maxsize=32)
    def handoff(commit: str) -> list[Record]:
        entry = git(folder, "ls-tree", commit, "--", path)
        header = entry.partition("\t")[0].split()
        if header and header[0] in ("100644", "100755"):
            return blob(header[2])
        return []

    events = []
    for line in log.splitlines():
        commit, seconds, *parents = line.split()
        time = datetime.fromtimestamp(int(seconds), UTC).isoformat()
        events.extend(transitions(commit, time, handoff(commit), (handoff(parent) for parent in parents)))
    # A commit elsewhere in state can change the roadmap without touching the handoff.
    state_changed = rebuild or bool(log) or bool(git(folder, "log", "-1", "--format=%H", revision, "--", prefix))
    return Replay(head, handoff(head), events, rebuild, state_changed)


TERMINAL = {"done", "failed", "stopped", "lost"}


@dataclass
class Status:
    identity: dict
    accounts: dict[str, dict]
    runs: dict[str, dict]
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


def read_status(repo: Path, previous: dict[str, dict] | None, time: str) -> Status:
    raw = json.loads(command(repo, "legion", "status", "--json"))
    if raw["warnings"] != [] or raw["settings"]["state"] != "ok":
        raise ValueError("Incomplete status")
    accounts = status_accounts(rows(raw["accounts"]))
    identity = {"repository": repo.name, "guardian": raw["repository"]["guardian"]}
    runs, events = {}, []
    for row in rows(raw["dispatches"]):
        run_id, state = text_field(row, "id"), text_field(row, "state")
        if run_id in runs or state not in TERMINAL | {"starting", "running"}:
            raise ValueError("Invalid dispatch")
        started = row["started"]
        elapsed = None
        if started is not None and state == "running":
            elapsed = max(0, int((datetime.fromisoformat(time) - datetime.fromisoformat(started)).total_seconds()))
        run = {k: row[k] for k in ("id", "task", "account", "mode", "state")}
        run.update(startedAt=started, elapsedSeconds=elapsed)
        runs[run_id] = run
        before = (previous or {}).get(run_id)
        if previous is not None and before is None:
            events.append(run_event(run, "dispatched", time))
        if previous is not None and state in TERMINAL and (before is None or before["state"] != state):
            events.append(run_event(run, state, time))
    for run_id, old in (previous or {}).items():
        if run_id not in runs:
            events.append(run_event(old, "departure", time))
    finished = sum(run["state"] in TERMINAL for run in runs.values())
    return Status(identity, accounts, runs, len(runs) - finished, finished, events)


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
