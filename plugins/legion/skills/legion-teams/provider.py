# The Teams provider. Only the skill talks to the SDK and the OS vault.

import os
from contextlib import ExitStack
from pathlib import Path
from typing import Literal

import click

from legion.core import _home, _settings_io
from legion.core._plugin import skill_file
from legion.core._settings_models import Agent, Channel
from legion.services.accounts._accounts import get_tool
from legion.services.channels import _channel, _receivers
from legion.services.lifecycle import _targets
from legion.services.status import TeamsReadiness

for filename in ("transport.py", "pairing.py", "claude_push.py"):
    skill_file(Path(__file__).parent, filename)

from . import claude_push, pairing, transport  # noqa: E402

listen = transport.listen
read_binding = transport.read_binding
vault_ready = transport.vault_ready
remove_health = transport.remove_health
delete_registered_secret = transport.delete_registered_secret
remove_binding = transport.remove_binding
pair = pairing.pair
serve = claude_push.main
CLAUDE_NOTICE = "Teams on Claude: look for 'Channel notifications registered' in Claude's MCP log for the Legion Teams server before sending a DM"
READY = "Teams binding and vault: ready"


def has_pairing_state(home: Path, channel_id: str) -> bool:
    base = transport.folder(home, channel_id)
    paths = _channel.receiver_paths(base, _channel._descriptor("teams"))
    return any(_channel.read_receiver(path, home, strict=True) for path in paths) or transport.binding_path(home, base).exists()


def reserve(home: Path, channel_id: str, claim: ExitStack, *, for_pairing: bool = False) -> Path:
    # Pairing and removal hold the same reservation while the vault is outside the Guardian lock.
    if for_pairing:
        pairing.claim_bot_identities(home, channel_id, claim)
    folder = transport.folder(home, channel_id)
    paths = _channel.receiver_paths(folder, _channel._descriptor("teams"))
    if not paths:
        raise _channel.ChannelError("Teams requires a receiver PID file")
    pid_file = paths[0]
    if not _home.owner_path_safe(pid_file, home):
        raise _channel.ChannelError(_home.link_refusal(pid_file))
    folder.mkdir(mode=0o700, parents=True, exist_ok=True)
    if not _receivers.claim_pid_file(pid_file, paths, home):
        raise _channel.ChannelError(f"Teams receiver for channel {channel_id} is still running; stop it first")
    claim.callback(_receivers.release_pid_file, pid_file, os.getpid(), home)
    return pid_file


def installed() -> bool:
    return transport.installed()


def check_account(home: Path, agent: Agent) -> list[str]:
    lines = [f"{agent.id:<10} {'Teams dependencies installed' if installed() else transport.MISSING_EXTRA}"]
    if agent.tool == "claude" and agent.provider is None:
        version = _targets.installed_version(_targets.account_folder(home, agent), get_tool(agent.tool))
        lines.append(f"{agent.id:<10} {'Legion plugin found' if version else 'Legion plugin not found; run legion setup'}")
    return lines


def check(home: Path, channel: str) -> int:
    try:
        if not installed():
            raise transport.TeamsError(transport.MISSING_EXTRA, transport.CheckCode.MISSING_EXTRA)
        settings = _settings_io.load(home)
        row = next((row for row in settings.channels if row.id == channel and row.kind == "teams"), None)
        if row is None:
            raise transport.TeamsError("Teams binding is no longer registered")
        read_binding(home, row)
        transport.read_secret(home, channel)
    except transport.TeamsError as error:
        click.echo(str(error), err=True)
        return error.code
    except (_settings_io.SettingsError, OSError, ValueError):
        click.echo("Teams binding could not be checked; run legion validate", err=True)
        return transport.CheckCode.INVALID_BINDING
    click.echo(READY)
    return transport.CheckCode.READY


def readiness(home: Path, channel: Channel, launch_id: str | None) -> TeamsReadiness:
    binding: Literal["ready", "unavailable"] = "ready"
    try:
        read_binding(home, channel)
    except transport.TeamsError:
        binding = "unavailable"
    running, socket = transport.receiver_status(home, channel.id, launch_id)
    return TeamsReadiness(binding=binding, extra="installed" if installed() else "missing", receiver_running=running, socket=socket)


# Teams has no command menu. It accepts a single text activity and no files.
def send(home: Path, channel: Channel, deadline: float, *, text: str | None, fmt: str | None = None, reply_to: str | None = None, files: object = None, launch_id: str | None = None) -> list[str]:
    if files:
        raise transport.TeamsError("Teams does not support sending files")
    if not text or not text.strip():
        raise transport.TeamsError("Teams requires message text")
    return transport.write(home, channel, deadline, text=text, fmt=fmt, message=reply_to, launch_id=launch_id)


def react(home: Path, channel: Channel, deadline: float, *, message: str, emoji: str) -> list[str]:
    return transport.write(home, channel, deadline, message=message, emoji=emoji)
