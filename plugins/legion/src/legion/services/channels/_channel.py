# Channel bindings in the owner's settings: add, remove, and a files-only readiness check.

import re
import shutil
from collections.abc import Callable
from pathlib import Path

from filelock import FileLock

from legion.core import _settings_io, _stop_event
from legion.core._home import (
    channel_folder,
    guardian_profile,
    guardians_lock,
    home_path,
    settings_path,
)
from legion.core._launch_record import read_registered_guardian_launch
from legion.core._settings_models import (
    NAME_PATTERN,
    Agent,
    Channel,
    ChannelDescriptor,
    PersonalisationSettings,
    resolve_worker,
)
from legion.core._validate import load_descriptors
from legion.services.accounts._launchers import nonlocal_refusal


class ChannelError(Exception):
    pass


def descriptors() -> list[ChannelDescriptor]:
    return load_descriptors(ChannelDescriptor, "channel.json")


def _descriptor(kind: str) -> ChannelDescriptor:
    for descriptor in descriptors():
        if descriptor.id == kind:
            return descriptor
    raise ChannelError(f"unknown channel kind '{kind}'")


def require_agent(settings: PersonalisationSettings, account: str) -> Agent:
    matches = [agent for agent in settings.agents if agent.id == account]
    if not matches:
        raise ChannelError(f"unknown account '{account}'")
    worker = resolve_worker(settings, matches[0].worker)
    if worker.kind != "local":
        raise ChannelError(nonlocal_refusal(matches[0], worker.alias))
    return matches[0]


# Hand-built, reason: check and launch share this user-facing readiness line.
def bot_folder_line(channel_id: str, ready: bool, setup: str) -> str:
    return f"{channel_id:<10} bot folder: {'ready' if ready else f'missing token ({setup})'}"


def add(
    home: Path,
    channel_id: str,
    kind: str,
    target: str,
    guardian: str,
    *,
    wait: bool = True,
    verify: Callable[[], bool] | None = None,
) -> str:
    if not re.fullmatch(NAME_PATTERN, channel_id):
        raise ChannelError(f"id '{channel_id}' must match ^{NAME_PATTERN}$")
    path = settings_path(home)
    if not path.is_file():
        raise _settings_io.SettingsError(_settings_io.missing_settings_message(path))
    with FileLock(guardians_lock(home), timeout=-1 if wait else 0), _settings_io.writer(home, wait=wait):
        settings = _settings_io.load(home)
        _descriptor(kind)
        try:
            exists = guardian_profile(home, guardian).is_file()
        except ValueError:
            exists = False
        if not exists:
            raise ChannelError(f"Guardian {guardian} does not exist")
        existing = [channel for channel in settings.channels if channel.id == channel_id]
        if existing:
            if (existing[0].kind, existing[0].target, existing[0].guardian) != (kind, target, guardian):
                raise ChannelError(f"channel {channel_id} exists with other values; remove it first")
            return f"skip: channel {channel_id} (already done)"
        settings.channels.append(Channel.model_construct(id=channel_id, kind=kind, target=target, guardian=guardian))
        _settings_io.save_locked(home, settings, verify=verify)
        return f"added: channel {channel_id}"


def remove(home: Path, channel_id: str) -> str:
    path = settings_path(home)
    if not path.is_file():
        raise _settings_io.SettingsError(_settings_io.missing_settings_message(path))
    with FileLock(guardians_lock(home)), _settings_io.writer(home):
        settings = _settings_io.load_unchecked(home)
        kept = [channel for channel in settings.channels if channel.id != channel_id]
        if len(kept) == len(settings.channels):
            return f"skip: channel remove {channel_id} (already done)"
        guardians = {channel.guardian for channel in settings.channels if channel.id == channel_id}
        for guardian, key, launch_id in _stop_event.awake_launches(home):
            if guardian in guardians:
                receipt = read_registered_guardian_launch(home, launch_id, guardian, key)
                where = f" in {receipt.repo}" if receipt else ""
                raise ChannelError(f"Guardian {guardian} is awake{where}; close that session first")
        _settings_io.save_locked(home, settings.model_copy(update={"channels": kept}))
        return f"removed: channel {channel_id}"


# Reads files only and starts no CLI. A bot folder's token file is looked for, never opened.
def check(home: Path, kind: str, accounts: list[str]) -> list[str]:
    settings = _settings_io.load(home)
    descriptor = _descriptor(kind)
    lines: list[str] = []
    checked: set[str] = set()
    states = descriptor.states
    state = None
    for account in accounts:
        agent = require_agent(settings, account)
        if state is None:
            state = states.get(agent.tool)
        ref = descriptor.tools.get(agent.tool)
        if ref is None:
            lines.append(f"{account:<10} not supported ({kind} supports: {', '.join(descriptor.tools)})")
            continue
        if ref.command and ref.command not in checked:
            checked.add(ref.command)
            lines.append(f"{ref.command:<10} {'found' if shutil.which(ref.command) else 'not found'}")
        folder = ref.plugin_folder
        if not folder:
            lines.append(f"{account:<10} {kind} plugin not needed")
            continue
        found = (home_path(agent.config_dir, home) / folder).is_dir()
        lines.append(f"{account:<10} {kind} plugin {'found' if found else 'not found'}")
    if state is not None:
        for row in settings.channels:
            if row.kind == kind:
                token = channel_folder(state.folder, row.id, home) / state.token_file
                lines.append(bot_folder_line(row.id, token.is_file(), state.setup))
    return lines
