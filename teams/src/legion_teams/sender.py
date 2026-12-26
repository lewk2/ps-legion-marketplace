import asyncio

from .client import BotRefusedError, Client, refused, status
from .reader import identifier

# Room for the envelope and JSON escaping, even with non-ASCII text.
PIECE = 2000
REACTIONS = {"👍": "like", "❤": "heart", "👀": "1f440_eyes", "✅": "2705_whiteheavycheckmark", "🚀": "launch", "📌": "1f4cc_pushpin"}


def failed(reason: str, ids: list[str] | None = None) -> dict:
    result: dict = {"status": "failed", "reason": reason}
    if ids:
        result["message_ids"] = ids
    return result


async def send(client: Client, entry: dict) -> dict:
    if entry.get("topic") is not None:
        return failed("unsupported")
    match entry:
        case {"kind": "command", "command": "mode_update", "mode": "simple"}:
            return {"status": "done"}
        case {"kind": "reaction", "message": str(message), "emoji": str(emoji)}:
            reaction = REACTIONS.get(emoji.removesuffix("\ufe0f"))
            if reaction and message.isascii() and message.isdecimal():
                return await react(client, message, reaction)
        case {"kind": "message", "text": str(text)} if text.strip() and not entry.get("files"):
            return await text_to_chat(client, text)
    return failed("unsupported")


async def react(client: Client, message: str, reaction: str) -> dict:
    client.check()
    try:
        async with asyncio.timeout(30):
            await client.api.conversations.add_reaction(client.chat, message, reaction)
    except Exception as error:
        if refused(error):
            raise BotRefusedError from None
        if status(error) in (400, 404, 410, 422):
            return failed("rejected")
        return {"status": "retry"}
    return {"status": "done"}


async def text_to_chat(client: Client, text: str) -> dict:
    ids: list[str] = []
    for offset in range(0, len(text), PIECE):
        if ids and client.lost.is_set():
            return failed("unavailable", ids)
        client.check()
        try:
            payload = client.models.MessageActivityInput(text=text[offset : offset + PIECE], text_format="plain")
            async with asyncio.timeout(30):
                sent = await client.api.conversations.create_activity(client.chat, payload)
            if not identifier(sent.id) or sent.id == "DO_NOT_USE_PLACEHOLDER_ID":
                return failed("unavailable", ids) if ids else {"status": "unconfirmed"}
            ids.append(sent.id)
        except Exception as error:
            if refused(error):
                client.denied = True
                if not ids:
                    raise BotRefusedError from None
                return failed("unavailable", ids)
            code = status(error)
            if code == 429 or isinstance(error, ConnectionRefusedError):
                return failed("unavailable", ids) if ids else {"status": "retry"}
            if code == 413:
                return failed("too_large", ids)
            if code in (400, 404, 410, 422):
                return failed("rejected", ids)
            return failed("unavailable", ids) if ids else {"status": "unconfirmed"}
    print("Message sent to Teams.", flush=True)
    return {"status": "arrived", "message_ids": ids}
