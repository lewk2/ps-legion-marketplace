"""Run with Legion's host environment and repository test fixtures on PYTHONPATH."""

import asyncio
from datetime import UTC, datetime
from importlib import import_module
from pathlib import Path

import httpx
import pytest
from conftest import KEYS, SETTINGS, Teams
from pydantic import SecretStr

from legion_teams import ProgramError, storage
from legion_teams.bridge import deliver
from legion_teams.post import Post
from legion_teams.reader import Incoming
from legion_teams.client import Client


async def tick() -> None:
    # The offline sandbox can block thread wakeups on the event loop socket.
    while True:  # noqa: ASYNC110 - poll only for sandboxed worker completions
        await asyncio.sleep(0.01)  # wait-ok: let the loop pick up Post worker completions


@pytest.mark.anyio
async def test_real_post(tmp_path: Path, teams: Teams, saved: Path) -> None:
    pytest.importorskip("legion", reason="Requires a separate Legion host environment")
    fixtures = import_module("post_fixtures")
    health = import_module("legion.host._health").Health(pid=42, started_at=datetime.now(UTC), version="1.2.3")
    state = import_module("legion.host._service_state").ServiceState(port=9090, health=health, key=SecretStr("a" * 64))
    stores = import_module("legion.services.stores").Stores(tmp_path)
    safe = import_module("missing_safe").MissingSafe()
    reader = import_module("legion.services.post.letters").Reader("keeper", "session", "conversation")
    with (
        fixtures.open_test_post(tmp_path, session_exists=lambda _: True, clock=lambda: 1000) as store,
        fixtures.open_test_app(state, lambda: None, stores, store, safe=safe) as app,
        storage.database(saved) as db,
    ):
        timer = asyncio.create_task(tick())
        async with asyncio.timeout(10), app.router.lifespan_context(app), httpx.AsyncClient(transport=httpx.ASGITransport(app), base_url=f"http://{state.address}") as http:
            owner = {"Authorization": state.authorization}
            url = "/post/owner/channels"
            capabilities = {"toLegion": ["text"], "fromLegion": ["text", "emojis"], "modes": ["simple"]}
            access = await http.post(url, headers=owner, json={"id": "test-bot", "mode": "simple", "capabilities": capabilities})
            assert access.status_code == 201
            post = Post(http, state.address, access.json()["key"])
            assert (await post.channel())["mode"] == "simple"
            topic = {"name": "Talk", "purpose": "talk", "guardians": {"action": "only", "value": "keeper"}}
            assert (await http.patch(f"{url}/test-bot/topics", headers=owner, json=topic)).status_code == 204
            for forwarded in (False, True):
                item = Incoming(str(int(forwarded)), SETTINGS.writer, SETTINGS.chat, text="example-body", written_at=1000, forwarded=forwarded)
                assert await post.letter(item) is None
                assert await post.letter(item) is None
            assert sorted(letter.authority for letter in store.letters.waiting(reader)) == ["information", "owner_word"]
            store.queue.send_test("test-bot", None, "simple")
            [entry_id] = await post.entries()
            entry = await post.entry(entry_id)
            assert entry
            await deliver(Client(KEYS, SETTINGS.writer, SETTINGS.chat), post, db, entry)
            assert not await post.entries()
            assert len(teams.sent) == 1
            assert await post.entry(entry_id) is None
            assert (await http.post(f"{url}/test-bot/key", headers=owner)).status_code == 200
            with pytest.raises(ProgramError, match="Legion refused"):
                await post.channel()
        timer.cancel()
