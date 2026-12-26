"""Legion's own-program HTTP contract."""

import asyncio
import json
import re
from collections.abc import AsyncIterator, Awaitable, Callable
from pathlib import Path

import httpx

from . import ProgramError
from .reader import Incoming


class UnavailableError(Exception):
    pass


async def retry[T](call: Callable[..., Awaitable[T]], *args: object) -> T:
    pause = 1
    while True:
        try:
            value = await call(*args)
            if pause > 1:
                print("Legion connected.", flush=True)
            return value
        except (httpx.TransportError, UnavailableError):
            print("Reconnecting to Legion…", flush=True)
            await asyncio.sleep(pause)
            pause = min(60, pause * 2)


def address(value: str) -> str:
    if value.endswith("address.json"):
        try:
            value = json.loads(Path(value).read_bytes())["address"]
        except (OSError, ValueError, KeyError, TypeError):
            raise UnavailableError from None
    match = re.fullmatch(r"(?:http://)?127\.0\.0\.1:([0-9]{1,5})/?", value)
    if not match or not 1 <= int(match[1]) <= 65535:
        raise ProgramError("Use Legion's address file or 127.0.0.1 with its port.")
    return f"http://127.0.0.1:{int(match[1])}/channel"


def check(response: httpx.Response) -> None:
    if response.status_code == 401:
        raise ProgramError("Legion refused the channel key.")
    if response.status_code >= 500 or response.status_code == 408:
        raise UnavailableError
    if response.status_code == 429:
        try:
            body = response.json() if len(response.content) < 4096 else {}
        except ValueError:
            body = {}
        if not isinstance(body, dict) or set(body) != {"code", "detail"} or body["code"] != "backlog" or not isinstance(body["detail"], str) or not body["detail"]:
            raise UnavailableError
    response.raise_for_status()


class Post:
    def __init__(self, http: httpx.AsyncClient, location: str, key: str) -> None:
        self.http = http
        self.location = location
        self.simple = True
        self.changed = asyncio.Event()
        self.headers = {"Authorization": f"Bearer {key}"}

    async def channel(self) -> dict:
        response = await self.http.get(address(self.location), headers=self.headers)
        check(response)
        state = response.json()
        self.simple = state["mode"] == "simple"
        return state

    async def letter(self, item: Incoming) -> str | None:
        if not self.simple:
            print("Refused: simple mode required", flush=True)
            return "Choose simple mode in Legion to use this chat."
        data = {"id": item.id, "written_at": item.written_at, "manifest": {"text": item.text, "parts": []}}
        if item.forwarded:
            data.update(sender=None, forwarded=True)
        if item.answers:
            data["answers"] = item.answers
        response = await self.http.post(address(self.location) + "/letters", headers=self.headers, files={"metadata": (None, json.dumps(data))})
        try:
            check(response)
        except httpx.HTTPStatusError:
            print("Refused: Legion rejected the message", flush=True)
            return "Legion could not accept this message."
        receipt = response.json()
        if receipt.get("status") == "accepted":
            if item.forwarded:
                print(f"Brought as information: {item.reason}", flush=True)
            else:
                print("Message brought to Legion.", flush=True)
            return receipt.get("answer")
        if receipt.get("status") in ("changed", "unread", "dropped"):
            print("Refused: Legion did not accept the message", flush=True)
            return receipt.get("answer") or "Legion could not accept this message."
        raise UnavailableError

    async def entries(self) -> list[str]:
        response = await self.http.get(address(self.location) + "/entries", headers=self.headers)
        check(response)
        return [item["id"] for item in response.json()]

    async def entry(self, entry_id: str) -> dict | None:
        response = await self.http.get(f"{address(self.location)}/entries/{entry_id}", headers=self.headers)
        if response.status_code in (403, 404):
            return None  # The topic or entry went away since the list.
        check(response)
        return response.json()

    async def result(self, entry_id: str, result: dict) -> None:
        response = await self.http.post(f"{address(self.location)}/entries/{entry_id}/result", headers=self.headers, json=result)
        if response.status_code not in (403, 404):
            check(response)

    async def ready(self) -> AsyncIterator[dict]:
        # The stream is only a wake-up. Always take the current list in Post's order.
        while True:
            self.changed.clear()
            await retry(self.channel)
            for entry_id in await retry(self.entries):
                entry = await retry(self.entry, entry_id)
                if entry is not None:
                    yield entry
            try:
                async with asyncio.timeout(30):
                    await self.changed.wait()
            except TimeoutError:
                pass

    async def events(self) -> None:
        timeout = httpx.Timeout(10, read=None)
        async with self.http.stream("GET", address(self.location) + "/events", headers=self.headers, timeout=timeout) as response:
            if not response.is_success:
                await response.aread()
            check(response)
            self.changed.set()
            async for line in response.aiter_lines():
                if line.startswith("data:"):
                    self.changed.set()
        raise UnavailableError
