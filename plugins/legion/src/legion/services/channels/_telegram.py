import json
import logging
import re
import sys
from collections.abc import Callable, Iterator
from contextlib import ExitStack, contextmanager
from pathlib import Path
from typing import Literal, Optional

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
from legion.core._http import https_client
from legion.core._settings_models import ChannelState, NAME_PATTERN
from legion.services.channels import _channel

MESSAGE_LIMIT = 4096
PHOTO_SUFFIXES = {".jpg", ".jpeg", ".png", ".gif", ".webp"}
_BOT_TOKEN = re.compile(r"\d+:[A-Za-z0-9_-]+")
_MENU_COMMANDS = [
    {"command": "where", "description": "Where we are"},
    {"command": "goals", "description": "Goals and tasks"},
    {"command": "backlog", "description": "Backlog"},
    {"command": "limits", "description": "Limits left"},
    {"command": "continue", "description": "Continue"},
]

# post(token, method, fields, files) returns the Bot API "result" or raises TelegramError.
Post = Callable[[str, str, dict[str, str], list[tuple[str, Path]]], JsonValue]


# The Telegram plugin's access.json. The bridge reads only the policy and allowlist; the plugin's other
# settings (groups, pending pairings, reactions) stay as they are.
class Access(BaseModel):
    model_config = ConfigDict(extra="allow")
    dm_policy: Literal["pairing", "allowlist", "disabled"] = Field("pairing", alias="dmPolicy")
    allow_from: list[str] = Field(default_factory=list, alias="allowFrom")


class _Allowlist(BaseModel):
    allow_from: list[str | int] = Field(default_factory=list, alias="allowFrom")


# Bot API objects: only the fields legion reads; Telegram adds fields over time.
class User(BaseModel):
    id: int
    first_name: str = ""
    username: Optional[str] = None


class Chat(BaseModel):
    id: int
    type: str


class Message(BaseModel):
    message_id: int
    chat: Chat
    sender: Optional[User] = Field(None, alias="from")
    text: Optional[str] = None
    caption: Optional[str] = None


class Update(BaseModel):
    update_id: int
    message: Optional[Message] = None


class ReplyParameters(BaseModel):
    message_id: int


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
    # A plain-words failure. `code` is the Bot API error code, or 0 for a network failure.
    def __init__(self, description: str, code: int = 0) -> None:
        super().__init__(description)
        self.code = code


def _bot_state_folder(channel: str, home: Path) -> tuple[ChannelState, Path]:
    if not re.fullmatch(NAME_PATTERN, channel):
        raise TelegramError(f"bad channel id '{channel}'")
    state = (_channel._descriptor("telegram").state or {}).get("codex")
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


# httpx and httpcore log request URLs and response headers, and a Telegram URL holds the bot token. During a
# Telegram call their loggers (and every child logger) are silent and cut off from the handlers above them.
@contextmanager
def _http_logging_silenced() -> Iterator[None]:
    names = {"httpx", "httpcore"}
    names.update(name for name in logging.Logger.manager.loggerDict if name.startswith(("httpx.", "httpcore.")))
    saved = [(logger, logger.level, logger.propagate) for logger in map(logging.getLogger, names)]
    try:
        for logger, _level, _propagate in saved:
            logger.setLevel(logging.CRITICAL + 1)
            logger.propagate = False
        yield
    finally:
        for logger, level, propagate in saved:
            logger.setLevel(level)
            logger.propagate = propagate


# The response, or None for any failure of the HTTP layer: its errors can quote the URL, which holds the token.
def _post(url: str, fields: dict[str, str], files: list[tuple[str, Path]]) -> Optional[httpx.Response]:
    try:
        with ExitStack() as stack, _http_logging_silenced():
            uploads = {name: (path.name, stack.enter_context(path.open("rb"))) for name, path in files}
            with https_client(60) as client:
                return client.post(url, data=fields, files=uploads or None)
    except Exception:
        return None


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


# Every error is raised outside an except block, so no HTTP-layer error is chained or shown.
def call_bot(token: str, method: str, fields: dict[str, str], files: list[tuple[str, Path]]) -> JsonValue:
    response = _post(f"https://api.telegram.org/bot{token}/{method}", fields, files)
    if response is None:
        raise TelegramError("network error", 0)
    reply = _reply(response)
    if not response.is_success:
        raise TelegramError(_explanation(reply, token) or f"HTTP {response.status_code}", response.status_code)
    if reply is None:
        raise TelegramError("network error", 0)
    if not reply.ok:
        raise TelegramError(_explanation(reply, token) or "request failed", reply.error_code)
    return reply.result


def _approved_chat_ids(channel: str, home: Path) -> list[int]:
    path = bot_folder(channel, home) / "access.json"
    if not owner_path_safe(path, home):
        raise TelegramError(link_refusal(path))
    try:
        access = _Allowlist.model_validate_json(path.read_text(encoding="utf-8"), strict=True)
        return list(dict.fromkeys(map(int, access.allow_from)))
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
    chat_ids = _approved_chat_ids(channel, home)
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
        raise TelegramError(f"Telegram sent an unexpected reply to {method}")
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


def _run(action: Callable[[], None]) -> int:
    try:
        action()
    except TelegramError as error:
        print(f"telegram: {' '.join(str(error).split())}", file=sys.stderr)
        return 1
    return 0


def send(
    channel: str,
    chat: str,
    text: str,
    text_format: str,
    reply_to: Optional[int],
    files: list[Path],
    *,
    post: Optional[Post] = None,
    home: Optional[Path] = None,
    quiet: bool = False,
) -> int:
    def action() -> None:
        call = post or call_bot
        token = read_token(channel, home)
        reply = {"reply_parameters": ReplyParameters(message_id=reply_to).model_dump_json()} if reply_to else {}
        for part in _split(text) if text else []:
            fields = {"chat_id": chat, "text": part}
            if text_format == "markdownv2":
                fields["parse_mode"] = "MarkdownV2"
            sent = _sent(call(token, "sendMessage", fields | reply, []), "sendMessage")
            if not quiet:
                print(sent.message_id, flush=True)
            reply = {}
        for path in files:
            photo = path.suffix.lower() in PHOTO_SUFFIXES
            field = "photo" if photo else "document"
            method = "sendPhoto" if photo else "sendDocument"
            sent = _sent(call(token, method, {"chat_id": chat} | reply, [(field, path)]), method)
            if not quiet:
                print(sent.message_id, flush=True)
            reply = {}

    return _run(action)


def react(channel: str, chat: str, message: str, emoji: str, *, post: Optional[Post] = None, home: Optional[Path] = None) -> int:
    def action() -> None:
        fields = {"chat_id": chat, "message_id": message, "reaction": _REACTIONS.dump_json([EmojiReaction(emoji=emoji)]).decode()}
        (post or call_bot)(read_token(channel, home), "setMessageReaction", fields, [])

    return _run(action)
