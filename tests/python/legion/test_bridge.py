import json
import os
import subprocess
import sys
from pathlib import Path
from typing import Any, BinaryIO, Optional

import pytest
from cli_runner import run as cli
from settings_fakes import save_settings

from legion.core import _settings_io
from legion.core._home import repo_key, run_folder
from legion.core._launch_record import launch_path, publish_launch
from legion.core._settings_models import Agent, Provider, Worker
from legion.services.channels import _bridge, _telegram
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
    publish_launch(launch_path(home, LAUNCH_ID), tool, "account-a", guardian=guardian, repo=repo, channel=channel)
    return registration


def bridge_words(home: Path, repo: Path) -> list[str]:
    return ["--home", str(home), "telegram", "bridge", "--channel", "main", "--repo", str(repo), "--launch", LAUNCH_ID]


@pytest.mark.parametrize("case", ["missing", "dead", "wrong-tool", "wrong-repo", "foreign", "console-only"])
def test_bridge_refuses_missing_dead_wrong_tool_wrong_repo_foreign_guardian_or_console_only_launch_before_the_token(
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
    monkeypatch.setattr(_telegram, "call_bot", lambda *_args: pytest.fail("unowned bridge tried polling"))
    assert cli(bridge_words(tmp_path, tmp_path)) == 5
    assert "does not own channel 'main'" in capsys.readouterr().err
    assert not (tmp_path / ".legion/channels").exists()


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
    tmp_path: Path, bot_folder: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str], case: int | str, expected: int
) -> None:
    own_launch(tmp_path, tmp_path)
    if case == "unreadable":
        (bot_folder / "bot.pid").mkdir()
    elif isinstance(case, str):
        (bot_folder / case).write_text(str(os.getpid()), encoding="utf-8")

    def post(*_args: object) -> Any:
        assert isinstance(case, int)
        raise TelegramError("fixture API error", case)

    monkeypatch.setattr(_telegram, "call_bot", post)
    assert cli(bridge_words(tmp_path, tmp_path)) == expected
    assert capsys.readouterr().err.startswith("telegram: ")
    if case != "bridge.pid":
        assert not (bot_folder / "bridge.pid").exists()


@pytest.mark.parametrize("loss", ["dead", "replaced", "transient"])
def test_bridge_rechecks_the_launch_after_a_poll(tmp_path: Path, bot_folder: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str], loss: str) -> None:
    child = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(40)"])
    registration = own_launch(tmp_path, tmp_path, pid=child.pid)
    claim = bot_folder / "bridge.pid"
    calls = []
    try:

        def post(*_args: object) -> Any:
            calls.append("getUpdates")
            assert calls == ["getUpdates"]
            assert claim.read_text(encoding="utf-8") == str(os.getpid())
            child.kill()
            child.wait(timeout=5)
            if loss == "replaced":
                registration.unlink()
                write_registration(tmp_path, tmp_path, os.getpid())
                # A newer claim must not be removed by the old bridge's cleanup.
                claim.write_text(str(child.pid), encoding="utf-8")
            if loss == "transient":
                raise TelegramError("fixture network error", 0)
            return [update(1)]

        monkeypatch.setattr(_telegram, "call_bot", post)
        assert cli(bridge_words(tmp_path, tmp_path)) == 5
        assert "does not own channel 'main'" in capsys.readouterr().err
        assert calls == ["getUpdates"]
        assert not list((tmp_path / ".legion/inbox").rglob("*.json"))
        if loss == "replaced":
            assert claim.read_text(encoding="utf-8") == str(child.pid)
        else:
            assert not claim.exists()
    finally:
        if child.poll() is None:
            child.kill()
        child.wait(timeout=5)


@pytest.fixture
def bot_folder(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    monkeypatch.setattr(Path, "home", lambda: tmp_path)
    folder = tmp_path / ".legion" / "channels" / "telegram" / "main"
    folder.mkdir(parents=True)
    (folder / ".env").write_text(f"TELEGRAM_BOT_TOKEN={BOT_KEY}\n", encoding="utf-8")
    (folder / "access.json").write_text(json.dumps({"dmPolicy": "allowlist", "allowFrom": ["42"], "groups": {}}), encoding="utf-8")
    return folder


def update(update_id: int, sender: int = 42, chat_type: str = "private", text: Optional[str] = "hello") -> dict[str, Any]:
    message: dict[str, Any] = {
        "message_id": update_id * 10,
        "chat": {"id": sender, "type": chat_type},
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


def run(repo: Path, script: Script, delivered: list[tuple[str, str]], sleeps: Optional[list[float]] = None) -> int:
    def deliver(guardian: str, sender: str, text: str) -> None:
        assert guardian == "fixture"
        delivered.append((sender, text))

    pauses = sleeps if sleeps is not None else []
    own_launch(repo, repo)
    return _bridge.run("main", repo, LAUNCH_ID, post=script, deliver=deliver, sleep=pauses.append, home=repo)


@pytest.mark.usefixtures("bot_folder")
@pytest.mark.parametrize("custom_delivery", [False, True])
def test_bridge_delivers_to_its_guardian(tmp_path: Path, custom_delivery: bool) -> None:
    script = Script([update(1)], KeyboardInterrupt())
    sent = "telegram chat_id=42 message_id=10 user=ann\nhello"
    if custom_delivery:
        delivered: list[tuple[str, str]] = []
        assert run(tmp_path, script, delivered) == 0
        assert delivered == [("telegram", sent)]
    else:
        own_launch(tmp_path, tmp_path)
        assert _bridge.run("main", tmp_path, LAUNCH_ID, post=script, home=tmp_path) == 0
        (saved,) = (tmp_path / ".legion/inbox/fixture/new").glob("*.json")
        assert json.loads(saved.read_bytes())["text"] == sent


@pytest.mark.usefixtures("bot_folder")
def test_guardian_named_telegram_is_not_the_bridge(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]) -> None:
    own_launch(tmp_path, tmp_path)
    profile = tmp_path / ".legion/guardians/fixture/profile.md"
    profile.parent.mkdir(parents=True)
    profile.touch()
    (tmp_path / ".legion/guardian").write_text("fixture\n", encoding="utf-8")
    sender = "b" * 32
    publish_launch(launch_path(tmp_path, sender), "codex", "account-a", guardian="telegram", repo=tmp_path, channel="")
    monkeypatch.setenv("LEGION_HOME", str(tmp_path))
    monkeypatch.setenv("LEGION_LAUNCH_ID", sender)
    registration = run_folder(tmp_path) / f"{os.getpid()}.pid"
    original = registration.read_text(encoding="utf-8")
    registration.write_text(original.replace(LAUNCH_ID, sender).replace("fixture", "telegram"), encoding="utf-8")
    assert cli(["mcp", "inbox_write", "-p", "action", "send", "-p", "repo", str(tmp_path), "-p", "text", "from a Guardian"]) == 0
    registration.write_text(original, encoding="utf-8")
    assert _bridge.run("main", tmp_path, LAUNCH_ID, post=Script([update(1)], KeyboardInterrupt()), home=tmp_path) == 0
    capsys.readouterr()
    monkeypatch.setenv("LEGION_LAUNCH_ID", LAUNCH_ID)
    assert cli(["mcp", "inbox"]) == 0
    messages = json.loads(capsys.readouterr().out)["data"]["messages"]
    assert [message["from"] for message in messages] == ["Guardian telegram", "telegram"]


@pytest.mark.usefixtures("bot_folder")
def test_delivers_only_allowlisted_private_text(tmp_path: Path) -> None:
    delivered: list[tuple[str, str]] = []
    batch = [update(1), update(2, sender=7), update(3, chat_type="group"), update(4, text=None), update(5, text="")]
    assert run(tmp_path, Script(batch, KeyboardInterrupt()), delivered) == 0
    assert delivered == [("telegram", "telegram chat_id=42 message_id=10 user=ann\nhello")]


@pytest.mark.usefixtures("bot_folder")
def test_advances_offset_and_polls_with_timeout(tmp_path: Path) -> None:
    script = Script([update(5), update(9, sender=7)], [], KeyboardInterrupt())
    run(tmp_path, script, [])
    assert script.calls[0] == {"timeout": "30", "allowed_updates": '["message"]'}
    assert script.calls[1]["offset"] == "10"
    assert script.calls[2]["offset"] == "10"


@pytest.mark.usefixtures("bot_folder")
def test_name_falls_back_to_first_name(tmp_path: Path) -> None:
    delivered: list[tuple[str, str]] = []
    item = update(1)
    del item["message"]["from"]["username"]
    run(tmp_path, Script([item], KeyboardInterrupt()), delivered)
    assert delivered[0][1].startswith("telegram chat_id=42 message_id=10 user=Ann\n")


def test_conflict_exits_with_one_line(bot_folder: Path, tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    script = Script(TelegramError("Conflict: terminated by other getUpdates request", 409))
    assert run(tmp_path, script, []) == 3
    assert capsys.readouterr().err == "telegram: another program is polling this bot (Conflict: terminated by other getUpdates request)\n"
    assert not (bot_folder / "bridge.pid").exists()


@pytest.mark.usefixtures("bot_folder")
def test_network_errors_back_off_and_retry(tmp_path: Path) -> None:
    sleeps: list[float] = []
    script = Script(TelegramError("network error", 0), TelegramError("Bad Gateway", 502), [update(1)], KeyboardInterrupt())
    delivered: list[tuple[str, str]] = []
    assert run(tmp_path, script, delivered, sleeps=sleeps) == 0
    assert sleeps == [1, 2]
    assert len(delivered) == 1


@pytest.mark.usefixtures("bot_folder")
def test_a_malformed_result_backs_off_without_showing_the_token(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    sleeps: list[float] = []
    script = Script([{"update_id": BOT_KEY, "message": BOT_KEY}], KeyboardInterrupt())
    assert run(tmp_path, script, [], sleeps=sleeps) == 0
    assert sleeps == [1]
    captured = capsys.readouterr()
    assert BOT_KEY not in captured.out + captured.err
    with pytest.raises(TelegramError) as caught:
        parse_updates([{"update_id": BOT_KEY}])
    assert (str(caught.value), caught.value.__cause__, caught.value.__context__) == ("Telegram sent an unexpected reply to getUpdates", None, None)


def test_stale_pid_files_do_not_block_and_pid_file_is_removed(bot_folder: Path, tmp_path: Path) -> None:
    (bot_folder / "bridge.pid").write_text("4294967295", encoding="utf-8")
    (bot_folder / "bot.pid").write_text("not a number", encoding="utf-8")
    seen: list[str] = []

    class Peek(Script):
        def __call__(self, token: str, method: str, fields: dict[str, str], files: list[tuple[str, BinaryIO]]) -> Any:
            seen.append((bot_folder / "bridge.pid").read_text(encoding="utf-8"))
            return super().__call__(token, method, fields, files)

    assert run(tmp_path, Peek(KeyboardInterrupt()), []) == 0
    assert seen[0] == str(os.getpid())
    assert not (bot_folder / "bridge.pid").exists()


def test_missing_bot_folder_is_plain_error(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]) -> None:
    monkeypatch.setattr(Path, "home", lambda: tmp_path)
    assert run(tmp_path, Script(), []) == 5
    assert "no bot token" in capsys.readouterr().err


def test_process_alive_for_this_process_only() -> None:
    assert _bridge.process_alive(os.getpid())
    assert not _bridge.process_alive(0)
    assert not _bridge.process_alive(2**64)


@pytest.mark.usefixtures("bot_folder")
def test_update_without_sender_or_with_unknown_fields_is_skipped(tmp_path: Path) -> None:
    delivered: list[tuple[str, str]] = []
    channel_post = {"update_id": 1, "channel_post": {"message_id": 1, "chat": {"id": -1, "type": "channel"}}}
    no_sender = update(2)
    del no_sender["message"]["from"]
    assert run(tmp_path, Script([channel_post, no_sender, update(3)], KeyboardInterrupt()), delivered) == 0
    assert delivered == [("telegram", "telegram chat_id=42 message_id=30 user=ann\nhello")]


def test_access_file_with_wrong_types_delivers_nothing(bot_folder: Path, tmp_path: Path) -> None:
    (bot_folder / "access.json").write_text(json.dumps({"dmPolicy": "allowlist", "allowFrom": [42]}), encoding="utf-8")
    delivered: list[tuple[str, str]] = []
    assert run(tmp_path, Script([update(1)], KeyboardInterrupt()), delivered) == 0
    assert delivered == []


def test_disabled_policy_delivers_nothing(bot_folder: Path, tmp_path: Path) -> None:
    (bot_folder / "access.json").write_text(json.dumps({"dmPolicy": "disabled", "allowFrom": ["42"], "groups": {}}), encoding="utf-8")
    delivered: list[tuple[str, str]] = []
    assert run(tmp_path, Script([update(1)], KeyboardInterrupt()), delivered) == 0
    assert delivered == []


def test_pid_file_is_claimed_exclusively(tmp_path: Path, bot_folder: Path) -> None:
    own_launch(tmp_path, tmp_path)
    path = bot_folder / "bridge.pid"

    def post(*_args: object) -> Any:
        competing = Script()
        assert _bridge.run("main", tmp_path, LAUNCH_ID, post=competing, home=tmp_path) == 3
        assert not competing.calls
        assert path.read_text(encoding="utf-8") == str(os.getpid())
        raise KeyboardInterrupt

    assert _bridge.run("main", tmp_path, LAUNCH_ID, post=post, home=tmp_path) == 0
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
