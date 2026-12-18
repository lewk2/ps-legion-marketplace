import os
import sys
import time
from collections.abc import Callable
from contextlib import suppress
from functools import partial
from pathlib import Path
from typing import Optional

import psutil
from filelock import FileLock
from legion.core import _settings_io, _stop_event
from legion.core._atomic_write import atomic_write_bytes
from legion.core._home import (
    legion_home,
    link_refusal,
    owner_path_safe,
    resolve_directory,
    same_path,
)
from legion.core._launch_record import read_registered_guardian_launch
from legion.services.channels import _channel, _inbox, _telegram
from legion.services.channels._telegram import (
    Access,
    Message,
    Post,
    TelegramError,
    Update,
    User,
    bot_folder,
    parse_updates,
    read_token,
)

MAX_BACKOFF = 60
STOPPED = 0
CONFLICT = 3
UNAUTHORIZED = 4
REFUSED = 5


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


def _live_pid(path: Path) -> bool:
    try:
        text = path.read_text(encoding="utf-8")
    except FileNotFoundError:
        return False
    except (OSError, UnicodeError):
        raise TelegramError(f"cannot read {path}") from None
    try:
        return process_alive(int(text))
    except ValueError:
        return False


def release_pid_file(path: Path, pid: int, home: Path) -> None:
    lock = path.with_suffix(".lock")
    if not owner_path_safe(lock, home) or not owner_path_safe(path, home) or not path.is_file():
        return
    with suppress(OSError, UnicodeError), FileLock(lock):
        if owner_path_safe(path, home) and path.read_text(encoding="utf-8").strip() == str(pid):
            path.unlink()


def _require_real_file(path: Path, home: Path) -> None:
    if not owner_path_safe(path, home):
        raise TelegramError(link_refusal(path))


def _owned_registration(home: Path, launch_id: str, repo: Path, channel: str, refusal: str) -> tuple[psutil.Process, str, str, str]:
    registration = _stop_event.guardian_registration(home, launch_id)
    if registration is None:
        raise TelegramError(refusal)
    _, tool, guardian, key = registration
    ref = _channel._descriptor("telegram").tools.get(tool)
    if not ref or not ref.bridge:
        raise TelegramError(refusal)
    receipt = read_registered_guardian_launch(home, launch_id, guardian, key)
    if receipt is None or receipt.channel != channel or receipt.lease.tool != tool or not same_path(receipt.repo, repo):
        raise TelegramError(refusal)
    settings = _settings_io.load(home)
    if not any(row.id == channel and row.kind == "telegram" and row.guardian == guardian for row in settings.channels):
        raise TelegramError(refusal)
    return registration


def _claim_pid_file(pid_file: Path, paths: list[Path], home: Path, require_owner: Callable[[], None]) -> bool:
    lock = pid_file.with_suffix(".lock")
    _require_real_file(lock, home)
    with FileLock(lock):
        require_owner()
        for path in paths:
            _require_real_file(path, home)
        if any(_live_pid(path) for path in paths):
            return False
        atomic_write_bytes(pid_file, str(os.getpid()).encode("ascii"), keep_mode=False)
        return True


def _allow_from(path: Path) -> list[str]:
    try:
        access = Access.model_validate_json(path.read_text(encoding="utf-8"))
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
    root = legion_home(home)
    send = deliver or partial(_inbox.send, home=root)
    call = post or _telegram.call_bot
    refusal = f"launch {launch_id!r} does not own channel {channel!r} in this repository"

    def require_owner() -> None:
        if _stop_event.guardian_registration(root, launch_id) != registration:
            raise TelegramError(refusal)

    pid_file = None
    claimed = False
    offset: Optional[int] = None
    backoff = 1
    try:
        repo = resolve_directory(repo)
        registration = _owned_registration(root, launch_id, repo, channel, refusal)
        folder = bot_folder(channel, root)
        filenames = _channel._descriptor("telegram").receiver_pid_files
        _, tool, guardian, _ = registration
        pid_file = folder / filenames[tool]
        paths = [folder / name for name in filenames.values()]
        access = folder / "access.json"
        _require_real_file(access, root)
        require_owner()
        token = read_token(channel, root)
        claimed = _claim_pid_file(pid_file, paths, root, require_owner)
        if not claimed:
            print("telegram: another receiver is polling this channel", file=sys.stderr)
            return CONFLICT

        while True:
            require_owner()
            fields = {"timeout": "30", "allowed_updates": '["message"]'}
            if offset is not None:
                fields["offset"] = str(offset)
            try:
                updates = parse_updates(call(token, "getUpdates", fields, []))
            except TelegramError as error:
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
            _deliver_updates(updates, _allow_from(access), guardian, send)
            if updates:
                offset = updates[-1].update_id + 1
    except KeyboardInterrupt:
        return STOPPED
    except (TelegramError, _settings_io.SettingsError, _channel.ChannelError, OSError, ValueError) as error:
        if claimed and isinstance(error, (OSError, ValueError)):
            raise
        print(f"telegram: {' '.join(str(error).split())}", file=sys.stderr)
        return REFUSED
    finally:
        if claimed and pid_file is not None:
            release_pid_file(pid_file, os.getpid(), root)
