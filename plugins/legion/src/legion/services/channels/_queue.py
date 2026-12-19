import logging
from collections.abc import Callable
from pathlib import Path
from typing import Literal

from filelock import Timeout
from pydantic import BaseModel

from legion.core._home import channel_folder, message_folder
from legion.services.channels import _channel, _inbox


class ChannelFile(BaseModel):
    kind: Literal["voice", "audio", "photo", "video", "document"]
    path: str | None = None
    name: str | None = None
    size: int | None = None
    skipped: str | None = None


class ChannelMessage(_inbox.InboxMessage):
    reply_to: str | None
    files: list[ChannelFile]


class ChannelBatch(BaseModel):
    channel: str
    kind: str
    receiver: Literal["running", "stopped"]
    messages: list[ChannelMessage]
    more: bool


def store(queue: Path, name: str, message: ChannelMessage) -> bool:
    return _inbox.store(queue, name, message.model_dump_json().encode("utf-8"))


def nudge(home: Path, guardian: str, channel: str) -> None:
    _inbox.nudge(guardian, f"New owner message on channel {channel}; read it with the channel tool.", home, logging.warning)


def has_pending(home: Path, guardian: str, channel: str) -> bool:
    return bool(channel) and _inbox.folder_has_pending(message_folder(home, guardian, channel))


def read_batch(home: Path, max_tokens: int | None, warn: Callable[[str], None]) -> ChannelBatch:
    launch, row = _channel.owned_channel(home, "channel")
    descriptor = _channel._descriptor(row.kind)
    state = descriptor.states.get(launch.tool)
    filename = descriptor.receiver_pid_files.get(launch.tool)
    running = state and filename and _channel.read_receiver(channel_folder(state.folder, row.id, home) / filename, home)
    try:
        messages, more = _inbox.take(message_folder(home, launch.guardian, row.id), ChannelMessage, max_tokens, warn=warn)
    except Timeout:
        raise _channel.ChannelError("channel is busy; try again") from None
    return ChannelBatch(channel=row.id, kind=row.kind, receiver="running" if running else "stopped", messages=messages, more=more)
