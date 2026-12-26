import argparse
import asyncio
import getpass
import secrets
import signal
import sqlite3
import warnings
from pathlib import Path
from time import time

import httpx

from . import ProgramError, storage
from .bridge import run
from .client import Client, DisconnectedError, connect, credentials, quiet
from .post import Post, UnavailableError
from .reader import Incoming
from .storage import Settings


def hidden(prompt: str) -> str:
    with warnings.catch_warnings():
        warnings.simplefilter("error", getpass.GetPassWarning)
        try:
            return getpass.getpass(prompt).strip()
        except getpass.GetPassWarning:
            raise ProgramError("Use a terminal that can hide secret input.") from None


async def proof(client: Client) -> Incoming:
    code = f"{secrets.randbelow(1000000):06d}"
    issued = time()
    print(f"Send only {code} in your personal chat with the bot within ten minutes.", flush=True)
    while True:
        item, ack = await client.pending.get()
        if not ack.done():
            ack.set_result(200)
        if item.written_at <= issued or time() >= issued + 600:
            client.pairing_rejected("outside pairing window")
        elif item.text.replace(" ", "") != code:
            client.pairing_rejected("incorrect code")
        else:
            return item


async def pair(client: Client) -> Incoming:
    async with connect(client):
        waiting = asyncio.create_task(proof(client))
        lost = asyncio.create_task(client.lost.wait())
        try:
            await asyncio.wait([waiting, lost], timeout=600, return_when=asyncio.FIRST_COMPLETED)
            client.check()
            if not waiting.done():
                raise ProgramError("The pairing code expired. Run setup again.")
            return waiting.result()
        finally:
            waiting.cancel()
            lost.cancel()
            await asyncio.gather(waiting, lost, return_exceptions=True)


def ask_bot(path: Path) -> dict[str, str]:
    if storage.secrets() is not None or path.exists():
        raise ProgramError("Run forget before setting up another pairing.")
    return credentials(input("Bot client ID: "), input("Tenant ID: "), hidden("Bot client secret: "))


def ask_legion(item: Incoming) -> tuple[str, str] | None:
    print(f"Entra object ID: {item.writer}\nDisplay name (unverified): {item.name}")
    if input("Is this you? Type yes to pair. ").strip() != "yes":
        print("Pairing cancelled.")
        return None
    print("In Legion choose Channels > Connect a channel > Own program and make the key now.")
    location = input("Legion address file or 127.0.0.1:port: ").strip().strip('"')
    if location.endswith("address.json"):
        location = str(Path(location).expanduser().resolve())
    return location, hidden("Legion channel key: ")


async def setup(path: Path, http: httpx.AsyncClient) -> None:
    keys = ask_bot(path)
    print("Signing in to Teams…", flush=True)
    item = await pair(Client(keys))
    access = ask_legion(item)
    if not access:
        return
    location, key = access
    print("Connecting to Legion…", flush=True)
    state = await Post(http, location, key).channel()
    if state["mode"] != "simple":
        raise ProgramError("Choose simple mode in Legion and run setup again.")
    storage.save(path, Settings(location, item.writer, item.chat), keys | {"key": key})
    print("Connected and saved. Choose the channel purpose in Legion.")


async def execute(command: str) -> None:
    path = storage.settings_path()
    if command == "forget":
        storage.forget(path)
        return
    async with httpx.AsyncClient(trust_env=False, timeout=10) as http:
        if command == "setup":
            await setup(path, http)
            return
        loop = asyncio.get_running_loop()
        task = asyncio.current_task()
        assert task is not None
        signal.signal(signal.SIGTERM, lambda *_: loop.call_soon_threadsafe(task.cancel))
        keys = storage.secrets()
        if not keys or not path.is_file():
            raise ProgramError("Run setup first.")
        with storage.database(path) as db:
            settings = Settings(*db.execute("SELECT address, writer, chat FROM settings").fetchone())
            post = Post(http, settings.address, keys.pop("key"))
            print("Connecting…", flush=True)
            await run(settings, keys, post, db)


def main() -> None:
    quiet()
    parser = argparse.ArgumentParser(description="Connect a personal Teams chat to Legion.")
    parser.add_argument("command", choices=["setup", "run", "forget"])
    command = parser.parse_args().command
    try:
        asyncio.run(execute(command))
    except (KeyboardInterrupt, asyncio.CancelledError, EOFError):
        print("Stopped.")
    except ProgramError as error:
        raise SystemExit(str(error)) from None
    except DisconnectedError:
        raise SystemExit("Teams disconnected. Check Socket Mode and try again.") from None
    except (UnavailableError, httpx.HTTPError):
        raise SystemExit("Cannot reach Legion. Check its address and try again.") from None
    except (OSError, sqlite3.Error):
        raise SystemExit("Check the private settings folder and close any other running copy.") from None
    except Exception:
        # Exceptions from the SDK, HTTP client and keyring can include private data.
        raise SystemExit("Could not finish. Check the installation and saved settings.") from None
