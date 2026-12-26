import re
from dataclasses import dataclass
from datetime import datetime
from html.parser import HTMLParser
from time import time
from typing import TypeGuard, override


def identifier(value: object) -> TypeGuard[str]:
    return isinstance(value, str) and 0 < len(value) <= 256 and value.isprintable() and value == value.strip()


def code_text(text: str) -> bool:
    return re.fullmatch("[0-9]{6}", text.replace(" ", "")) is not None


def personal(data: dict, tenant: str) -> bool:
    chat = data["conversation"]
    channel = data.get("channelData", {})
    if data["channelId"] != "msteams" or chat.get("conversationType") != "personal" or chat.get("isGroup", False) is not False:
        return False
    if any(key in channel for key in ("team", "channel", "meeting")):
        return False
    # A sender tenant by itself does not establish the chat's tenant.
    tenants = [chat.get("tenantId"), channel.get("tenant", {}).get("id")]
    if not any(tenants):
        return False
    for source in (data, channel, data["from"], data["recipient"]):
        tenants.append(source.get("tenantId"))
    return all(isinstance(value, str) and value.casefold() == tenant for value in tenants if value is not None)


def unexpected(kind: str, name: str) -> str:
    if re.fullmatch(r"[A-Za-z][A-Za-z0-9_.-]{0,40}", name):
        return f"unexpected {kind} `{name}`"
    return f"unexpected {kind}"


class HtmlCopy(HTMLParser):
    def __init__(self) -> None:
        super().__init__()
        self.parts: list[str] = []
        self.reason = ""

    def handle_data(self, data: str) -> None:
        self.parts.append(data)

    def handle_endtag(self, tag: str) -> None:
        if tag in ("p", "div", "br"):
            self.parts.append(" ")
        elif tag != "span":
            self.reason = self.reason or unexpected("tag", tag)

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        self.handle_endtag(tag)
        if attrs and not self.reason:
            self.reason = "HTML attributes"

    @override
    def handle_comment(self, data: str) -> None:
        self.reason = "extra HTML markup"

    handle_pi = handle_comment

    def handle_decl(self, decl: str) -> None:
        self.handle_comment(decl)

    def unknown_decl(self, data: str) -> None:
        self.handle_comment(data)

    def check(self, content: str, text: str) -> str:
        try:
            self.feed(content)
            self.close()
        except AssertionError:
            return "invalid HTML"
        if self.reason:
            return self.reason
        return "" if "".join(self.parts).split() == text.split() else "HTML text differs"


def information_reason(data: dict) -> str:
    # Teams personal chats can omit type and role on a 29: user account.
    # Extra fields, entities, replies and rich text
    # can represent delegation, quotes or forwards even with a personal chat ID.
    author = data["from"]
    sender = author.get("id")
    if not identifier(sender) or not sender.startswith("29:") or not sender[3:].strip():
        return "uncertain sender"
    if sender == data["recipient"].get("id"):
        return "uncertain sender"
    if author.get("type", "person") != "person" or author.get("role", "user") != "user":
        return "uncertain sender"
    fields = {"type", "id", "timestamp", "localTimestamp", "locale", "serviceUrl", "channelId", "channelData", "from", "recipient", "conversation", "text", "textFormat", "attachments", "entities"}
    for source, allowed in (
        (author, {"id", "type", "role", "aadObjectId", "name", "tenantId"}),
        (data.get("channelData", {}), {"tenant", "tenantId", "chat"}),
        (data, fields),
    ):
        for key in source:
            if key not in allowed:
                return unexpected("field", key)
    if data.get("textFormat", "plain") != "plain":
        return "rich text"
    if any(entity.get("type") != "clientInfo" for entity in data.get("entities", [])):
        return "unexpected entity"
    if re.search(r"(?im)^\s*>|<\s*(?:quoted|blockquote)\b", data["text"]):
        return "quoted text"
    for attachment in data.get("attachments", []):
        reason = HtmlCopy().check(attachment["content"], data["text"])
        if reason:
            return reason
    return ""


@dataclass(frozen=True)
class Incoming:
    id: str
    writer: str
    chat: str
    name: str = ""
    text: str = ""
    written_at: float = 0
    forwarded: bool = False
    answers: str | None = None
    refusal: str = ""
    reason: str = ""


def convert(data: dict, tenant: str) -> Incoming | None:
    if data.get("type") not in ("message", "messageUpdate") or not personal(data, tenant):
        return None
    writer = data["from"].get("aadObjectId")
    chat = data["conversation"].get("id")
    activity_id = data.get("id")
    if not identifier(writer) or not identifier(chat) or not identifier(activity_id):
        return None
    if data["type"] == "messageUpdate" or data.get("channelData", {}).get("eventType") == "editMessage" or data.get("edited") or data.get("editedTimestamp"):
        return Incoming(activity_id, writer, chat, refusal="Send it as a new message.")
    for attachment in data.get("attachments", []):
        if (
            not isinstance(attachment, dict)
            or attachment.get("contentType") != "text/html"
            or not isinstance(attachment.get("content"), str)
            or any(attachment.get(key) for key in ("name", "contentUrl", "thumbnailUrl", "url"))
        ):
            return Incoming(activity_id, writer, chat, refusal="Send plain text without attachments.")
    text = data.get("text")
    timestamp = data.get("timestamp")
    if isinstance(timestamp, str):
        timestamp = datetime.fromisoformat(timestamp)
    if not isinstance(text, str) or not text.strip() or not isinstance(timestamp, datetime) or timestamp.utcoffset() is None:
        return None
    reply = data.get("replyToId")
    name = data["from"].get("name")
    written = timestamp.timestamp()
    reason = "future timestamp" if written > time() + 60 else information_reason(data)
    return Incoming(
        activity_id,
        writer,
        chat,
        name=name if identifier(name) else "(unavailable)",
        text=text,
        written_at=written,
        answers=reply if identifier(reply) else None,
        forwarded=bool(reason),
        reason=reason,
    )
