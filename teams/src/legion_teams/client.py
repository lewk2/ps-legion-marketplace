import asyncio
import logging
import os
import sys
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from importlib import import_module
from typing import Any
from uuid import UUID

from . import ProgramError
from .reader import Incoming, code_text, convert


class DisconnectedError(Exception):
    pass


class BotRefusedError(ProgramError):
    def __init__(self) -> None:
        super().__init__("Teams refused the bot credentials or Socket Mode access.")


def quiet() -> None:
    # The SDK loads dotenv during import. Frames and HTTP traces can contain secrets.
    os.environ["PYTHON_DOTENV_DISABLED"] = "1"
    logging.disable(sys.maxsize)
    logging.captureWarnings(True)


def credentials(client: str, tenant: str, secret: str) -> dict[str, str]:
    try:
        if not secret.strip():
            raise ValueError
        return {"client_id": str(UUID(client.strip())), "tenant_id": str(UUID(tenant.strip())), "client_secret": secret.strip()}
    except ValueError:
        raise ProgramError("Check the bot client ID, tenant ID and client secret.") from None


def status(error: Exception) -> int | None:
    return getattr(error, "status_code", None) or getattr(getattr(error, "response", None), "status_code", None)


def refused(error: Exception) -> bool:
    if getattr(error, "terminal", False) or status(error) in (401, 403):
        return True
    return isinstance(error, ValueError) and error.args in (("invalid_client",), ("unauthorized_client",), ("invalid_tenant",))


class Client:
    def __init__(self, keys: dict[str, str], writer: str = "", chat: str = "") -> None:
        quiet()
        apps = import_module("microsoft_teams.apps")
        self.models = import_module("microsoft_teams.api")
        auth = import_module("microsoft_teams.apps.token_manager")
        self.manager = auth.TokenManager(self.models.ClientCredentials(**keys))
        self.tenant = keys["tenant_id"]
        self.writer = writer
        self.chat = chat
        self.reported: set[str] = set()
        self.ready = asyncio.Event()
        self.lost = asyncio.Event()
        self.denied = False
        self.pending: asyncio.Queue[tuple[Incoming, asyncio.Future[int]]] = asyncio.Queue(64)
        self.socket = apps.SocketModeAdapter(process_activity=self.receive, get_app_token=self.token, client_id=keys["client_id"])
        self.socket.events.on("ready", self.connected)
        self.socket.events.on("disconnected", self.disconnected)
        self.api = self.models.ApiClient("https://smba.trafficmanager.net/teams", token_provider=apps.AppTokenProvider(self.manager))

    async def token(self) -> Any:
        try:
            token = await self.manager.get_bot_token()
        except Exception as error:
            if not refused(error):
                raise
            token = None
        if not token:
            self.denied = True
            self.lost.set()
            raise BotRefusedError
        return token

    def connected(self, _event: Any) -> None:
        if self.socket.status == "ready":
            self.ready.set()

    def disconnected(self, event: Any) -> None:
        if event.terminal or (event.error and refused(event.error)):
            self.denied = True
        self.lost.set()

    async def serve(self) -> None:
        try:
            await self.socket.start()
        except Exception as error:
            if refused(error):
                self.denied = True
        finally:
            self.lost.set()

    def check(self) -> None:
        if self.denied:
            raise BotRefusedError
        if self.lost.is_set():
            raise DisconnectedError

    def pairing_rejected(self, reason: str) -> None:
        if reason not in self.reported:
            self.reported.add(reason)
            print(f"Pairing code not accepted: {reason}", flush=True)

    async def receive(self, event: Any) -> Any:
        if self.lost.is_set():
            return self.models.InvokeResponse(status=503)
        proof = False
        try:
            # CoreActivity preserves extra fields, including possible delegation markers.
            data = event.body.model_dump(by_alias=True, exclude_none=True)
            text = data.get("text")
            proof = isinstance(text, str) and code_text(text)
            item = convert(data, self.tenant)
            if item and not item.refusal:
                self.models.ActivityTypeAdapter.validate_python(data)
        except (AttributeError, KeyError, TypeError, ValueError, OverflowError):
            item = None
        if item is None:
            if proof and not self.chat:
                self.pairing_rejected("invalid or unsupported activity")
            return self.models.InvokeResponse()
        if self.chat:
            if item.writer != self.writer or item.chat != self.chat:
                return self.models.InvokeResponse()
            if proof and not item.refusal:
                print("Refused: six digits reserved for pairing", flush=True)
                return self.models.InvokeResponse()
        elif not proof:
            return self.models.InvokeResponse()
        elif item.refusal or item.forwarded or not self.ready.is_set():
            self.pairing_rejected(item.refusal or item.reason or "Teams not ready")
            return self.models.InvokeResponse()
        if self.pending.full():
            return self.models.InvokeResponse(status=503)
        if item.refusal:
            print(f"Refused: {item.refusal}", flush=True)
        ack = asyncio.get_running_loop().create_future()
        self.pending.put_nowait((item, ack))
        # Socket Mode sends the acknowledgement only when this callback returns.
        return self.models.InvokeResponse(status=await ack)


@asynccontextmanager
async def connect(client: Client) -> AsyncIterator[None]:
    serving = asyncio.create_task(client.serve())
    ready = asyncio.create_task(client.ready.wait())
    lost = asyncio.create_task(client.lost.wait())
    try:
        await asyncio.wait([ready, lost], timeout=40, return_when=asyncio.FIRST_COMPLETED)
        client.check()
        if not client.ready.is_set():
            raise DisconnectedError
        print("Teams connected.", flush=True)
        yield
    finally:
        client.lost.set()
        for task in (ready, lost, serving):
            task.cancel()
        await asyncio.gather(ready, lost, serving, return_exceptions=True)
        await client.socket.stop()
        await client.api.http.http.aclose()
