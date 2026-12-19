import json
import logging
import math
import os
import re
import stat
import time
from collections.abc import Callable
from contextlib import ExitStack, suppress
from datetime import datetime
from pathlib import Path
from typing import BinaryIO, Literal, Optional
from urllib.parse import quote

import httpx
from filelock import Timeout
from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    JsonValue,
    TypeAdapter,
    ValidationError,
)

from legion.core import _settings_io
from legion.core._home import (
    channel_folder,
    legion_home,
    link_refusal,
    owner_path_safe,
)
from legion.core._http import HttpsError, https_client
from legion.core._settings_models import ChannelState, NAME_PATTERN
from legion.services.channels import _channel

MESSAGE_LIMIT = 4096
MAX_FILE_BYTES = 50 * 2**20
MAX_PHOTO_BYTES = 10 * 2**20
MAX_DOWNLOAD_BYTES = 20 * 2**20
DOWNLOAD_TIMEOUT = 60.0
PROVIDER_TIMEOUT = 60.0
PHOTO_SUFFIXES = {".jpg", ".jpeg", ".png", ".gif", ".webp"}
VOICE_SUFFIXES = {".ogg", ".oga", ".opus", ".mp3", ".m4a"}
_BOT_TOKEN = re.compile(r"\d+:[A-Za-z0-9_-]+")
_MENU_COMMANDS = [
    {"command": "where", "description": "Where we are"},
    {"command": "goals", "description": "Goals and tasks"},
    {"command": "backlog", "description": "Backlog"},
    {"command": "limits", "description": "Limits left"},
    {"command": "continue", "description": "Continue"},
]

# post(token, method, fields, files) returns the Bot API "result" or raises TelegramError.
Post = Callable[[str, str, dict[str, str], list[tuple[str, BinaryIO]]], JsonValue]


# The policy and allowlist in the Telegram plugin's access.json.
class Access(BaseModel):
    model_config = ConfigDict(extra="allow")
    dm_policy: Literal["pairing", "allowlist", "disabled"] = Field("pairing", alias="dmPolicy")
    allow_from: list[str | int] = Field(default_factory=list, alias="allowFrom")


# Bot API objects: only the fields legion reads; Telegram adds fields over time.
class User(BaseModel):
    id: int
    first_name: str = ""
    username: Optional[str] = None


class Chat(BaseModel):
    id: int
    type: str


class ReplyParameters(BaseModel):
    message_id: int


class Attachment(BaseModel):
    file_id: str
    file_size: int | None = None
    file_name: str | None = None
    mime_type: str | None = None
    width: int = 0
    height: int = 0


class Message(BaseModel):
    message_id: int
    chat: Chat
    date: datetime | None = None
    sender: Optional[User] = Field(None, alias="from")
    text: Optional[str] = None
    caption: Optional[str] = None
    reply_to_message: ReplyParameters | None = None
    voice: Attachment | None = None
    audio: Attachment | None = None
    video: Attachment | None = None
    document: Attachment | None = None
    photo: list[Attachment] = Field(default_factory=list)


class Update(BaseModel):
    update_id: int
    message: Optional[Message] = None


class EmojiReaction(BaseModel):
    type: Literal["emoji"] = "emoji"
    emoji: str


_REACTIONS = TypeAdapter(list[EmojiReaction])
_UPDATES = TypeAdapter(list[Update])


class Reply(BaseModel):
    ok: bool = False
    result: JsonValue = None
    description: Optional[str] = None
    error_code: int = 0


class TelegramError(Exception):
    # A plain-words failure. `code` is the Bot API error code, or 0 for a network failure. `may_have_arrived` is set when
    # the request may have gone out without a valid Telegram answer.
    def __init__(self, description: str, code: int = 0, may_have_arrived: bool = False) -> None:
        super().__init__(description)
        self.code = code
        self.may_have_arrived = may_have_arrived


def _bot_state_folder(channel: str, home: Path) -> tuple[ChannelState, Path]:
    if not re.fullmatch(NAME_PATTERN, channel):
        raise TelegramError(f"bad channel id '{channel}'")
    state = _channel._descriptor("telegram").state
    if state is None:
        raise TelegramError("Telegram channel state is not configured")
    folder = channel_folder(state.folder, channel, home)
    if not owner_path_safe(folder, home):
        raise TelegramError(link_refusal(folder))
    return state, folder


def bot_folder(channel: str, home: Optional[Path] = None) -> Path:
    _, folder = _bot_state_folder(channel, legion_home(home))
    return folder


def _token_from_file(env_file: Path) -> str | None:
    if env_file.is_file():
        for line in env_file.read_text(encoding="utf-8").splitlines():
            name, _, value = line.partition("=")
            token = value.strip().strip("\"'")
            if name.strip() == "TELEGRAM_BOT_TOKEN" and token:
                return token
    return None


def read_token(channel: str, home: Optional[Path] = None) -> str:
    root = legion_home(home)
    state, folder = _bot_state_folder(channel, root)
    if state.token_file is None:
        raise TelegramError("Telegram requires a token file in its channel descriptor")
    path = folder / state.token_file
    if not owner_path_safe(path, root):
        raise TelegramError(link_refusal(path))
    try:
        token = _token_from_file(path)
    except (OSError, UnicodeError):
        raise TelegramError(f"cannot read the bot token from {path}") from None
    if token is not None:
        if not _BOT_TOKEN.fullmatch(token):
            raise TelegramError(f"the bot token for channel '{channel}' has a wrong format")
        return token
    raise TelegramError(f"no bot token for channel '{channel}' in {path}; {state.setup}")


# httpx and httpcore log request URLs, and a Telegram URL holds the bot token. Their loggers stay silent for the whole
# process, so overlapping calls and later calls never print a URL; child loggers inherit the level.
for _name in ("httpx", "httpcore"):
    logging.getLogger(_name).setLevel(logging.CRITICAL + 1)
    logging.getLogger(_name).propagate = False


# The response, or a plain error for any failure of the HTTP layer (its errors can quote the URL, which holds the token).
# A connection that was never made sent nothing; any other failure may have come after the request went out.
def _post(url: str, fields: dict[str, str], files: list[tuple[str, BinaryIO]], timeout: float) -> httpx.Response | TelegramError:
    try:
        uploads = {name: (Path(handle.name).name, handle) for name, handle in files}
        with https_client(timeout) as client:
            return client.post(url, data=fields, files=uploads or None)
    except (httpx.ConnectError, httpx.ConnectTimeout, httpx.PoolTimeout):
        return TelegramError("network error")
    except Exception:
        return TelegramError("network error", may_have_arrived=True)


def _reply(response: httpx.Response) -> Optional[Reply]:
    try:
        return Reply.model_validate_json(response.content)
    except ValidationError:
        return None


# Telegram's own explanation, unless it echoes the token.
def _explanation(reply: Optional[Reply], token: str) -> Optional[str]:
    if reply is None or not reply.description or token in reply.description:
        return None
    return reply.description


# Every error is raised outside an except block, so no HTTP-layer error is chained or shown. Anything that is not a
# valid Telegram reply, whatever its HTTP status, may have come after the request went out; a valid rejection speaks for itself.
def call_bot(token: str, method: str, fields: dict[str, str], files: list[tuple[str, BinaryIO]], timeout: float = PROVIDER_TIMEOUT) -> JsonValue:
    response = _post(f"https://api.telegram.org/bot{token}/{method}", fields, files, timeout)
    if isinstance(response, TelegramError):
        raise response
    reply = _reply(response)
    if reply is None or not (reply.ok or reply.description or reply.error_code):
        raise TelegramError("network error" if response.is_success else f"HTTP {response.status_code}", 0 if response.is_success else response.status_code, may_have_arrived=True)
    if not response.is_success:
        raise TelegramError(_explanation(reply, token) or f"HTTP {response.status_code}", response.status_code)
    if not reply.ok:
        raise TelegramError(_explanation(reply, token) or "request failed", reply.error_code)
    return reply.result


def _download_size_error(size: int) -> TelegramError:
    megabytes = (size + 2**20 - 1) // 2**20
    limit = MAX_DOWNLOAD_BYTES // 2**20
    return TelegramError(f"too large to download ({megabytes} MB; Telegram bots download up to {limit} MB)")


def _download(token: str, attachment: Attachment, target: Path, home: Path) -> tuple[Path, int]:
    deadline = time.monotonic() + DOWNLOAD_TIMEOUT

    def remaining() -> float:
        seconds = deadline - time.monotonic()
        if seconds <= 0:
            raise TelegramError("download took too long")
        return seconds

    with https_client(DOWNLOAD_TIMEOUT) as client:
        response = client.post(f"https://api.telegram.org/bot{token}/getFile", data={"file_id": attachment.file_id}, timeout=remaining(), follow_redirects=False)
        reply = _reply(response)
        result = reply.result if response.is_success and reply and reply.ok else None
        remote = result.get("file_path") if isinstance(result, dict) else None
        if not isinstance(remote, str) or "\\" in remote or any(part in {"", ".", ".."} for part in remote.split("/")):
            raise TelegramError("download failed")
        announced = result.get("file_size") if isinstance(result, dict) else None
        if isinstance(announced, int) and announced > MAX_DOWNLOAD_BYTES:
            raise _download_size_error(announced)
        suffix = Path(attachment.file_name or "").suffix.lower()
        if not re.fullmatch(r"\.[a-z0-9]{1,8}", suffix):
            suffix = Path(remote).suffix.lower()
        path = target.with_suffix(suffix) if re.fullmatch(r"\.[a-z0-9]{1,8}", suffix) else target
        if not owner_path_safe(path, home):
            raise TelegramError("download failed")
        path.parent.mkdir(parents=True, exist_ok=True)
        size = 0
        try:
            url = f"https://api.telegram.org/file/bot{token}/{quote(remote)}"
            with client.stream("GET", url, headers={"Accept-Encoding": "identity"}, timeout=remaining(), follow_redirects=False) as stream:
                stream.raise_for_status()
                remaining()
                # The listener publishes the record after this returns. An interrupted file can be overwritten.
                path.unlink(missing_ok=True)
                with path.open("xb") as file:
                    for block in stream.iter_bytes():
                        remaining()
                        size += len(block)
                        if size > MAX_DOWNLOAD_BYTES:
                            raise _download_size_error(size)
                        file.write(block)
                    remaining()
                    file.flush()
                    os.fsync(file.fileno())
        except BaseException:
            with suppress(OSError):
                path.unlink(missing_ok=True)
            raise
        return path, size


def download_file(token: str, attachment: Attachment, target: Path, home: Path) -> tuple[Path, int]:
    if attachment.file_size is not None and attachment.file_size > MAX_DOWNLOAD_BYTES:
        raise _download_size_error(attachment.file_size)
    try:
        return _download(token, attachment, target, home)
    except httpx.TimeoutException:
        reason = "download took too long"
    except (httpx.HTTPError, httpx.InvalidURL, HttpsError):
        reason = "download failed"
    raise TelegramError(reason)


def access(path: Path, home: Path) -> Access:
    if not owner_path_safe(path, home):
        raise TelegramError(link_refusal(path))
    return Access.model_validate_json(path.read_text(encoding="utf-8"), strict=True)


def _approved_chat_ids(channel: str, home: Path) -> list[int]:
    path = bot_folder(channel, home) / "access.json"
    try:
        return list(dict.fromkeys(map(int, access(path, home).allow_from)))
    except FileNotFoundError:
        return []
    except (OSError, ValueError):
        raise TelegramError(f"cannot read allowed chat IDs from {path}") from None


def _menu_call(token: str, method: str, fields: dict[str, str]) -> JsonValue:
    try:
        return call_bot(token, method, fields, [])
    except TelegramError as error:
        reason = f"HTTP {error.code}" if error.code else "network error"
        raise TelegramError(f"{method} failed ({reason})") from None


def menu(channel: str, home: Path) -> str:
    scopes: list[dict[str, str | int]] = [{"type": "default"}]
    scopes.extend({"type": "chat", "chat_id": chat_id} for chat_id in _approved_chat_ids(channel, home))
    token = read_token(channel, home)
    commands = json.dumps(_MENU_COMMANDS)
    changed = False
    print("checking: telegram menu", flush=True)
    for scope in scopes:
        fields = {"scope": json.dumps(scope)}
        current = _menu_call(token, "getMyCommands", fields)
        if not isinstance(current, list):
            raise TelegramError("Telegram sent an unexpected reply to getMyCommands")
        if current == _MENU_COMMANDS:
            continue
        if _menu_call(token, "setMyCommands", fields | {"commands": commands}) is not True:
            raise TelegramError("Telegram sent an unexpected reply to setMyCommands")
        changed = True
    return "set: telegram menu" if changed else "skip: telegram menu (already done)"


def finish_pairing(channel: str, home: Path, guardian: str) -> str:
    for binding in _settings_io.load(home).channels:
        if binding.id == channel or (binding.kind == "telegram" and binding.guardian == guardian):
            return f"skip: channel {binding.id} (already done)"
    try:
        chat_ids = _approved_chat_ids(channel, home)
    except TelegramError as error:
        return str(error)
    if not chat_ids:
        return ""
    if len(chat_ids) > 1:
        return f"More than one chat is approved for Telegram channel {channel}. Use /telegram:access to leave only the intended chat approved. This revokes access for the other chats."

    def check_access() -> bool:
        # The plugin can change access while the settings file is being staged.
        try:
            still_approved = _approved_chat_ids(channel, home) == chat_ids
        except TelegramError:
            still_approved = False
        if not still_approved:
            raise TelegramError(f"Approved chats changed for Telegram channel {channel}. Try another turn to finish pairing.")
        return True

    try:
        _channel.add(home, channel, "telegram", str(chat_ids[0]), guardian, wait=False, verify=check_access)
    except TelegramError as error:
        return str(error)
    except (_channel.ChannelError, _settings_io.SettingsError, Timeout):
        return f"Could not save the binding for Telegram channel {channel}. Try another turn to finish pairing."
    return f"Telegram channel {channel} is paired. Close this session and relaunch with --channel {channel}."


# A malformed result can hold the token, and pydantic's error quotes it: the fixed-message error is raised after the handler.
def _sent(result: JsonValue, method: str) -> Message:
    try:
        message: Optional[Message] = Message.model_validate(result)
    except ValidationError:
        message = None
    if message is None:
        raise TelegramError(f"unexpected reply to {method}", may_have_arrived=True)
    return message


def parse_updates(result: JsonValue) -> list[Update]:
    try:
        updates: Optional[list[Update]] = _UPDATES.validate_python(result)
    except ValidationError:
        updates = None
    if updates is None:
        raise TelegramError("Telegram sent an unexpected reply to getUpdates")
    return updates


def _split(text: str) -> list[str]:
    parts: list[str] = []
    while len(text) > MESSAGE_LIMIT:
        cut = text.rfind("\n", 0, MESSAGE_LIMIT)
        if cut <= 0:
            parts.append(text[:MESSAGE_LIMIT])
            text = text[MESSAGE_LIMIT:]
        else:
            parts.append(text[:cut])
            text = text[cut + 1 :]
    return [*parts, text]


class OutgoingFile(BaseModel):
    model_config = ConfigDict(extra="forbid")
    path: str
    send_as: Optional[Literal["photo", "document", "voice"]] = Field(default=None, alias="as")


def _token_file_names() -> set[str]:
    return {state.token_file.casefold() for descriptor in _channel.descriptors() for state in descriptor.states.values() if state.token_file is not None}


# Every file is opened once, before anything is sent. The open handle is what gets checked and what gets uploaded:
# a real file by absolute path, not a token file or inside the channels folders, within Telegram's size limits.
def _open_files(files: list[OutgoingFile], home: Path, stack: ExitStack) -> list[tuple[BinaryIO, str]]:
    channels = home / ".legion" / "channels"
    token_names = _token_file_names()
    opened: list[tuple[BinaryIO, str]] = []
    for file in files:
        path = Path(file.path)
        if not path.is_absolute():
            raise TelegramError(f"{file.path} must be an absolute path")
        if not path.is_file():
            raise TelegramError(f"{path} is not a file")
        resolved = path.resolve()
        in_channels = channels.is_dir() and any(parent.samefile(channels) for parent in resolved.parents)
        if in_channels or resolved.name.casefold() in token_names:
            raise TelegramError(f"{path} is a channel token file or inside a channel folder; Legion does not send it")
        try:
            handle = stack.enter_context(path.open("rb"))
        except OSError:
            raise TelegramError(f"cannot read {path}") from None
        size = os.fstat(handle.fileno())
        if not stat.S_ISREG(size.st_mode):
            raise TelegramError(f"{path} is not a file")
        suffix = path.suffix.lower()
        kind = file.send_as or ("photo" if suffix in PHOTO_SUFFIXES else "document")
        if kind == "voice" and suffix not in VOICE_SUFFIXES:
            raise TelegramError(f"{path.name}: Telegram sends voice from .ogg, .mp3 or .m4a")
        limit = MAX_PHOTO_BYTES if kind == "photo" else MAX_FILE_BYTES
        if size.st_size > limit:
            raise TelegramError(f"{path.name} is {math.ceil(size.st_size / 2**20)} MB; Telegram accepts up to {limit // 2**20} MB")
        opened.append((handle, kind))
    return opened


# One call to the provider. The deadline of the whole tool call is checked before the call and caps each network wait;
# a transfer that keeps moving can finish after it. Code 408 marks a call that was never started.
def _call(post: Optional[Post], token: str, method: str, fields: dict[str, str], files: list[tuple[str, BinaryIO]], deadline: Optional[float]) -> JsonValue:
    remaining = None if deadline is None else deadline - time.monotonic()
    if remaining is not None and remaining <= 0:
        raise TelegramError("the call took too long", 408)
    if post is not None:
        return post(token, method, fields, files)
    if remaining is None:
        return call_bot(token, method, fields, files)
    return call_bot(token, method, fields, files, timeout=min(remaining, PROVIDER_TIMEOUT))


def send(
    channel: str,
    chat: str,
    text: Optional[str],
    fmt: Optional[str],
    reply_to: Optional[str],
    files: list[OutgoingFile],
    *,
    home: Optional[Path] = None,
    post: Optional[Post] = None,
    deadline: Optional[float] = None,
) -> list[str]:
    root = legion_home(home)
    with ExitStack() as stack:
        uploads = _open_files(files, root, stack)
        if reply_to is not None and not reply_to.isdecimal():
            raise TelegramError(f"reply_to {reply_to} is not a Telegram message ID")
        token = read_token(channel, root)
        reply = {"reply_parameters": ReplyParameters(message_id=int(reply_to)).model_dump_json()} if reply_to else {}
        ids: list[str] = []

        def deliver(method: str, fields: dict[str, str], attached: list[tuple[str, BinaryIO]]) -> None:
            try:
                sent = _sent(_call(post, token, method, fields | reply, attached, deadline), method)
            except TelegramError as error:
                reason = f"Telegram: {error}" + ("; the message may have arrived" if error.may_have_arrived else "")
                raise TelegramError(reason + (f"; sent before the failure: {', '.join(ids)}" if ids else ""), error.code) from None
            ids.append(str(sent.message_id))
            reply.clear()

        for part in _split(text) if text else []:
            fields = {"chat_id": chat, "text": part}
            if fmt == "markdown":
                fields["parse_mode"] = "MarkdownV2"
            deliver("sendMessage", fields, [])
        for handle, kind in uploads:
            deliver(f"send{kind.title()}", {"chat_id": chat}, [(kind, handle)])
        return ids


def react(channel: str, chat: str, message: str, emoji: str, *, home: Optional[Path] = None, post: Optional[Post] = None, deadline: Optional[float] = None) -> None:
    fields = {"chat_id": chat, "message_id": message, "reaction": _REACTIONS.dump_json([EmojiReaction(emoji=emoji)]).decode()}
    try:
        if _call(post, read_token(channel, home), "setMessageReaction", fields, [], deadline) is not True:
            raise TelegramError("unexpected reply to setMessageReaction")
    except TelegramError as error:
        # Which emoji a chat accepts varies, so Telegram's own rejection is the answer.
        if error.code == 400 and "REACTION_INVALID" in str(error):
            raise TelegramError(f"Telegram does not accept the reaction {emoji}", 400) from None
        raise TelegramError(f"Telegram: {error}", error.code) from None
