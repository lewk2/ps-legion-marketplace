import asyncio
import getpass
import logging
import os
import signal
import sys
from datetime import UTC, datetime, timedelta
from pathlib import Path
from types import SimpleNamespace

import httpx
import pytest
from conftest import KEY, KEYS, PERSON, PRIVATE, SETTINGS, Teams

from legion_teams import ProgramError, storage
from legion_teams.client import BotRefusedError, Client
from legion_teams.main import execute, main, setup


@pytest.mark.anyio
@pytest.mark.parametrize("answer", ["no", "yes"])
async def test_setup(teams: Teams, vault: dict, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str], answer: str) -> None:
    questions = iter([KEYS["client_id"], KEYS["tenant_id"], answer, SETTINGS.address])
    hidden = iter([KEYS["client_secret"], KEY])
    monkeypatch.setattr("builtins.input", lambda _: next(questions))
    monkeypatch.setattr(getpass, "getpass", lambda _: next(hidden))
    issued = asyncio.Event()

    def code(_limit: int) -> int:
        issued.set()
        return 42173

    monkeypatch.setattr("secrets.randbelow", code)
    calls = []

    def channel(request: httpx.Request) -> httpx.Response:
        calls.append(request.url.path)
        assert request.headers["Authorization"] == f"Bearer {KEY}"
        assert not vault
        return httpx.Response(200, json={"mode": "simple"})

    async with httpx.AsyncClient(transport=httpx.MockTransport(channel)) as http, asyncio.timeout(5):
        task = asyncio.create_task(setup(storage.settings_path(), http))
        await issued.wait()
        assert not calls
        other = PERSON | {"aadObjectId": "wrong"}
        for invalid in [
            {"text": "123456"},
            {"text": "042173\n"},
            {"forwarded": True},
            {"attachments": [{"contentType": "text/html", "content": "<blockquote>042173</blockquote>"}]},
            {"attachments": [{"contentType": "text/html", "content": "<blockquote>042173</blockquote>"}]},
            {"type": "messageUpdate"},
            {"timestamp": datetime.now(UTC) - timedelta(seconds=10)},
            {"timestamp": datetime.now(UTC) + timedelta(seconds=65)},
            {"attachments": [{}]},
            {"channelData": {"tenant": {"id": "wrong"}}},
        ]:
            assert await teams.push(**({"from": other, "text": "042173"} | invalid)) == 200
        assert await teams.push(text="042 173", attachments=[{"contentType": "text/html", "content": "<p>042&nbsp;173</p>"}]) == 200
        await task
    output = capsys.readouterr().out
    reasons = [line for line in output.splitlines() if line.startswith("Pairing code not accepted:")]
    assert reasons.count("Pairing code not accepted: unexpected tag `blockquote`") == 1
    assert "Pairing code not accepted: incorrect code" in reasons
    assert "Pairing code not accepted: outside pairing window" in reasons
    assert "Pairing code not accepted: Send plain text without attachments." in reasons
    assert output.count("042173") == 1
    assert "123456" not in output
    assert "unverified" in output
    assert PERSON["name"] in output
    assert PERSON["aadObjectId"] in output
    assert KEY not in output
    assert KEYS["client_secret"] not in output
    assert teams.stopped == 1
    path = storage.settings_path()
    if answer == "no":
        assert not calls
        assert not vault
        assert not path.exists()
        return
    assert calls == ["/channel"]
    assert len(vault) == 1
    assert storage.secrets() == KEYS | {"key": KEY}
    assert all(value.encode() not in path.read_bytes() for value in [KEY, *KEYS.values()])
    if os.name != "nt":
        assert path.stat().st_mode & 0o777 == 0o600
        assert path.parent.stat().st_mode & 0o777 == 0o700
    with storage.database(path) as db:
        assert db.execute("SELECT * FROM settings").fetchone() == (SETTINGS.address, SETTINGS.writer, SETTINGS.chat)


def test_forget(saved: Path, vault: dict, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(sys, "argv", ["legion-teams", "forget"])
    for answer in ["y", "yes"]:
        monkeypatch.setattr("builtins.input", lambda _, value=answer: value)
        main()
        assert saved.exists() == bool(vault) == (answer != "yes")


def test_no_keyring(monkeypatch: pytest.MonkeyPatch, vault: dict) -> None:
    def fail(*_args: object) -> None:
        raise RuntimeError(PRIVATE)

    monkeypatch.setattr(storage, "SystemBackend", lambda: SimpleNamespace(get_password=fail, set_password=fail))
    monkeypatch.setattr(sys, "argv", ["legion-teams", "setup"])
    with pytest.raises(SystemExit, match="system keyring") as error:
        main()
    assert PRIVATE not in str(error.value)
    with pytest.raises(ProgramError, match="keyring"):
        storage.save(storage.settings_path(), SETTINGS, KEYS)
    assert not storage.settings_path().exists()
    assert not vault


@pytest.mark.anyio
async def test_refused_and_quiet(teams: Teams, caplog: pytest.LogCaptureFixture) -> None:
    caplog.clear()
    teams.failure = ValueError("invalid_client")
    client = Client(KEYS)
    with pytest.raises(BotRefusedError):
        await client.token()
    assert os.environ["PYTHON_DOTENV_DISABLED"] == "1"
    assert not logging.getLogger("msal").isEnabledFor(logging.CRITICAL)
    assert not caplog.text


@pytest.mark.anyio
async def test_foreground_shutdown(teams: Teams, saved: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    handlers = {}

    async def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/channel":
            return httpx.Response(200, json={"mode": "simple"})
        if request.url.path == "/channel/events":
            await asyncio.Future()
        return httpx.Response(200, json=[])

    http = httpx.AsyncClient(transport=httpx.MockTransport(handler))
    monkeypatch.setattr(httpx, "AsyncClient", lambda **_: http)
    monkeypatch.setattr(signal, "signal", handlers.__setitem__)
    async with asyncio.timeout(4):
        running = asyncio.create_task(execute("run"))
        await teams.started.wait()
        handlers[signal.SIGTERM](signal.SIGTERM, None)
        with pytest.raises(asyncio.CancelledError):
            await running
    assert teams.stopped == 1
    assert http.is_closed
    with storage.database(saved) as db:
        assert db.execute("SELECT writer FROM settings").fetchone() == (SETTINGS.writer,)
