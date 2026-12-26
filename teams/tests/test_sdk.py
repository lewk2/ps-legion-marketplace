"""Use the installed models and HTTP client with no credentials or network."""

import asyncio
import os
from datetime import UTC, datetime
from importlib import import_module
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from conftest import CHAT, KEYS, PERSON, SETTINGS

from legion_teams.client import Client
from legion_teams.sender import send


@pytest.mark.anyio
async def test_sdk_offline(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.chdir(tmp_path)
    monkeypatch.delenv("PYTHON_DOTENV_DISABLED", raising=False)
    (tmp_path / ".env").write_text("TEAMS_DOTENV_SENTINEL=loaded\n")
    client = Client(KEYS, SETTINGS.writer, SETTINGS.chat)
    assert "TEAMS_DOTENV_SENTINEL" not in os.environ
    core = import_module("microsoft_teams.apps.events").CoreActivity
    data = {
        "type": "message",
        "channelId": "msteams",
        "id": "123",
        "conversation": CHAT,
        "from": PERSON,
        "recipient": {"id": "28:example"},
        "timestamp": datetime.now(UTC).isoformat(),
        "text": "hello",
        "serviceUrl": "https://example.com",
    }
    async with asyncio.timeout(3):
        for extra in [{}, {"attachments": [{"contentType": "text/html", "content": "<p>hello</p>"}]}, {"forwarded": True}, {"type": "messageUpdate"}]:
            body = core.model_validate(data | extra)
            callback = asyncio.create_task(client.receive(SimpleNamespace(body=body)))
            item, ack = await client.pending.get()
            assert not callback.done()
            assert item.forwarded == ("forwarded" in extra)
            assert bool(item.refusal) == ("type" in extra)
            ack.set_result(200)
            assert (await callback).status == 200
    http = import_module("httpx2")
    request = http.Request("POST", "https://example.com")
    network = AsyncMock(return_value=http.Response(200, request=request, json={"id": "456"}))
    monkeypatch.setattr(http.AsyncClient, "request", network)
    monkeypatch.setattr(client.manager, "get_app_token", AsyncMock(return_value="example"))
    try:
        assert await send(client, {"kind": "message", "text": "hello"}) == {"status": "arrived", "message_ids": ["456"]}
        assert await send(client, {"kind": "reaction", "message": "123", "emoji": "👀"}) == {"status": "done"}
        text, reaction = network.await_args_list
        assert text.kwargs["json"]["textFormat"] == "plain"
        assert reaction.args[1].endswith("/activities/123/reactions/1f440_eyes")
    finally:
        await client.api.http.http.aclose()
