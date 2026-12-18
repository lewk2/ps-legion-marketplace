"""Poll independent sources and publish the host's dashboard snapshot."""

import argparse
import json
import subprocess
import sys
from collections.abc import Callable, Collection, Iterator
from concurrent.futures import Executor, Future, ThreadPoolExecutor
from contextlib import contextmanager
from datetime import UTC, datetime
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from tempfile import NamedTemporaryFile
from time import time
from typing import Any

import narration
import sources

if sys.platform == "win32":
    import msvcrt
else:
    import fcntl

INTERVAL = {"git": 5, "status": 5, "goals": 60, "backlog": 60, "github": 60, "usage": 300}
READ_ERRORS = (OSError, subprocess.SubprocessError, ValueError, KeyError, TypeError, OverflowError, AttributeError, RecursionError)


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
        "fields": {},
        "milestone": {"milestoneId": None, "stage": None},
        "pr_refs": None,
        "accounts": None,
        "runs": [],
        "identity": {"repository": repo.name, "guardian": None},
        "counts": dict.fromkeys(("activeRuns", "finishedOpen", "openGoals", "backlog")),
        "roadmap": [],
        "usage": [],
        "pr": [],
        "sourceHealth": {name: health() for name in INTERVAL},
        "recent": [],
        "narrative": {"whatHappened": None},
        "narratedThrough": None,
        "narratedAt": None,
    }


class Watcher:
    def __init__(self, repo: Path, pool: Executor, account: str | None = None) -> None:
        self.repo = repo.resolve()
        self.pool = pool
        self.folder = self.repo / ".legion/temp/narrator"
        sources.refuse_links(self.repo, self.folder / "data.json")
        self.folder.mkdir(parents=True, exist_ok=True)
        self.state = empty_state(self.repo)
        self.reported_failures: set[str] = set()
        self.pending: list[dict] = []
        self.next_call = 0.0
        self.jobs: dict[str, Future] = {}
        self.obsolete: set[str] = set()
        self.due = dict.fromkeys(INTERVAL, 0.0)
        self.next_publish = 0.0
        self.account = account
        self.login: Path | None = None
        self.through: str | None = None
        self.state["sourceHealth"]["narrator"] = health("unavailable" if account else "idle")

    def refresh(self, name: str) -> None:
        self.due[name] = 0
        if name in self.jobs:
            self.obsolete.add(name)

    def replace_targets(self, name: str, targets: Collection[str]) -> None:
        self.refresh(name)
        self.state["sourceHealth"][name] = health("unavailable" if targets else "idle")

    def invalidate_narration(self) -> None:
        if "narrator" in self.jobs:
            self.obsolete.add("narrator")
        last = self.state["narratedAt"]
        if last and self.state["sourceHealth"]["narrator"]["state"] == "current":
            self.state["sourceHealth"]["narrator"] = health("stale", last)

    def apply_git(self, result: tuple[str, list[sources.Record]]) -> None:
        s = self.state
        cursor, handoff = result
        fields = {}
        refs = set()
        for kind, value in handoff:
            if kind == "pr":
                refs.add(value)
            else:
                fields[kind] = value
        if refs != s["pr_refs"]:
            self.replace_targets("github", refs)
            s["pr"] = []
        if s["cursor"] is not None:
            self.refresh("goals")
            self.refresh("backlog")
        s.update(cursor=cursor, fields=fields, pr_refs=refs)

    def apply_status(self, result: sources.Status, now: float) -> None:
        s = self.state
        if result.identity["guardian"] != s["identity"]["guardian"]:
            # The local Guardian assignment can change without a state commit.
            self.refresh("git")
            s["sourceHealth"]["git"] = health()
            self.replace_targets("github", [])
            s.update(cursor=None, fields={}, pr_refs=None, pr=[])
        if s["accounts"] is None or list(result.accounts) != list(s["accounts"]):
            self.replace_targets("usage", result.accounts)
            s["usage"] = [u for u in s["usage"] if u["account"] in result.accounts]
        if self.account:
            self.select_login(result.accounts)
            if s["accounts"] is not None:
                previous = {row["id"] for row in s["recent"]}
                closed = [row for row in result.recent if row["id"] not in previous]
                if closed:
                    self.pending.extend(closed)
                    self.next_call = max(self.next_call, now + 15)
                    self.invalidate_narration()
        s.update(identity=result.identity, accounts=result.accounts, runs=result.runs, recent=result.recent)
        s["counts"].update(activeRuns=result.active, finishedOpen=result.finished_open)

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
                    self.apply_git(result)
            elif name == "status":
                self.apply_status(result, now)
            elif name == "goals":
                count, roadmap, milestone = result
                s["counts"]["openGoals"] = count
                s.update(roadmap=roadmap, milestone=milestone)
            elif name == "backlog":
                s["counts"]["backlog"] = result
            elif name == "github":
                s["pr"] = result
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
        except (narration.IsolationError, FileNotFoundError):
            self.account = self.login = None
            self.pending.clear()
            s["sourceHealth"]["narrator"] = health("unavailable", s["narratedAt"])
            print("Claude isolation could not be verified. Using metrics only until restart.", flush=True)
            return
        except READ_ERRORS as error:
            s["sourceHealth"]["narrator"] = health("stale" if s["narratedAt"] else "unavailable", s["narratedAt"])
            if isinstance(error, (subprocess.TimeoutExpired, TimeoutError)):
                reason = "timed out"
            elif isinstance(error, (narration.ProviderError, subprocess.CalledProcessError)):
                reason = "the provider rejected the request"
            else:
                reason = "the reply was malformed"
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
        batch = sorted(self.pending, key=lambda row: datetime.fromisoformat(row["endedAt"]), reverse=True)
        self.through = batch[0]["id"]
        context = {**s["fields"], **s["milestone"]}
        self.jobs["narrator"] = self.pool.submit(narration.narrate, self.repo, self.login, batch, context)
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
        if s["sourceHealth"]["status"]["observedAt"] is not None:
            self.poll("git", now, sources.read_handoff, s["identity"]["guardian"], s["cursor"])
        self.poll("status", now, sources.read_status, stamp(now))
        self.poll("goals", now, sources.read_goals)
        self.poll("backlog", now, sources.read_backlog)
        if s["pr_refs"]:
            self.poll("github", now, sources.read_prs, s["pr_refs"])
        if s["accounts"]:
            self.poll("usage", now, sources.read_limits, list(s["accounts"]))
        if self.advance_narration(now):
            changed = True
        if changed or now >= self.next_publish:
            atomic_json(self.folder / "data.json", self.dashboard(now))
            self.next_publish = now + 5

    def dashboard(self, now: float) -> dict:
        s = self.state
        fields = s["fields"]
        work = {k: fields.get(k) for k in ("activity", "nextAction", "openDecision")}
        work.update(s["milestone"])
        public = ("identity", "counts", "sourceHealth", "usage", "runs", "roadmap", "pr", "recent", "narrative", "narratedThrough", "narratedAt")
        return {
            "schemaVersion": 1,
            "updatedAt": stamp(now),
            "mode": "narration" if self.login else "metrics-only",
            "work": work,
            **{k: s[k] for k in public},
        }


@contextmanager
def watch_lock(repo: Path) -> Iterator[None]:
    path = repo / ".legion/temp/narrator/watch.lock"
    sources.refuse_links(repo, path)
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("ab") as stream:
        try:
            if sys.platform == "win32":
                stream.seek(0)
                msvcrt.locking(stream.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                fcntl.flock(stream.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        except (BlockingIOError, PermissionError):
            sys.exit(f"Another Narrator is already watching {repo.name}. Stop it first, or open its page.")
        yield


def serve(repo: Path, port: int, account: str | None) -> None:
    page = Path(__file__).with_name("assets") / "index.html"
    data = repo / ".legion/temp/narrator/data.json"

    routes = {"/": (page, "text/html; charset=utf-8"), "/data.json": (data, "application/json")}

    class Handler(BaseHTTPRequestHandler):
        def do_GET(self) -> None:
            # BaseHTTPRequestHandler collapses leading slashes in self.path.
            resource = routes.get(self.requestline.split()[1])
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

    with watch_lock(repo), ThreadingHTTPServer(("127.0.0.1", port), Handler) as server, ThreadPoolExecutor(max_workers=7) as pool:
        watcher = Watcher(repo, pool, account)
        server.timeout = 0.25
        mode = "narration requested" if account else "metrics only"
        print(f"Watching {repo.name} · {mode} · http://127.0.0.1:{server.server_port}/", flush=True)
        try:
            while True:
                watcher.step(time())
                server.handle_request()
        except KeyboardInterrupt:
            print("Stopping watcher. Finishing active reads.", flush=True)
    print("Watcher stopped.")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--account", help="local Claude account for narration")
    parser.add_argument("--port", type=int, default=8765, help="loopback port (default: 8765, 0: choose a free port)")
    args = parser.parse_args()
    if not 0 <= args.port <= 65535:
        parser.error("--port must be between 0 and 65535")
    if args.account is not None and not args.account.strip():
        parser.error("--account requires an account name")
    try:
        serve(Path.cwd(), args.port, args.account)
    except (OSError, ValueError) as error:
        sys.exit(f"Watcher could not start or publish ({type(error).__name__}).")
