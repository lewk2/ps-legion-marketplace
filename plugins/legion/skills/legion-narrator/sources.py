"""Read the current handoff and live facts for one host repository."""

import json
import os
import re
import stat
import subprocess
from codecs import BOM_UTF8
from collections.abc import Callable, Iterator
from dataclasses import dataclass
from datetime import UTC, datetime
from functools import cache
from pathlib import Path

type Record = tuple[str, str]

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
        if section == "## State" and line.startswith("Activity: "):
            result.append(("activity", line.removeprefix("Activity: ")))
    for heading, field in (("## Next action", "nextAction"), ("## Open decisions", "openDecision")):
        value = "\n".join(context[heading]).strip()
        if value and value not in {"none", "<exact next action>"}:
            result.append((field, value))
    if sum(kind == "activity" for kind, _ in result) > 1:
        result = [record for record in result if record[0] != "activity"]
    return list(dict.fromkeys(result))


def command(folder: Path, *args: str, timeout: float = 20) -> str:
    env = None
    if args[0] == "gh":
        env = {**os.environ, "GH_HOST": "github.com", "GH_PROMPT_DISABLED": "1"}
    elif args[0] == "git":
        overrides = {"GIT_DIR", "GIT_WORK_TREE", "GIT_COMMON_DIR", "GIT_INDEX_FILE", "GIT_PREFIX"}
        env = {key: value for key, value in os.environ.items() if key not in overrides}
    return subprocess.run(  # noqa: S603 - fixed source executables, argv only
        list(args),
        env=env,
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


def read_handoff(repo: Path, guardian: str | None, cursor: str | None) -> tuple[str, list[Record]] | None:
    folder, prefix = state_repository(repo)
    entry = git(folder, "ls-tree", "HEAD", "--", prefix.rstrip("/"))
    tree = entry.partition("\t")[0].split()
    if tree and tree[1] != "tree":
        raise ValueError("Invalid state tree")
    state = tree[2] if tree else ""
    if state == cursor:
        return None
    if state and guardian is not None:
        if not re.fullmatch(r"[a-z][a-z0-9-]*", guardian):
            raise ValueError("Invalid Guardian ID")
        entry = git(folder, "ls-tree", state, "--", f"handoff/{guardian}.md")
        handoff = entry.partition("\t")[0].split()
        if handoff and handoff[0] in ("100644", "100755"):
            return state, handoff_records(git(folder, "cat-file", "blob", handoff[2]))
    return state, []


TERMINAL = {"done", "failed", "stopped", "lost"}


@dataclass
class Status:
    identity: dict
    accounts: dict[str, dict]
    runs: list[dict]
    recent: list[dict]
    active: int
    finished_open: int


def rows(value: object) -> list[dict]:
    if not isinstance(value, list) or not all(isinstance(row, dict) for row in value):
        raise ValueError("Incomplete source rows")
    return value


def text_field(row: dict, key: str) -> str:
    value = row[key]
    if not isinstance(value, str) or not value:
        raise ValueError(f"Invalid {key}")
    return value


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


CREDENTIAL = re.compile(
    r"(?i)-----BEGIN |\bbearer\s+|(?:api[-_ ]?key|access[-_ ]?key|private[-_ ]?key|token|password|passwd|secret|authorization)[\"']?\s*[:=]"
    r"|\b(?:gh[pousr]_|github_pat_|sk-|xox[baprs]-|eyJ[\w-]+\.eyJ)"
)
PATH_START = re.compile(r"file:/|[a-zA-Z]:[/\\]|\\\\|(?<![\w.])[/\\]|~[/\\]")


def redact(text: str) -> str:
    if CREDENTIAL.search(text):
        return "[redacted]"
    path = PATH_START.search(text)
    if path:
        text = text[: path.start()] + "[path]"
    return text.encode("utf-8")[:1024].decode("utf-8", "ignore")


def run_fields(row: dict) -> dict:
    run: dict[str, str | None] = {key: text_field(row, key) for key in ("id", "account", "mode", "state")}
    for key in ("task", "intent"):
        value = row.get(key)
        run[key] = redact(value) if isinstance(value, str) and value.strip() else None
    return run


def linked_worktrees(repo: Path) -> list[Path]:
    try:
        listing = git(repo, "worktree", "list", "--porcelain", "-z")
    except (OSError, ValueError, subprocess.SubprocessError):
        return []
    roots = []
    for record in listing.split("\0\0"):
        first, *attrs = record.split("\0")
        if first.startswith("worktree ") and not any(attr == "bare" or attr.startswith("prunable") for attr in attrs):
            roots.append(Path(first.removeprefix("worktree ")))
    return roots


REPORT_PREFIX = 8192
HEADING = re.compile(rb"^#{1,6}[ \t]")


def report_admission(repo: Path) -> Callable[[Path], bool]:
    worktrees = cache(lambda: linked_worktrees(repo))

    @cache
    def git_dirs(root: Path) -> tuple[Path, Path] | None:
        try:
            refuse_links(root, root / ".git")
            top, common = git(root, "rev-parse", "--path-format=absolute", "--show-toplevel", "--git-common-dir").splitlines()
            return Path(top).resolve(strict=True), Path(common).resolve(strict=True)
        except (OSError, ValueError, subprocess.SubprocessError):
            return None

    def admitted(path: Path) -> bool:
        if not path.is_absolute() or ".." in path.parts:
            return False
        root = repo
        if not path.is_relative_to(repo):
            root = next((tree for tree in worktrees() if path.is_relative_to(tree)), None)
            if root is None:
                return False
        refuse_links(repo if root == repo else Path(path.anchor), path)
        if root != repo:
            checkout, main = git_dirs(root), git_dirs(repo)
            if not checkout or not main or checkout != (root, main[1]):
                return False
        return path.resolve(strict=True).is_relative_to(root)

    return admitted


def report_summary(path: Path, admitted: Callable[[Path], bool]) -> str | None:
    """Read only a report's leading Summary section from an admitted regular file."""
    try:
        if not admitted(path):
            return None
        info = path.lstat()
        if not stat.S_ISREG(info.st_mode):
            return None
        flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_NONBLOCK", 0) | getattr(os, "O_BINARY", 0)
        with open(path, "rb", opener=lambda name, _: os.open(name, flags)) as stream:
            opened = os.fstat(stream.fileno())
            if not stat.S_ISREG(opened.st_mode) or not os.path.samestat(info, opened):
                return None
            body = stream.read(REPORT_PREFIX + 1)
        truncated = len(body) > REPORT_PREFIX
        lines = body[:REPORT_PREFIX].removeprefix(BOM_UTF8).splitlines()
        if truncated:
            lines.pop()  # A partial line cannot terminate the Summary.
        if not lines or lines[0].rstrip() != b"## Summary":
            return None
        summary = []
        for line in lines[1:]:
            if HEADING.match(line):
                break
            if line.strip():
                summary.append(line.strip())
        else:
            if truncated:
                return None
        if 1 <= len(summary) <= 2:
            return redact(b"\n".join(summary).decode("utf-8"))
    except (OSError, ValueError):
        pass
    return None


def read_status(repo: Path, time: str) -> Status:
    raw = json.loads(command(repo, "legion", "status", "--json"))
    if raw["warnings"] != [] or raw["settings"]["state"] != "ok":
        raise ValueError("Incomplete status")
    accounts = status_accounts(rows(raw["accounts"]))
    identity = {"repository": repo.name, "guardian": raw["repository"]["guardian"]}
    runs = {}
    for row in rows(raw["dispatches"]):
        run_id, state = text_field(row, "id"), text_field(row, "state")
        if run_id in runs or state not in TERMINAL | {"starting", "running"}:
            raise ValueError("Invalid dispatch")
        started = row["started"]
        elapsed = None
        if started is not None and state == "running":
            elapsed = max(0, int((datetime.fromisoformat(time) - datetime.fromisoformat(started)).total_seconds()))
        run = run_fields(row)
        run.update(startedAt=started, elapsedSeconds=elapsed)
        runs[run_id] = run
    finished = sum(run["state"] in TERMINAL for run in runs.values())
    recent = []
    recent_ids = set()
    admit_report = report_admission(repo)
    for row in rows(raw["recent_dispatches"]):
        run_id = text_field(row, "id")
        if run_id in recent_ids:
            raise ValueError("Duplicate closed dispatch")
        recent_ids.add(run_id)
        # The dispatch can close between the two journal queries.
        if run_id in runs:
            continue
        run = run_fields(row)
        if run["state"] not in TERMINAL:
            raise ValueError("Invalid closed dispatch")
        ended = text_field(row, "ended")
        if datetime.fromisoformat(ended).tzinfo is None:
            raise ValueError("Invalid closed dispatch time")
        report = row.get("report")
        summary = report_summary(Path(report), admit_report) if isinstance(report, str) and report else None
        recent.append({**run, "endedAt": ended, "summary": summary})
    return Status(identity, accounts, list(runs.values()), recent, len(runs) - finished, finished)


def strategy(repo: Path, *args: str) -> dict:
    data = json.loads(command(repo, "legion", *args, "--json"))
    if data["problems"] != []:
        raise ValueError("Incomplete strategy")
    return data


def roadmap_item(item: dict) -> dict:
    return {**{key: text_field(item, key) for key in ("id", "title", "status")}, "waitingOn": item.get("waitingOn")}


def read_goals(repo: Path) -> tuple[int, list[dict], dict]:
    data = strategy(repo, "goals", "list")
    goals = rows(data["goals"])
    roadmap = []
    for goal in goals:
        milestones = []
        for row in rows(goal["milestones"]):
            milestones.append({**roadmap_item(row), "tasks": [roadmap_item(t) for t in rows(row["tasks"])]})
        roadmap.append({**roadmap_item(goal), "milestones": milestones})
    if len(roadmap) != data["counts"]["goal"]:
        raise ValueError("Incomplete goal list")
    # Match the strategy summary's current item at each level in the returned order.
    current_states = ("active", "waiting")
    goal = next((item for item in goals if item["status"] in current_states), None)
    candidates = goal["milestones"] if goal is not None else []
    milestone = next((item for item in candidates if item["status"] in current_states), None)
    stage = milestone.get("stage") if milestone is not None else None
    current = {"milestoneId": milestone["id"] if milestone is not None else None, "stage": stage if isinstance(stage, str) and stage.strip() else None}
    return len(roadmap), roadmap, current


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
    remote = "upstream" if "upstream" in remotes else "origin"
    if remote not in remotes:
        raise ValueError("Missing GitHub upstream")
    url = git(repo, "remote", "get-url", "--all", remote).strip()
    match = re.fullmatch(r"(?:https?://github\.com/|ssh://git@github\.com/|git@github\.com:)([\w.-]+/[\w.-]+?)(?:\.git)?/?", url, re.IGNORECASE | re.ASCII)
    if not match or any(part in {".", ".."} for part in match[1].split("/")):
        raise ValueError("Unknown GitHub upstream")
    return match[1]


def read_prs(repo: Path, refs: set[str]) -> list[dict]:
    if not refs:
        return []
    target = github_target(repo)
    numbers = []
    for ref in refs:
        owner_repo, _, digits = ref.rpartition("#")
        if not owner_repo or owner_repo.casefold() == target.casefold():
            numbers.append(int(digits))
    prs = []
    for number in sorted(set(numbers)):
        fields = "number,title,state,headRefOid,statusCheckRollup"
        raw = json.loads(command(repo, "gh", "pr", "view", str(number), "--repo", target, "--json", fields))
        head = text_field(raw, "headRefOid")
        if raw["number"] != number or not re.fullmatch(r"[a-fA-F0-9]{40}|[a-fA-F0-9]{64}", head):
            raise ValueError("Unconfirmed pull request head")
        checks = []
        for check in rows(raw["statusCheckRollup"]):
            name = check.get("name") or check.get("context")
            state = check.get("conclusion") or check.get("status") or check.get("state")
            if not name or not state:
                raise ValueError("Incomplete check")
            checks.append({"name": name, "state": state})
        prs.append({"number": number, "headRefOid": head, "state": text_field(raw, "state"), "title": raw["title"], "checks": checks})
    return prs
