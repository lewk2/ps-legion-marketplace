# A stopped Guardian uses the console and the Teams socket to verify a personal chat.

import asyncio
import getpass
import re
import secrets
import warnings
from collections.abc import Callable
from contextlib import ExitStack, suppress
from pathlib import Path
from time import monotonic
from typing import Any
from uuid import UUID, uuid4

import click
from filelock import FileLock, Timeout

from legion.core import _home
from legion.core._settings_models import NAME_PATTERN, Channel
from legion.services.channels import _teams

_CONNECT_TIMEOUT = 30
_CODE_TIMEOUT = 120
_AUTH_FAILED = "Teams pairing failed during socket authentication. Check the bot client ID, tenant ID and client secret, and that the bot has Socket Mode enabled."
_CODE_EXPIRED = "Teams pairing code expired. Run the pairing command again."


def claim_bot_identities(home: Path, channel_id: str, claim: ExitStack) -> None:
    # Different channel IDs must not open pairing sockets for the same bot or publish competing bindings.
    path = _teams.folder(home, channel_id).parent / "pairing.lock"
    if not _home.owner_path_safe(path, home):
        raise _teams.TeamsError(_home.link_refusal(path))
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    try:
        claim.enter_context(FileLock(path, timeout=0))
    except Timeout:
        raise _teams.TeamsError("Another Teams channel is being paired; finish it first") from None


def _require_unique_bot(home: Path, channel_id: str, client_id: str) -> None:
    directory = _teams.folder(home, channel_id).parent
    for candidate in directory.iterdir():
        if candidate.name == channel_id or not re.fullmatch(NAME_PATTERN, candidate.name):
            continue
        other = _teams.binding_at(home, candidate.name)
        if other is not None and other.client_id.casefold() == client_id:
            raise _teams.TeamsError(f"Teams bot client ID is already bound or reserved for channel {candidate.name}; use that channel ID or remove it with legion channel remove --id {candidate.name}")


def _hidden(prompt: str) -> str:
    with warnings.catch_warnings():
        # getpass may otherwise fall back to echoing through standard input.
        warnings.simplefilter("error", getpass.GetPassWarning)
        try:
            return getpass.getpass(prompt)
        except getpass.GetPassWarning:
            raise _teams.TeamsError("Teams pairing needs a terminal that can hide input") from None


def _guid(field: str) -> str:
    text = _hidden(f"Teams {field}: ").strip().lower()
    try:
        if str(UUID(text)) == text:
            return text
    except ValueError:
        pass
    raise _teams.TeamsError(f"Teams {field} must be a GUID")


async def _match_dm(app: Any, tenant_id: str, code: str) -> _teams.PersonalMessage:
    loop = asyncio.get_running_loop()
    ready: asyncio.Future[None] = loop.create_future()
    match: asyncio.Future[_teams.PersonalMessage] = loop.create_future()
    deadline = 0.0

    def on_ready(_event: Any) -> None:
        nonlocal deadline
        if not ready.done() and app.socket_mode.status == "ready":
            deadline = monotonic() + _CODE_TIMEOUT
            click.echo("Send this code exactly as shown in a personal Teams message to the bot within two minutes.")
            click.echo(f"Teams pairing code: {code}")
            ready.set_result(None)

    async def on_message(context: Any) -> None:
        if not ready.done() or match.done():
            return
        if monotonic() >= deadline:
            match.set_exception(_teams.TeamsError(_CODE_EXPIRED))
            return
        activity = context.activity
        if getattr(activity, "text", None) != code:
            return
        message = _teams.personal_message(activity, tenant_id)
        if message is not None:
            match.set_result(message)

    start = None
    try:
        app.socket_mode.events.on("ready", on_ready)
        app.on_message(on_message)
        # Socket Mode dials out. An explicit port bypasses the SDK's PORT fallback.
        start = asyncio.create_task(app.start(port=3978))
        await asyncio.wait({start, ready}, timeout=_CONNECT_TIMEOUT, return_when=asyncio.FIRST_COMPLETED)
        if not ready.done():
            raise _teams.TeamsError(_AUTH_FAILED)
        await asyncio.wait({start, match}, timeout=max(0, deadline - monotonic()), return_when=asyncio.FIRST_COMPLETED)
        if match.done():
            return match.result()
        if start.done():
            raise _teams.TeamsError("Teams pairing socket closed before receiving the code. Run the pairing command again.")
        raise _teams.TeamsError(_CODE_EXPIRED)
    finally:
        if start is not None:
            start.cancel()
            await asyncio.gather(start, return_exceptions=True)
        ready.cancel()
        match.cancel()
        with suppress(Exception):
            await app.stop()


def _verified_binding(client_id: str, tenant_id: str, secret: str, key: str) -> _teams.TeamsBinding | None:
    # Avoid characters that look alike.
    characters = "".join(secrets.choice("ABCDEFGHJKLMNPQRSTUVWXYZ23456789") for _ in range(10))
    code = f"{characters[:5]}-{characters[5:]}"
    click.echo("Authenticating the Teams bot and opening the pairing socket.")
    with _teams.quiet_sdk():
        try:
            app = _teams.new_app(client_id, tenant_id, secret)
        except _teams.TeamsError:
            raise
        except Exception:
            raise _teams.TeamsError(_AUTH_FAILED) from None
        try:
            message = asyncio.run(_match_dm(app, tenant_id, code))
        except _teams.TeamsError:
            raise
        except Exception:
            raise _teams.TeamsError("Teams pairing failed during the personal chat exchange; run the pairing command again") from None
    try:
        binding = _teams.TeamsBinding.model_validate(
            {"schemaVersion": 1, "key": key, "clientId": client_id, "tenantId": tenant_id, "senderId": message.sender_id, "conversationId": message.conversation_id}
        )
    except ValueError:
        raise _teams.TeamsError("Teams pairing received an invalid personal chat identity") from None
    click.echo(f"Confirm Teams chat {binding.conversation_id} from Entra sender {binding.sender_id} in tenant {binding.tenant_id}.")
    answer = click.prompt("Save this verified Teams chat? [y/N]", default="", show_default=False).strip().lower()
    return binding if answer == "y" else None


def pair(
    home: Path,
    channel_id: str,
    existing: Channel | None,
    verify: Callable[[], None],
    publish: Callable[[_teams.TeamsBinding], None],
) -> int:
    if not _teams.installed():
        raise _teams.TeamsError(_teams.MISSING_EXTRA)
    # Refuse linked or unreadable destinations before asking for credentials.
    previous = _teams.binding_at(home, channel_id)
    if existing is not None:
        key = existing.target
        if previous is not None and previous.key != key:
            raise _teams.TeamsError(f"Teams binding key for channel {channel_id} does not match settings; restore its verified binding")
    else:
        key = previous.key if previous is not None else uuid4().hex
    try:
        client_id = _guid("bot client ID")
        tenant_id = _guid("tenant ID")
        secret = _hidden("Teams client secret: ").strip()
        if not secret:
            raise _teams.TeamsError("Teams client secret is required")
        _require_unique_bot(home, channel_id, client_id)
        binding = _verified_binding(client_id, tenant_id, secret, key)
        if binding is None:
            raise click.Abort
    except (EOFError, KeyboardInterrupt, click.Abort):
        click.echo("Teams pairing cancelled.")
        return 0

    verify()
    already_saved = False
    if existing is not None and previous == binding:
        try:
            already_saved = secrets.compare_digest(_teams.read_secret(home, channel_id).encode(), secret.encode())
        except _teams.TeamsError as error:
            if error.code not in (_teams.CheckCode.MISSING_SECRET, _teams.CheckCode.UNAVAILABLE_VAULT):
                raise
    if not already_saved:
        if previous is None:
            # Make an interrupted first pairing discoverable by channel remove.
            _teams.write_binding(home, channel_id, binding)
        _teams.store_secret(home, channel_id, secret)
        if previous is not None and previous != binding:
            _teams.write_binding(home, channel_id, binding)
    del secret
    publish(binding)
    click.echo(f"skip: Teams channel {channel_id} (already done)" if already_saved else f"paired: Teams channel {channel_id}")
    return 0
