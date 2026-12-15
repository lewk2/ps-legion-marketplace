# Docker transport for one named run, with a host-side writer barrier.

import json
import os
import subprocess
import sys
import tarfile
import tempfile
import time
from collections.abc import Callable
from contextlib import suppress
from dataclasses import dataclass
from functools import partial
from io import BytesIO
from pathlib import Path, PurePosixPath
from typing import IO, Literal

from filelock import Timeout

from legion.core import _settings_io, _stop_event
from legion.core._atomic_write import atomic_write, atomic_write_bytes
from legion.core._detach import DetachError, spawn_detached
from legion.core._runtime_grants import RUNTIME_GRANT_REFUSAL, START_GRANTS_REFUSED
from legion.core._run import GUEST_CONFIG_ROOT
from legion.core._settings_models import Agent, container_name, resolve_worker
from legion.core._skill_limits import load_limits
from legion.services.accounts._accounts import get_tool
from legion.services.dispatch import (
    _contained,
    _exchange,
    _journal,
)
from legion.services.dispatch._admit import guest_account
from legion.services.dispatch._contained import GUEST_USER
from legion.services.dispatch._contained_engine import (
    CONTAINER_ID,
    GUEST_ACCOUNT,
    GUEST_TOOLS,
    UP_RESULT,
    UP_SECONDS,
    AccountMount,
    Owner,
    RecordedLaunch,
    guest_layout,
    placement_directories,
    run_folder,
    verify,
)
from legion.services.dispatch._exchange import CollectError
from legion.services.dispatch._security import SecurityError
from legion.services.dispatch.container_environments import ContainerEnvironmentError, runtime_grant_payload
from legion.services.limits import check_copilot_login, copilot_login_refusal
from legion.services.limits.limit_probes import (
    CLEANUP_SECONDS,
    Measurement,
    probe_environment,
    probe_stdio,
)
from legion.services.runs._named_run import RESULT, RunRefusalError

GUEST_HELPER = "/opt/legion/guest.py"
GUEST_PYTHON = "/opt/legion/uv/bin/python"
UP_WAIT_SECONDS = _contained.CHECK_SECONDS + UP_SECONDS + 15


def guest_probe_words(agent: Agent, token: str, deadline: float) -> list[str]:
    tool = get_tool(agent.tool)
    if tool.config_env is None:
        raise SecurityError("The tool has no container profile")
    environment = probe_environment(PurePosixPath("/")) | {
        "PATH": "/usr/local/bin:/usr/bin:/bin",
        "HOME": "/home/member",
        tool.config_env: GUEST_ACCOUNT,
    }
    if (policy := tool.identity_environment) is not None and policy.config_variable is not None and policy.directory is not None:
        environment[policy.config_variable] = str(GUEST_CONFIG_ROOT / policy.directory)
    cutoff = time.time() + (deadline - time.monotonic()) - CLEANUP_SECONDS
    return [
        "/usr/bin/env",
        "-i",
        *(f"{key}={value}" for key, value in environment.items()),
        GUEST_PYTHON,
        "-I",
        "-B",
        GUEST_HELPER,
        "probe",
        token,
        str(cutoff),
        GUEST_TOOLS[agent.tool],
    ]


class RuntimeGrantStartError(CollectError):
    def __init__(self) -> None:
        super().__init__(RUNTIME_GRANT_REFUSAL)


@dataclass
class ContainedRun:
    home: Path
    dispatch_id: str

    location = "the Contained container"
    owes_cleanup_from_probe = True
    cleanup_label = "Docker cleanup"
    poll_seconds = 1
    worker_identity = None

    def _record(self) -> tuple[RecordedLaunch, Owner, str | None]:
        row = _journal.get(self.home, self.dispatch_id)
        if row is None:
            raise CollectError(f"unknown dispatch {self.dispatch_id}")
        launch = json.loads(row["launch"])
        return launch, Owner.from_launch(launch), launch.get("container_id") if launch.get("container_pending") else None

    @property
    def _scratch(self) -> Path:
        launch, _, _ = self._record()
        return run_folder(self.home, launch)

    def prepare(self, agent: Agent, repo: Path, worktree: Path) -> None:
        folder = guest_account(self.home, agent, repo, worktree)
        launch, owner, _ = self._record()
        if placement_directories(repo, folder) != launch["placement_directories"]:
            raise SecurityError("the Contained repository or account folder changed during admission")
        root = run_folder(self.home, launch)
        root.mkdir(mode=0o700)
        (root / "workspace").mkdir()
        (root / "docker-config").mkdir()
        mount = AccountMount(folder)
        _render(root, launch["image"], mount)
        try:
            container = _start(self.home, self.dispatch_id, root)
        except (DetachError, OSError, SecurityError, ValueError):
            _journal.cancel_container_start(self.home, self.dispatch_id)
            raise
        verify(owner, container, launch["image"], mount)
        if not _journal.record_container(self.home, self.dispatch_id, container):
            raise SecurityError("the runner no longer holds the Contained dispatch")
        _check_tool(owner, container, agent.tool)

    def _destination(self) -> tuple[RecordedLaunch, Owner, str]:
        launch, owner, container = self._record()
        if container is None or not CONTAINER_ID.fullmatch(container):
            raise CollectError("the Contained run has no verified container")
        self._check_engine(owner)
        return launch, owner, container

    @staticmethod
    def _check_engine(owner: Owner) -> None:
        try:
            owner.require_engine()
        except (OSError, SecurityError) as error:
            raise CollectError(str(error), exit_code=4) from None

    @staticmethod
    def _helper(owner: Owner, container: str, action: str, token: str, *args: str, user: str = GUEST_USER, interactive: bool = False) -> list[str]:
        flags = ["--interactive"] if interactive else []
        return owner.docker_command("exec", *flags, "--user", user, container, GUEST_PYTHON, "-I", "-B", GUEST_HELPER, action, token, *args)

    def _probe_call(self, agent: Agent, deadline: float) -> tuple[list[str], dict[str, str]]:
        launch, owner, container = self._destination()
        command = owner.docker_command(
            "exec",
            "--interactive",
            "--user",
            GUEST_USER,
            "--workdir",
            "/",
            container,
            *guest_probe_words(agent, launch["run_token"], deadline),
        )
        return command, owner.environment()

    def probe(self, agent: Agent, cwd: Path, deadline: float) -> Measurement:
        command, environment = self._probe_call(agent, deadline)
        return probe_stdio(agent.tool, command, environment, cwd, deadline, wait_for_exit=True)

    def require_copilot_login(self, home: Path, agent: Agent, stop_requested: Callable[[], bool]) -> None:
        binding = resolve_worker(_settings_io.load(home), agent.worker)
        cwd = self._scratch

        def probe(deadline: float) -> tuple[str, str] | None:
            command, environment = self._probe_call(agent, deadline)
            return load_limits("copilot").check_login_stdio(command, environment, cwd, deadline, stop_requested=stop_requested)

        result = check_copilot_login(home, agent, binding, probe)
        if reason := copilot_login_refusal(agent.id, result):
            raise RunRefusalError(reason)

    def stage(self, home: Path, commit: str, archive: IO[bytes]) -> None:
        launch, owner, container = self._destination()
        command = self._helper(owner, container, "stage-inputs", launch["run_token"], user="root", interactive=True)
        inputs = "attachments" if launch.get("attachment_directory") else "inputs"
        deadline = _exchange.send_archive(home, command, archive, environment=owner.environment(), label=f"{inputs} to the Contained member")
        command = self._helper(owner, container, "checkout", launch["run_token"], commit)
        with tempfile.TemporaryFile(dir=self._scratch) as empty:
            _exchange.send_archive(home, command, empty, environment=owner.environment(), label="the Contained checkout plan", finish_seconds=deadline - time.monotonic())

    def _call(self, action: str, *args: str, timeout: float = 30, stdin: bytes | None = None) -> bytes:
        launch, owner, container = self._destination()
        reply = BytesIO()
        command = self._helper(owner, container, action, launch["run_token"], *args, interactive=stdin is not None)
        self._receive(owner, command, reply, limit=_exchange.PROGRESS_WIRE_LIMIT if action == "progress" else 512, timeout=timeout, stdin=stdin)
        return reply.getvalue()

    def _receive(self, owner: Owner, command: list[str], output: IO[bytes], *, limit: int, timeout: float, stdin: bytes | None = None) -> None:
        try:
            code, detail = _exchange.receive_bytes(command, owner.environment(), output, limit=limit, timeout=timeout, label="the Contained reply", stdin=stdin)
        except (OSError, subprocess.TimeoutExpired):
            raise CollectError("the Contained exchange did not finish; try again later", exit_code=4) from None
        if code:
            if detail and stdin is None:
                print(" ".join(detail.decode("utf-8", "replace").split())[-300:], file=sys.stderr, flush=True)
            raise CollectError("the Contained exchange failed")

    def start(self, agent: Agent) -> None:
        row = _journal.get(self.home, self.dispatch_id)
        assert row is not None
        launch: RecordedLaunch = json.loads(row["launch"])
        try:
            names = launch.get("runtime_secrets", [])
            if not isinstance(names, list):
                raise RuntimeGrantStartError()
            payload = runtime_grant_payload(container_name(launch.get("worker")) or "the container", names, os.environ)
        except ContainerEnvironmentError:
            raise RuntimeGrantStartError() from None
        reply = self._call("start", agent.tool, stdin=payload)
        if payload is not None:
            if reply == START_GRANTS_REFUSED:
                raise RuntimeGrantStartError()
            if reply != b"started\n":
                raise CollectError("the Contained start reply was unavailable", exit_code=4)

    def state(self, *, deadline: float | None = None) -> str:
        scratch = self._scratch
        if (scratch / "result-ready").is_file() or (scratch / "result.tar").is_file():
            return "finished"
        if self._record()[2] is None:
            return "absent"
        timeout = 30 if deadline is None else min(30, max(0.001, deadline - time.monotonic()))
        return _exchange.read_state(self._call("state", timeout=timeout), self.location)

    def stop(self) -> Literal["sealed", "unknown"]:
        if not self._record()[2]:
            return "unknown"
        scratch = self._scratch
        if (scratch / "writers-stopped").is_file() and not (scratch / "result.tar").is_file():
            # The copy never completed. A missing container cannot supply a result.
            _, owner, container = self._destination()
            return "unknown" if self._running(owner, container) is None else "sealed"
        state = self.state()
        if state == "finished":
            return "sealed"
        if state != "absent" and self._call("stop", timeout=45).strip() == b"sealed":
            return "sealed"
        _, owner, container = self._destination()
        self._stop_container(owner, container)
        return "unknown"

    def _stop_container(self, owner: Owner, container: str) -> bool:
        # A missing stop reply is recoverable by inspecting the same ID on the recorded engine.
        running = self._running(owner, container)
        if running:
            with suppress(SecurityError):
                _contained.run(owner.docker_command("stop", "--time", "0", container), env=owner.environment())
            running = self._running(owner, container)
            if running:
                raise CollectError("Docker could not stop the Contained container", exit_code=4)
        return running is not None

    @staticmethod
    def _running(owner: Owner, container: str) -> bool | None:
        try:
            return owner.running(container)
        except (OSError, SecurityError) as error:
            raise CollectError(str(error), exit_code=4) from None

    def result(self, archive: IO[bytes]) -> None:
        scratch = self._scratch
        spool = scratch / "result.tar"
        barrier = scratch / "writers-stopped"
        confirmed = barrier.is_file()
        if not confirmed or not spool.is_file():
            launch, owner, container = self._destination()
            if not confirmed:
                # Keep the seal observation across a crash before the stopped receipt is written.
                atomic_write_bytes(scratch / "result-ready", b"ready\n")
                exists = self._stop_container(owner, container)
                if exists:
                    atomic_write_bytes(barrier, b"stopped\n")
            else:
                running = self._running(owner, container)
                if running:
                    raise CollectError("Docker could not confirm the Contained container stopped", exit_code=4)
                exists = running is False
            if not exists:
                raise CollectError("the Contained run has no verified container", exit_code=4)
            if not spool.is_file():
                result = guest_layout(launch["run_token"]).directory / RESULT
                command = owner.docker_command("cp", f"{container}:{result}", "-")
                print("Receiving the Contained result...", file=sys.stderr, flush=True)
                atomic_write(spool, partial(self._receive, owner, command, limit=_exchange.RESULT_WIRE_LIMIT, timeout=900))
        with spool.open("rb") as source:
            _copy_result(source, archive)

    def discard(self) -> None:
        _, owner, _ = self._record()
        scratch = self._scratch
        try:
            with owner.lock(self.home, timeout=5):
                _journal.remove_owned_container(self.home, self.dispatch_id, owner)
            _exchange.remove_scratch(scratch, scratch.parent)
        except (OSError, SecurityError, Timeout) as error:
            raise CollectError("Docker has not confirmed Contained cleanup; try again later", exit_code=4) from error

    def progress(self) -> str:
        scratch = self._scratch
        if (scratch / "writers-stopped").is_file():
            raise CollectError("the Contained run has stopped; collect its output tails")
        return _exchange.read_progress(self._call("progress"), self.location)


def _copy_result(source: IO[bytes], target: IO[bytes]) -> None:
    # Docker includes the result directory. Pass only its bounded regular files
    # to the shared manifest and result reader.
    refusal = "the result archive contains an unexpected or unbounded file"
    try:
        with tarfile.open(fileobj=source, mode="r|") as incoming, tarfile.open(fileobj=target, mode="w|") as outgoing:
            root = incoming.next()
            if root is None or root.name != RESULT or not root.isdir() or root.size != 0:
                raise CollectError(refusal)
            seen = set()
            while (entry := incoming.next()) is not None:
                directory, _, name = entry.name.partition("/")
                limit = _exchange.RESULT_LIMITS.get(name)
                if directory != RESULT or entry.type not in (tarfile.REGTYPE, tarfile.AREGTYPE) or entry.sparse is not None or limit is None or not 0 <= entry.size <= limit or name in seen:
                    raise CollectError(refusal)
                seen.add(name)
                stream = incoming.extractfile(entry)
                assert stream is not None
                clean = tarfile.TarInfo(name)
                clean.size = entry.size
                with stream:
                    outgoing.addfile(clean, stream)
    except (OSError, ValueError, tarfile.TarError, OverflowError):
        raise CollectError("the result archive is unreadable") from None


def _render(root: Path, image: str, mount: AccountMount) -> None:
    config = json.loads((_contained.DEFINITION / "devcontainer.json").read_text(encoding="utf-8"))
    if issues := _contained.definition_profile_issues(config):
        raise SecurityError("; ".join(issues))
    config.update(image=image, workspaceFolder="/work", workspaceMount=mount.argument())
    config["runArgs"].append("--pull=never")
    (root / "devcontainer.json").write_text(json.dumps(config), encoding="utf-8")


def _start(home: Path, id: str, root: Path) -> str:
    print("Starting the Contained member's Dev Container...", file=sys.stderr, flush=True)
    process = spawn_detached(
        [sys.executable, "-I", "-m", "legion.services.dispatch._contained_up", str(home), id],
        cwd=root,
        stdin=None,
        stdout=root / "up.stdout",
        stderr=root / "up.log",
        environment=os.environ,
    )
    result = root / UP_RESULT
    deadline = time.monotonic() + UP_WAIT_SECONDS
    while True:
        try:
            reply = json.loads(result.read_text(encoding="utf-8"))
        except (FileNotFoundError, PermissionError):
            # Windows can deny the read briefly while the startup process publishes its receipt.
            if process is not None and not _stop_event.still_running(process) and not result.exists():
                raise SecurityError("the Contained startup process ended without a result") from None
            if time.monotonic() >= deadline:
                raise SecurityError("the Contained startup is still pending; Docker cleanup will be retried") from None
            time.sleep(0.05)
        else:
            if "error" in reply:
                raise SecurityError(reply["error"])
            return reply["id"]


def _check_tool(owner: Owner, container_id: str, tool: str) -> None:
    # Verify the UID and selected executable before running the member tool.
    check = 'test "$(id -u)" = 1000 && test -x "$1"'
    command = owner.docker_command("exec", "--user", GUEST_USER, container_id, "/bin/sh", "-c", check, "sh", GUEST_TOOLS[tool])
    if _contained.run(command, env=owner.environment()).exit_code:
        raise SecurityError(f"the Contained image cannot run {tool} as its non-root member")
