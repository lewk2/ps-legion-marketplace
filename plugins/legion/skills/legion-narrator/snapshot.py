"""Poll independent sources and publish the host's restartable metrics snapshot."""

import json
import math
import subprocess
from collections.abc import Callable
from concurrent.futures import Executor, Future
from datetime import UTC, datetime
from pathlib import Path
from tempfile import NamedTemporaryFile
from typing import Any

import narration
import watch

INTERVAL = {"git": 5, "status": 5, "goals": 60, "backlog": 60, "github": 60, "usage": 300}
READ_ERRORS = (OSError, subprocess.SubprocessError, ValueError, KeyError, TypeError, IndexError, OverflowError, AttributeError, RecursionError)
RECENT_LIMIT = 50


def stamp(now: float) -> str:
    return datetime.fromtimestamp(now, UTC).isoformat()


def health(state: str = "unavailable", observed: str | None = None) -> dict:
    return {"state": state, "observedAt": observed}


def atomic_json(path: Path, value: dict) -> None:
    temp = None
    try:
        with NamedTemporaryFile(mode="w", encoding="utf-8", dir=path.parent, delete=False) as stream:
            temp = Path(stream.name)
            json.dump(value, stream, separators=(",", ":"), allow_nan=False)
        temp.replace(path)
    finally:
        if temp:
            temp.unlink(missing_ok=True)


def empty_state(repo: Path) -> dict:
    return {
        "cursor": None,
        "handoff": [],
        "reports": {},
        "accounts": None,
        "runs": None,
        "identity": {"repository": repo.name, "guardian": None},
        "counts": dict.fromkeys(("activeRuns", "finishedOpen", "openGoals", "backlog")),
        "roadmap": [],
        "usage": [],
        "pr": [],
        "checks": [],
        "sourceHealth": {name: health() for name in INTERVAL},
        "seen": {"git": [], "status": []},
        "recent": [],
        "pending": [],
        "lastCall": None,
        "narrative": dict.fromkeys(("whatHappened", "whatNext", "waitingOnOwner")),
        "narratedThrough": None,
        "narratedAt": None,
    }


def check_observations(state: dict) -> None:
    # These collections are consumed before a fresh observation can replace them.
    if state["cursor"] is not None and not isinstance(state["cursor"], str):
        raise TypeError("Invalid checkpoint cursor")
    last_call = state["lastCall"]
    if last_call is not None and (type(last_call) not in (int, float) or not math.isfinite(last_call)):
        raise ValueError("Invalid checkpoint call time")
    for name in ("runs", "accounts"):
        if state[name] is not None:
            watch.rows(list(state[name].values()))
    for name in ("recent", "pending"):
        for event in watch.rows(state[name]):
            for key in ("key", "type", "time", "source", "detail"):
                watch.text_field(event, key)
    for goal in watch.rows(state["roadmap"]):
        for milestone in watch.rows(goal["milestones"]):
            watch.text_field(milestone, "id")
            watch.rows(milestone["tasks"])
    for key, value in state["handoff"]:
        if not isinstance(key, str) or not isinstance(value, str):
            raise TypeError("Invalid checkpoint handoff")
    if not all(isinstance(k, str) for source in ("git", "status") for k in state["seen"][source]):
        raise ValueError("Invalid checkpoint event keys")


def mark_usage_stale(rows: list[dict]) -> None:
    for row in rows:
        if row["state"] == "current":
            row["state"] = "stale"


def load_state(repo: Path, path: Path) -> tuple[dict, bool]:
    initial = empty_state(repo)
    try:
        saved = json.loads(path.read_text(encoding="utf-8"))
        # Restore only the checkpoint fields. Running jobs belong to this process.
        state = {k: saved[k] for k in initial}
        if any(v is not None and not isinstance(state[k], type(v)) for k, v in initial.items()):
            raise ValueError("Invalid checkpoint")
        check_observations(state)
        mark_usage_stale(state["usage"])
        for name in INTERVAL:
            source = state["sourceHealth"][name]
            if source["observedAt"] is not None:
                source["state"] = "stale"
        return state, False
    except FileNotFoundError:
        return initial, False
    except READ_ERRORS:
        return initial, True


class Watcher:
    def __init__(self, repo: Path, pool: Executor, config: watch.Config | None = None) -> None:
        self.repo = repo.resolve()
        self.pool = pool
        self.folder = self.repo / ".legion/temp/narrator"
        for name in ("state.json", "data.json"):
            watch.refuse_links(self.repo, self.folder / name)
        self.folder.mkdir(parents=True, exist_ok=True)
        self.state, self.gap = load_state(self.repo, self.folder / "state.json")
        self.seen = {source: set(self.state["seen"][source]) for source in ("git", "status")}
        self.jobs: dict[str, Future] = {}
        self.obsolete: set[str] = set()
        self.due = dict.fromkeys(INTERVAL, 0.0)
        self.next_publish = 0.0
        config = config or watch.read_config(self.repo)
        self.account = config.account
        self.login: Path | None = None
        self.pending_key: str | None = None
        self.ready_at = 0.0
        self.through: str | None = None
        self.state["sourceHealth"]["narrator"] = health("unavailable" if self.account or config.diagnostic else "idle", self.state["narratedAt"])
        if config.diagnostic:
            print(config.diagnostic, flush=True)

    def refresh(self, name: str) -> None:
        self.due[name] = 0
        if name in self.jobs:
            self.obsolete.add(name)

    def replace_targets(self, name: str, targets: list) -> None:
        self.refresh(name)
        self.state["sourceHealth"][name] = health("unavailable" if targets else "idle")

    def record(self, source: str, events: list[watch.Event], pending: list[watch.Event]) -> None:
        seen = self.seen[source]
        fresh = [e for e in events if e["key"] not in seen]
        if not fresh:
            return
        self.state["pending"].extend(e for e in pending if e["key"] not in seen)
        seen.update(e["key"] for e in fresh)
        self.state["seen"][source].extend(e["key"] for e in fresh)
        recent = [{**e, "detail": e["detail"][:512]} for e in reversed(fresh)]
        recent.extend(self.state["recent"])
        self.state["recent"] = sorted(recent, key=lambda e: e["time"], reverse=True)[:RECENT_LIMIT]

    def record_gap(self, reason: str, time: str) -> None:
        self.record("git", [{"key": f"replay-gap:{time}", "time": time, "type": "replay-gap", "detail": reason, "source": "git"}], [])

    def apply_git(self, result: watch.Replay, time: str) -> None:
        s = self.state
        old_work = dict(s["handoff"])
        new_work = dict(result.handoff)
        if self.login and (result.gap or any(old_work.get(k) != new_work.get(k) for k in ("stage", "activity", "nextAction", "openDecision"))):
            if "narrator" in self.jobs:
                self.obsolete.add("narrator")
            if s["narratedAt"]:
                s["sourceHealth"]["narrator"] = health("stale", s["narratedAt"])
        if result.gap:
            # Drop facts from the abandoned history. Pending dispatch observations survive.
            reachable = {e["key"] for e in result.events}
            old = self.seen["git"]
            s["pending"] = [e for e in s["pending"] if e["key"] not in old or e["key"] in reachable]
            s["recent"] = [e for e in s["recent"] if e["key"] not in old]
            old.clear()
            s["seen"]["git"] = []
            self.record_gap("Replay gap: saved commit is unreachable. Rebuilt reachable history.", time)
        old_refs = {v for k, v in s["handoff"] if k == "pr"}
        refs = {v for k, v in result.handoff if k == "pr"}
        if old_refs != refs or s["cursor"] is None:
            self.replace_targets("github", sorted(refs))
            s["pr"], s["checks"] = [], []
        if s["cursor"] is not None:
            for area in result.changed_areas:
                self.refresh(area)
        s.update(cursor=result.cursor, handoff=result.handoff)
        self.record("git", result.events, result.pending)

    def apply_status(self, result: watch.Status) -> None:
        s = self.state
        if s["accounts"] is None or list(result.accounts) != list(s["accounts"]):
            self.replace_targets("usage", list(result.accounts))
            s["usage"] = [u for u in s["usage"] if u["account"] in result.accounts]
        if self.account:
            self.select_login(result.accounts)
        s.update(identity=result.identity, accounts=result.accounts, runs=result.runs, reports=result.reports)
        s["counts"].update(activeRuns=result.active, finishedOpen=result.finished_open)
        self.record("status", result.events, result.events)

    def select_login(self, accounts: dict) -> None:
        row = accounts.get(self.account, {})
        login = None
        if row.get("tool") == "claude" and row.get("placement") == "local" and row.get("config_dir"):
            try:
                candidate = Path(row["config_dir"]).expanduser()
                if candidate.is_absolute() and candidate.is_dir():
                    login = candidate
            except (OSError, RuntimeError):
                pass
        if login != self.login and "narrator" in self.jobs:
            self.obsolete.add("narrator")
        if login != self.login or (login is None and self.state["sourceHealth"]["status"]["state"] != "current"):
            last = self.state["narratedAt"]
            state = "stale" if last else "idle"
            if login is None:
                state = "unavailable"
                print("Narrator needs a local Claude account with an available login directory. Using metrics only.", flush=True)
            self.state["sourceHealth"]["narrator"] = health(state, last)
        self.login = login

    def apply_usage(self, readings: list[dict]) -> None:
        previous = {u["account"]: u for u in self.state["usage"]}
        for i, row in enumerate(readings):
            old = previous.get(row["account"])
            if row["state"] == "unknown" and old and old["state"] in {"current", "stale"}:
                readings[i] = {**old, "state": "stale", "reason": row["reason"], "running": row["running"]}
        self.state["usage"] = readings

    def finish(self, name: str, job: Future, now: float) -> None:
        if name in self.obsolete:
            self.obsolete.remove(name)
            return
        s = self.state
        observed = stamp(now)
        current = True
        try:
            result = job.result()
            if name == "git":
                self.apply_git(result, observed)
            elif name == "status":
                self.apply_status(result)
            elif name == "goals":
                s["counts"]["openGoals"], s["roadmap"] = result
            elif name == "backlog":
                s["counts"]["backlog"] = result
            elif name == "github":
                s["pr"], s["checks"] = result
            else:
                self.apply_usage(result)
                current = not any(row["state"] != "current" and row["reason"] for row in result)
        except READ_ERRORS:
            current = False
            if name == "usage":
                mark_usage_stale(s["usage"])
        if current:
            s["sourceHealth"][name] = health("current", observed)
        else:
            last = s["sourceHealth"][name]["observedAt"]
            s["sourceHealth"][name] = health("stale" if last else "unavailable", last)

    def poll(self, name: str, now: float, reader: Callable, *args: Any, **kwargs: Any) -> None:
        if name not in self.jobs and now >= self.due[name]:
            budget = max(60, 10 + 6 * len(self.state["accounts"] or {})) if name == "usage" else 60
            self.jobs[name] = self.pool.submit(watch.bounded_read, budget, reader, self.repo, *args, **kwargs)
            self.due[name] = now + INTERVAL[name]

    def finish_narration(self, job: Future, now: float) -> None:
        s = self.state
        obsolete = "narrator" in self.obsolete
        self.obsolete.discard("narrator")
        try:
            reply = job.result()
        except (narration.IsolationError, FileNotFoundError):
            self.account = self.login = None
            s["sourceHealth"]["narrator"] = health("unavailable", s["narratedAt"])
            print("Claude isolation could not be verified. Using metrics only until restart.", flush=True)
            return
        except READ_ERRORS:
            s["sourceHealth"]["narrator"] = health("stale" if s["narratedAt"] else "unavailable", s["narratedAt"])
            return
        if obsolete or s["pending"]:
            return
        fields = dict(s["handoff"])
        if not fields.get("nextAction"):
            reply["whatNext"] = None
        if not fields.get("openDecision"):
            reply["waitingOnOwner"] = None
        s.update(narrative=reply, narratedThrough=self.through, narratedAt=stamp(now))
        s["sourceHealth"]["narrator"] = health("current", s["narratedAt"])

    def advance_narration(self, now: float) -> bool:
        s = self.state
        pending = s["pending"]
        key = pending[-1]["key"] if pending else None
        if key != self.pending_key:
            if key and s["sourceHealth"]["narrator"]["state"] == "current":
                s["sourceHealth"]["narrator"] = health("stale", s["narratedAt"])
            self.pending_key = key
            self.ready_at = now + 15
        job = self.jobs.get("narrator")
        if job:
            if not job.done():
                return False
            self.finish_narration(self.jobs.pop("narrator"), now)
            return True
        if not self.login or not pending or now < self.ready_at:
            return False
        if any(s["sourceHealth"][source]["state"] != "current" for source in ("git", "status")):
            return False
        if s["lastCall"] is not None and now < s["lastCall"] + 60:
            return False
        batch = sorted(pending, key=lambda e: e["time"])
        self.through = batch[-1]["key"]
        self.jobs["narrator"] = self.pool.submit(narration.narrate, self.repo, self.login, batch, dict(s["handoff"]))
        s.update(lastCall=now, pending=[])
        self.pending_key = None
        return True

    def step(self, now: float) -> None:
        """Collect completed reads, schedule due sources and publish without waiting."""
        s = self.state
        changed = self.gap
        if self.gap:
            self.record_gap("Replay gap: checkpoint unreadable. Rebuilding reachable history.", stamp(now))
            self.gap = False
        # Apply Git and status before their dependants, even when both complete together.
        for name in INTERVAL:
            if name in self.jobs and self.jobs[name].done():
                self.finish(name, self.jobs.pop(name), now)
                changed = True
        self.poll("git", now, watch.replay, s["cursor"], listed_reports=s["reports"])
        self.poll("status", now, watch.read_status, s["runs"], stamp(now), handoff=s["handoff"])
        self.poll("goals", now, watch.read_goals)
        self.poll("backlog", now, watch.read_backlog)
        if any(k == "pr" for k, _ in s["handoff"]):
            self.poll("github", now, watch.read_prs, s["handoff"])
        if s["accounts"]:
            self.poll("usage", now, watch.read_limits, list(s["accounts"]))
        if self.advance_narration(now):
            changed = True
        if changed:
            atomic_json(self.folder / "state.json", s)
        if changed or now >= self.next_publish:
            atomic_json(self.folder / "data.json", self.dashboard(now))
            self.next_publish = now + 5

    def dashboard(self, now: float) -> dict:
        s = self.state
        fields = dict(s["handoff"])
        milestone, _, stage = fields.get("stage", "").partition(" | ")
        work = {k: fields.get(k) for k in ("activity", "nextAction", "openDecision")}
        work.update(milestoneId=milestone if stage else None, stage=stage or None)
        roadmap = []
        for goal in s["roadmap"]:
            milestones = [{**m, "stage": stage if m["id"] == work["milestoneId"] else None} for m in goal["milestones"]]
            roadmap.append({**goal, "milestones": milestones})
        public = ("identity", "counts", "sourceHealth", "usage", "pr", "checks", "recent", "narrative", "narratedThrough", "narratedAt")
        return {
            "schemaVersion": 1,
            "updatedAt": stamp(now),
            "mode": "narration" if self.login else "metrics-only",
            "work": work,
            "roadmap": roadmap,
            "runs": list((s["runs"] or {}).values()),
            "lastEvent": next(iter(s["recent"]), None),
            **{k: s[k] for k in public},
        }
