from __future__ import annotations

import json
import logging
import os
import subprocess
import sys
from collections.abc import Awaitable, Callable
from importlib.machinery import ModuleSpec
from pathlib import Path
from types import ModuleType, SimpleNamespace
from typing import Any

import pytest
from settings_fakes import save_settings

from legion.core import _home
from legion.core._atomic_write import atomic_write_bytes
from legion.core._launch_record import launch_path, publish_launch
from legion.core._settings_models import Channel, PersonalisationSettings
from legion.services.channels._provider import load_provider

provider = load_provider("teams")
_teams = provider.transport


LAUNCH = "a" * 32
VAULT_VALUE = "fixture-secret"


def bind_launch(home: Path, repo: Path, *, tool: str) -> Channel:
    profile = _home.guardian_profile(home, "keeper")
    profile.parent.mkdir(parents=True)
    profile.write_text("Fixture", encoding="utf-8")
    row = Channel(id="chat", kind="teams", target="fixture-key", guardian="keeper")
    account = {"id": f"{tool}-a", "tool": tool, "configDir": str(home / tool)}
    save_settings(home, PersonalisationSettings.model_validate({"schemaVersion": 1, "agents": [account], "channels": [row]}))
    write_teams_binding(home, row)
    publish_launch(launch_path(home, LAUNCH), tool, account["id"], guardian=row.guardian, repo=repo, channel=row.id, channel_kind="teams")
    return row


@pytest.fixture
def channel(tmp_path: Path) -> Channel:
    return bind_launch(tmp_path, tmp_path, tool="codex")


def write_teams_binding(home: Path, channel: Channel) -> Path:
    binding = {
        "schemaVersion": 1,
        "key": channel.target,
        "clientId": "fixture-client",
        "tenantId": "fixture-tenant",
        "senderId": "fixture-sender",
        "conversationId": "fixture-conversation",
    }
    folder = _home.channel_folder("channels/teams", channel.id, home)
    folder.mkdir(mode=0o700, parents=True, exist_ok=True)
    atomic_write_bytes(folder / "binding.json", json.dumps(binding).encode("utf-8"), keep_mode=False)
    return folder


def store_secret(home: Path, channel_id: str, values: dict[tuple[str, str], str], secret: str) -> None:
    service = f"legion:teams:{os.path.normcase(str(_home.resolve_directory(home)))}:{channel_id}"
    values[service, "client-secret"] = secret


def patch_probe(monkeypatch: pytest.MonkeyPatch, run: Callable[..., object]) -> None:
    monkeypatch.setattr(_teams, "subprocess", SimpleNamespace(run=run, DEVNULL=subprocess.DEVNULL, TimeoutExpired=subprocess.TimeoutExpired))


class FakeApp:
    def __init__(self, **options: Any) -> None:
        self.options = options
        self.api: SimpleNamespace
        self.handlers: dict[str, Callable[[Any], None]] = {}
        self.socket_mode = SimpleNamespace(status="idle", events=SimpleNamespace(on=self.handlers.__setitem__))
        self.message: Callable[[Any], Awaitable[None]]
        self.calls: list[tuple[Any, ...]] = []
        self.serve: Callable[[FakeApp], Awaitable[None]] | None = None
        self.response: object = SimpleNamespace(id="confirmation")
        self.send_error = False

    def configure(self, **options: Any) -> FakeApp:
        self.options = options
        return self

    def on_message(self, callback: Callable[[Any], Awaitable[None]]) -> None:
        self.message = callback

    async def start(self, *, port: int) -> None:
        self.calls.append(("start", port))
        assert self.serve is not None
        await self.serve(self)

    async def initialize(self) -> None:
        self.calls.append(("initialize",))

    async def send(self, conversation_id: str, text: Any) -> object:
        self.calls.append(("send", conversation_id, text))
        if self.send_error:
            logging.getLogger("microsoft_teams.apps").error("fixture data %s", VAULT_VALUE)
            raise RuntimeError(VAULT_VALUE)
        return self.response

    async def stop(self) -> None:
        self.calls.append(("stop",))


def activity(**overrides: Any) -> SimpleNamespace:
    return SimpleNamespace(
        activity=SimpleNamespace(
            **(
                {
                    "type": "message",
                    "id": "activity-id",
                    "channel_id": "msteams",
                    "conversation": SimpleNamespace(id="fixture-conversation", tenant_id="fixture-tenant", conversation_type="personal", is_group=False),
                    "from_": SimpleNamespace(aad_object_id="fixture-sender"),
                    "channel_data": None,
                    "text": "  hello\r\nthere  ",
                }
                | overrides
            )
        )
    )


def patch_sdk(monkeypatch: pytest.MonkeyPatch, app: Callable[..., object]) -> None:
    module = ModuleType("microsoft_teams.apps")
    module.__spec__ = ModuleSpec(module.__name__, None)
    module.__dict__.update(App=app, SocketModeOptions=lambda: SimpleNamespace(geos=("amer", "emea", "apac")))
    monkeypatch.setitem(sys.modules, module.__name__, module)


def patch_socket_app(monkeypatch: pytest.MonkeyPatch, app: Callable[..., object], vault: Callable[[Path, str], str]) -> None:
    patch_sdk(monkeypatch, app)
    monkeypatch.setattr(_teams, "read_secret", vault)


@pytest.fixture
def sdk(monkeypatch: pytest.MonkeyPatch) -> FakeApp:
    app = FakeApp()
    patch_socket_app(monkeypatch, app.configure, lambda *_: VAULT_VALUE)
    return app
