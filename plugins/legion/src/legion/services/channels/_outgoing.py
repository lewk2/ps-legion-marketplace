# What a Guardian sends to the owner, routed by the kind of the channel it owns.

from pathlib import Path

from pydantic import BaseModel

from legion.core._settings_models import Channel
from legion.services.channels import _teams, _telegram
from legion.services.channels._channel import ChannelError
from legion.services.channels._telegram import OutgoingFile


class Sent(BaseModel):
    ids: list[str]


def send(home: Path, channel: Channel, *, text: str | None, fmt: str | None, reply_to: str | None, files: list[OutgoingFile], deadline: float) -> list[str]:
    if channel.kind == "teams":
        if files:
            raise ChannelError("Teams does not support sending files")
        if not text or not text.strip():
            raise ChannelError("Teams requires message text")
        return _teams.write(home, channel, deadline, text=text, fmt=fmt, message=reply_to)
    if channel.kind != "telegram":
        raise ChannelError(f"channel kind {channel.kind} cannot send")
    return _telegram.send(channel.id, channel.target, text, fmt, reply_to, files, home=home, deadline=deadline)


def react(home: Path, channel: Channel, *, message: str, emoji: str, deadline: float) -> None:
    if channel.kind == "teams":
        _teams.write(home, channel, deadline, message=message, emoji=emoji)
        return
    if channel.kind != "telegram":
        raise ChannelError(f"channel kind {channel.kind} cannot send")
    _telegram.react(channel.id, channel.target, message, emoji, home=home, deadline=deadline)
