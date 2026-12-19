# Channel bindings in the owner's settings and explicit readiness checks.

import os
import re
import shutil
from collections.abc import Callable
from contextlib import ExitStack
from pathlib import Path

import psutil
from filelock import FileLock

from legion.core import _settings_io, _stop_event
from legion.core._home import (
    channel_folder,
    guardian_profile,
    guardians_lock,
    home_path,
    link_refusal,
    owner_path_safe,
    settings_path,
)
from legion.core._launch_record import GuardianLaunch, read_registered_guardian_launch
from legion.core._settings_models import (
    NAME_PATTERN,
    Agent,
    Channel,
    ChannelDescriptor,
    PersonalisationSettings,
    placement,
    resolve_worker,
)
from legion.core._validate import load_descriptors
from legion.services.accounts._accounts import get_tool
from legion.services.accounts._launchers import nonlocal_refusal
from legion.services.channels import _receivers, _teams
from legion.services.lifecycle import _targets
from legion.services.repository._repository import RepositoryError, require_registered_guardian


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


def token_path(folder: Path, filename: str, home: Path, error: type[Exception] = ChannelError) -> Path:
    token = folder / filename
    if not owner_path_safe(token, home):
        raise error(link_refusal(token))
    return token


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
    if kind == "teams":
        raise ChannelError(f"Pair Teams with legion --pair {channel_id} --kind teams")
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


def remove(home: Path, channel_id: str, *, warn: Callable[[str], None] = print) -> str:
    path = settings_path(home)
    if not path.is_file() and not _has_teams_pairing_state(home, channel_id):
        raise _settings_io.SettingsError(_settings_io.missing_settings_message(path))

    def current() -> tuple[PersonalisationSettings | None, list[Channel]]:
        if not path.exists():
            return None, []
        settings = _settings_io.load_unchecked(home)
        return settings, [channel for channel in settings.channels if channel.id == channel_id]

    lock = guardians_lock(home)
    with ExitStack() as claim:
        with FileLock(lock), _settings_io.writer(home, require_existing=False):
            settings, rows = current()
            if not rows and not _has_teams_pairing_state(home, channel_id):
                if settings is None:
                    raise _settings_io.SettingsError(_settings_io.missing_settings_message(path))
                return f"skip: channel remove {channel_id} (already done)"
            guardians = {row.guardian for row in rows}
            for guardian, key, launch_id in _stop_event.awake_launches(home):
                if guardian in guardians:
                    receipt = read_registered_guardian_launch(home, launch_id, guardian, key)
                    where = f" in {receipt.repo}" if receipt else ""
                    raise ChannelError(f"Guardian {guardian} is awake{where}; close that session first")
            if settings is not None and rows and all(row.kind != "teams" for row in rows):
                _remove_rows(home, settings, channel_id)
                return f"removed: channel {channel_id}"
            reserve_teams(home, channel_id, claim)
        warning = _teams.delete_registered_secret(home, channel_id)
        with FileLock(lock), _settings_io.writer(home, require_existing=False):
            settings, current_rows = current()
            if current_rows != rows:
                raise ChannelError(f"channel {channel_id} changed; run channel remove again")
            _teams.remove_binding(home, channel_id)
            if settings is not None and rows:
                _remove_rows(home, settings, channel_id)
    if warning:
        warn(warning)
    return f"removed: channel {channel_id}"


def _remove_rows(home: Path, settings: PersonalisationSettings, channel_id: str) -> None:
    kept = [channel for channel in settings.channels if channel.id != channel_id]
    _settings_io.save_locked(home, settings.model_copy(update={"channels": kept}))


def _has_teams_pairing_state(home: Path, channel_id: str) -> bool:
    if not re.fullmatch(NAME_PATTERN, channel_id):
        return False
    paths = receiver_paths(_teams.folder(home, channel_id), _descriptor("teams"))
    return any(read_receiver(path, home, strict=True) for path in paths) or _teams.has_pairing_state(home, channel_id)


def receiver_paths(folder: Path, descriptor: ChannelDescriptor) -> list[Path]:
    return [folder / name for name in descriptor.receiver_pid_files.values()]


def reserve_teams(home: Path, channel_id: str, claim: ExitStack) -> Path:
    # Pairing and removal hold the same reservation while the vault is outside the Guardian lock.
    folder = _teams.folder(home, channel_id)
    paths = receiver_paths(folder, _descriptor("teams"))
    if not paths:
        raise ChannelError("Teams requires a receiver PID file")
    pid_file = paths[0]
    if not owner_path_safe(pid_file, home):
        raise ChannelError(link_refusal(pid_file))
    folder.mkdir(mode=0o700, parents=True, exist_ok=True)
    if not _receivers.claim_pid_file(pid_file, paths, home):
        raise ChannelError(f"Teams receiver for channel {channel_id} is still running; stop it first")
    claim.callback(_receivers.release_pid_file, pid_file, os.getpid(), home)
    return pid_file


# The channel row this live Guardian launch owns. The receipt counts only when it matches the live registration, and
# settings are read on every call, so a removed or changed row stops the next operation.
def owned_channel(home: Path, tool: str, *, launch_id: str | None = None) -> tuple[GuardianLaunch, Channel]:
    try:
        launch = require_registered_guardian(home, tool, launch_id=launch_id)
    except RepositoryError as error:
        raise ChannelError(str(error)) from None
    if not launch.channel:
        raise ChannelError("this launch has no channel; relaunch with --channel <id>")
    settings = _settings_io.load(home)
    if launch.channel_kind == "teams" or tool == "channel listen":
        registration = _stop_event.guardian_registration(home, launch.launch_id, account=launch.account)
        if registration is None or _stop_event.stop_raised(home, pid=os.getpid()) or _stop_event.stop_raised(home, pid=registration[0].pid):
            raise ChannelError("the channel launch is no longer active")
        if launch.tool not in _descriptor(launch.channel_kind).tools or not any(
            agent.id == launch.account and agent.tool == launch.tool and agent.provider is None and placement(agent) == "local" for agent in settings.agents
        ):
            raise ChannelError("the channel requires the active local subscription account")
    for row in settings.channels:
        if row.id == launch.channel and row.kind == launch.channel_kind and row.guardian == launch.guardian:
            return launch, row
    raise ChannelError(f"this launch does not own channel {launch.channel}")


def receiver_identity(pid: int) -> tuple[int, float | None] | None:
    if pid <= 0:
        return None
    try:
        process = psutil.Process(pid)
        if _stop_event.still_running(process):
            return pid, process.create_time()
    except psutil.AccessDenied:
        # The process can hold the receiver even if its creation time is unavailable.
        return pid, None
    except (psutil.NoSuchProcess, OverflowError):
        pass
    return None


def read_receiver(pid_file: Path, home: Path, *, strict: bool = False) -> tuple[int, float | None] | None:
    if not owner_path_safe(pid_file, home):
        if strict:
            raise ChannelError(link_refusal(pid_file))
        return None
    try:
        pid = int(pid_file.read_text(encoding="utf-8"))
    except (OSError, UnicodeError) as error:
        if strict and not isinstance(error, FileNotFoundError):
            raise ChannelError(f"cannot read {pid_file}") from None
        return None
    except ValueError:
        return None
    return receiver_identity(pid)


# Explicit readiness checks probe the Teams vault and check Telegram's token path.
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
        if kind == "teams":
            lines.append(f"{account:<10} {'Teams dependencies installed' if _teams.installed() else _teams.MISSING_EXTRA}")
            if agent.tool == "claude" and agent.provider is None:
                version = _targets.installed_version(_targets.account_folder(home, agent), get_tool(agent.tool))
                lines.append(f"{account:<10} {'Legion plugin found' if version else 'Legion plugin not found; run legion setup'}")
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
            if row.kind != kind:
                continue
            if state.credential == "os-vault":
                try:
                    _teams.vault_ready(home, row)
                except _teams.TeamsError as error:
                    lines.append(f"{row.id:<10} {error}")
                else:
                    lines.append(f"{row.id:<10} Teams binding and vault: ready")
            elif state.token_file is not None:
                token = token_path(channel_folder(state.folder, row.id, home), state.token_file, home)
                lines.append(bot_folder_line(row.id, token.is_file(), state.setup))
    return lines
