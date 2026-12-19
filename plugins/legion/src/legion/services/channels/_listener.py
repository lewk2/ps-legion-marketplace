import logging
import os
import sys
import time
from collections.abc import Callable, Iterator
from contextlib import suppress
from datetime import UTC, datetime
from pathlib import Path
from typing import Literal, Optional

from filelock import Timeout
from legion.core import _settings_io, _stop_event
from legion.core._home import (
    legion_home,
    link_refusal,
    message_folder,
    owner_path_safe,
    resolve_directory,
    same_path,
)
from legion.core._launch_record import GuardianLaunch
from legion.core._settings_models import Channel
from legion.services.channels import (
    _channel,
    _inbox,
    _receivers,
    _telegram,
)
from legion.services.channels._queue import ChannelFile, ChannelMessage
from legion.services.channels._telegram import (
    Attachment,
    Message,
    Post,
    TelegramError,
    Update,
    bot_folder,
    parse_updates,
    read_token,
)

MAX_BACKOFF = 60


def _require_real_file(path: Path, home: Path) -> None:
    if not owner_path_safe(path, home):
        raise TelegramError(link_refusal(path))


def _files(message: Message, token: str, target: Path, home: Path) -> list[ChannelFile]:
    photo = max(message.photo, key=lambda item: (item.width * item.height, item.file_size or 0), default=None)
    kinds: tuple[tuple[Literal["voice", "audio", "photo", "video", "document"], Attachment | None], ...] = (
        ("voice", message.voice),
        ("audio", message.audio),
        ("photo", photo),
        ("video", message.video),
        ("document", message.document),
    )
    files: list[ChannelFile] = []
    for kind, attachment in kinds:
        if attachment is None:
            continue
        name = attachment.file_name.replace(token, "[hidden]") if attachment.file_name else None
        file = ChannelFile(kind=kind, name=name, size=attachment.file_size)
        try:
            path, file.size = _telegram.download_file(token, attachment, target.with_name(f"{target.name}-{len(files)}"), home)
            file.path = str(path)
        except TelegramError as error:
            file.skipped = str(error)
        files.append(file)
    return files


def _owner_messages(updates: list[Update], allowed: set[str], target: str, token: str, queue: Path, home: Path) -> Iterator[tuple[str, ChannelMessage]]:
    for item in updates:
        message = item.message
        if message is None or message.sender is None or message.chat.type != "private" or str(message.chat.id) != target or str(message.sender.id) not in allowed:
            continue
        stem = f"{item.update_id:020d}"
        name = f"{stem}.json"
        # Only this receiver writes records; a reader can move an existing record from new to done.
        if (queue / "new" / name).exists() or (queue / "done" / name).exists():
            continue
        sender = message.sender
        yield (
            name,
            ChannelMessage(
                id=str(message.message_id),
                sender=" ".join(str(sender.username or sender.first_name or sender.id).split()),
                at=(message.date or datetime.now(UTC)).isoformat(),
                text=(message.text or message.caption or "").replace(token, "[hidden]"),
                reply_to=str(message.reply_to_message.message_id) if message.reply_to_message else None,
                files=_files(message, token, queue / "files" / stem, home),
            ),
        )


def _poll(
    root: Path,
    channel: str,
    access_file: Path,
    token: str,
    call: Post,
    sleep: Callable[[float], None],
    require_owner: Callable[[], tuple[GuardianLaunch, Channel]],
) -> int:
    offset: int | None = None
    backoff = 1
    stored = False
    while True:
        # If settings are temporarily unavailable, keep the offset and retry after the backoff.
        with suppress(_settings_io.SettingsError):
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
                    return _receivers.CONFLICT
                if error.code == 401:
                    print(f"telegram: {error}", file=sys.stderr)
                    return _receivers.UNAUTHORIZED
            else:
                launch, row = require_owner()
                queue = message_folder(root, launch.guardian, channel)
                try:
                    try:
                        approved = _telegram.access(access_file, root)
                        allowed = {str(chat) for chat in approved.allow_from} if approved.dm_policy != "disabled" else set()
                    except ValueError:
                        allowed = set()
                    for name, message in _owner_messages(updates, allowed, row.target, token, queue, root):
                        stored |= _inbox.store(queue, name, message.model_dump_json().encode("utf-8"))
                except (OSError, Timeout):
                    pass
                else:
                    if updates:
                        offset = max(item.update_id for item in updates) + 1
                    if stored:
                        _inbox.nudge(launch.guardian, f"New owner message on channel {channel}; read it with the channel tool.", root, logging.warning)
                        stored = False
                    backoff = 1
                    continue
        sleep(backoff)
        backoff = min(backoff * 2, MAX_BACKOFF)


def run(
    channel: str,
    repo: Path,
    launch_id: str,
    *,
    post: Post | None = None,
    sleep: Callable[[float], None] = time.sleep,
    home: Optional[Path] = None,
) -> int:
    root = legion_home(home)
    call = post or _telegram.call_bot
    refusal = f"launch {launch_id!r} does not own channel {channel!r} in this repository"

    def require_owner() -> tuple[GuardianLaunch, Channel]:
        try:
            launch, row = _channel.owned_channel(root, "channel listen", launch_id=launch_id)
        except _channel.ChannelError:
            raise TelegramError(refusal) from None
        ref = descriptor.tools.get(launch.tool)
        if _stop_event.guardian_registration(root, launch_id) != registration or not ref or not ref.listener or row.kind != "telegram" or row.id != channel or not same_path(launch.repo, repo):
            raise TelegramError(refusal)
        return launch, row

    pid_file = None
    claimed = False
    try:
        repo = resolve_directory(repo)
        descriptor = _channel._descriptor("telegram")
        registration = _stop_event.guardian_registration(root, launch_id)
        launch, _ = require_owner()
        folder = bot_folder(channel, root)
        filenames = descriptor.receiver_pid_files
        pid_file = folder / filenames[launch.tool]
        paths = [folder / name for name in filenames.values()]
        access_file = folder / "access.json"
        _require_real_file(access_file, root)
        require_owner()
        token = read_token(channel, root)
        claimed = _receivers.claim_pid_file(pid_file, paths, root, require_owner)
        if not claimed:
            print("telegram: another receiver is polling this channel", file=sys.stderr)
            return _receivers.CONFLICT

        return _poll(root, channel, access_file, token, call, sleep, require_owner)
    except KeyboardInterrupt:
        return _receivers.STOPPED
    except _settings_io.SettingsError:
        print("telegram: cannot read valid Legion settings", file=sys.stderr)
        return _receivers.REFUSED
    except (TelegramError, _channel.ChannelError, OSError, ValueError) as error:
        if claimed and isinstance(error, (OSError, ValueError)):
            raise
        print(f"telegram: {' '.join(str(error).split())}", file=sys.stderr)
        return _receivers.REFUSED
    finally:
        if claimed and pid_file is not None:
            _receivers.release_pid_file(pid_file, os.getpid(), root)
