import asyncio
import sqlite3

from .client import BotRefusedError, Client, DisconnectedError, connect
from .post import Post, retry
from .sender import send, text_to_chat
from .storage import Settings, first_answer


async def incoming(client: Client, post: Post, db: sqlite3.Connection) -> None:
    while True:
        item, ack = await client.pending.get()
        answer = item.refusal or await retry(post.letter, item)
        if answer and first_answer(db, item.id, item.refusal or "receipt"):
            await text_to_chat(client, answer)
            client.check()
        if not ack.done():
            ack.set_result(200)


async def deliver(client: Client, post: Post, db: sqlite3.Connection, entry: dict) -> None:
    entry_id = entry["id"]
    message = entry["kind"] == "message"
    client.check()
    # Commit before the first possible send. A crash leaves the ID for the next run.
    if message and not db.execute("INSERT OR IGNORE INTO sending VALUES (?)", (entry_id,)).rowcount:
        result = {"status": "unconfirmed"}
    elif not post.simple and entry["kind"] != "command":
        result = {"status": "failed", "reason": "unsupported"}
    else:
        try:
            result = await send(client, entry)
        except BotRefusedError:
            # A refusal before the first piece is safe to try after replacing credentials.
            client.denied = True
            result = {"status": "retry"}
    if client.denied:
        try:
            await post.result(entry_id, result)
        except Exception:
            raise BotRefusedError from None
    else:
        await retry(post.result, entry_id, result)
    if message:
        db.execute("DELETE FROM sending WHERE entry = ?", (entry_id,))
    client.check()


async def outgoing(client: Client, post: Post, db: sqlite3.Connection) -> None:
    async for entry in post.ready():
        await deliver(client, post, db, entry)


async def session(client: Client, post: Post, db: sqlite3.Connection) -> None:
    async with connect(client):
        tasks = [
            asyncio.create_task(incoming(client, post, db)),
            asyncio.create_task(outgoing(client, post, db)),
            asyncio.create_task(retry(post.events)),
            asyncio.create_task(client.lost.wait()),
        ]
        try:
            await asyncio.wait(tasks, return_when=asyncio.FIRST_COMPLETED)
            for task in tasks:
                if task.done():
                    task.result()
            client.check()
        finally:
            for task in tasks:
                task.cancel()
            await asyncio.gather(*tasks, return_exceptions=True)


async def run(settings: Settings, keys: dict[str, str], post: Post, db: sqlite3.Connection) -> None:
    pause = 1
    while True:
        await retry(post.channel)
        print("Legion connected.", flush=True)
        client = Client(keys, settings.writer, settings.chat)
        try:
            await session(client, post, db)
        except DisconnectedError:
            if client.ready.is_set():
                pause = 1
            print("Reconnecting to Teams…", flush=True)
            await asyncio.sleep(pause)
            pause = min(60, pause * 2)
