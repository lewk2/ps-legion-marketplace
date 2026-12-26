import asyncio
import logging
import sys
from collections import deque
from collections.abc import Callable, Iterator
from datetime import UTC, datetime
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

from legion_teams import storage
from legion_teams.client import credentials
from legion_teams.storage import Settings

KEYS = credentials("1" * 32, "a" * 32, "example-secret")
KEY = "ps-example"
CHAT = {"id": "example-chat", "conversationType": "personal", "tenantId": KEYS["tenant_id"].upper()}
PERSON = {"id": "29:example", "aadObjectId": "example-writer", "name": "Example name"}
SETTINGS = Settings("127.0.0.1:9090", PERSON["aadObjectId"], CHAT["id"])
PRIVATE = " ".join([*KEYS.values(), KEY, "example-body", "example-activity", "Authorization"])


@pytest.fixture
def anyio_backend() -> str:
    return "asyncio"


class HttpError(Exception):
    def __init__(self, status: int) -> None:
        super().__init__(PRIVATE)
        self.response = SimpleNamespace(status_code=status)


class Teams:
    def __init__(self) -> None:
        self.events = SimpleNamespace(on=self.on)
        self.handlers: dict[str, Callable] = {}
        self.sent: list[tuple[str, str, str]] = []
        self.reactions: list[tuple[str, str, str]] = []
        self.responses: deque[str | Exception] = deque()
        self.started = asyncio.Event()
        self.failure: Exception | None = None
        self.stopped = 0
        self.status = "connecting"

    def on(self, name: str, handler: Callable) -> None:
        self.handlers[name] = handler

    def socket(self, *, process_activity: Callable, get_app_token: Callable, client_id: str) -> "Teams":
        assert client_id == KEYS["client_id"]
        self.receive = process_activity
        self.token = get_app_token
        return self

    async def start(self) -> None:
        await self.token()
        self.status = "ready"
        self.handlers["ready"](SimpleNamespace())
        self.started.set()
        await asyncio.Future()

    async def stop(self) -> None:
        self.stopped += 1

    async def sign_in(self) -> str:
        for name in ("msal", "httpx", "microsoft_teams.apps", "websockets.client"):
            logging.getLogger(name).critical(PRIVATE)
        if self.failure:
            raise self.failure
        return "example"

    def manager(self, keys: dict) -> SimpleNamespace:
        assert keys == KEYS
        return SimpleNamespace(get_bot_token=self.sign_in)

    def api(self, url: str, *, token_provider: Any) -> SimpleNamespace:
        assert url == "https://smba.trafficmanager.net/teams"
        assert token_provider
        return SimpleNamespace(conversations=self, http=SimpleNamespace(http=SimpleNamespace(aclose=self.close)))

    async def close(self) -> None:
        pass

    async def push(self, **fields: Any) -> int:
        data = {
            "type": "message",
            "channelId": "msteams",
            "id": "example-activity",
            "conversation": CHAT,
            "channelData": {"tenant": {"id": KEYS["tenant_id"]}},
            "from": PERSON,
            "recipient": {"id": "28:example"},
            "timestamp": datetime.now(UTC),
            "text": "example-body",
        } | fields
        model = SimpleNamespace(model_dump=lambda **_: {key: value for key, value in data.items() if value is not None})
        async with asyncio.timeout(5):
            return (await self.receive(SimpleNamespace(body=model))).status

    async def create_activity(self, chat: str, payload: SimpleNamespace) -> SimpleNamespace:
        self.sent.append((chat, payload.text, payload.text_format))
        response = self.responses.popleft() if self.responses else "123"
        if isinstance(response, Exception):
            raise response
        return SimpleNamespace(id=response)

    async def add_reaction(self, chat: str, message: str, reaction: str) -> None:
        self.reactions.append((chat, message, reaction))


@pytest.fixture
def teams(monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture, capsys: pytest.CaptureFixture[str]) -> Iterator[Teams]:
    server = Teams()
    apps = SimpleNamespace(SocketModeAdapter=server.socket, AppTokenProvider=lambda manager: manager)
    api = SimpleNamespace(
        ActivityTypeAdapter=SimpleNamespace(validate_python=dict),
        ClientCredentials=dict,
        InvokeResponse=lambda status=200: SimpleNamespace(status=status),
        ApiClient=server.api,
        MessageActivityInput=SimpleNamespace,
    )
    monkeypatch.setitem(sys.modules, "microsoft_teams.apps", apps)
    monkeypatch.setitem(sys.modules, "microsoft_teams.api", api)
    monkeypatch.setitem(sys.modules, "microsoft_teams.apps.token_manager", SimpleNamespace(TokenManager=server.manager))
    caplog.set_level(logging.DEBUG)
    yield server
    output = capsys.readouterr()
    for value in PRIVATE.split():
        assert value not in caplog.text + output.out + output.err


@pytest.fixture
def vault(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> dict:
    values = {}
    backend = SimpleNamespace(
        get_password=lambda service, user: values.get((service, user)),
        set_password=lambda service, user, value: values.update({(service, user): value}),
        delete_password=lambda service, user: values.pop((service, user)),
    )
    monkeypatch.setattr(storage, "SystemBackend", lambda: backend)
    monkeypatch.setattr(storage, "settings_path", lambda: tmp_path / "private" / "settings.db")
    return values


@pytest.fixture
def saved(vault: dict) -> Path:
    path = storage.settings_path()
    storage.save(path, SETTINGS, KEYS | {"key": KEY})
    assert len(vault) == 1
    return path
