import _thread
import contextlib
import os
import shutil
import subprocess
import sys
import tempfile
import time
from collections.abc import Callable
from contextvars import ContextVar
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
from mcp.shared.memory import create_connected_server_and_client_session
from mcp.types import (
    CallToolRequest,
    CallToolResult,
    ServerResult,
    TextContent,
    ToolAnnotations,
)
from pydantic import (
    BaseModel,
    Field,
    JsonValue,
    TypeAdapter,
    ValidationError,
)

from legion.cli import _resolve_home
from legion.cli._answer import Answer, failure
from legion.core import _process, _stop_event
from legion.core._context import ContextFiles, ContextState, overseer_pack
from legion.core._home import legion_home, resolve_directory
from legion.core._run import hidden_creation_flags, is_member
from legion.core._strategy_models import TITLE_LIMIT, ActivityLog
from legion.mcp._bridge import MEMBER_BRIDGE_REFUSAL, JsonObject
from legion.mcp._paging import (
    Page,
    PageBudget,
    PageNumber,
    paged,
)
from legion.services.channels import (
    _channel,
    _inbox,
    _queue,
    _teams,
    _telegram,
)
from legion.services.channels._telegram import OutgoingFile
from legion.services.dispatch import (
    CollectResult,
    Receipt,
    Request,
    close_dispatch,
    collect,
    progress as dispatch_progress,
    start,
)
from legion.services.dispatch._admit import DispatchId
from legion.services.limits import AccountLimits
from legion.services.limits.limit_probes import PROBE_SECONDS
from legion.services.repository._repository import requesting_launch_id, require_guardian
from legion.services.status import StatusReport
from legion.services.status._remember import MemoryReceipt, MemoryScope, remember
from legion.services.status._takeover import TakeoverBrief, overseer_repository, takeover_brief as read_takeover_brief
from legion.services.strategy import StrategyError, Target
from legion.services.strategy import activity as read_activity
from legion.services.strategy import write as write_strategy
from legion.services.strategy._write import BacklogAction, GoalAction

# Leave 5 s for serialization within Copilot's documented 30 s default.
CALL_BUDGET = 25.0
# How long the server gets to end on its own after the stop event, before the process is ended.
STOP_GRACE_SECONDS = 2.0
_call_warnings: ContextVar[list[str]] = ContextVar("call_warnings")


@dataclass(frozen=True)
class _StartedProcess:
    process: Process
    identity: psutil.Process | None


# Tools backed by the CLI run it as a child process, so cancelling a call means ending that process tree.
# The child gets its own temporary folder; it is removed after the child ends, even when the child was killed.
async def _run_cli(
    arguments: list[str],
    home: Optional[Path],
    cwd: Optional[Path] = None,
    *,
    budget: float = CALL_BUDGET,
) -> JsonValue:
    deadline = anyio.current_time() + budget
    temp = Path(tempfile.mkdtemp(prefix="legion-mcp-"))
    try:
        environment = {**os.environ, "TEMP": str(temp), "TMP": str(temp), "TMPDIR": str(temp)}
        returncode, output, errors = await _run_child(arguments, home, cwd, environment, deadline)
    finally:
        shutil.rmtree(temp, ignore_errors=True)
    try:
        answer = Answer.model_validate_json(output)
    except ValidationError:
        if returncode == 0:
            raise
    else:
        if answer.error is not None:
            raise ValueError(answer.error["message"])
        if returncode == 0:
            return answer.data
    raise ValueError(errors.decode("utf-8", errors="replace").strip() or f"legion exited with {returncode}")


async def _run_child(arguments: list[str], home: Optional[Path], cwd: Optional[Path], environment: dict[str, str], deadline: float) -> tuple[int, bytearray, bytearray]:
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
            returncode = await process.wait()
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
    return returncode, output, errors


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


def _progress_sender(ctx: Context, *, limit_check: bool = False) -> Callable[[str], None] | None:
    meta = ctx.request_context.meta
    if meta is None or meta.progressToken is None:
        return None
    # Takeover probes use their own thread pool.
    token = anyio.lowlevel.current_token()
    updates = 0

    async def notify(message: str) -> None:
        nonlocal updates
        updates += 1
        with anyio.move_on_after(1, shield=True), contextlib.suppress(anyio.BrokenResourceError, anyio.ClosedResourceError):
            await ctx.report_progress(updates, message=f"Checking limits for {message}..." if limit_check else message)

    def send(message: str) -> None:
        anyio.from_thread.run(notify, message, token=token)

    return send


def _add_context_tools(server: FastMCP, home: Path | None) -> None:
    @server.tool(
        description="Read this Guardian launch's context. Follow next until empty and join the page text.",
        annotations=ToolAnnotations(readOnlyHint=True, openWorldHint=False),
    )
    async def context(page: PageNumber = 1, tag: str | None = None, max_tokens: PageBudget = None) -> str | Page:
        context_home = resolve_directory(legion_home(_resolve_home(home)))
        launch = await anyio.to_thread.run_sync(lambda: require_guardian(overseer_repository(Path.cwd(), "read context"), context_home))

        files = ContextFiles(context_home, launch)

        async def produce() -> str:
            return await anyio.to_thread.run_sync(lambda: overseer_pack(context_home, launch).text)

        async def complete(read_tag: str) -> None:
            await _finish_in_thread(lambda: files.write_state(ContextState(read_tag, time.time())))

        return await paged("context", produce, home=context_home, scope=[launch.launch_id], page=page, tag=tag, max_tokens=max_tokens, complete=complete)

    @server.tool(
        description="Save one durable owner choice or lesson for later sessions. Requires a Guardian launch for the repository.",
        annotations=ToolAnnotations(readOnlyHint=False, destructiveHint=False, idempotentHint=True, openWorldHint=False),
    )
    async def context_write(action: Literal["add"], text: str, repo: str | None = None, scope: MemoryScope = "repo", override: bool = False) -> Annotated[CallToolResult, MemoryReceipt]:
        del action  # The schema accepts only add.
        folder = Path(repo) if repo is not None else Path.cwd()
        selected_home = _resolve_home(home)
        warnings: list[str] = []
        receipt = await _finish_in_thread(lambda: remember(folder, selected_home, text, scope, override=override, warn=warnings.append))
        return CallToolResult(
            content=[TextContent(type="text", text=receipt.model_dump_json())],
            structuredContent=receipt.model_dump(mode="json"),
            _meta={"warnings": warnings} if warnings else None,
        )

    _close_tool_schemas(server, "context", "context_write")


def _close_tool_schemas(server: FastMCP, *names: str) -> None:
    for name in names:
        registered = server._tool_manager.get_tool(name)
        assert registered is not None
        registered.parameters["additionalProperties"] = False


def _add_dispatch_tool(server: FastMCP, home: Path | None) -> None:
    @server.tool(
        description=(
            "Start a detached member with request and return its receipt. Repeat an interrupted start with the same inputs. "
            "Use progress with id for the latest output, including skipped bytes. "
            "Use collect with id to recover a result. Set abandon only with the owner's approval. "
            "Use close with id to record closure and show account limits. Start, collect and close require a Guardian launch."
        ),
        annotations=ToolAnnotations(readOnlyHint=False, destructiveHint=False, idempotentHint=True, openWorldHint=True),
    )
    async def dispatch(
        ctx: Context, action: Literal["start", "progress", "collect", "close"], request: Request | None = None, id: DispatchId | None = None, abandon: bool = False
    ) -> Receipt | CollectResult | str:
        dispatch_home = legion_home(_resolve_home(home))
        if action == "progress":
            assert id is not None  # Required by action validation.
            return await anyio.to_thread.run_sync(dispatch_progress, dispatch_home, id)

        progress = _progress_sender(ctx, limit_check=action == "close")
        if action == "start":
            assert request is not None
            return await _finish_in_thread(lambda: start(dispatch_home, request, copy_progress=progress))

        assert id is not None
        if action == "collect":

            def settle() -> CollectResult:
                if progress is not None:
                    progress(f"Collecting dispatch {id}...")
                return collect(dispatch_home, id, abandon=abandon, warn=_call_warnings.get().append)

            return await _finish_in_thread(settle)
        return await _finish_in_thread(lambda: close_dispatch(dispatch_home, id, progress=progress, warn=_call_warnings.get().append))


class Sent(BaseModel):
    ids: list[str]


def _add_channel_tools(server: FastMCP, home: Path | None) -> None:
    @server.tool(
        description="Read this launch's channel receiver state and unread owner messages. Marks the returned batch read. Read again while more is true.",
        annotations=ToolAnnotations(readOnlyHint=True),
    )
    async def channel(max_tokens: PageBudget = None) -> _queue.ChannelBatch:
        channel_home = legion_home(_resolve_home(home))
        return await _finish_in_thread(lambda: _queue.read_batch(channel_home, max_tokens, _call_warnings.get().append))

    @server.tool(
        description=(
            "Send a message or files to the owner through this launch's channel, or react to one of the owner's messages. "
            "The channel is the one this Guardian launch owns; no chat or channel is named. "
            "text longer than the kind's limit is split. format is text (default) or markdown, in the kind's own markup. "
            "reply_to and message are message IDs from the channel. Each file needs an absolute path and may say how to send it with as. Returns the sent message IDs. "
            "Requires a Guardian launch with a channel."
        ),
        annotations=ToolAnnotations(readOnlyHint=False, destructiveHint=False, idempotentHint=False, openWorldHint=True),
    )
    async def channel_write(
        action: Literal["send", "react"],
        text: str | None = None,
        format: Literal["text", "markdown"] | None = None,
        reply_to: str | None = None,
        files: list[OutgoingFile] | None = None,
        message: str | None = None,
        emoji: str | None = None,
    ) -> Sent:
        channel_home = legion_home(_resolve_home(home))
        deadline = time.monotonic() + CALL_BUDGET

        def write() -> Sent:
            _, row = _channel.owned_channel(channel_home, "channel_write")
            if row.kind == "teams":
                if files:
                    raise _channel.ChannelError("Teams does not support sending files")
                if action == "send" and (not text or not text.strip()):
                    raise _channel.ChannelError("Teams requires message text")
                return Sent(ids=_teams.write(channel_home, row, deadline, text=text, fmt=format, message=reply_to if action == "send" else message, emoji=emoji))
            if row.kind != "telegram":
                raise _channel.ChannelError(f"channel kind {row.kind} cannot send")
            if action == "send":
                return Sent(ids=_telegram.send(row.id, row.target, text, format, reply_to, files or [], home=channel_home, deadline=deadline))
            assert message is not None  # Required by action validation.
            assert emoji is not None
            _telegram.react(row.id, row.target, message, emoji, home=channel_home, deadline=deadline)
            return Sent(ids=[])

        return await _finish_in_thread(write)

    _close_tool_schemas(server, "channel")


def _add_inbox_tools(server: FastMCP, home: Path | None) -> None:
    @server.tool(
        description="Read this Guardian's unread messages and mark the returned batch read. Read again while more is true.",
        annotations=ToolAnnotations(readOnlyHint=True),
    )
    async def inbox(max_tokens: PageBudget = None) -> _inbox.InboxBatch:
        selected_home = legion_home(_resolve_home(home))
        return await _finish_in_thread(lambda: _inbox.read_batch(selected_home, max_tokens, _call_warnings.get().append))

    @server.tool(
        description="Send a message as this Guardian to one Guardian or a repository's assigned Guardian.",
        annotations=ToolAnnotations(readOnlyHint=False, destructiveHint=False, idempotentHint=False, openWorldHint=True),
    )
    async def inbox_write(
        ctx: Context,
        action: Literal["send"],
        text: Annotated[str, Field(min_length=1)],
        guardian: str | None = None,
        repo: str | None = None,
    ) -> _inbox.InboxReceipt:
        del action
        selected_home = legion_home(_resolve_home(home))
        progress = _progress_sender(ctx)
        return await _finish_in_thread(lambda: _inbox.send_to_guardian(selected_home, text, guardian, repo, _call_warnings.get().append, progress))

    _close_tool_schemas(server, "inbox", "inbox_write")


def _folder_key(folder: Path) -> str:
    return os.path.normcase(str(resolve_directory(folder)))


async def _read_strategy(
    home: Path | None, group: str, action: str, identifier: str | None, all_items: bool, repo: str | None, page: int, tag: str | None, max_tokens: int | None
) -> dict[str, object] | Page:
    if (action == "show") != (identifier is not None):
        raise ValueError("id is required for show and not allowed for list")
    folder = Path(repo) if repo is not None else Path.cwd()

    async def produce() -> dict[str, object]:
        arguments = [group, action, *([identifier] if identifier is not None else []), "--json", *(["--all"] if all_items else [])]
        return TypeAdapter(dict[str, object]).validate_python(await _run_cli(arguments, home, folder))

    return await paged(group, produce, home=legion_home(_resolve_home(home)), scope=[action, identifier, all_items, _folder_key(folder)], page=page, tag=tag, max_tokens=max_tokens)


def _add_status_tool(server: FastMCP, home: Path | None) -> None:
    @server.tool(
        description=(
            "Read Legion status for a repository. The overview includes local version and process checks. "
            "Read the takeover view for context and account limits once per takeover and after context compaction, "
            "after reading all of `context`. The takeover view requires a Guardian launch. "
            "For a paged report, follow next until empty and join the page text."
        ),
        annotations=ToolAnnotations(readOnlyHint=True, openWorldHint=True),
    )
    async def status(
        ctx: Context,
        view: Literal["overview", "takeover"] = "overview",
        repo: str | None = None,
        page: PageNumber = 1,
        tag: str | None = None,
        max_tokens: PageBudget = None,
    ) -> StatusReport | TakeoverBrief | Page:
        folder = Path(repo) if repo is not None else Path.cwd()
        selected_home = _resolve_home(home)
        paging_home = resolve_directory(legion_home(selected_home))
        launch_id = requesting_launch_id() if view == "takeover" else None
        if view == "takeover" and tag is not None:
            receipt = await anyio.to_thread.run_sync(lambda: require_guardian(overseer_repository(folder, "read a takeover brief"), paging_home))
            launch_id = receipt.launch_id
        folder_key = _folder_key(folder)

        progress = _progress_sender(ctx, limit_check=True)

        async def produce() -> StatusReport | TakeoverBrief:
            if view == "overview":
                return StatusReport.model_validate(await _run_cli(["status", "--json"], home, folder))
            return await _finish_in_thread(lambda: read_takeover_brief(folder, selected_home, progress=progress))

        return await paged("status", produce, home=paging_home, scope=[view, folder_key, launch_id], page=page, tag=tag, max_tokens=max_tokens)


_ACTION_ARGUMENTS: dict[str, dict[str, tuple[set[str], set[str]]]] = {  # Required and optional keys by tool and action.
    "dispatch": {
        "start": ({"request"}, set()),
        "progress": ({"id"}, set()),
        "collect": ({"id"}, {"abandon"}),
        "close": ({"id"}, set()),
    },
    "channel_write": {
        "send": (set(), {"text", "format", "reply_to", "files"}),
        "react": ({"message", "emoji"}, set()),
    },
}


def _tool_call_error(request: CallToolRequest) -> str | None:
    if is_member(os.environ):
        return "Legion members do not use MCP tools"
    tool = request.params.name
    if tool not in _ACTION_ARGUMENTS:
        return None
    arguments = request.params.arguments or {}
    action = arguments.get("action")
    if isinstance(action, str) and action in _ACTION_ARGUMENTS[tool]:
        # Check supplied keys before FastMCP fills defaults. The generated schema checks types and the action enum.
        required, optional = _ACTION_ARGUMENTS[tool][action]
        if missing := sorted(key for key in required if arguments.get(key) is None):
            return f"Input validation error: {tool} {action} requires {', '.join(missing)}"
        if unexpected := sorted(arguments.keys() - required - optional - {"action"}):
            return f"Input validation error: {tool} {action} does not accept {', '.join(unexpected)}"
        if (tool, action) == ("channel_write", "send") and not (arguments.get("text") or arguments.get("files")):
            return "Input validation error: channel_write send needs text or files"
    return None


def _check_tool_calls(server: FastMCP) -> None:
    # FastMCP permits coercion (including JSON strings into arrays) without input validation.
    protocol = server._mcp_server
    protocol.call_tool(validate_input=True)(server.call_tool)
    validated_call = protocol.request_handlers[CallToolRequest]

    async def checked_call(request: CallToolRequest) -> ServerResult:
        if error := _tool_call_error(request):
            return ServerResult(CallToolResult(isError=True, content=[TextContent(type="text", text=error)]))
        warnings: list[str] = []
        token = _call_warnings.set(warnings)
        try:
            result = await validated_call(request)
        finally:
            _call_warnings.reset(token)
        if warnings and isinstance(result.root, CallToolResult) and not result.root.isError:
            result.root.meta = {**(result.root.meta or {}), "warnings": warnings}
        return result

    protocol.request_handlers[CallToolRequest] = checked_call


def build(home: Optional[Path] = None) -> FastMCP:
    server = FastMCP("legion", log_level="ERROR")
    _check_tool_calls(server)

    _add_status_tool(server, home)
    _add_context_tools(server, home)

    @server.tool(
        description="Check quota live for named accounts and show running member counts. Each call returns that call's reading, or unknown with the reason.",
        annotations=ToolAnnotations(readOnlyHint=False, destructiveHint=False, openWorldHint=True),
    )
    async def limits(accounts: list[str]) -> list[AccountLimits]:
        arguments = ["limits", "--json"]
        for account in accounts:
            arguments += ["--id", account]
        return TypeAdapter(list[AccountLimits]).validate_python(await _run_cli(arguments, home, budget=CALL_BUDGET + 2 * PROBE_SECONDS * len(accounts)))

    _add_dispatch_tool(server, home)
    _add_channel_tools(server, home)
    _add_inbox_tools(server, home)

    @server.tool(
        description="List goals, or show one by id or unique title part, with the tag of each file read. all=true adds closed items from history.",
        annotations=ToolAnnotations(readOnlyHint=True, openWorldHint=False),
    )
    async def goals(
        action: Literal["list", "show"],
        id: str | None = None,
        all: bool = False,
        repo: str | None = None,
        page: PageNumber = 1,
        tag: str | None = None,
        max_tokens: PageBudget = None,
    ) -> dict[str, object] | Page:
        return await _read_strategy(home, "goals", action, id, all, repo, page, tag, max_tokens)

    @server.tool(
        description="List the backlog, or show one item by id, with the tag of each file read. all=true adds closed items from history.",
        annotations=ToolAnnotations(readOnlyHint=True, openWorldHint=False),
    )
    async def backlog(
        action: Literal["list", "show"],
        id: str | None = None,
        all: bool = False,
        repo: str | None = None,
        page: PageNumber = 1,
        tag: str | None = None,
        max_tokens: PageBudget = None,
    ) -> dict[str, object] | Page:
        return await _read_strategy(home, "backlog", action, id, all, repo, page, tag, max_tokens)

    @server.tool(
        description="Read the roadmap changes made since a tag, oldest first, from the activity log. A tag older than the log, or none, answers read fresh.",
        annotations=ToolAnnotations(readOnlyHint=True, openWorldHint=False),
    )
    async def activity(
        since: str,
        repo: str | None = None,
        page: PageNumber = 1,
        tag: str | None = None,
        max_tokens: PageBudget = None,
    ) -> ActivityLog | Page:
        folder = Path(repo) if repo is not None else Path.cwd()
        owner_home = legion_home(_resolve_home(home))

        async def produce() -> ActivityLog:
            return await anyio.to_thread.run_sync(read_activity, folder, since)

        return await paged("activity", produce, home=owner_home, scope=[since, _folder_key(folder)], page=page, tag=tag, max_tokens=max_tokens)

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


# The shell bridge: one call through an in-memory session with the same server, so validation, request context and time limits are MCP's.
# `arguments` builds the argument object from the tool's input schema; a ValueError from it is a usage problem.
async def call(home: Optional[Path], tool: str, arguments: Callable[[JsonObject], JsonObject], report: Optional[Callable[[str], None]] = None) -> Answer:
    if is_member(os.environ):
        return failure("refused", MEMBER_BRIDGE_REFUSAL)
    server = build(home)

    async def on_progress(progress: float, total: float | None, message: str | None) -> None:
        # The SDK fixes this signature; only the message is shown.
        del progress, total
        if report is not None and message is not None:
            report(message)

    async with create_connected_server_and_client_session(server) as session:
        listed = {item.name: item for item in (await session.list_tools()).tools}
        if tool not in listed:
            return failure("usage", f"unknown tool {tool!r}; run legion mcp --help")
        schema = listed[tool].inputSchema
        try:
            argument_object = arguments(schema)
        except ValueError as error:
            return failure("usage", str(error))
        if "max_tokens" in schema.get("properties", {}):
            argument_object.setdefault("max_tokens", 0)
        result = await session.call_tool(tool, argument_object, progress_callback=on_progress)
    text = "\n".join(part.text for part in result.content if isinstance(part, TextContent))
    if result.isError:
        text = text.removeprefix(f"Error executing tool {tool}: ")
        return failure("usage" if text.startswith("Input validation error") else "failed", text)
    data: JsonValue = result.structuredContent if result.structuredContent is not None else text
    # The SDK wraps unions, lists and strings as {"result": value}.
    registered = server._tool_manager.get_tool(tool)
    if result.structuredContent is not None and registered is not None and registered.fn_metadata.wrap_output:
        data = result.structuredContent["result"]
    warnings = (result.meta or {}).get("warnings", [])
    return Answer(ok=True, data=data, warnings=warnings)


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
