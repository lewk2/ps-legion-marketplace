"""Poll independent sources and publish the host's dashboard snapshot."""

import json
import subprocess
import sys
from collections.abc import Callable
from concurrent.futures import Executor, Future, ThreadPoolExecutor
from dataclasses import dataclass
from datetime import UTC, datetime
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from tempfile import NamedTemporaryFile
from time import time
from typing import Any

import narration
import sources

INTERVAL = {"git": 5, "status": 5, "goals": 60, "backlog": 60, "github": 60, "usage": 300}
READ_ERRORS = (OSError, subprocess.SubprocessError, ValueError, KeyError, TypeError, OverflowError, AttributeError, RecursionError)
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
        "accounts": None,
        "runs": None,
        "identity": {"repository": repo.name, "guardian": None},
        "counts": dict.fromkeys(("activeRuns", "finishedOpen", "openGoals", "backlog")),
        "roadmap": [],
        "usage": [],
        "pr": [],
        "checks": [],
        "sourceHealth": {name: health() for name in INTERVAL},
        "recent": [],
        "narrative": {"whatHappened": None},
        "narratedThrough": None,
        "narratedAt": None,
    }


@dataclass
class Config:
    port: int = 8765
    account: str | None = None
    diagnostic: str | None = None


def read_config(repo: Path) -> Config:
    path = repo / ".legion/temp/narrator/config.json"
    port = 8765
    try:
        sources.refuse_links(repo, path)
        config = json.loads(path.read_text(encoding="utf-8"))
        candidate = config.get("port", port)
        if type(candidate) is not int or not 0 <= candidate <= 65535:
            raise ValueError("Invalid port")
        port = candidate
        if config.keys() - {"port", "account"}:
            raise ValueError("Unknown Narrator setting")
        if "account" not in config:
            return Config(port)
        account = config["account"]
        if not isinstance(account, str) or not account.strip():
            raise ValueError("Invalid account")
        return Config(port, account)
    except FileNotFoundError:
        return Config()
    except (ValueError, AttributeError, OSError, RecursionError):
        return Config(port, diagnostic="Invalid Narrator configuration. Using metrics only.")


class Watcher:
    def __init__(self, repo: Path, pool: Executor, config: Config | None = None) -> None:
        self.repo = repo.resolve()
        self.pool = pool
        self.folder = self.repo / ".legion/temp/narrator"
        sources.refuse_links(self.repo, self.folder / "data.json")
        self.folder.mkdir(parents=True, exist_ok=True)
        self.state = empty_state(self.repo)
        self.seen_runs: set[str] = set()
        self.reported_failures: set[str] = set()
        self.pending: list[sources.Event] = []
        self.next_call = 0.0
        self.jobs: dict[str, Future] = {}
        self.obsolete: set[str] = set()
        self.due = dict.fromkeys(INTERVAL, 0.0)
        self.next_publish = 0.0
        config = config or read_config(self.repo)
        self.account = config.account
        self.login: Path | None = None
        self.through: str | None = None
        self.state["sourceHealth"]["narrator"] = health("unavailable" if self.account or config.diagnostic else "idle")
        if config.diagnostic:
            print(config.diagnostic, flush=True)

    def refresh(self, name: str) -> None:
        self.due[name] = 0
        if name in self.jobs:
            self.obsolete.add(name)

    def replace_targets(self, name: str, targets: list) -> None:
        self.refresh(name)
        self.state["sourceHealth"][name] = health("unavailable" if targets else "idle")

    def record(self, events: list[sources.Event], now: float, *, live: bool) -> None:
        if not events:
            return
        if live and self.account:
            self.pending.extend(events)
            self.next_call = max(self.next_call, now + 15)
            if self.state["sourceHealth"]["narrator"]["state"] == "current":
                self.state["sourceHealth"]["narrator"] = health("stale", self.state["narratedAt"])
        recent = [{**e, "detail": e["detail"][:512]} for e in reversed(events)]
        recent.extend(self.state["recent"])
        self.state["recent"] = sorted(recent, key=lambda e: e["time"], reverse=True)[:RECENT_LIMIT]

    def apply_git(self, result: sources.Replay, now: float) -> None:
        s = self.state
        if result.rebuild and s["cursor"] is not None:
            s["recent"] = []
            self.pending.clear()
        old_work, new_work = dict(s["handoff"]), dict(result.handoff)
        if result.rebuild or any(old_work.get(k) != new_work.get(k) for k in ("stage", "activity")):
            if "narrator" in self.jobs:
                self.obsolete.add("narrator")
            if s["narratedAt"]:
                s["sourceHealth"]["narrator"] = health("stale", s["narratedAt"])
        old_refs = {v for k, v in s["handoff"] if k == "pr"}
        refs = {v for k, v in result.handoff if k == "pr"}
        if old_refs != refs or s["cursor"] is None:
            self.replace_targets("github", sorted(refs))
            s["pr"], s["checks"] = [], []
        if s["cursor"] is not None and result.state_changed:
            self.refresh("goals")
            self.refresh("backlog")
        s.update(cursor=result.cursor, handoff=result.handoff)
        self.record(result.events, now, live=not result.rebuild)

    def apply_status(self, result: sources.Status, now: float) -> None:
        s = self.state
        if s["accounts"] is None or list(result.accounts) != list(s["accounts"]):
            self.replace_targets("usage", list(result.accounts))
            s["usage"] = [u for u in s["usage"] if u["account"] in result.accounts]
        if self.account:
            self.select_login(result.accounts)
        s.update(identity=result.identity, accounts=result.accounts, runs=result.runs)
        s["counts"].update(activeRuns=result.active, finishedOpen=result.finished_open)
        events = [e for e in result.events if e["key"] not in self.seen_runs]
        self.seen_runs.update(e["key"] for e in events)
        self.record(events, now, live=True)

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
                if result is not None:
                    self.apply_git(result, now)
            elif name == "status":
                self.apply_status(result, now)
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
                for row in s["usage"]:
                    if row["state"] == "current":
                        row["state"] = "stale"
        if current:
            s["sourceHealth"][name] = health("current", observed)
        else:
            last = s["sourceHealth"][name]["observedAt"]
            s["sourceHealth"][name] = health("stale" if last else "unavailable", last)

    def poll(self, name: str, now: float, reader: Callable, *args: Any) -> None:
        if name not in self.jobs and now >= self.due[name]:
            self.jobs[name] = self.pool.submit(reader, self.repo, *args)
            self.due[name] = now + INTERVAL[name]

    def finish_narration(self, job: Future, now: float) -> None:
        s = self.state
        obsolete = "narrator" in self.obsolete
        self.obsolete.discard("narrator")
        try:
            reply = job.result()
        except (narration.IsolationError, FileNotFoundError) as error:
            self.account = self.login = None
            self.pending.clear()
            s["sourceHealth"]["narrator"] = health("unavailable", s["narratedAt"])
            diagnostic = "Claude isolation could not be verified. Using metrics only until restart."
            if isinstance(error, narration.IsolationError) and error.args:
                diagnostic = f"Narration failed: {error}. {diagnostic}"
            print(diagnostic, flush=True)
            return
        except READ_ERRORS as error:
            s["sourceHealth"]["narrator"] = health("stale" if s["narratedAt"] else "unavailable", s["narratedAt"])
            if isinstance(error, narration.NarrationError):
                reason = str(error)
            elif isinstance(error, json.JSONDecodeError):
                reason = "the reply was not valid JSON"
            elif isinstance(error, (subprocess.TimeoutExpired, TimeoutError)):
                reason = "timed out"
            else:
                reason = f"could not read the narration result ({type(error).__name__})"
            if reason not in self.reported_failures:
                self.reported_failures.add(reason)
                print(f"Narration failed: {reason}", flush=True)
            return
        if obsolete or self.pending:
            return
        s.update(narrative=reply, narratedThrough=self.through, narratedAt=stamp(now))
        s["sourceHealth"]["narrator"] = health("current", s["narratedAt"])

    def advance_narration(self, now: float) -> bool:
        s = self.state
        job = self.jobs.get("narrator")
        if job:
            if not job.done():
                return False
            self.finish_narration(self.jobs.pop("narrator"), now)
            return True
        if not self.login or not self.pending or now < self.next_call:
            return False
        if any(s["sourceHealth"][source]["state"] != "current" for source in ("git", "status")):
            return False
        batch = sorted(self.pending, key=lambda e: e["time"])
        self.through = batch[-1]["key"]
        self.jobs["narrator"] = self.pool.submit(narration.narrate, self.repo, self.login, batch, dict(s["handoff"]))
        self.next_call = now + 60
        self.pending.clear()
        return True

    def step(self, now: float) -> None:
        """Collect completed reads, schedule due sources and publish without waiting."""
        s = self.state
        changed = False
        # Apply Git and status before their dependants, even when both complete together.
        for name in INTERVAL:
            if name in self.jobs and self.jobs[name].done():
                self.finish(name, self.jobs.pop(name), now)
                changed = True
        self.poll("git", now, sources.read_handoff_history, s["cursor"])
        self.poll("status", now, sources.read_status, s["runs"], stamp(now))
        self.poll("goals", now, sources.read_goals)
        self.poll("backlog", now, sources.read_backlog)
        if any(k == "pr" for k, _ in s["handoff"]):
            self.poll("github", now, sources.read_prs, s["handoff"])
        if s["accounts"]:
            self.poll("usage", now, sources.read_limits, list(s["accounts"]))
        if self.advance_narration(now):
            changed = True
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


def route(path: str, page: Path, data: Path) -> tuple[Path, str] | None:
    """Select a public resource by its exact request target."""
    if path == "/":
        return page, "text/html; charset=utf-8"
    if path == "/data.json":
        return data, "application/json"
    return None


def serve(repo: Path) -> None:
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
                    sources.refuse_links(repo, path)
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
