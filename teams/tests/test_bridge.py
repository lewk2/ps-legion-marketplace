import asyncio
import json
from datetime import UTC, datetime, timedelta
from pathlib import Path
from types import SimpleNamespace

import httpx
import pytest
from conftest import CHAT, KEY, KEYS, PERSON, PRIVATE, SETTINGS, HttpError, Teams

from legion_teams import ProgramError, storage
from legion_teams.bridge import deliver, incoming, run
from legion_teams.client import BotRefusedError, Client
from legion_teams.post import Post
from legion_teams.sender import send

pytestmark = pytest.mark.anyio
MESSAGE = {"id": "e1", "kind": "message", "text": "example-body"}


def opened() -> Client:
    return Client(KEYS, SETTINGS.writer, SETTINGS.chat)


async def test_input(teams: Teams, saved: Path, capsys: pytest.CaptureFixture[str]) -> None:
    letters = []

    def bring(request: httpx.Request) -> httpx.Response:
        assert request.url.path == "/channel/letters"
        assert b'name="metadata"' in request.content
        assert b"filename=" not in request.content
        letters.append(json.loads(request.content.split(b"\r\n\r\n")[1].split(b"\r\n")[0]))
        return httpx.Response(200, json={"status": "accepted"})

    async with httpx.AsyncClient(transport=httpx.MockTransport(bring)) as http:
        with storage.database(saved) as db:
            worker = asyncio.create_task(incoming(opened(), Post(http, SETTINGS.address, KEY), db))
            for invalid in [
                {"from": PERSON | {"aadObjectId": "other"}},
                {"conversation": CHAT | {"id": "another"}},
                {"conversation": CHAT | {"conversationType": "groupChat"}},
                {"conversation": CHAT | {"isGroup": True}},
                {"channelData": {"tenant": {"id": "other"}}},
                {"channelData": {"meeting": {}}},
                {"from": PERSON | {"tenantId": "wrong"}},
                {"conversation": CHAT | {"tenantId": "other"}},
                {"conversation": CHAT | {"tenantId": None}, "channelData": None},
                {"from": {"name": "someone"}},
                {"type": "event"},
                {"id": "a" * 257},
                {"text": "042 173"},
                {"timestamp": "bad"},
                {"timestamp": None},
                {"text": " "},
            ]:
                assert await teams.push(**invalid) == 200
                await teams.push(**(invalid | {"type": "messageUpdate", "from": PERSON | {"aadObjectId": "stranger"}}))
            assert not letters
            assert not teams.sent
            now = datetime.now(UTC)
            for _ in range(2):
                assert await teams.push(timestamp=now) == 200
            assert letters == [{"id": "example-activity", "written_at": now.timestamp(), "manifest": {"text": "example-body", "parts": []}}] * 2
            for fields in [
                {"forwarded": True},
                {"channelData": {"onBehalfOf": [PERSON]}},
                {"entities": [{"type": "quotedReply"}]},
                {"text": "> quoted"},
                {"from": PERSON | {"type": "bot"}},
                {"recipient": PERSON},
                {"from": PERSON | {"id": "29:"}},
                {"from": PERSON | {"agenticUserId": "agent"}},
                {"value": {"action": "unknown"}},
                {"textFormat": "markdown"},
                {"timestamp": now + timedelta(seconds=65)},
                {"replyToId": "question"},
            ]:
                await teams.push(**fields)
                assert letters[-1]["forwarded"] is True
                assert letters[-1]["sender"] is None
            assert letters[-1]["answers"] == "question"
            html = {"contentType": "text/html", "content": "<div><p>A&amp;B<br/><span>C</span></p></div>"}
            await teams.push(text="A&B  C", attachments=[html])
            assert letters[-1]["manifest"]["text"] == "A&B  C"
            assert "forwarded" not in letters[-1]
            capsys.readouterr()
            for content, reason in [
                ("<blockquote>example-body</blockquote>", "unexpected tag `blockquote`"),
                ('<div itemtype="quotedReply">example-body</div>', "HTML attributes"),
                ('<a href="private">example-body</a>', "unexpected tag `a`"),
                ("example-body<img/>", "unexpected tag `img`"),
                ("<p>other</p>", "HTML text differs"),
                ("<private:tag>example-body</private:tag>", "unexpected tag"),
            ]:
                await teams.push(attachments=[html | {"content": content}])
                assert letters[-1]["forwarded"] is True
                assert letters[-1]["manifest"]["text"] == "example-body"
                assert capsys.readouterr().out.splitlines() == [f"Brought as information: {reason}"]
            for key, reason in [("extra.field", "unexpected field `extra.field`"), ("private\nfield", "unexpected field"), ("x" * 42, "unexpected field")]:
                await teams.push(**{key: PRIVATE})
                assert capsys.readouterr().out.splitlines() == [f"Brought as information: {reason}"]
            before = len(letters)
            for _ in range(2):
                await teams.push(type="messageUpdate")
                await teams.push(attachments=[{"content": "example-body"}])
            for other in [{"name": PRIVATE}, {"contentUrl": PRIVATE}, {"thumbnailUrl": PRIVATE}, {"content": {}}, {"contentType": "text/plain"}]:
                await teams.push(attachments=[html, html | other])
                assert capsys.readouterr().out.splitlines()[-1] == "Refused: Send plain text without attachments."
            assert len(letters) == before
            assert [text for _, text, _ in teams.sent] == ["Send it as a new message.", "Send plain text without attachments."]
            worker.cancel()
            await asyncio.gather(worker, return_exceptions=True)


async def test_post_down_rate_backlog_and_changed_port(teams: Teams, saved: Path) -> None:
    path = saved.parent / "address.json"
    path.write_text(json.dumps({"address": SETTINGS.address}))
    blocked = asyncio.Event()
    resume = asyncio.Event()
    calls = []

    async def bring(request: httpx.Request) -> httpx.Response:
        calls.append(request.url.port)
        assert b"example-activity" in request.content
        if len(calls) == 1:
            raise httpx.ConnectError(PRIVATE)
        if len(calls) == 2:
            return httpx.Response(429, json={"code": "rate", "detail": "Wait."})
        if len(calls) == 3:
            blocked.set()
            await resume.wait()
            return httpx.Response(200, json={"status": "accepted"})
        return httpx.Response(429, json={"code": "backlog", "detail": "Full."})

    async with httpx.AsyncClient(transport=httpx.MockTransport(bring)) as http, asyncio.timeout(8):
        with storage.database(saved) as db:
            worker = asyncio.create_task(incoming(opened(), Post(http, str(path), KEY), db))
            callback = asyncio.create_task(teams.push())
            await blocked.wait()
            assert not callback.done()
            resume.set()
            assert await callback == 200
            path.write_text('{"address":"127.0.0.1:9091"}')
            assert await teams.push() == 200
            assert calls == [9090, 9090, 9090, 9091]
            assert len(teams.sent) == 1
            assert "could not accept" in teams.sent[0][1]
            worker.cancel()
            await asyncio.gather(worker, return_exceptions=True)


async def test_split_reactions_commands(teams: Teams) -> None:
    client = opened()
    teams.responses.extend(["first", "second", "last"])
    text = "line 🎧\n" * 600
    assert await send(client, MESSAGE | {"text": text}) == {"status": "arrived", "message_ids": ["first", "second", "last"]}
    assert "".join(piece for _, piece, _ in teams.sent) == text
    assert all(chat == SETTINGS.chat and fmt == "plain" for chat, _, fmt in teams.sent)
    mode = {"kind": "command", "command": "mode_update", "mode": "simple"}
    reaction = {"kind": "reaction", "message": "123", "emoji": "❤️"}
    assert await send(client, mode) == await send(client, reaction) == {"status": "done"}
    for entry in [MESSAGE | {"files": [{}]}, MESSAGE | {"topic": "other"}, mode | {"mode": "topics"}, reaction | {"emoji": "unknown"}, reaction | {"message": "wrong"}]:
        assert await send(client, entry) == {"status": "failed", "reason": "unsupported"}
    assert teams.reactions == [(SETTINGS.chat, "123", "heart")]


async def test_results(teams: Teams) -> None:
    client = opened()
    for response in (TimeoutError(PRIVATE), HttpError(503), RuntimeError(PRIVATE), "", "DO_NOT_USE_PLACEHOLDER_ID"):
        teams.responses.append(response)
        assert await send(client, MESSAGE) == {"status": "unconfirmed"}
    for response in (HttpError(429), ConnectionRefusedError(PRIVATE)):
        teams.responses.append(response)
        assert await send(client, MESSAGE) == {"status": "retry"}
    for code, reason in [(413, "too_large"), (400, "rejected")]:
        teams.responses.append(HttpError(code))
        assert await send(client, MESSAGE) == {"status": "failed", "reason": reason}
    for code in [429, 503, 403]:
        teams.responses.extend(["first", HttpError(code)])
        assert await send(client, MESSAGE | {"text": "a" * 4000}) == {"status": "failed", "reason": "unavailable", "message_ids": ["first"]}
    teams.responses.append(HttpError(401))
    with pytest.raises(BotRefusedError):
        await send(opened(), MESSAGE)


async def test_crash_after_send(teams: Teams, saved: Path) -> None:
    results = []

    def record(request: httpx.Request) -> httpx.Response:
        assert request.url.path == "/channel/entries/e1/result"
        if not results:
            results.append("crash")
            raise asyncio.CancelledError
        results.append(json.loads(request.content))
        return httpx.Response(204)

    async with httpx.AsyncClient(transport=httpx.MockTransport(record)) as http:
        post = Post(http, SETTINGS.address, KEY)
        with storage.database(saved) as db, pytest.raises(asyncio.CancelledError):
            await deliver(opened(), post, db, MESSAGE)
        with storage.database(saved) as db:
            await deliver(opened(), post, db, MESSAGE)
    assert results == ["crash", {"status": "unconfirmed"}]
    assert len(teams.sent) == 1


class Events(httpx.AsyncByteStream):
    def __init__(self) -> None:
        self.wake = asyncio.Event()
        self.revoked = asyncio.Event()

    async def __aiter__(self):
        await self.wake.wait()
        yield b'data: "e1"\n\n'
        await self.revoked.wait()
        yield b'data: "e2"\n\n'
        await asyncio.Future()


async def test_stream_list_and_revoked_key(teams: Teams, saved: Path) -> None:
    events = Events()
    results = []
    lists = []

    def handler(request: httpx.Request) -> httpx.Response:
        if results:
            return httpx.Response(401)
        match request.url.path:
            case "/channel":
                return httpx.Response(200, json={"mode": "simple"})
            case "/channel/events":
                return httpx.Response(200, stream=events)
            case "/channel/entries":
                lists.append(1)
                if len(lists) == 1:
                    events.wake.set()
                    return httpx.Response(200, json=[])
                return httpx.Response(200, json=[{"id": "e1"}])
            case "/channel/entries/e1":
                return httpx.Response(200, json=MESSAGE)
            case "/channel/entries/e1/result":
                results.append(json.loads(request.content))
                events.revoked.set()
                return httpx.Response(204)
        raise AssertionError

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as http, asyncio.timeout(5):
        with storage.database(saved) as db, pytest.raises(ProgramError, match="Legion refused"):
            await run(SETTINGS, KEYS, Post(http, SETTINGS.address, KEY), db)
    assert results == [{"status": "arrived", "message_ids": ["123"]}]
    assert len(teams.sent) == teams.stopped == 1


async def test_teams_reconnect_then_bot_refused(teams: Teams, saved: Path) -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/channel":
            return httpx.Response(200, json={"mode": "simple"})
        if request.url.path == "/channel/events":
            return httpx.Response(200, stream=Events())
        return httpx.Response(200, json=[])

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as http, asyncio.timeout(5):
        with storage.database(saved) as db:
            task = asyncio.create_task(run(SETTINGS, KEYS, Post(http, SETTINGS.address, KEY), db))
            await teams.started.wait()
            teams.failure = ValueError("invalid_client")
            teams.handlers["disconnected"](SimpleNamespace(terminal=False, error=ConnectionError()))
            with pytest.raises(BotRefusedError):
                await task
    assert teams.stopped == 2


async def test_reconnect_stream_and_retry_only_result(teams: Teams, saved: Path) -> None:
    streams = []
    results = []
    events = Events()

    def handler(request: httpx.Request) -> httpx.Response:
        match request.url.path:
            case "/channel":
                return httpx.Response(200, json={"mode": "simple"})
            case "/channel/events":
                streams.append(1)
                if len(streams) == 1:
                    return httpx.Response(200, content=b"")
                return httpx.Response(200, stream=events)
            case "/channel/entries":
                return httpx.Response(200, json=[{"id": "e1"}] if len(streams) == 2 else [])
            case "/channel/entries/e1":
                return httpx.Response(200, json=MESSAGE)
            case "/channel/entries/e1/result":
                results.append(json.loads(request.content))
                if len(results) == 1:
                    raise httpx.ReadError(PRIVATE)
                teams.handlers["disconnected"](SimpleNamespace(terminal=True, error=None))
                return httpx.Response(204)
        raise AssertionError

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as http, asyncio.timeout(6):
        with storage.database(saved) as db, pytest.raises(BotRefusedError):
            await run(SETTINGS, KEYS, Post(http, SETTINGS.address, KEY), db)
    assert results == [{"status": "arrived", "message_ids": ["123"]}] * 2
    assert len(teams.sent) == 1


@pytest.mark.parametrize("address", ["https://example.com", "127.0.0.1:1234@example.com", "127.0.0.1:65536"])
async def test_key_stays_local(address: str) -> None:
    def unexpected(_request: httpx.Request) -> httpx.Response:
        pytest.fail("The channel key left the machine")

    async with httpx.AsyncClient(transport=httpx.MockTransport(unexpected)) as http:
        with pytest.raises(ProgramError, match="address"):
            await Post(http, address, KEY).channel()


@pytest.mark.parametrize("partial", [False, True])
async def test_refused_send_reports_then_stops(partial: bool, teams: Teams, saved: Path) -> None:
    results = []
    if partial:
        teams.responses.append("first")
    teams.responses.append(HttpError(403))

    def handler(request: httpx.Request) -> httpx.Response:
        results.append(json.loads(request.content))
        return httpx.Response(204)

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as http:
        with storage.database(saved) as db, pytest.raises(BotRefusedError):
            await deliver(opened(), Post(http, SETTINGS.address, KEY), db, MESSAGE | {"text": "a" * 4500})
    if partial:
        assert results == [{"status": "failed", "message_ids": ["first"], "reason": "unavailable"}]
    else:
        assert results == [{"status": "retry"}]
