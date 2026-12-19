# Claude's stdio adapter. Launch authorization and socket ownership stay in the transport.

import asyncio
import logging
import os
import sys
from collections.abc import Callable
from contextlib import redirect_stdout
from pathlib import Path
from typing import Any, TextIO

from legion.core import _home, _run
from legion.core._launch_record import (
    LAUNCH_ID,
    LAUNCH_ID_PATTERN,
    GuardianLaunch,
    launch_path,
    read_guardian_launch,
)
from legion.services.channels import _channel, _listener

from . import transport as _teams

_OWNERSHIP_INTERVAL = 1
_INSTRUCTIONS = "Teams messages arrive as channel events. Reply with Legion’s channel_write tool."


def _candidate(home: Path) -> GuardianLaunch | None:
    launch_id = os.environ.get(LAUNCH_ID, "")
    if _run.is_member(os.environ) or not LAUNCH_ID_PATTERN.fullmatch(launch_id):
        return None
    if not _home.owner_path_safe(launch_path(home, launch_id), home):
        return None
    receipt = read_guardian_launch(home, launch_id)
    return receipt if receipt is not None and receipt.channel and receipt.tool == "claude" else None


async def _watch_claim(require_claim: Callable[[], None], receiver: asyncio.Task[int]) -> None:
    while True:
        await asyncio.sleep(_OWNERSHIP_INTERVAL)
        if receiver.done() or receiver.cancelling():
            return
        try:
            require_claim()
        except _teams.TeamsError:
            receiver.cancel()
            return


async def _serve(home: Path, candidate: GuardianLaunch | None, protocol: TextIO) -> None:
    # Decide the receipt path before loading the optional MCP extra. Its stdio
    # transport handles UTF-8 JSON-RPC and the pinned server negotiates revisions.
    from anyio import wrap_file
    from mcp import types
    from mcp.server.lowlevel import Server
    from mcp.server.stdio import stdio_server
    from mcp.shared.message import SessionMessage

    async with stdio_server(stdout=wrap_file(protocol)) as (incoming, outgoing):
        initialized = asyncio.Event()
        admission: asyncio.Future[Callable[[], None] | None] = asyncio.get_running_loop().create_future()
        tasks: list[asyncio.Task[Any]] = []

        async def on_claim(require_claim: Callable[[], None]) -> None:
            admission.set_result(require_claim)
            await initialized.wait()

        async def notify(text: str) -> None:
            frame = types.JSONRPCNotification(jsonrpc="2.0", method="notifications/claude/channel", params={"content": text})
            await outgoing.send(SessionMessage(types.JSONRPCMessage(frame)))

        async def receive(receipt: GuardianLaunch) -> int:
            try:
                with _listener.receiver(home, receipt.channel, receipt.repo, receipt.launch_id, push_kind="teams") as (row, pid_file, require_owner):
                    return await _teams.listen(home, row, receipt.launch_id, pid_file, require_owner, notify=notify, on_claim=on_claim)
            except _listener.ReceiverConflictError:
                print("Teams receiver claim is already held", file=sys.stderr)
                return 1
            except _channel.ChannelError:
                return 1
            finally:
                if not admission.done():
                    admission.set_result(None)

        server: Server[Any, Any] = Server("teams")
        capabilities = {}
        try:
            if candidate is not None:
                receiver = asyncio.create_task(receive(candidate))
                tasks.append(receiver)
                require_claim = await admission
                if require_claim is not None:
                    tasks.append(asyncio.create_task(_watch_claim(require_claim, receiver)))
                    server.instructions = _INSTRUCTIONS
                    capabilities = {"claude/channel": {}}

                    async def on_initialized(_notification: types.InitializedNotification) -> None:
                        initialized.set()

                    server.notification_handlers[types.InitializedNotification] = on_initialized

            options = server.create_initialization_options(experimental_capabilities=capabilities)
            if not capabilities:
                options.capabilities.experimental = None
            await server.run(incoming, outgoing, options)
        finally:
            for task in tasks:
                if not task.done() and not task.cancelling():
                    task.cancel()
            await asyncio.gather(*tasks, return_exceptions=True)


def main(home: Path | None = None) -> int:
    root = _home.legion_home(home)
    candidate = _candidate(root)
    level = logging.Logger.manager.disable
    # Preserve the pipe before redirecting fd-level writers. Drop Python stdout
    # prints and library logs since their content can include credentials.
    with os.fdopen(os.dup(1), "w", encoding="utf-8", newline="\n") as protocol, open(os.devnull, "w", encoding="utf-8") as discard, redirect_stdout(discard):
        os.dup2(2, 1)
        logging.disable(logging.CRITICAL)
        try:
            asyncio.run(_serve(root, candidate, protocol))
        except KeyboardInterrupt:
            return 0
        except ModuleNotFoundError as error:
            if error.name == "mcp":
                print("MCP dependencies are missing; run legion setup.", file=sys.stderr)
                return 1
            print("Teams channel failed during MCP stdio", file=sys.stderr)
            return 1
        except Exception:
            print("Teams channel failed during MCP stdio", file=sys.stderr)
            return 1
        finally:
            logging.disable(level)
            os.dup2(protocol.fileno(), 1)
    return 0
