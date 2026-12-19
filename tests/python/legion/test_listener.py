import json
import os
import subprocess
import sys
from pathlib import Path
from typing import Any, BinaryIO, Optional

import pytest
from cli_runner import run as cli
from settings_fakes import save_settings

<<<<<<< HEAD:tests/python/legion/test_bridge.py
from legion.core import _settings_io
from legion.core._home import repo_key, run_folder
||||||| 5bcfea52:tests/python/legion/test_bridge.py
from legion.core._home import repo_key, run_folder
=======
from legion.core._home import repo_key, run_folder, settings_path
>>>>>>> upstream/main:tests/python/legion/test_listener.py
from legion.core._launch_record import launch_path, publish_launch
<<<<<<< HEAD:tests/python/legion/test_bridge.py
from legion.core._settings_models import Agent, Provider, Worker
from legion.services.channels import _bridge, _telegram
||||||| 5bcfea52:tests/python/legion/test_bridge.py
from legion.services.channels import _bridge, _telegram
=======
from legion.services.channels import _listener, _telegram
>>>>>>> upstream/main:tests/python/legion/test_listener.py
from legion.services.channels._telegram import TelegramError, parse_updates

BOT_KEY = "123456:secret-token"
LAUNCH_ID = "a" * 32


def write_registration(home: Path, repo: Path, pid: int, tool: str = "codex", guardian: str = "fixture") -> Path:
    path = run_folder(home) / f"{pid}.pid"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("\n".join((str(pid), tool, "account-a", LAUNCH_ID, guardian, repo_key(repo))), encoding="utf-8")
    return path


def own_launch(home: Path, repo: Path, *, pid: int | None = None, tool: str = "codex", guardian: str = "fixture", channel: str = "main") -> Path:
    settings = home / ".legion/configuration/personalisation.json"
    settings.parent.mkdir(parents=True, exist_ok=True)
    settings.write_text(
        json.dumps(
            {
                "schemaVersion": 1,
                "agents": [{"id": "account-a", "tool": tool, "configDir": str(home / "client")}],
                "channels": [{"id": "main", "kind": "telegram", "target": "42", "guardian": "fixture"}],
            }
        ),
        encoding="utf-8",
    )
    registration = write_registration(home, repo, os.getpid() if pid is None else pid, tool, guardian)
    publish_launch(launch_path(home, LAUNCH_ID), tool, "account-a", guardian=guardian, repo=repo, channel=channel, channel_kind="telegram" if channel else "")
    return registration


def listener_words(home: Path, repo: Path) -> list[str]:
    return ["--home", str(home), "channel", "listen", "--channel", "main", "--repo", str(repo), "--launch", LAUNCH_ID]


@pytest.mark.parametrize("case", ["missing", "dead", "wrong-tool", "wrong-repo", "foreign", "console-only"])
def test_listener_refuses_missing_dead_wrong_tool_wrong_repo_foreign_guardian_or_console_only_launch_before_the_token(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str], case: str
) -> None:
    registration = own_launch(
        tmp_path,
        tmp_path / "other" if case == "wrong-repo" else tmp_path,
        pid=4294967295 if case == "dead" else None,
        tool="claude" if case == "wrong-tool" else "codex",
        guardian="other" if case == "foreign" else "fixture",
        channel="" if case == "console-only" else "main",
    )
    if case == "missing":
        registration.unlink()
    monkeypatch.setattr(_telegram, "call_bot", lambda *_args: pytest.fail("unowned listener tried polling"))
    assert cli(listener_words(tmp_path, tmp_path)) == 5
    assert "does not own channel 'main'" in capsys.readouterr().err
    assert not (tmp_path / ".legion/channels").exists()


<<<<<<< HEAD:tests/python/legion/test_bridge.py
@pytest.mark.parametrize("change", ["removed", "tool", "foundry", "ssh", "container"])
def test_telegram_bridge_requires_configured_local_subscription(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str], change: str) -> None:
    own_launch(tmp_path, tmp_path)
    settings = _settings_io.load(tmp_path)
    agent = settings.agents[0]
    if change == "removed":
        settings.agents.clear()
    elif change == "tool":
        agent.tool = "claude"
    elif change == "foundry":
        agent.provider = Provider.model_validate({"kind": "foundry", "endpoint": "https://example.invalid", "default": "a", "deployments": [{"name": "a"}]})
    elif change == "ssh":
        settings.workers = [Worker(id="fixture-worker", identity="b" * 32, os="linux")]
        settings.agents = [Agent.model_validate({"id": agent.id, "tool": agent.tool, "worker": "fixture-worker"})]
    else:
        agent.worker = "container"
    save_settings(tmp_path, settings)
    monkeypatch.setattr(_telegram, "call_bot", lambda *_: pytest.fail("refused launch tried polling"))

    # With no token file, reaching the token reader would report a missing token instead.
    assert cli(bridge_words(tmp_path, tmp_path)) == 5
    assert capsys.readouterr().err == f"telegram: launch {LAUNCH_ID!r} does not own channel 'main' in this repository\n"


@pytest.mark.parametrize(("case", "expected"), [("bot.pid", 3), ("bridge.pid", 3), ("unreadable", 5), (409, 3), (401, 4)])
def test_bridge_conflict_and_unauthorized_have_distinct_exits(
||||||| 5bcfea52:tests/python/legion/test_bridge.py
@pytest.mark.parametrize(("case", "expected"), [("bot.pid", 3), ("bridge.pid", 3), ("unreadable", 5), (409, 3), (401, 4)])
def test_bridge_conflict_and_unauthorized_have_distinct_exits(
=======
@pytest.mark.parametrize(("case", "expected"), [("bot.pid", 3), ("listener.pid", 3), ("unreadable", 5), (409, 3), (401, 4)])
def test_listener_conflict_and_unauthorized_have_distinct_exits(
>>>>>>> upstream/main:tests/python/legion/test_listener.py
    tmp_path: Path, bot_folder: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str], case: int | str, expected: int
) -> None:
    own_launch(tmp_path, tmp_path)
    if case == "unreadable":
        (bot_folder / "bot.pid").mkdir()
    elif isinstance(case, str):
        (bot_folder / case).write_text(str(os.getpid()), encoding="utf-8")

    def post(*_args: object) -> Any:
        assert isinstance(case, int)
        raise TelegramError("Conflict: terminated by other getUpdates request" if case == 409 else "fixture API error", case)

    monkeypatch.setattr(_telegram, "call_bot", post)
    assert cli(listener_words(tmp_path, tmp_path)) == expected
    error = capsys.readouterr().err
    if case == 409:
        assert error == "telegram: another program is polling this bot (Conflict: terminated by other getUpdates request)\n"
    else:
        assert error.startswith("telegram: ")
    if case != "listener.pid":
        assert not (bot_folder / "listener.pid").exists()


@pytest.mark.parametrize("loss", ["dead", "replaced", "transient", "row-removed"])
def test_listener_rechecks_the_launch_after_a_poll(tmp_path: Path, bot_folder: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str], loss: str) -> None:
    child = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(40)"])
    registration = own_launch(tmp_path, tmp_path, pid=child.pid)
    claim = bot_folder / "listener.pid"
    calls = []
    try:

        def post(*_args: object) -> Any:
            calls.append("getUpdates")
            assert calls == ["getUpdates"]
            assert claim.read_text(encoding="utf-8") == str(os.getpid())
            if loss == "row-removed":
                (tmp_path / ".legion/configuration/personalisation.json").write_text('{"schemaVersion":1,"agents":[],"channels":[]}', encoding="utf-8")
            else:
                child.kill()
                child.wait(timeout=5)
            if loss == "replaced":
                registration.unlink()
                write_registration(tmp_path, tmp_path, os.getpid())
                # A newer claim must not be removed by the old listener's cleanup.
                claim.write_text(str(child.pid), encoding="utf-8")
            if loss == "transient":
                raise TelegramError("fixture network error", 0)
            return [update(1)]

        monkeypatch.setattr(_telegram, "call_bot", post)
        assert cli(listener_words(tmp_path, tmp_path)) == 5
        assert "does not own channel 'main'" in capsys.readouterr().err
        assert calls == ["getUpdates"]
        assert not saved_messages(tmp_path)
        if loss == "replaced":
            assert claim.read_text(encoding="utf-8") == str(child.pid)
        else:
            assert not claim.exists()
    finally:
        if child.poll() is None:
            child.kill()
        child.wait(timeout=5)


@pytest.fixture(name="bot_folder")
def fixture_bot_folder(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    monkeypatch.setattr(Path, "home", lambda: tmp_path)
    folder = tmp_path / ".legion" / "channels" / "telegram" / "main"
    folder.mkdir(parents=True)
    (folder / ".env").write_text(f"TELEGRAM_BOT_TOKEN={BOT_KEY}\n", encoding="utf-8")
    (folder / "access.json").write_text(json.dumps({"dmPolicy": "allowlist", "allowFrom": ["42"], "groups": {}}), encoding="utf-8")
    return folder


def update(update_id: int, sender: int = 42, chat_type: str = "private", text: Optional[str] = "hello") -> dict[str, Any]:
    message: dict[str, Any] = {
        "message_id": update_id * 10,
        "chat": {"id": 42, "type": chat_type},
        "date": 0,
        "from": {"id": sender, "first_name": "Ann", "username": "ann"},
    }
    if text is not None:
        message["text"] = text
    return {"update_id": update_id, "message": message}


class Script:
    # Fake Bot API: each getUpdates call returns the next scripted reply; an exception reply is raised.

    def __init__(self, *replies: Any) -> None:
        self.replies = list(replies)
        self.calls: list[dict[str, str]] = []

    def __call__(self, token: str, method: str, fields: dict[str, str], files: list[tuple[str, BinaryIO]]) -> Any:
        assert (token, method) == (BOT_KEY, "getUpdates")
        self.calls.append(fields)
        reply = self.replies.pop(0)
        if isinstance(reply, BaseException):
            raise reply
        return reply


def run(repo: Path, script: Script, sleeps: list[float] | None = None) -> int:
    pauses = sleeps if sleeps is not None else []
    own_launch(repo, repo)
    return _listener.run("main", repo, LAUNCH_ID, post=script, sleep=pauses.append, home=repo)


def saved_messages(home: Path) -> list[dict[str, Any]]:
    return [json.loads(path.read_bytes()) for path in sorted((home / ".legion/messages/fixture/main/new").glob("*.json"))]


def test_delivers_only_allowlisted_private_messages(tmp_path: Path, bot_folder: Path, capsys: pytest.CaptureFixture[str]) -> None:
    (bot_folder / "access.json").write_text('{"allowFrom":["42","7"]}', encoding="utf-8")
    other = update(6, sender=7, text="dropped owner text")
    other["message"]["chat"]["id"] = 7
    sticker = update(4, text=None)
    sticker["message"]["sticker"] = {"file_id": "sticker-id"}
    location = update(5, text=None)
    location["message"]["location"] = {"latitude": 0, "longitude": 0}
    batch = [update(1), update(2, sender=8), update(3, chat_type="group"), sticker, location, other]
    assert run(tmp_path, Script(batch, KeyboardInterrupt())) == 0
    assert [(message["id"], message["text"], message["files"]) for message in saved_messages(tmp_path)] == [("10", "hello", []), ("40", "", []), ("50", "", [])]
    captured = capsys.readouterr()
    assert "dropped owner text" not in captured.out + captured.err


@pytest.mark.usefixtures("bot_folder")
def test_advances_offset_and_polls_with_timeout(tmp_path: Path) -> None:
    script = Script([update(5), update(9, sender=7)], [], KeyboardInterrupt())
    run(tmp_path, script)
    assert script.calls[0] == {"timeout": "30", "allowed_updates": '["message"]'}
    assert script.calls[1]["offset"] == "10"
    assert script.calls[2]["offset"] == "10"


@pytest.mark.usefixtures("bot_folder")
def test_name_falls_back_to_first_name(tmp_path: Path) -> None:
    item = update(1)
    del item["message"]["from"]["username"]
    run(tmp_path, Script([item], KeyboardInterrupt()))
    assert saved_messages(tmp_path)[0]["from"] == "Ann"


@pytest.mark.usefixtures("bot_folder")
def test_network_errors_back_off_and_retry(tmp_path: Path) -> None:
    sleeps: list[float] = []
    script = Script(TelegramError("network error", 0), TelegramError("Bad Gateway", 502), [update(1)], KeyboardInterrupt())
    assert run(tmp_path, script, sleeps=sleeps) == 0
    assert sleeps == [1, 2]
    assert len(saved_messages(tmp_path)) == 1


@pytest.mark.usefixtures("bot_folder")
def test_a_malformed_result_backs_off_without_showing_the_token(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    sleeps: list[float] = []
    script = Script([{"update_id": BOT_KEY, "message": BOT_KEY}], KeyboardInterrupt())
    assert run(tmp_path, script, sleeps=sleeps) == 0
    assert sleeps == [1]
    captured = capsys.readouterr()
    assert BOT_KEY not in captured.out + captured.err
    with pytest.raises(TelegramError) as caught:
        parse_updates([{"update_id": BOT_KEY}])
    assert (str(caught.value), caught.value.__cause__, caught.value.__context__) == ("Telegram sent an unexpected reply to getUpdates", None, None)


def test_stale_pid_files_do_not_block_and_pid_file_is_removed(bot_folder: Path, tmp_path: Path) -> None:
    (bot_folder / "listener.pid").write_text("4294967295", encoding="utf-8")
    (bot_folder / "bot.pid").write_text("not a number", encoding="utf-8")
    seen: list[str] = []

    class Peek(Script):
        def __call__(self, token: str, method: str, fields: dict[str, str], files: list[tuple[str, BinaryIO]]) -> Any:
            seen.append((bot_folder / "listener.pid").read_text(encoding="utf-8"))
            return super().__call__(token, method, fields, files)

    assert run(tmp_path, Peek(KeyboardInterrupt())) == 0
    assert seen[0] == str(os.getpid())
    assert not (bot_folder / "listener.pid").exists()


def test_missing_bot_folder_is_plain_error(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]) -> None:
    monkeypatch.setattr(Path, "home", lambda: tmp_path)
    assert run(tmp_path, Script()) == 5
    assert "no bot token" in capsys.readouterr().err


@pytest.mark.usefixtures("bot_folder")
def test_update_without_sender_or_with_unknown_fields_is_skipped(tmp_path: Path) -> None:
    channel_post = {"update_id": 1, "channel_post": {"message_id": 1, "chat": {"id": -1, "type": "channel"}}}
    no_sender = update(2)
    del no_sender["message"]["from"]
    assert run(tmp_path, Script([channel_post, no_sender, update(3)], KeyboardInterrupt())) == 0
    assert [message["id"] for message in saved_messages(tmp_path)] == ["30"]


def test_access_file_accepts_integer_ids(bot_folder: Path, tmp_path: Path) -> None:
    (bot_folder / "access.json").write_text(json.dumps({"dmPolicy": "allowlist", "allowFrom": [42]}), encoding="utf-8")
    assert run(tmp_path, Script([update(1)], KeyboardInterrupt())) == 0
    assert [message["id"] for message in saved_messages(tmp_path)] == ["10"]


@pytest.mark.parametrize("access", ['{"dmPolicy":"disabled","allowFrom":["42"]}', '{"allowFrom":[42,false]}', "{"])
def test_disabled_or_malformed_access_delivers_nothing(bot_folder: Path, tmp_path: Path, access: str) -> None:
    (bot_folder / "access.json").write_text(access, encoding="utf-8")
    assert run(tmp_path, Script([update(1)], KeyboardInterrupt())) == 0
    assert not saved_messages(tmp_path)


def test_unreadable_access_retries_without_advancing(bot_folder: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    read_text = Path.read_text
    sleeps: list[float] = []

    def read(path: Path, *args: Any, **kwargs: Any) -> str:
        if path == bot_folder / "access.json" and len(sleeps) < 2:
            raise PermissionError("fixture file is held open")
        return read_text(path, *args, **kwargs)

    monkeypatch.setattr(Path, "read_text", read)
    batch = [update(1)]
    script = Script(batch, batch, batch, KeyboardInterrupt())
    assert run(tmp_path, script, sleeps) == 0
    assert sleeps == [1, 2]
    assert [call.get("offset") for call in script.calls] == [None, None, None, "2"]
    assert [message["id"] for message in saved_messages(tmp_path)] == ["10"]


@pytest.mark.usefixtures("bot_folder")
@pytest.mark.parametrize("fault", ["invalid", "unreadable"])
def test_settings_fault_retries_without_saving_or_advancing(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, fault: str) -> None:
    own_launch(tmp_path, tmp_path)
    settings = settings_path(tmp_path)
    read_bytes = Path.read_bytes
    script = Script([update(1)], [update(2)], [update(2)], KeyboardInterrupt())
    sleeps: list[float] = []

    def read(path: Path) -> bytes:
        if path == settings and len(script.calls) == 2 and len(sleeps) < 2:
            if fault == "unreadable":
                raise PermissionError("fixture file is held open")
            return b"{"
        return read_bytes(path)

    def sleep(seconds: float) -> None:
        assert [message["id"] for message in saved_messages(tmp_path)] == ["10"]
        sleeps.append(seconds)

    monkeypatch.setattr(Path, "read_bytes", read)
    assert _listener.run("main", tmp_path, LAUNCH_ID, post=script, sleep=sleep, home=tmp_path) == 0
    assert sleeps == [1, 2]
    assert [call.get("offset") for call in script.calls] == [None, "2", "2", "3"]
    assert [message["id"] for message in saved_messages(tmp_path)] == ["10", "20"]


@pytest.mark.usefixtures("bot_folder")
def test_invalid_settings_at_start_refuses_without_echoing_file_contents(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    own_launch(tmp_path, tmp_path)
    settings_path(tmp_path).write_text(f'{{"{BOT_KEY}": 1, "{BOT_KEY}": 2}}', encoding="utf-8")
    script = Script()
    assert _listener.run("main", tmp_path, LAUNCH_ID, post=script, home=tmp_path) == 5
    assert not script.calls
    assert capsys.readouterr().err == "telegram: cannot read valid Legion settings\n"


def test_pid_file_is_claimed_exclusively(tmp_path: Path, bot_folder: Path) -> None:
    own_launch(tmp_path, tmp_path)
    path = bot_folder / "listener.pid"

    def post(*_args: object) -> Any:
        competing = Script()
        assert _listener.run("main", tmp_path, LAUNCH_ID, post=competing, home=tmp_path) == 3
        assert not competing.calls
        assert path.read_text(encoding="utf-8") == str(os.getpid())
        raise KeyboardInterrupt

    assert _listener.run("main", tmp_path, LAUNCH_ID, post=post, home=tmp_path) == 0
    assert not path.exists()


def test_receiver_claim_is_neutral_and_checks_all_receiver_paths(tmp_path: Path) -> None:
    bridge = tmp_path / "bridge.pid"
    bot = tmp_path / "bot.pid"
    bot.write_text(str(os.getpid()), encoding="ascii")
    assert not _bridge.claim_pid_file(bridge, [bridge, bot], tmp_path)
    assert not bridge.exists()
    bot.write_bytes(b"\xff")
    with pytest.raises(_bridge.ClaimError, match="cannot read") as caught:
        _bridge.claim_pid_file(bridge, [bridge, bot], tmp_path)
    assert "telegram" not in str(caught.value).lower()
    bot.unlink()
    assert _bridge.claim_pid_file(bridge, [bridge, bot], tmp_path)
    assert not _bridge.claim_pid_file(bot, [bridge, bot], tmp_path)
    _bridge.release_pid_file(bridge, os.getpid(), tmp_path)
    assert not bridge.exists()
