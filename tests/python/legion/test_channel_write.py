import contextlib
import json
import os
import time
from collections.abc import Callable
from pathlib import Path
from urllib.parse import parse_qs
from typing import Any, BinaryIO

import anyio
import httpx
import pytest
from cli_runner import run
from pydantic import JsonValue
from test_mcp_bridge import mcp_call

from legion.core._home import repo_key, run_folder
from legion.core._http import https_client
from legion.core._launch_record import launch_path, publish_launch
from legion.mcp import server
from legion.services.channels import _telegram
from legion.services.channels._telegram import OutgoingFile, TelegramError

BOT_KEY = "123456:secret-token"
LAUNCH_ID = "a" * 32
TARGET = "42"


@pytest.fixture(autouse=True)
def owner_shell(monkeypatch: pytest.MonkeyPatch) -> None:
    for name in ("LEGION_ROLE", "LEGION_TASK", "LEGION_HOME"):
        monkeypatch.delenv(name, raising=False)


def write_settings(home: Path, channels: list[dict[str, str]]) -> None:
    settings = home / ".legion/configuration/personalisation.json"
    settings.parent.mkdir(parents=True, exist_ok=True)
    settings.write_text(json.dumps({"schemaVersion": 1, "agents": [], "channels": channels}), encoding="utf-8")


def own_launch(home: Path, *, guardian: str = "fixture", channel: str = "main", kind: str = "telegram", repo: Path | None = None) -> None:
    path = run_folder(home) / f"{os.getpid()}.pid"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("\n".join((str(os.getpid()), "claude", "account-a", LAUNCH_ID, "fixture", repo_key(home))), encoding="utf-8")
    publish_launch(launch_path(home, LAUNCH_ID), "claude", "account-a", guardian=guardian, repo=repo or home, channel=channel, channel_kind=kind if channel else "")


@pytest.fixture
def bound(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    monkeypatch.setattr(Path, "home", lambda: tmp_path)
    folder = tmp_path / ".legion/channels/telegram/main"
    folder.mkdir(parents=True)
    (folder / ".env").write_text(f"TELEGRAM_BOT_TOKEN={BOT_KEY}\n", encoding="utf-8")
    write_settings(tmp_path, [{"id": "main", "kind": "telegram", "target": TARGET, "guardian": "fixture"}])
    own_launch(tmp_path)
    monkeypatch.setenv("LEGION_LAUNCH_ID", LAUNCH_ID)
    return tmp_path


class Bot:
    def __init__(self, monkeypatch: pytest.MonkeyPatch) -> None:
        self.requests: list[httpx.Request] = []
        self.reply: Callable[[httpx.Request], httpx.Response] = self.sent
        monkeypatch.setattr(_telegram, "https_client", lambda timeout: https_client(timeout, httpx.MockTransport(self.handle)))

    def handle(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        return self.reply(request)

    def sent(self, request: httpx.Request) -> httpx.Response:
        result: dict[str, Any] = {"message_id": 100 + len(self.requests), "chat": {"id": 42, "type": "private"}, "date": 0}
        return httpx.Response(200, json={"ok": True, "result": result}) if "sendMessage" in str(request.url) or "send" in str(request.url) else httpx.Response(200, json={"ok": True, "result": True})

    def methods(self) -> list[str]:
        return [request.url.path.rsplit("/", 1)[1] for request in self.requests]


@pytest.fixture
def bot(monkeypatch: pytest.MonkeyPatch) -> Bot:
    return Bot(monkeypatch)


def call(capsys: pytest.CaptureFixture[str], home: Path, *words: str) -> tuple[int, dict[str, Any]]:
    return mcp_call(capsys, "channel_write", *words, home=home)


def test_send_goes_to_the_bound_target_only(bound: Path, bot: Bot, capsys: pytest.CaptureFixture[str]) -> None:
    code, result = call(capsys, bound, "-p", "action", "send", "-p", "text", "Tests pass")
    assert (code, result["data"]) == (0, {"ids": ["101"]})
    [request] = bot.requests
    assert request.url.path == f"/bot{BOT_KEY}/sendMessage"
    assert b"chat_id=42" in request.content
    assert b"parse_mode" not in request.content


def test_channel_write_schema_names_no_chat_or_channel() -> None:
    async def read() -> dict[str, Any]:
        tool = next(item for item in await server.build().list_tools() if item.name == "channel_write")
        return tool.inputSchema

    schema = anyio.run(read)
    properties = schema["properties"]
    assert set(properties) == {"action", "text", "format", "reply_to", "files", "message", "emoji"}
    assert set(schema["$defs"]["OutgoingFile"]["properties"]) == {"path", "as"}


@pytest.mark.parametrize("case", ["no-launch", "console-only", "row-removed", "other-guardian", "other-kind", "dead-registration", "other-repository", "linked-receipt"])
@pytest.mark.parametrize("tool", ["channel", "channel_write"])
def test_channel_refusals(bound: Path, bot: Bot, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str], case: str, tool: str) -> None:
    expected = "does not own channel main"
    if case == "no-launch":
        monkeypatch.delenv("LEGION_LAUNCH_ID")
        expected = "channel_write needs a Guardian launch; open this repository through Legion"
    elif case == "console-only":
        own_launch(bound, channel="")
        expected = "this launch has no channel; relaunch with --channel <id>"
    elif case == "row-removed":
        write_settings(bound, [])
    elif case == "other-guardian":
        write_settings(bound, [{"id": "main", "kind": "telegram", "target": TARGET, "guardian": "other"}])
    elif case == "other-kind":
        own_launch(bound, kind="slack")
    elif case == "dead-registration":
        (run_folder(bound) / f"{os.getpid()}.pid").unlink()
        expected = "channel_write needs a Guardian launch"
    elif case == "other-repository":
        # A receipt for another repository under the same launch ID does not match the registration.
        own_launch(bound, repo=bound / "elsewhere")
        expected = "channel_write needs a Guardian launch"
    else:
        receipt = launch_path(bound, LAUNCH_ID)
        copy = bound / "receipt-copy"
        receipt.replace(copy)
        try:
            receipt.symlink_to(copy)
        except OSError as error:
            pytest.skip(f"symlinks unavailable: {error}")
        expected = "channel_write needs a Guardian launch"
    args = ["-p", "action", "send", "-p", "text", "hi"] if tool == "channel_write" else []
    code, result = mcp_call(capsys, tool, *args, home=bound)
    assert (code, result["error"]["code"]) == (1, "failed")
    assert expected.replace("channel_write", tool) in result["error"]["message"]
    assert bot.requests == []


@pytest.fixture
def pictures(tmp_path: Path) -> Path:
    folder = tmp_path / "outside"
    folder.mkdir()
    return folder


@pytest.mark.parametrize("case", ["relative", "missing", "too-large", "large-photo", "channel-folder", "link-into-it", "token-file-elsewhere", "upper-case-token-name", "other-spelling-of-channels"])
def test_files_checked_before_anything_is_sent(bound: Path, bot: Bot, pictures: Path, capsys: pytest.CaptureFixture[str], case: str) -> None:
    good = pictures / "notes.txt"
    good.write_text("x", encoding="utf-8")
    bad = pictures / "bad.bin"
    expected = ""
    if case == "relative":
        path, expected = "notes.txt", "must be an absolute path"
    elif case == "missing":
        path, expected = str(pictures / "gone.txt"), "is not a file"
    elif case in ("too-large", "large-photo"):
        bad = pictures / ("big.bin" if case == "too-large" else "big.png")
        with bad.open("wb") as stream:
            stream.truncate((60 if case == "too-large" else 12) * 2**20)
        path = str(bad)
        expected = "Telegram accepts up to 50 MB" if case == "too-large" else "Telegram accepts up to 10 MB"
    else:
        folder = bound / ".legion/channels/telegram/main"
        path = str(folder / ".env")
        expected = "is a channel token file or inside a channel folder; Legion does not send it"
        if case == "token-file-elsewhere":
            elsewhere = pictures / ".env"
            elsewhere.write_text("TELEGRAM_BOT_TOKEN=other\n", encoding="utf-8")
            path = str(elsewhere)
        if case == "upper-case-token-name":
            upper = pictures / ".ENV"
            upper.write_text("x", encoding="utf-8")
            path = str(upper)
        if case == "other-spelling-of-channels":
            spelled = bound / ".legion/CHANNELS/telegram/main/notes.txt"
            if not spelled.parent.is_dir():
                pytest.skip("this disk tells channels from CHANNELS")
            (folder / "notes.txt").write_text("x", encoding="utf-8")
            path = str(spelled)
        if case == "link-into-it":
            link = pictures / "innocent.txt"
            try:
                link.symlink_to(folder / ".env")
            except OSError as error:
                pytest.skip(f"symlinks unavailable: {error}")
            path = str(link)
    files = json.dumps([{"path": str(good)}, {"path": path}])
    code, result = call(capsys, bound, "-p", "action", "send", "-p", "text", "see", "-p", "files", files)
    assert code == 1
    assert expected in result["error"]["message"]
    assert BOT_KEY not in result["error"]["message"]
    assert bot.requests == []


def test_files_go_out_as_photo_or_document(bound: Path, bot: Bot, pictures: Path, capsys: pytest.CaptureFixture[str]) -> None:
    image = pictures / "pic.png"
    image.write_bytes(b"png")
    notes = pictures / "notes.txt"
    notes.write_text("x", encoding="utf-8")
    files = json.dumps([{"path": str(image)}, {"path": str(notes), "as": "document"}])
    code, result = call(capsys, bound, "-p", "action", "send", "-p", "files", files, "-p", "format", "markdown", "-p", "text", "*hi*")
    assert (code, result["data"]) == (0, {"ids": ["101", "102", "103"]})
    assert bot.methods() == ["sendMessage", "sendPhoto", "sendDocument"]
    assert b"parse_mode" in bot.requests[0].content


@pytest.mark.parametrize("suffix", [".ogg", ".oga", ".opus", ".mp3", ".m4a", ".wav"])
def test_send_as_voice_checks_suffix_before_sending(bound: Path, bot: Bot, pictures: Path, capsys: pytest.CaptureFixture[str], suffix: str) -> None:
    voice = pictures / f"voice{suffix}"
    voice.write_bytes(b"voice")
    files = json.dumps([{"path": str(voice), "as": "voice"}])
    code, result = call(capsys, bound, "-p", "action", "send", "-p", "text", "listen", "-p", "files", files)
    if suffix == ".wav":
        assert code == 1
        assert "voice.wav: Telegram sends voice from .ogg, .mp3 or .m4a" in result["error"]["message"]
        assert not bot.requests
    else:
        assert code == 0
        assert bot.methods() == ["sendMessage", "sendVoice"]
        assert b'name="voice"' in bot.requests[1].content


def test_the_sent_bytes_are_those_of_the_checked_file(bound: Path, pictures: Path) -> None:
    document = pictures / "notes.txt"
    document.write_bytes(b"checked")
    other = pictures / "other.txt"
    other.write_bytes(b"swapped")
    uploaded: list[bytes] = []

    def post(_token: str, method: str, _fields: dict[str, str], files: list[tuple[str, BinaryIO]]) -> JsonValue:
        if method == "sendMessage":
            # Where the system lets an open file be replaced, the swap must not reach the upload.
            with contextlib.suppress(OSError):
                other.replace(document)
        uploaded.extend(handle.read() for _field, handle in files)
        return {"message_id": 7, "chat": {"id": 42, "type": "private"}, "date": 0}

    _telegram.send("main", TARGET, "see", "text", None, [OutgoingFile(path=str(document))], home=bound, post=post)
    assert uploaded == [b"checked"]


def test_send_needs_text_or_files(bound: Path, capsys: pytest.CaptureFixture[str]) -> None:
    code, result = call(capsys, bound, "-p", "action", "send")
    assert (code, result["error"]["code"]) == (2, "usage")
    assert result["error"]["message"].startswith("Input validation error: channel_write send needs text or files")


def test_react_needs_message_and_emoji(bound: Path, capsys: pytest.CaptureFixture[str]) -> None:
    code, result = call(capsys, bound, "-p", "action", "react", "-p", "message", "9")
    assert (code, result["error"]["code"]) == (2, "usage")
    assert "channel_write react requires emoji" in result["error"]["message"]


def test_react_sets_the_reaction_on_the_target_chat(bound: Path, bot: Bot, capsys: pytest.CaptureFixture[str]) -> None:
    code, result = call(capsys, bound, "-p", "action", "react", "-p", "message", "9", "-p", "emoji", "👍")
    assert (code, result["data"]) == (0, {"ids": []})
    assert bot.methods() == ["setMessageReaction"]
    assert b"chat_id=42" in bot.requests[0].content
    fields = parse_qs(bot.requests[0].content.decode())
    assert fields["message_id"] == ["9"]
    assert json.loads(fields["reaction"][0]) == [{"type": "emoji", "emoji": "👍"}]


def test_send_over_deadline_reports_sent_ids(bound: Path) -> None:
    def slow(_token: str, _method: str, _fields: dict[str, str], _files: list[tuple[str, BinaryIO]]) -> JsonValue:
        time.sleep(0.2)  # wait-ok: the fake provider call must outlast the deadline
        return {"message_id": 7, "chat": {"id": 42, "type": "private"}, "date": 0}

    with pytest.raises(TelegramError) as raised:
        _telegram.send("main", TARGET, "a" * 4000 + "\n" + "b" * 4000, "text", None, [], home=bound, post=slow, deadline=time.monotonic() + 0.1)
    assert str(raised.value) == "Telegram: the call took too long; sent before the failure: 7"


def test_a_provider_failure_names_what_was_sent(bound: Path, bot: Bot, capsys: pytest.CaptureFixture[str]) -> None:
    def fail_second(request: httpx.Request) -> httpx.Response:
        if len(bot.requests) == 2:
            return httpx.Response(400, json={"ok": False, "error_code": 400, "description": "Bad Request: chat not found"})
        return bot.sent(request)

    bot.reply = fail_second
    code, result = call(capsys, bound, "-p", "action", "send", "-p", "text", "a" * 4000 + "\n" + "b" * 4000)
    assert code == 1
    assert result["error"]["message"] == "Telegram: Bad Request: chat not found; sent before the failure: 101"


def refuse(request: httpx.Request) -> httpx.Response:
    raise httpx.ConnectError("refused", request=request)


def busy(request: httpx.Request) -> httpx.Response:
    raise httpx.PoolTimeout("busy", request=request)


def silent(request: httpx.Request) -> httpx.Response:
    raise httpx.ReadTimeout("no answer", request=request)


@pytest.mark.parametrize(
    ("failure", "reason"),
    [
        (refuse, "network error"),
        (busy, "network error"),
        (silent, "network error; the message may have arrived"),
        (lambda _request: httpx.Response(504, text="<html>Gateway Timeout</html>"), "HTTP 504; the message may have arrived"),
        (lambda _request: httpx.Response(502, json={"ok": False, "error_code": 502, "description": "Bad Gateway"}), "Bad Gateway"),
    ],
)
def test_the_message_may_have_arrived_only_when_a_request_could_have_gone_out(
    bound: Path, bot: Bot, capsys: pytest.CaptureFixture[str], failure: Callable[[httpx.Request], httpx.Response], reason: str
) -> None:
    bot.reply = lambda request: bot.sent(request) if len(bot.requests) < 2 else failure(request)
    code, result = call(capsys, bound, "-p", "action", "send", "-p", "text", "a" * 4000 + "\n" + "b" * 4000)
    assert code == 1
    assert result["error"]["message"] == f"Telegram: {reason}; sent before the failure: 101"


def test_rejected_reaction_is_a_plain_error(bound: Path, bot: Bot, capsys: pytest.CaptureFixture[str]) -> None:
    bot.reply = lambda _request: httpx.Response(400, json={"ok": False, "error_code": 400, "description": "Bad Request: REACTION_INVALID"})
    code, result = call(capsys, bound, "-p", "action", "react", "-p", "message", "9", "-p", "emoji", "🦄")
    assert (code, result["error"]["message"]) == (1, "Telegram does not accept the reaction 🦄")
    assert BOT_KEY not in json.dumps(result)


def test_the_telegram_group_is_gone() -> None:
    assert run(["telegram"]) == 2
