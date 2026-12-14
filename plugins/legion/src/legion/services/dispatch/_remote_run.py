# Host-side SSH exchange for a worker run.

import subprocess
import sys
import tempfile
from collections.abc import Callable
from dataclasses import dataclass
from functools import cached_property, partial
from io import BytesIO
from pathlib import Path
from typing import IO, Literal

from legion.core import _exchange_archive
from legion.core._settings_models import (
    Agent,
    ResolvedWorker,
    WorkerSystem,
    ssh_alias,
    ssh_selector,
)
from legion.services import workers
from legion.services.dispatch import _exchange
from legion.services.dispatch._exchange import CollectError
from legion.services.limits import check_copilot_login, copilot_login_refusal
from legion.services.limits.limit_probes import (
    LimitsError,
    Measurement,
    ProbeError,
    probe_stdio,
)
from legion.services.runs._named_run import RunRefusalError
from legion.services.workers._setup import probe_copilot_login, refusal
from legion.services.workers import _ssh

_PROTOCOL = str(_exchange_archive.EXCHANGE_PROTOCOL)


def probe_account(worker: str, system: WorkerSystem, identity: str, agent: Agent, cwd: Path, deadline: float) -> Measurement:
    alias = ssh_alias(agent)
    if alias is None or worker.removeprefix("ssh:") != alias:
        raise ProbeError("worker unreachable")
    try:
        call = workers.connect(alias, system, "probe", _PROTOCOL, identity, agent.id, deadline=deadline)
    except workers.WorkerError:
        raise ProbeError("worker unreachable") from None
    return probe_stdio(agent.tool, call.command, call.environment, cwd, deadline, wait_for_exit=True, unreachable_exit_code=255)


def probe_worker_account(worker: ResolvedWorker, agent: Agent, deadline: float) -> Measurement:
    assert worker.identity is not None
    assert worker.alias is not None
    try:
        system = _ssh.require_system(worker.alias, worker.system)
    except _ssh.WorkerError as error:
        raise LimitsError(str(error)) from None
    with tempfile.TemporaryDirectory(prefix="legion-limits-") as folder:
        return probe_account(worker.selector, system, worker.identity, agent, Path(folder), deadline)


@dataclass(frozen=True)
class RemoteRun:
    worker: str
    identity: str
    token: str
    system: WorkerSystem | None

    owes_cleanup_from_probe = False
    cleanup_label = "remote cleanup"
    # Each state read is an SSH round trip.
    poll_seconds = 10

    @property
    def location(self) -> str:
        return f"worker {self.worker}"

    @property
    def worker_identity(self) -> str:
        return self.identity

    @cached_property
    def resolved_system(self) -> WorkerSystem:
        return self.system or _ssh.probe(self.worker).system

    def prepare(self, agent: Agent, repo: Path, worktree: Path) -> None:
        pass

    def probe(self, agent: Agent, cwd: Path, deadline: float) -> Measurement:
        return probe_account(self.worker, self.resolved_system, self.identity, agent, cwd, deadline)

    def require_copilot_login(self, home: Path, agent: Agent, stop_requested: Callable[[], bool]) -> None:
        binding = ResolvedWorker(ssh_selector(self.worker), "ssh", self.worker, self.identity, self.system)
        probe = partial(probe_copilot_login, binding, agent.id, stop_requested=stop_requested)
        result = check_copilot_login(home, agent, binding, probe)
        if reason := copilot_login_refusal(agent.id, result):
            raise RunRefusalError(reason)

    def _unreachable(self) -> CollectError:
        return CollectError(f"worker {self.worker} cannot be reached; try again later.", exit_code=4)

    def _call(self, verb: str, *operands: str, timeout: float = 30, deadline: float | None = None) -> bytes:
        try:
            reply = workers.run(self.worker, self.resolved_system, verb, _PROTOCOL, self.identity, self.token, *operands, timeout=timeout, deadline=deadline)
        except workers.WorkerError as error:
            raise CollectError(str(error)) from None
        if reply.failure:
            raise self._unreachable()
        if reply.code:
            raise CollectError(str(refusal(self.worker, reply.out)))
        return reply.out

    def stage(self, home: Path, commit: str, archive: IO[bytes]) -> None:
        try:
            call = workers.connect(self.worker, self.resolved_system, "stage", _PROTOCOL, self.identity, self.token, commit)
        except workers.WorkerError as error:
            raise CollectError(str(error)) from None
        _exchange.send_archive(home, call.command, archive, environment=call.environment, label=f"inputs to {self.location}", explain=workers.classify)

    def start(self, agent: Agent) -> None:
        self._call("start", agent.id)

    def state(self, *, deadline: float | None = None) -> str:
        reply = self._call("state", deadline=deadline).rstrip(b"\r\n")
        return _exchange.read_state(reply, f"worker {self.worker}")

    def result(self, archive: IO[bytes]) -> None:
        self._download("result", archive, limit=_exchange.RESULT_WIRE_LIMIT, timeout=900, label="result archive")

    def _download(self, verb: str, destination: IO[bytes], *, limit: int, timeout: float, label: str) -> None:
        try:
            call = workers.connect(self.worker, self.resolved_system, verb, _PROTOCOL, self.identity, self.token)
        except workers.WorkerError as error:
            raise CollectError(str(error)) from None
        if verb == "result":
            print(f"Receiving result from worker {self.worker}...", file=sys.stderr, flush=True)
        try:
            code, diagnostic = _exchange.receive_bytes(call.command, call.environment, destination, limit=limit, timeout=timeout, label=f"worker {self.worker}: {label}")
        except (OSError, subprocess.TimeoutExpired):
            raise self._unreachable() from None
        if workers.classify(code, diagnostic):
            raise self._unreachable()
        if code:
            destination.seek(0)
            raise CollectError(str(refusal(self.worker, destination.read(512))))

    def stop(self) -> Literal["sealed", "unknown"]:
        reply = self._call("stop", timeout=45).rstrip(b"\r\n")
        if reply == b"sealed":
            return "sealed"
        if reply == b"unknown":
            return "unknown"
        raise CollectError(f"worker {self.worker}: invalid stop reply.")

    def discard(self) -> None:
        if self._call("discard").rstrip(b"\r\n") not in {b"discarded", b"skip: worker run (already done)", b"absent"}:
            raise CollectError(f"worker {self.worker}: invalid discard reply.")

    def progress(self) -> str:
        reply = BytesIO()
        self._download("progress", reply, limit=_exchange.PROGRESS_WIRE_LIMIT, timeout=30, label="progress reply")
        return _exchange.read_progress(reply.getvalue(), f"worker {self.worker}")
