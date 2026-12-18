import _thread
import contextlib
import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Annotated, Literal, Optional

import anyio
import psutil
from anyio.abc import (
    ByteReceiveStream,
    Process,
)
from mcp.server.fastmcp import Context, FastMCP
from mcp.types import ToolAnnotations
from pydantic import Field, TypeAdapter

from legion.cli import _resolve_home
from legion.core import _process, _stop_event
from legion.core._home import legion_home
from legion.core._run import hidden_creation_flags, is_member
from legion.core._strategy_models import TITLE_LIMIT, ActivityLog
from legion.services.dispatch import (
    Receipt,
    Request,
    close_dispatch,
    progress as dispatch_progress,
    start,
)
from legion.services.dispatch._admit import DispatchId
from legion.services.limits import AccountLimits
from legion.services.limits.limit_probes import PROBE_SECONDS
from legion.services.status import StatusReport
from legion.services.status._remember import MemoryReceipt, MemoryScope
from legion.services.status._takeover import TakeoverBrief, takeover_brief as read_takeover_brief
from legion.services.strategy import StrategyError, Target
from legion.services.strategy import write as write_strategy
from legion.services.strategy._write import BacklogAction, GoalAction

# Leave 5 s for serialization within Copilot's documented 30 s default.
CALL_BUDGET = 25.0
# How long the server gets to end on its own after the stop event, before the process is ended.
STOP_GRACE_SECONDS = 2.0


@dataclass(frozen=True)
class _StartedProcess:
    process: Process
    identity: psutil.Process | None


# Members may read goals and the backlog.
def _refuse_member(message: str = "Legion members do not use MCP tools") -> None:
    if is_member(os.environ):
        raise ValueError(message)


# Tools backed by the CLI run it as a child process, so cancelling a call means ending that process tree.
# The child gets its own temporary folder; it is removed after the child ends, even when the child was killed.
async def _run_cli(
    arguments: list[str],
    home: Optional[Path],
    cwd: Optional[Path] = None,
    *,
    budget: float = CALL_BUDGET,
) -> bytes:
    deadline = anyio.current_time() + budget
    temp = Path(tempfile.mkdtemp(prefix="legion-mcp-"))
    try:
        environment = {**os.environ, "TEMP": str(temp), "TMP": str(temp), "TMPDIR": str(temp)}
        return await _run_child(arguments, home, cwd, environment, deadline)
    finally:
        shutil.rmtree(temp, ignore_errors=True)


async def _run_child(arguments: list[str], home: Optional[Path], cwd: Optional[Path], environment: dict[str, str], deadline: float) -> bytes:
    # -I keeps a repository-local module in the working folder from shadowing the installed package.
    command = [sys.executable, "-I", "-m", "legion.cli", *(["--home", str(home)] if home is not None else []), *arguments]
    output = bytearray()
    errors = bytearray()

    async def collect(stream: ByteReceiveStream, buffer: bytearray) -> None:
        async for chunk in stream:
            buffer.extend(chunk)

    child = await _start(command, cwd, environment)
    process = child.process
    try:
        with anyio.fail_at(deadline):
            async with anyio.create_task_group() as group:
                assert process.stdout is not None
                assert process.stderr is not None
                group.start_soon(collect, process.stdout, output)
                group.start_soon(collect, process.stderr, errors)
            await process.wait()
    except TimeoutError:
        raise ValueError("MCP call deadline exceeded") from None
    finally:
        # Also runs on cancel or EOF; the shield lets the cleanup finish.
        with anyio.CancelScope(shield=True):
            try:
                if child.identity is not None:
                    await anyio.to_thread.run_sync(_process.end_tree, child.identity)
            finally:
                await process.aclose()
    if process.returncode != 0:
        raise ValueError(errors.decode("utf-8", errors="replace").strip() or f"legion exited with {process.returncode}")
    return bytes(output)


# Starting is short; shielding it means a started child is always known to the cleanup of its caller.
async def _start(command: list[str], cwd: Optional[Path], environment: dict[str, str]) -> _StartedProcess:
    with anyio.CancelScope(shield=True):
        process = await anyio.open_process(command, stdin=subprocess.DEVNULL, cwd=cwd, env=environment, creationflags=hidden_creation_flags())
        # Keep the identity from spawn: psutil checks it before signalling, so a reused pid is never hit.
        try:
            return _StartedProcess(process=process, identity=psutil.Process(process.pid))
        except psutil.NoSuchProcess:
            return _StartedProcess(process=process, identity=None)
    raise AssertionError("unreachable: the shielded start always returns")  # pyright cannot see that a shield never swallows


async def _finish_in_thread[T](operation: Callable[[], T]) -> T:
    try:
        return await anyio.to_thread.run_sync(operation, abandon_on_cancel=False)
    finally:
        # The operation must finish, but the SDK already answered a cancelled request.
        await anyio.lowlevel.checkpoint_if_cancelled()


def _add_takeover_tools(server: FastMCP, home: Path | None) -> None:
    @server.tool(
        description="Read takeover context and account limits once per takeover and after context compaction, after `legion context refresh` and a full read of its pack. Requires a Guardian launch.",
        annotations=ToolAnnotations(readOnlyHint=False, destructiveHint=False, openWorldHint=True),
    )
    async def takeover_brief(repo: str | None = None) -> TakeoverBrief:
        _refuse_member("Legion members cannot read a takeover brief.")
        folder = Path(repo) if repo is not None else Path.cwd()
        return await _finish_in_thread(lambda: read_takeover_brief(folder, _resolve_home(home)))

    @server.tool(
        description="Save one durable owner choice or lesson for later sessions. Requires a Guardian launch for the repository.",
        annotations=ToolAnnotations(readOnlyHint=False, destructiveHint=False, idempotentHint=True, openWorldHint=False),
    )
    async def remember(text: str, scope: MemoryScope = "repo", repo: str | None = None, override: bool = False) -> MemoryReceipt:
        repo_args = ["--repo", repo] if repo is not None else []
        override_args = ["--override"] if override else []
        arguments = ["remember", "--scope", scope, "--json", *repo_args, *override_args, "--", text]
        report = await _run_cli(arguments, home)
        return MemoryReceipt.model_validate_json(report)


def _add_dispatch_tools(server: FastMCP, home: Path | None) -> None:
    @server.tool(
        description="Start a detached member and return its receipt. Repeat an interrupted call with the same ID and inputs.",
        annotations=ToolAnnotations(readOnlyHint=False, destructiveHint=False, idempotentHint=True, openWorldHint=True),
    )
    async def dispatch(request: Request, ctx: Context) -> Receipt:
        dispatch_home = legion_home(_resolve_home(home))
        updates = 0

        async def notify(progress: int, message: str) -> None:
            # A cancelled or stalled connection must not stop admission.
            with anyio.move_on_after(1, shield=True), contextlib.suppress(anyio.BrokenResourceError, anyio.ClosedResourceError):
                await ctx.report_progress(progress, message=message)

        def copy_progress(message: str) -> None:
            nonlocal updates
            updates += 1
            anyio.from_thread.run(notify, updates, message)

        meta = ctx.request_context.meta
        progress = copy_progress if meta is not None and meta.progressToken is not None else None
        # Keep admission running if the caller cancels after the worker starts.
        return await _finish_in_thread(lambda: start(dispatch_home, request, copy_progress=progress))

    @server.tool(
        description="Close a finished dispatch and show its account limits. Requires a Guardian launch for the run's repository. The journal keeps the closed run.",
        annotations=ToolAnnotations(readOnlyHint=False, destructiveHint=False, idempotentHint=True, openWorldHint=True),
    )
    async def dispatch_close(id: DispatchId) -> str:
        return await _finish_in_thread(lambda: close_dispatch(legion_home(_resolve_home(home)), id))

    @server.tool(
        description="Read the latest output from a remote member, with a count of skipped bytes.",
        annotations=ToolAnnotations(readOnlyHint=True, openWorldHint=True),
    )
    async def progress(id: DispatchId) -> str:
        _refuse_member("a member cannot read dispatch progress")
        return await anyio.to_thread.run_sync(lambda: dispatch_progress(legion_home(_resolve_home(home)), id))


def build(home: Optional[Path] = None) -> FastMCP:
    server = FastMCP("legion", log_level="ERROR")
    # FastMCP permits coercion (including JSON strings into arrays) by default.
    server._mcp_server.call_tool(validate_input=True)(server.call_tool)

    @server.tool(description="Read Legion status for a repository, with local version and process checks.", annotations=ToolAnnotations(readOnlyHint=True, openWorldHint=False))
    async def status(repo: Optional[str] = None) -> StatusReport:
        _refuse_member()
        report = await _run_cli(["status", "--json"], home, Path(repo) if repo is not None else None)
        return StatusReport.model_validate_json(report)

    _add_takeover_tools(server, home)

    @server.tool(
        description="Check quota live for named accounts and show running member counts. Each call returns that call's reading, or unknown with the reason.",
        annotations=ToolAnnotations(readOnlyHint=False, destructiveHint=False, openWorldHint=True),
    )
    async def limits(accounts: list[str]) -> list[AccountLimits]:
        _refuse_member()
        arguments = ["limits", "--json"]
        for account in accounts:
            arguments += ["--id", account]
        return TypeAdapter(list[AccountLimits]).validate_json(await _run_cli(arguments, home, budget=CALL_BUDGET + 2 * PROBE_SECONDS * len(accounts)))

    _add_dispatch_tools(server, home)

    async def read_strategy(group: str, action: str, identifier: Optional[str], all_items: bool, repo: Optional[str]) -> dict[str, object]:
        if (action == "show") != (identifier is not None):
            raise ValueError("id is required for show and not allowed for list")
        arguments = [group, action, *([identifier] if identifier is not None else []), "--json", *(["--all"] if all_items else [])]
        return json.loads(await _run_cli(arguments, home, Path(repo) if repo is not None else None))

    @server.tool(
        description="List goals, or show one by id or unique title part, in the same JSON as legion goals, with the tag of each file read. all=true adds closed items from history.",
        annotations=ToolAnnotations(readOnlyHint=True, openWorldHint=False),
    )
    async def goals(action: Literal["list", "show"], id: Optional[str] = None, all: bool = False, repo: Optional[str] = None) -> dict[str, object]:
        return await read_strategy("goals", action, id, all, repo)

    @server.tool(
        description="List the backlog, or show one item by id, in the same JSON as legion backlog, with the tag of each file read. all=true adds closed items from history.",
        annotations=ToolAnnotations(readOnlyHint=True, openWorldHint=False),
    )
    async def backlog(action: Literal["list", "show"], id: Optional[str] = None, all: bool = False, repo: Optional[str] = None) -> dict[str, object]:
        return await read_strategy("backlog", action, id, all, repo)

    @server.tool(
        description="Read the roadmap changes made since a tag, oldest first, from the activity log. A tag older than the log, or none, answers read fresh.",
        annotations=ToolAnnotations(readOnlyHint=True, openWorldHint=False),
    )
    async def activity(since: str, repo: Optional[str] = None) -> ActivityLog:
        _refuse_member("Legion members cannot read the activity log")
        return ActivityLog.model_validate_json(await _run_cli(["activity", since, "--json"], home, Path(repo) if repo is not None else None))

    # Writes run in this process, one short call each; the lock and Git calls have their own limits inside the 25 s budget.
    async def change_strategy(
        group: Literal["goals", "backlog"],
        action: BacklogAction,
        item: Optional[dict[str, object]],
        why: Optional[str],
        target: Optional[Target],
        repo: Optional[str],
        intent: Optional[str],
        tags: dict[str, str],
    ) -> dict[str, object]:
        root = Path(repo) if repo is not None else Path.cwd()
        try:
            return await anyio.to_thread.run_sync(lambda: write_strategy(root, group, action, item, why, target, intent=intent, tags=tags, home=_resolve_home(home)))
        except StrategyError as error:
            raise ValueError(str(error)) from None

    writes = ToolAnnotations(readOnlyHint=False, destructiveHint=True, idempotentHint=False, openWorldHint=False)

    @server.tool(
        description=(
            "Change goals, milestones and tasks and commit it: add, set, move, reorder or close. "
            "Adding a goal or milestone requires intent (the owner's shaped words) and accepts why for the reason. "
            "For existing work send the item as read; target holds kind, parent ids, number, order and historyFile. "
            "For move send only item.id, its current integer revision, the requested status and any needed source parent IDs or waitingOn. "
            "Send the required tags from your reads."
        ),
        annotations=writes,
    )
    async def goals_write(
        action: GoalAction,
        tags: dict[str, str],
        item: Annotated[Optional[dict[str, object]], Field(json_schema_extra={"properties": {"title": {"maxLength": TITLE_LIMIT}}})] = None,
        repo: Optional[str] = None,
        why: Optional[str] = None,
        target: Optional[Target] = None,
        intent: Optional[str] = None,
    ) -> dict[str, object]:
        return await change_strategy("goals", action, item, why, target, repo, intent, tags)

    @server.tool(
        description=(
            "Change the backlog and commit it: add, set, move, reorder, close or pick_up. "
            "Adding an item requires intent (the owner's shaped words) along with item.reason. "
            "For existing work send the item as read; for pick_up target holds kind, parent ids, number and title. "
            "Send the required tags from your reads."
        ),
        annotations=writes,
    )
    async def backlog_write(
        action: BacklogAction,
        tags: dict[str, str],
        item: Optional[dict[str, object]] = None,
        repo: Optional[str] = None,
        why: Optional[str] = None,
        target: Optional[Target] = None,
        intent: Optional[str] = None,
    ) -> dict[str, object]:
        return await change_strategy("backlog", action, item, why, target, repo, intent, tags)

    return server


# The stop event interrupts the server. A blocked read of stdin cannot be cancelled, so the process ends after a short grace.
def _stop_serving() -> None:
    _thread.interrupt_main()
    time.sleep(STOP_GRACE_SECONDS)
    os._exit(0)


# While it serves, this process is registered for the stop event; an update makes it exit.
def main(home: Optional[Path] = None) -> int:
    with _stop_event.registered(legion_home(_resolve_home(home)), _stop_serving), contextlib.suppress(KeyboardInterrupt):
        build(home).run(transport="stdio")
    return 0
