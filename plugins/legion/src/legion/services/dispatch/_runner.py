# Claim and finish a member dispatch using the detached runner's identity.

import json
import os
import sys
import time
from collections.abc import Callable, Mapping
from contextlib import suppress
from datetime import UTC, datetime
from functools import partial
from pathlib import Path
from threading import Event
from typing import IO, Literal, Protocol

import psutil
from pydantic import BaseModel

from legion.core import _home, _settings_io, _stop_event
from legion.core._detach import DetachError
from legion.core._settings_io import SettingsError
from legion.core._settings_models import Agent, parse_worker
from legion.services.accounts._accounts import get_tool
from legion.services.accounts._launch import UPDATE_STOP
from legion.services.dispatch import (
    _attachments,
    _contained_run,
    _exchange,
    _journal,
    _local_run,
    _remote_run,
)
from legion.services.dispatch._admit import (
    fingerprint,
    matches_launch_account,
    review_unchanged,
    account_and_worker,
)
from legion.services.dispatch._exchange import CollectError
from legion.services.dispatch._journal import COLLECT_COMMAND, DispatchError
from legion.services.dispatch._security import SecurityError
from legion.services.limits import check_account, limit_reached_line
from legion.services.repository import _guard, _repository
from legion.services.runs._named_run import RunRefusalError
from legion.services.strategy import _activity
from legion.services.workers._setup import enrolled_worker
from legion.services.workers._ssh import WorkerError, require_system

SILENCE_SECONDS = 15 * 60


class CollectResult(BaseModel):
    state: Literal["settled", "abandoned", "unreachable", "active"]
    message: str


class Placement(Protocol):
    @property
    def location(self) -> str: ...
    @property
    def cleanup_label(self) -> str: ...
    @property
    def worker_identity(self) -> str | None: ...
    @property
    def poll_seconds(self) -> float: ...
    @property
    def owes_cleanup_from_probe(self) -> bool: ...
    def prepare(self, agent: Agent, repo: Path, worktree: Path) -> None: ...
    def stage(self, home: Path, commit: str, archive: IO[bytes]) -> None: ...
    def start(self, agent: Agent, /) -> None: ...
    def state(self, *, deadline: float | None = None) -> str: ...
    def stop(self) -> Literal["sealed", "unknown"]: ...
    def result(self, archive: IO[bytes]) -> None: ...
    def discard(self) -> None: ...
    def progress(self) -> str: ...


def _placement(home: Path, id: str, launch: Mapping[str, str], *, recover: bool = False) -> Placement | None:
    token, selector = launch.get("run_token"), launch.get("worker")
    if token is None:
        return None
    if alias := _journal.recorded_ssh_alias(launch):
        identity = launch.get("identity")
        if not identity:
            return None
        system = launch.get("os")
        if system == "windows" or system == "linux" or system == "macos":
            return _remote_run.RemoteRun(alias, identity, token, system)
        try:
            enrolled = enrolled_worker(_settings_io.load_or_empty(home, references=False), alias)
            known = enrolled.os if enrolled else None
            system = known if recover else require_system(alias, known)
        except (SettingsError, WorkerError) as error:
            raise CollectError(str(error)) from None
        return _remote_run.RemoteRun(alias, identity, token, system)
    if selector is None:
        # A named exchange can still owe settlement from before host selectors were recorded.
        if not recover or launch.get("identity") or not (launch.get("remote") or launch.get("remote_outcome")):
            return None
        selector = "container" if "engine" in launch else "local"
    if parse_worker(selector)[0] == "container":
        return _contained_run.ContainedRun(home, id)
    resume_session = launch.get("session") if launch.get("resume") else None
    return _local_run.LocalRun(home, token, resume_session=resume_session) if selector == "local" else None


def run_dispatch(home: Path, id: str, *, monotonic: Callable[[], float] = time.monotonic) -> int:
    row = _journal.get(home, id)
    pid = os.getpid()
    if row is None or not _journal.claim(home, id, pid, psutil.Process(pid).create_time()):
        print(f"dispatch {id} could not claim the run", file=sys.stderr)
        return 0
    request, launch = json.loads(row["request"]), json.loads(row["launch"])
    try:
        placement = _placement(home, id, launch)
    except CollectError as error:
        return _finish_exchange(home, id, pid, "failed", str(error))
    if placement is not None:
        return _run_exchange(home, id, pid, request, launch, placement, monotonic)
    return _finish_exchange(home, id, pid, "failed", "the dispatch has no named member run", clear_pending=launch.get("remote") == "pending")


def _review_checkout(worktree: Path, commit: str) -> str:
    try:
        return "unchanged" if review_unchanged(worktree, commit) else "changed"
    except DispatchError:
        return "changed"


def _probe_member(home: Path, request: Mapping[str, str], placement: Placement, agent: Agent, stop_requested: Callable[[], bool]) -> datetime | None:
    worktree = Path(request["worktree"])
    placement.prepare(agent, Path(request["repo"]), worktree)
    if agent.provider is not None:
        # A detached supervisor cannot ask the owner to sign in.
        _local_run.foundry_token()
    print(f"Checking limits on {agent.id} on {placement.location}...", file=sys.stderr, flush=True)
    probe = partial(placement.probe, agent, worktree) if isinstance(placement, (_remote_run.RemoteRun, _contained_run.ContainedRun)) else None
    login = partial(placement.probe_login, agent, stop_requested=stop_requested) if isinstance(placement, _contained_run.ContainedRun) else None
    reading = check_account(
        home,
        agent,
        model=request.get("model"),
        guest_probe=probe,
        guest_login=login,
        stop_requested=stop_requested,
        worker_identity=placement.worker_identity,
    )
    if reading.reason == "sign-in verification failed":
        raise RunRefusalError(reading.rows[0].status)
    return reading.reset_at


def _run_exchange(home: Path, id: str, pid: int, request: Mapping[str, str], launch: _exchange.Launch, placement: Placement, monotonic: Callable[[], float]) -> int:
    account = request["account"]
    changed = f"account {account} changed since dispatch; dispatch again"

    def current_account() -> Agent:
        selected = account_and_worker(home, account)
        if selected is None or not matches_launch_account(launch, selected[1], fingerprint(home, *selected)):
            raise DispatchError(changed)
        return selected[0]

    stop = Event()

    def stopped() -> bool:
        return _stop_event.stop_raised(home, pid=pid)

    # The Contained container exists from the probe on, so it owes cleanup even before staging and is discarded at once.
    def non_start(state: str, reason: str, *, staged: bool = False) -> int:
        if placement.owes_cleanup_from_probe or staged:
            code = _finish_exchange(home, id, pid, state, reason, settlement_cleanup=True)
            if placement.owes_cleanup_from_probe:
                _collect_exchange(home, id, pid, placement, stopped)
            return code
        return _finish_exchange(home, id, pid, state, reason, clear_pending=True)

    def refused(error: Exception, fallback: str, *, staged: bool = False) -> int:
        if stopped():
            return non_start("stopped", UPDATE_STOP, staged=staged)
        return non_start("failed", str(error) or fallback, staged=staged)

    try:
        agent = current_account()
    except (DispatchError, SettingsError, StopIteration, OSError, ValueError):
        return non_start("failed", changed)
    if stopped():
        return non_start("stopped", UPDATE_STOP)
    with _stop_event.registered(home, account=(agent.tool, account, "member")), _stop_event.watching(home, stop.set, wait_for_stop=True):
        try:
            reset = _probe_member(home, request, placement, agent, stop.is_set)
            agent = current_account()
        except (DetachError, SecurityError, DispatchError, SettingsError, StopIteration, OSError, ValueError, RunRefusalError, _local_run.FoundrySignInError) as error:
            return refused(error, changed)
        if reset:
            return non_start("failed", limit_reached_line(account, reset))
        if stopped():
            return non_start("stopped", UPDATE_STOP)
        if error := _stage(home, request, launch, placement, stopped, current_account):
            return refused(error, f"{placement.location}: the member did not start", staged=True)
        return _wait_exchange(home, id, pid, agent, placement, stop, monotonic)


# A stop that arrives while staging ends the run as stopped, with the staged inputs owed cleanup.
def _stage(home: Path, request: Mapping[str, str], launch: _exchange.Launch, placement: Placement, stopped: Callable[[], bool], current_account: Callable[[], Agent]) -> Exception | None:
    try:
        with _exchange.input_archive(home, request, launch) as archive:
            placement.stage(home, launch["commit"], archive)
        if stopped():
            return _exchange.AttachmentTransferStoppedError()
        if isinstance(placement, _contained_run.ContainedRun):
            current_account()
    except (_exchange.AttachmentTransferStoppedError, DispatchError, SettingsError, StopIteration, SecurityError, _attachments.AttachmentError, OSError, ValueError) as error:
        return error
    return None


def _finish_exchange(home: Path, id: str, pid: int, state: str, reason: str, *, settlement_cleanup: bool = False, clear_pending: bool = False) -> int:
    print(reason, file=sys.stderr, flush=True)
    if not _journal.finish(home, id, pid, state, exit_code=None, reason=reason, settlement_cleanup=settlement_cleanup, clear_pending=clear_pending):
        print(f"dispatch {id} could not record the outcome because the runner no longer holds the claim", file=sys.stderr)
        return 1
    return int(state == "failed")


def _collect_exchange(home: Path, id: str, pid: int, placement: Placement, stop_requested: Callable[[], bool]) -> int:
    try:
        print(collect_result(home, id, placement, runner_pid=pid, stop_requested=stop_requested), file=sys.stderr, flush=True)
    except (DispatchError, OSError, ValueError) as error:
        reason = " ".join(str(error).split())
        row = _journal.get(home, id)
        if row is not None and row["state"] == "running":
            stopped = stop_requested()
            cause = f"{UPDATE_STOP}. " if stopped else ""
            return _finish_exchange(home, id, pid, "stopped" if stopped else "lost", f"{cause}{reason}. Run {COLLECT_COMMAND} {id} to settle it.")
        # The outcome may already be durable even when discard failed.
        print(f"{reason} Run {COLLECT_COMMAND} {id} to finish cleanup.", file=sys.stderr, flush=True)
    row = _journal.get(home, id)
    return (row["exit_code"] or int(row["state"] == "failed")) if row is not None else 1


def _wait_exchange(home: Path, id: str, pid: int, agent: Agent, placement: Placement, stop: Event, monotonic: Callable[[], float]) -> int:
    def stop_requested() -> bool:
        return stop.is_set() or _stop_event.stop_raised(home, pid=pid)

    last_beat = datetime.now(UTC)
    deadline = monotonic() + SILENCE_SECONDS
    if not stop_requested():
        print(f"Starting member on {placement.location}...", file=sys.stderr, flush=True)
        # An interrupted reply cannot tell us whether the worker started. Only state is safe to retry.
        try:
            placement.start(agent)
        except (_contained_run.RuntimeGrantStartError, RunRefusalError) as error:
            state, reason = ("stopped", UPDATE_STOP) if stop_requested() else ("failed", str(error))
            code = _finish_exchange(home, id, pid, state, reason, settlement_cleanup=True)
            _collect_exchange(home, id, pid, placement, stop_requested)
            return code
        except CollectError:
            pass
    counter = 0
    while not stop_requested():
        reply = None
        now = monotonic()
        if now < deadline:
            with suppress(CollectError):
                reply = placement.state(deadline=deadline)
            now = monotonic()
        if stop_requested():
            break
        state, seen, deadline = silence_deadline(reply, counter, deadline, now)
        if state == "finished":
            return _collect_exchange(home, id, pid, placement, stop_requested)
        if state == "lost":
            retry = f"{COLLECT_COMMAND} {id}"
            reason = f"no heartbeat from {placement.location} since {last_beat.isoformat(timespec='seconds')}; {retry} later, or {retry} -p abandon true"
            return _finish_exchange(home, id, pid, "lost", reason)
        if seen > counter:
            counter = seen
            last_beat = datetime.now(UTC)
        stop.wait(min(placement.poll_seconds, deadline - now))
    with suppress(CollectError):
        if placement.stop() == "sealed":
            return _collect_exchange(home, id, pid, placement, lambda: True)
    return _finish_exchange(home, id, pid, "stopped", f"{UPDATE_STOP}. The member may still run on {placement.location}; {COLLECT_COMMAND} {id} settles it.")


def silence_deadline(reply: str | None, last_counter: int, deadline: float, now: float) -> tuple[Literal["finished", "waiting", "lost"], int, float]:
    if reply == "finished":
        return "finished", last_counter, deadline
    if reply and reply.startswith("running "):
        counter = int(reply.removeprefix("running "))
        if counter > last_counter:
            return "waiting", counter, now + SILENCE_SECONDS
    return ("lost" if now >= deadline else "waiting"), last_counter, deadline


def _row(home: Path, id: str) -> _journal.Row:
    row = _journal.get(home, id)
    if row is None:
        raise DispatchError(f"unknown dispatch {id}")
    return row


def progress(home: Path, id: str) -> str:
    launch = json.loads(_row(home, id)["launch"])
    placement = _placement(home, id, launch, recover=True)
    if placement is None:
        raise CollectError(f"dispatch {id} does not use a named member run.")
    if launch.get("remote") is None:
        raise CollectError(f"dispatch {id} has no member progress to read.")
    return placement.progress()


def _settle(
    home: Path,
    id: str,
    directory: Path,
    row: _journal.Row,
    placement: Placement,
    *,
    note: Callable[[str], None],
    runner_pid: int | None = None,
    stop_requested: Callable[[], bool] = lambda: False,
) -> str:
    request, launch = json.loads(row["request"]), json.loads(row["launch"])
    account = request["account"]

    def record(outcome: _exchange.Outcome, stopped: bool) -> bool:
        quota = limit_reached_line(account, outcome.reset_at) if outcome.hit else None
        details = ". ".join(part for part in (quota, outcome.failure_reason) if part)
        checkout = _review_checkout(Path(request["worktree"]), launch["commit"]) if row["mode"] == "review" else None
        if runner_pid is None:
            state = _journal.finish_late(
                home,
                id,
                row["state"],
                succeeded=outcome.succeeded,
                exit_code=outcome.exit_code,
                reason=details,
                checkout=checkout,
            )
            if state is None:
                return False
        else:
            state = "stopped" if stopped or outcome.stopped else ("done" if outcome.succeeded else "failed")
            cause = UPDATE_STOP if stopped else ("stop requested" if state == "stopped" else None)
            reason = ". ".join(part for part in (cause, details) if part) or None
            session = outcome.session
            if get_tool(request["tool"]).member_resume is not None and (state != "done" or stop_requested()):
                session = None
            if not _journal.finish(
                home,
                id,
                runner_pid,
                state,
                exit_code=outcome.exit_code,
                session_id=session,
                reason=reason,
                checkout=checkout,
                settlement_cleanup=True,
                result_collected=True,
            ):
                return False
        note(f"dispatch: collected {id} {state}")
        return True

    return _exchange.settle(home, id, directory, row, receive=placement.result, record=record, discard=placement.discard, stop_requested=stop_requested)


def _repo(row: _journal.Row) -> Path:
    return _home.resolve_directory(Path(json.loads(row["request"])["repo"]))


def collect_result(home: Path, id: str, placement: Placement, *, runner_pid: int, stop_requested: Callable[[], bool] = lambda: False) -> str:
    with _exchange.settlement_lock(home, id) as directory:
        repo = _repo(_row(home, id))
        with _guard.guard(repo, timeout=60) as guard:
            row = _row(home, id)
            phase = json.loads(row["launch"]).get("remote")
            if row["runner_pid"] != runner_pid or (row["state"] != "running" and phase not in (None, "cleanup")):
                raise DispatchError(f"dispatch {id} changed during collection")

            def note(what: str) -> None:
                warning = _activity.note(repo, home, guard, what, "")
                if warning:
                    print(f"warning: {' '.join(warning.splitlines())}", file=sys.stderr, flush=True)

            return _settle(home, id, directory, row, placement, note=note, runner_pid=runner_pid, stop_requested=stop_requested)


def _abandon(home: Path, id: str, placement: Placement, row: _journal.Row, *, note: Callable[[str], None]) -> str:
    try:
        stopped = placement.stop()
    except CollectError:
        stopped = None
    if stopped == "sealed":
        raise CollectError(f"dispatch {id} has a result ready; run {COLLECT_COMMAND} {id}")

    reason = ". ".join(filter(None, (row["reason"], "abandoned by the owner")))
    if not _journal.abandon_result(home, id, f"{reason}; {placement.cleanup_label} not confirmed"):
        raise DispatchError(f"dispatch {id} changed during abandonment")
    note(f"dispatch: abandoned {id}")
    if stopped is not None:
        try:
            placement.discard()
        except CollectError:
            pass
        else:
            if not _journal.confirm_abandon_cleanup(home, id, f"{reason}; {placement.cleanup_label} done"):
                raise DispatchError(f"dispatch {id} changed during abandonment")
            return f"abandoned: dispatch {id}; {placement.cleanup_label} done"
    return f"abandoned: dispatch {id}; {placement.cleanup_label} not confirmed"


def collect(home: Path, id: str, *, abandon: bool = False, warn: Callable[[str], None] | None = None) -> CollectResult:
    try:
        return _collect(home, id, abandon=abandon, warn=warn)
    except CollectError as error:
        if error.exit_code == 4:
            return CollectResult(state="unreachable", message=str(error))
        if error.exit_code == 5:
            return CollectResult(state="active", message=str(error))
        raise


def _collect(home: Path, id: str, *, abandon: bool, warn: Callable[[str], None] | None) -> CollectResult:
    with _exchange.settlement_lock(home, id, active_on_busy=True) as directory:
        repo = _repo(_row(home, id))
        with _guard.guard(repo):
            _repository.require_guardian(repo, home)
            _journal.reconcile(home, recover_contained=False, dispatch_id=id)
            row = _row(home, id)
        launch = json.loads(row["launch"])
        phase = launch.get("remote")
        placement = _placement(home, id, launch, recover=True)
        if placement is None:
            raise CollectError(f"dispatch {id} does not use a named member run.")
        running = f"dispatch {id} is still running on {placement.location}; try again later."
        if row["state"] in _journal.ACTIVE:
            raise CollectError(running, exit_code=5)
        if phase is None:
            return CollectResult(state="abandoned" if launch.get("remote_outcome") == "abandoned" else "settled", message=_exchange.settlement_status(id, row))
        if phase == "pending" and row["state"] not in ("lost", "stopped"):
            raise CollectError(f"dispatch {id} has an invalid settlement phase or state.")
        if phase == "pending" and not abandon:
            state = placement.state()
            if state.startswith("running "):
                raise CollectError(running, exit_code=5)
            if state != "finished":
                raise CollectError(f"the outcome of dispatch {id} on {placement.location} cannot be known; {COLLECT_COMMAND} {id} -p abandon true gives it up.")

        with _guard.guard(repo) as guard:
            caller = _repository.require_guardian(repo, home)

            def note(what: str) -> None:
                warning = _activity.note(repo, home, guard, what, caller.guardian)
                if warning and warn is not None:
                    warn(warning)

            if phase == "pending" and abandon:
                return CollectResult(state="abandoned", message=_abandon(home, id, placement, row, note=note))
            return CollectResult(state="settled", message=_settle(home, id, directory, row, placement, note=note))
