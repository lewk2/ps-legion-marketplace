import json
import logging
import shutil
from collections.abc import Callable
from pathlib import Path
from typing import Any, Optional
from urllib.parse import parse_qs

import httpx
import pytest
from pydantic import JsonValue

from app_fakes import make_link
from cli_runner import run
from legion.core import _validate
from legion.core._http import https_client
from legion.services.channels import _telegram
from legion.services.channels._telegram import Access, TelegramError
import contextlib

BOT_KEY = "123456:secret-token"


@pytest.fixture
def bot_folder(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    monkeypatch.setattr(Path, "home", lambda: tmp_path)
    folder = tmp_path / ".legion" / "channels" / "telegram" / "main"
    folder.mkdir(parents=True)
    (folder / ".env").write_text(f"OTHER=1\nTELEGRAM_BOT_TOKEN={BOT_KEY}\n", encoding="utf-8")
    return folder


class FakePost:
    def __init__(self, error: Optional[TelegramError] = None) -> None:
        self.calls: list[tuple[str, str, dict[str, str], list[tuple[str, Path]]]] = []
        self.error = error

    def __call__(self, token: str, method: str, fields: dict[str, str], files: list[tuple[str, Path]]) -> Any:
        self.calls.append((token, method, fields, files))
        if self.error:
            raise self.error
        return {"message_id": 100 + len(self.calls), "chat": {"id": 42, "type": "private"}, "date": 0}


@pytest.mark.usefixtures("bot_folder")
def test_send_text_with_format_and_reply(capsys: pytest.CaptureFixture[str]) -> None:
    post = FakePost()
    assert _telegram.send("main", "42", "hi", "markdownv2", 7, [], post=post) == 0
    token, method, fields, files = post.calls[0]
    assert (token, method, files) == (BOT_KEY, "sendMessage", [])
    assert json.loads(fields.pop("reply_parameters")) == {"message_id": 7}
    assert fields == {"chat_id": "42", "text": "hi", "parse_mode": "MarkdownV2"}
    assert capsys.readouterr().out == "101\n"


@pytest.mark.usefixtures("bot_folder")
def test_send_plain_text_has_no_parse_mode() -> None:
    post = FakePost()
    _telegram.send("main", "42", "hi", "text", None, [], post=post)
    assert post.calls[0][2] == {"chat_id": "42", "text": "hi"}


@pytest.mark.usefixtures("bot_folder")
def test_send_splits_long_text(capsys: pytest.CaptureFixture[str]) -> None:
    post = FakePost()
    text = "a" * 4000 + "\n" + "b" * 4000
    _telegram.send("main", "42", text, "text", 7, [], post=post)
    assert [call[2]["text"] for call in post.calls] == ["a" * 4000, "b" * 4000]
    assert "reply_parameters" in post.calls[0][2]
    assert "reply_parameters" not in post.calls[1][2]
    assert capsys.readouterr().out == "101\n102\n"
    post = FakePost()
    _telegram.send("main", "42", "c" * 5000, "text", None, [], post=post)
    assert [len(call[2]["text"]) for call in post.calls] == [4096, 904]


@pytest.mark.usefixtures("bot_folder")
def test_send_files_photo_or_document(tmp_path: Path) -> None:
    image = tmp_path / "pic.PNG"
    image.write_bytes(b"png")
    document = tmp_path / "notes.txt"
    document.write_text("x", encoding="utf-8")
    post = FakePost()
    _telegram.send("main", "42", "see", "text", None, [image, document], post=post)
    assert [call[1] for call in post.calls] == ["sendMessage", "sendPhoto", "sendDocument"]
    assert post.calls[1][3] == [("photo", image)]
    assert post.calls[2][3] == [("document", document)]
    assert post.calls[1][2] == {"chat_id": "42"}


@pytest.mark.usefixtures("bot_folder")
def test_react(capsys: pytest.CaptureFixture[str]) -> None:
    post = FakePost()
    assert _telegram.react("main", "42", "9", "\N{THUMBS UP SIGN}", post=post) == 0
    _, method, fields, _ = post.calls[0]
    assert method == "setMessageReaction"
    assert fields["message_id"] == "9"
    assert json.loads(fields["reaction"]) == [{"type": "emoji", "emoji": "\N{THUMBS UP SIGN}"}]
    assert capsys.readouterr().out == ""


@pytest.mark.usefixtures("bot_folder")
def test_api_error_prints_description_only(capsys: pytest.CaptureFixture[str]) -> None:
    post = FakePost(TelegramError("Bad Request: chat not found", 400))
    assert _telegram.send("main", "42", "hi", "text", None, [], post=post) == 1
    captured = capsys.readouterr()
    assert captured.out == ""
    assert captured.err == "telegram: Bad Request: chat not found\n"
    assert BOT_KEY not in captured.err


def test_missing_token_is_plain_error(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]) -> None:
    monkeypatch.setattr(Path, "home", lambda: tmp_path)
    assert _telegram.send("main", "42", "hi", "text", None, [], post=FakePost()) == 1
    [line] = capsys.readouterr().err.splitlines()
    assert f"no bot token for channel 'main' in {tmp_path / '.legion/channels/telegram/main/.env'}" in line
    assert "restore this bot's token privately. For a new binding, run legion --pair <id>" in line


def test_send_uses_the_descriptors_token_filename(bot_folder: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    plugin = tmp_path / "plugin"
    shutil.copytree(_validate.PLUGIN_ROOT / "skills", plugin / "skills")
    shutil.copyfile(_validate.PLUGIN_ROOT / "tools.json", plugin / "tools.json")
    descriptor = plugin / "skills/legion-telegram/channel.json"
    data = json.loads(descriptor.read_text(encoding="utf-8"))
    data["state"]["codex"]["tokenFile"] = "custom.env"
    descriptor.write_text(json.dumps(data), encoding="utf-8")
    monkeypatch.setattr(_validate, "PLUGIN_ROOT", plugin)
    (bot_folder / ".env").rename(bot_folder / "custom.env")

    post = FakePost()
    assert _telegram.send("main", "42", "hi", "text", None, [], post=post) == 0
    assert post.calls[0][0] == BOT_KEY


@pytest.mark.usefixtures("bot_folder")
def test_bad_channel_id_is_refused(capsys: pytest.CaptureFixture[str]) -> None:
    assert _telegram.react("../x", "42", "9", "x", post=FakePost()) == 1
    assert "channel id" in capsys.readouterr().err


def use_transport(monkeypatch: pytest.MonkeyPatch, handler: Callable[[httpx.Request], httpx.Response]) -> None:
    monkeypatch.setattr(_telegram, "https_client", lambda timeout: https_client(timeout, httpx.MockTransport(handler)))


@pytest.fixture
def menu_folder(tmp_path: Path) -> Path:
    folder = tmp_path / ".legion/channels/telegram/main"
    folder.mkdir(parents=True)
    (folder / ".env").write_text(f'TELEGRAM_BOT_TOKEN="{BOT_KEY}"\n', encoding="utf-8")
    (folder / "access.json").write_text(json.dumps({"allowFrom": ["42", -100]}), encoding="utf-8")
    return folder


@pytest.mark.usefixtures("menu_folder")
def test_menu_requires_a_channel_uses_its_folder_and_repeats_skip(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]) -> None:
    calls: list[tuple[str, dict[str, str | int]]] = []
    menus: dict[int | str, list[dict[str, str]]] = {}
    commands = [
        {"command": "where", "description": "Where we are"},
        {"command": "goals", "description": "Goals and tasks"},
        {"command": "backlog", "description": "Backlog"},
        {"command": "limits", "description": "Limits left"},
        {"command": "continue", "description": "Continue"},
    ]

    def bot(request: httpx.Request) -> httpx.Response:
        prefix, method = request.url.path.rsplit("/", 1)
        assert request.method == "POST"
        assert prefix == f"/bot{BOT_KEY}"
        fields = parse_qs(request.content.decode())
        scope = json.loads(fields["scope"][0])
        key = scope.get("chat_id", scope["type"])
        calls.append((method, scope))
        if method == "getMyCommands":
            return httpx.Response(200, json={"ok": True, "result": menus.get(key, [])})
        assert method == "setMyCommands"
        menus[key] = json.loads(fields["commands"][0])
        return httpx.Response(200, json={"ok": True, "result": True})

    use_transport(monkeypatch, bot)
    monkeypatch.setenv("TELEGRAM_STATE_DIR", str(tmp_path / "another-bot"))
    base = ["--home", str(tmp_path), "telegram", "menu"]
    assert run(base) == 2
    assert "--channel" in capsys.readouterr().err
    args = [*base, "--channel", "main"]
    scopes = [{"type": "default"}, {"type": "chat", "chat_id": 42}, {"type": "chat", "chat_id": -100}]

    assert run(args) == 0
    assert calls == [(method, scope) for scope in scopes for method in ("getMyCommands", "setMyCommands")]
    assert menus == {"default": commands, 42: commands, -100: commands}
    captured = capsys.readouterr()
    assert captured.out.splitlines()[-1] == "set: telegram menu"
    assert captured.err == ""
    assert BOT_KEY not in captured.out

    calls.clear()
    assert run(args) == 0
    assert calls == [("getMyCommands", scope) for scope in scopes]
    captured = capsys.readouterr()
    assert captured.out.splitlines()[-1] == "skip: telegram menu (already done)"
    assert captured.err == ""
    assert BOT_KEY not in captured.out

    calls.clear()
    menus[42] = []
    assert run(args) == 0
    assert [scope for method, scope in calls if method == "setMyCommands"] == [scopes[1]]
    assert capsys.readouterr().out.splitlines()[-1] == "set: telegram menu"


@pytest.mark.parametrize("env_contents", [None, 'OTHER=value\nTELEGRAM_BOT_TOKEN=""\n'])
def test_cli_menu_missing_token_is_one_plain_error(menu_folder: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str], env_contents: str | None) -> None:
    def unexpected(_request: httpx.Request) -> httpx.Response:
        pytest.fail("the command contacted Telegram without a token")

    use_transport(monkeypatch, unexpected)
    token = menu_folder / ".env"
    if env_contents is None:
        token.unlink()
    else:
        token.write_text(env_contents, encoding="utf-8")

    assert run(["--home", str(tmp_path), "telegram", "menu", "--channel", "main"]) == 1
    captured = capsys.readouterr()
    assert captured.out == ""
    assert "no bot token" in captured.err


@pytest.mark.parametrize("failure", ["transport", "response"])
@pytest.mark.usefixtures("menu_folder")
def test_cli_menu_http_failure_hides_the_token(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str], caplog: pytest.LogCaptureFixture, failure: str) -> None:
    def bot(request: httpx.Request) -> httpx.Response:
        logging.getLogger("httpcore.connection").debug("request failed: %s", request.url)
        if failure == "transport":
            raise httpx.ConnectError(f"could not reach {request.url}", request=request)
        return httpx.Response(401, json={"ok": False, "description": f"invalid token in {request.url}"})

    use_transport(monkeypatch, bot)
    with caplog.at_level(logging.DEBUG):
        assert run(["--home", str(tmp_path), "telegram", "menu", "--channel", "main"]) == 1
    captured = capsys.readouterr()
    expected = "network error" if failure == "transport" else "HTTP 401"
    assert captured.err == f"telegram: getMyCommands failed ({expected})\n"
    assert BOT_KEY not in captured.out + captured.err + caplog.text


@pytest.mark.parametrize("item", ["folder", "access"])
def test_menu_access_scopes_and_linked_folder_refusal(menu_folder: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str], item: str) -> None:
    outside = tmp_path / "outside"
    linked = menu_folder if item == "folder" else menu_folder / "access.json"
    linked.rename(outside)
    try:
        if item == "folder":
            make_link(linked, outside)
        else:
            linked.symlink_to(outside)
    except OSError as error:
        pytest.skip(f"symlinks unavailable: {error}")
    use_transport(monkeypatch, lambda _request: pytest.fail("linked menu state must not be used"))
    assert run(["--home", str(tmp_path), "telegram", "menu", "--channel", "main"]) == 1
    assert "link" in capsys.readouterr().err


def test_menu_with_an_explicit_home_uses_that_home(menu_folder: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    other_home = tmp_path / "other"
    other = other_home / ".legion/channels/telegram/main"
    other.mkdir(parents=True)
    (other / ".env").write_text("TELEGRAM_BOT_TOKEN=123:other", encoding="utf-8")
    (other / "access.json").write_text('{"allowFrom":["77"]}', encoding="utf-8")
    monkeypatch.setenv("LEGION_HOME", str(other_home))
    monkeypatch.setenv("TELEGRAM_STATE_DIR", str(other))
    scopes = []

    def bot(request: httpx.Request) -> httpx.Response:
        assert request.url.path.startswith(f"/bot{BOT_KEY}/")
        if request.url.path.endswith("/getMyCommands"):
            scopes.append(json.loads(parse_qs(request.content.decode())["scope"][0]))
            return httpx.Response(200, json={"ok": True, "result": []})
        return httpx.Response(200, json={"ok": True, "result": True})

    use_transport(monkeypatch, bot)
    assert run(["--home", str(tmp_path), "telegram", "menu", "--channel", menu_folder.name]) == 0
    assert scopes == [{"type": "default"}, {"type": "chat", "chat_id": 42}, {"type": "chat", "chat_id": -100}]


@pytest.mark.parametrize("action", ["send", "react"])
def test_send_and_react_refuse_a_linked_token_file(bot_folder: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str], action: str) -> None:
    outside = tmp_path / "outside.env"
    token = bot_folder / ".env"
    token.rename(outside)
    try:
        token.symlink_to(outside)
    except OSError as error:
        pytest.skip(f"symlinks unavailable: {error}")
    use_transport(monkeypatch, lambda _request: pytest.fail("linked token must not be used"))
    words = ["--text", "hello"] if action == "send" else ["--message", "2", "--emoji", "👍"]
    assert run(["--home", str(tmp_path), "telegram", action, "--channel", bot_folder.name, "--chat", "42", *words]) == 1
    assert "link" in capsys.readouterr().err


def test_real_post_hides_token_in_errors(monkeypatch: pytest.MonkeyPatch) -> None:
    use_transport(monkeypatch, lambda _request: httpx.Response(409, json={"ok": False, "error_code": 409, "description": "Conflict"}))
    with pytest.raises(TelegramError) as caught:
        _telegram.call_bot(BOT_KEY, "getUpdates", {}, [])
    assert (caught.value.code, str(caught.value)) == (409, "Conflict")

    def offline(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("no route", request=request)

    use_transport(monkeypatch, offline)
    with pytest.raises(TelegramError) as caught:
        _telegram.call_bot(BOT_KEY, "getUpdates", {}, [])
    assert caught.value.code == 0
    assert BOT_KEY not in str(caught.value)
    assert caught.value.__cause__ is None
    assert caught.value.__context__ is None


def test_a_failure_without_a_description_names_the_http_status(monkeypatch: pytest.MonkeyPatch) -> None:
    use_transport(monkeypatch, lambda _request: httpx.Response(502, text="<html>bad gateway</html>"))
    with pytest.raises(TelegramError) as caught:
        _telegram.call_bot(BOT_KEY, "getUpdates", {}, [])
    assert (caught.value.code, str(caught.value)) == (502, "HTTP 502")


def test_real_post_sends_multipart(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    seen: dict[str, Any] = {}

    def accept(request: httpx.Request) -> httpx.Response:
        seen["url"] = str(request.url)
        seen["type"] = request.headers["content-type"]
        seen["body"] = request.read()
        return httpx.Response(200, json={"ok": True, "result": {"message_id": 5, "chat": {"id": 42, "type": "private"}}})

    use_transport(monkeypatch, accept)
    attachment = tmp_path / "a b.txt"
    attachment.write_bytes(b"payload")
    result = _telegram.call_bot(BOT_KEY, "sendDocument", {"chat_id": "42"}, [("document", attachment)])
    assert result == {"message_id": 5, "chat": {"id": 42, "type": "private"}}
    assert seen["url"] == f"https://api.telegram.org/bot{BOT_KEY}/sendDocument"
    assert seen["type"].startswith("multipart/form-data; boundary=")
    assert b'name="chat_id"\r\n\r\n42' in seen["body"]
    assert b'name="document"; filename="a b.txt"' in seen["body"]
    assert b"payload" in seen["body"]


def test_plain_post_is_form_encoded(monkeypatch: pytest.MonkeyPatch) -> None:
    seen: dict[str, Any] = {}

    def accept(request: httpx.Request) -> httpx.Response:
        seen["type"] = request.headers["content-type"]
        seen["body"] = request.read()
        return httpx.Response(200, json={"ok": True, "result": True})

    use_transport(monkeypatch, accept)
    assert _telegram.call_bot(BOT_KEY, "getMe", {"chat_id": "42"}, []) is True
    assert seen == {"type": "application/x-www-form-urlencoded", "body": b"chat_id=42"}


@pytest.mark.usefixtures("bot_folder")
def test_cli_send_and_react(monkeypatch: pytest.MonkeyPatch) -> None:
    post = FakePost()
    monkeypatch.setattr(_telegram, "call_bot", post)
    assert run(["telegram", "send", "--channel", "main", "--chat", "42", "--text", "hi", "--file", "x.txt", "--reply-to", "3"]) == 0
    assert [call[1] for call in post.calls] == ["sendMessage", "sendDocument"]
    assert run(["telegram", "react", "--channel", "main", "--chat", "42", "--message", "3", "--emoji", "x"]) == 0


def test_http_layer_errors_never_show_the_token(monkeypatch: pytest.MonkeyPatch) -> None:
    def invalid(request: httpx.Request) -> httpx.Response:
        raise httpx.InvalidURL(f"URL can't contain control characters. {request.url!r}")

    use_transport(monkeypatch, invalid)
    with pytest.raises(TelegramError) as caught:
        _telegram.call_bot(BOT_KEY, "getUpdates", {}, [])
    assert BOT_KEY not in str(caught.value)
    assert caught.value.__cause__ is None
    assert caught.value.__context__ is None


def test_a_description_that_echoes_the_token_reports_the_status_only(monkeypatch: pytest.MonkeyPatch) -> None:
    echo = f"Not Found: /bot{BOT_KEY}/getUpdates"
    use_transport(monkeypatch, lambda _request: httpx.Response(404, json={"ok": False, "error_code": 404, "description": echo}))
    with pytest.raises(TelegramError) as caught:
        _telegram.call_bot(BOT_KEY, "getUpdates", {}, [])
    assert (caught.value.code, str(caught.value)) == (404, "HTTP 404")
    use_transport(monkeypatch, lambda _request: httpx.Response(200, json={"ok": False, "error_code": 400, "description": echo}))
    with pytest.raises(TelegramError) as caught:
        _telegram.call_bot(BOT_KEY, "getUpdates", {}, [])
    assert (caught.value.code, str(caught.value)) == (400, "request failed")


class Collector(logging.Handler):
    def __init__(self) -> None:
        super().__init__(logging.DEBUG)
        self.records: list[logging.LogRecord] = []

    def emit(self, record: logging.LogRecord) -> None:
        self.records.append(record)


def respond(request: httpx.Request, status: int, body: dict[str, Any], headers: Optional[dict[str, str]] = None) -> httpx.Response:
    # What httpcore would log at DEBUG for this exchange, since the mock transport skips httpcore.
    logging.getLogger("httpcore.http11").debug("receive_response_headers.complete %s", request.url)
    return httpx.Response(status, json=body, headers=headers)


@pytest.mark.parametrize("case", ["success", "http error", "network error", "location echo"])
def test_http_loggers_are_silent_during_a_telegram_call_and_restored_after(monkeypatch: pytest.MonkeyPatch, case: str) -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        if case == "network error":
            logging.getLogger("httpcore.connection").debug("connect_tcp.failed %s", request.url)
            raise httpx.ConnectError("no route", request=request)
        if case == "http error":
            return respond(request, 409, {"ok": False, "error_code": 409, "description": "Conflict"})
        headers = {"Location": str(request.url)} if case == "location echo" else None
        return respond(request, 200, {"ok": True, "result": True}, headers)

    use_transport(monkeypatch, handler)
    collector = Collector()
    root = logging.getLogger()
    monkeypatch.setattr(root, "level", logging.DEBUG)
    root.addHandler(collector)
    httpx_logger = logging.getLogger("httpx")
    monkeypatch.setattr(httpx_logger, "level", logging.DEBUG)
    child = logging.getLogger("httpcore.http11")
    before = [(logger.level, logger.propagate) for logger in (httpx_logger, logging.getLogger("httpcore"), child)]
    try:
        with contextlib.suppress(TelegramError):
            _telegram.call_bot(BOT_KEY, "getUpdates", {}, [])
        assert [record for record in collector.records if record.name.startswith(("httpx", "httpcore"))] == []
        assert before == [(logger.level, logger.propagate) for logger in (httpx_logger, logging.getLogger("httpcore"), child)]
        logging.getLogger("httpx").info("after the call")
        assert [record.getMessage() for record in collector.records] == ["after the call"]
    finally:
        root.removeHandler(collector)


def test_a_malformed_result_in_a_successful_reply_hides_the_token() -> None:
    with pytest.raises(TelegramError) as caught:
        _telegram._sent({"message_id": BOT_KEY, "chat": BOT_KEY}, "sendMessage")
    assert BOT_KEY not in str(caught.value)
    assert (caught.value.__cause__, caught.value.__context__) == (None, None)


@pytest.mark.parametrize("token", ["no-colon", "123456:has space", "abc:def", "123456:"])
def test_malformed_token_is_refused_before_use(bot_folder: Path, capsys: pytest.CaptureFixture[str], token: str) -> None:
    (bot_folder / ".env").write_text(f"TELEGRAM_BOT_TOKEN={token}\n", encoding="utf-8")
    post = FakePost()
    assert _telegram.send("main", "42", "hi", "text", None, [], post=post) == 1
    error = capsys.readouterr().err
    assert "wrong format" in error
    assert token not in error
    assert post.calls == []


def test_access_file_round_trips_with_the_plugin_fields_it_does_not_use() -> None:
    text = json.dumps({"dmPolicy": "allowlist", "allowFrom": ["42"], "groups": {"-100": {"requireMention": True, "allowFrom": []}}, "pending": {}, "ackReaction": "👀"})
    access = Access.model_validate_json(text)
    assert (access.dm_policy, access.allow_from) == ("allowlist", ["42"])
    assert json.loads(access.model_dump_json(by_alias=True)) == json.loads(text)


def test_access_defaults_match_the_plugin() -> None:
    access = Access.model_validate_json("{}")
    assert (access.dm_policy, access.allow_from) == ("pairing", [])


@pytest.mark.usefixtures("bot_folder")
def test_send_refuses_a_reply_that_is_not_a_message(capsys: pytest.CaptureFixture[str]) -> None:
    def post(_token: str, _method: str, _fields: dict[str, str], _files: list[tuple[str, Path]]) -> JsonValue:
        return True

    assert _telegram.send("main", "42", "hi", "text", None, [], post=post) == 1
    assert capsys.readouterr().err == "telegram: Telegram sent an unexpected reply to sendMessage\n"
