from __future__ import annotations

import os
import re
import sys
import time
from collections.abc import Callable
from contextlib import ExitStack, suppress
from functools import partial
from importlib import import_module
from pathlib import Path
from typing import TYPE_CHECKING, Optional

import psutil
from filelock import FileLock
from legion.core import _settings_io, _stop_event
from legion.core._atomic_write import atomic_write_bytes
from legion.core._home import (
    legion_home,
    link_refusal,
    owner_path_safe,
    repo_key,
    resolve_directory,
    same_path,
)
from legion.core._launch_record import GuardianLaunch, read_registered_guardian_launch
from legion.core._settings_models import PersonalisationSettings, placement
from legion.services.channels import _inbox

if TYPE_CHECKING:
    from legion.services.channels._telegram import (
        Access,
        Message,
        Post,
        Update,
        User,
    )

MAX_BACKOFF = 60
STOPPED = 0
CONFLICT = 3
UNAUTHORIZED = 4
REFUSED = 5


class ClaimError(Exception):
    def __init__(self, message: str, *, stage: str | None = None) -> None:
        super().__init__(message)
        self.stage = stage


def process_alive(pid: int) -> bool:
    try:
        if pid <= 0 or not psutil.pid_exists(pid):
            return False
        process = psutil.Process(pid)
        return process.status() != psutil.STATUS_ZOMBIE and process.is_running()
    except (psutil.NoSuchProcess, OverflowError):
        return False
    except psutil.AccessDenied:
        # A PID we cannot inspect may still hold the bridge.
        return True


def live_pid_file(path: Path, home: Path) -> int | None:
    _require_real_file(path, home)
    try:
        text = path.read_text(encoding="utf-8")
    except FileNotFoundError:
        return None
    except (OSError, UnicodeError):
        raise ClaimError(f"cannot read {path}") from None
    try:
        pid = int(text)
    except ValueError:
        return None
    return pid if process_alive(pid) else None


def release_pid_file(path: Path, pid: int, home: Path, *, before_release: Callable[[], None] | None = None) -> None:
    lock = path.with_suffix(".lock")
    if not owner_path_safe(lock, home) or not owner_path_safe(path, home) or not path.is_file():
        return
    with suppress(OSError, UnicodeError), FileLock(lock):
        if owner_path_safe(path, home) and path.read_text(encoding="utf-8").strip() == str(pid):
            if before_release is not None:
                before_release()
            path.unlink()


def _require_real_file(path: Path, home: Path) -> None:
    if not owner_path_safe(path, home):
        raise ClaimError(link_refusal(path))


def launch_owner(home: Path, launch_id: str, repo: Path, channel: str, refusal: str, *, tool: str | None = None) -> tuple[psutil.Process, GuardianLaunch, PersonalisationSettings]:
    if not re.fullmatch(r"[a-f0-9]{32}", launch_id):
        raise ClaimError(refusal, stage="launch ID")
    if _stop_event.stop_raised(home, pid=os.getpid()):
        raise ClaimError(refusal, stage="registration")
    registration = _stop_event.guardian_registration(home, launch_id)
    if registration is None:
        raise ClaimError(refusal, stage="registration")
    process, registered_tool, guardian, key = registration
    if key != repo_key(repo):
        raise ClaimError(refusal, stage="repository")
    receipt = read_registered_guardian_launch(home, launch_id, guardian, key)
<<<<<<< HEAD
    if receipt is None or receipt.channel != channel or (tool is not None and receipt.lease.tool != tool):
        raise ClaimError(refusal, stage="receipt")
    if registered_tool != receipt.lease.tool or _stop_event.stop_raised(home, pid=process.pid):
        raise ClaimError(refusal, stage="registration")
    if _stop_event.guardian_registration(home, launch_id, account=receipt.lease.account) != registration:
        raise ClaimError(refusal, stage="registration")
    if not same_path(resolve_directory(repo), receipt.repo):
        raise ClaimError(refusal, stage="repository")
||||||| 48c6879d
    if receipt is None or receipt.channel != channel or receipt.lease.tool != tool or not same_path(receipt.repo, repo):
        raise TelegramError(refusal)
=======
    if receipt is None or receipt.channel != channel or receipt.tool != tool or not same_path(receipt.repo, repo):
        raise TelegramError(refusal)
>>>>>>> upstream/main
    settings = _settings_io.load(home)
    if not any(agent.id == receipt.lease.account and agent.tool == registered_tool and agent.provider is None and placement(agent) == "local" for agent in settings.agents):
        raise ClaimError(refusal, stage="account")
    return process, receipt, settings


def claim_pid_file(pid_file: Path, paths: list[Path], home: Path, require_owner: Callable[[], None] | None = None) -> bool:
    paths = sorted({*paths, pid_file})
    with ExitStack() as locks:
        for path in paths:
            lock = path.with_suffix(".lock")
            _require_real_file(lock, home)
            locks.enter_context(FileLock(lock))
        if require_owner is not None:
            require_owner()
        if any(live_pid_file(path, home) is not None for path in paths):
            return False
        atomic_write_bytes(pid_file, str(os.getpid()).encode("ascii"), keep_mode=False)
        return True


def _allow_from(path: Path, access_type: type[Access]) -> list[str]:
    try:
        access = access_type.model_validate_json(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return []
    if access.dm_policy == "disabled":
        return []
    return access.allow_from


def _inbox_text(message: Message, sender: User) -> Optional[str]:
    text = message.text or message.caption
    if not text:
        return None
    name = " ".join(str(sender.username or sender.first_name or sender.id).split())
    return f"telegram chat_id={message.chat.id} message_id={message.message_id} user={name}\n{text}"


def _deliver_updates(updates: list[Update], allowed: list[str], guardian: str, deliver: Callable[[str, str, str], None]) -> None:
    for item in updates:
        message = item.message
        if message is None or message.sender is None or message.chat.type != "private" or str(message.sender.id) not in allowed:
            continue
        text = _inbox_text(message, message.sender)
        if text:
            deliver(guardian, "telegram", text)


def _telegram_owner(home: Path, launch_id: str, repo: Path, channel: str, refusal: str) -> tuple[psutil.Process, GuardianLaunch]:
    process, receipt, settings = launch_owner(home, launch_id, repo, channel, refusal)
    if not any(row.id == channel and row.kind == "telegram" and row.guardian == receipt.guardian for row in settings.channels):
        raise ClaimError(refusal)
    return process, receipt


def run(
    channel: str,
    repo: Path,
    launch_id: str,
    *,
    post: Post | None = None,
    deliver: Optional[Callable[[str, str, str], None]] = None,
    sleep: Callable[[float], None] = time.sleep,
    home: Optional[Path] = None,
) -> int:
    # The Telegram adapter uses the channel registry, which also uses the shared claim.
    telegram = import_module("legion.services.channels._telegram")
    channels = import_module("legion.services.channels._channel")
    root = legion_home(home)
    send = deliver or partial(_inbox.send, home=root)
    call = post or telegram.call_bot
    refusal = f"launch {launch_id!r} does not own channel {channel!r} in this repository"

    def require_owner() -> None:
        if _telegram_owner(root, launch_id, repo, channel, refusal) != admitted:
            raise ClaimError(refusal)

    pid_file = None
    claimed = False
    offset: Optional[int] = None
    backoff = 1
    try:
        repo = resolve_directory(repo)
        admitted = _telegram_owner(root, launch_id, repo, channel, refusal)
        _, receipt = admitted
        descriptor = channels._descriptor("telegram")
        ref = descriptor.tools.get(receipt.lease.tool)
        if not ref or not ref.bridge:
            raise ClaimError(refusal)
        folder = telegram.bot_folder(channel, root)
        filenames = descriptor.receiver_pid_files
        pid_file = folder / filenames[receipt.lease.tool]
        paths = [folder / name for name in filenames.values()]
        access = folder / "access.json"
        _require_real_file(access, root)
        require_owner()
        token = telegram.read_token(channel, root)
        claimed = claim_pid_file(pid_file, paths, root, require_owner)
        if not claimed:
            print("telegram: another receiver is polling this channel", file=sys.stderr)
            return CONFLICT

        while True:
            require_owner()
            fields = {"timeout": "30", "allowed_updates": '["message"]'}
            if offset is not None:
                fields["offset"] = str(offset)
            try:
                updates = telegram.parse_updates(call(token, "getUpdates", fields, []))
            except telegram.TelegramError as error:
                require_owner()
                if error.code == 409:
                    print(f"telegram: another program is polling this bot ({error})", file=sys.stderr)
                    return CONFLICT
                if error.code == 401:
                    print(f"telegram: {error}", file=sys.stderr)
                    return UNAUTHORIZED
                sleep(backoff)
                backoff = min(backoff * 2, MAX_BACKOFF)
                continue
            require_owner()
            _require_real_file(access, root)
            backoff = 1
            _deliver_updates(updates, _allow_from(access, telegram.Access), receipt.guardian, send)
            if updates:
                offset = updates[-1].update_id + 1
    except KeyboardInterrupt:
        return STOPPED
    except (ClaimError, telegram.TelegramError, _settings_io.SettingsError, channels.ChannelError, OSError, ValueError) as error:
        if claimed and isinstance(error, (OSError, ValueError)):
            raise
        print(f"telegram: {' '.join(str(error).split())}", file=sys.stderr)
        return REFUSED
    finally:
        if claimed and pid_file is not None:
            release_pid_file(pid_file, os.getpid(), root)
