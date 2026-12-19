import asyncio
import logging
import shutil
from contextlib import nullcontext
from pathlib import Path
from types import SimpleNamespace

import pytest
import teams_fakes
from cli_runner import run
from settings_fakes import save_settings
from teams_fakes import (
    LAUNCH,
    VAULT_VALUE,
    FakeApp,
    bind_launch,
)
from test_mcp_bridge import mcp_call

from legion.core import (
    _home,
    _settings_io,
    _stop_event,
    _validate,
)
from legion.core._launch_record import launch_path, publish_launch
from legion.core._settings_models import (
    Agent,
    Channel,
    Provider,
    Worker,
)
from legion.mcp import server
from legion.services.channels import _teams

sdk = teams_fakes.sdk


def remove_claude_support(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    plugin = tmp_path / "plugin"
    shutil.copytree(_validate.PLUGIN_ROOT / "skills", plugin / "skills")
    shutil.copyfile(_validate.PLUGIN_ROOT / "tools.json", plugin / "tools.json")
    (plugin / "skills/legion-teams/references/tools/claude.md").unlink()
    monkeypatch.setattr(_validate, "PLUGIN_ROOT", plugin)


@pytest.fixture
def claude_channel(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Channel:
    monkeypatch.setenv("LEGION_LAUNCH_ID", LAUNCH)
    return bind_launch(tmp_path, tmp_path, tool="claude")


@pytest.mark.parametrize("tool", ["claude", "codex"])
def test_teams_channel_write_returns_confirmed_id(tmp_path: Path, tool: str, sdk: FakeApp, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]) -> None:
    row = bind_launch(tmp_path, tmp_path, tool=tool)
    monkeypatch.setenv("LEGION_LAUNCH_ID", LAUNCH)
    message = "Proactive reply 🌱\r\nsecond line\r\n\n"
    with _stop_event.registered(tmp_path, account=(tool, f"{tool}-a"), launch_id=LAUNCH, guardian=row.guardian, repo=_home.repo_key(tmp_path)):
        code, result = mcp_call(capsys, "channel_write", "-p", "action", "send", "-p", "text", message, home=tmp_path)
    assert (code, result["data"]) == (0, {"ids": ["confirmation"]}), result
    initialize, send = sdk.calls
    assert initialize == ("initialize",)
    assert send[:2] == ("send", "fixture-conversation")
    assert (send[2].text, send[2].text_format) == (message, "plain")
    assert sdk.options["service_url"] == "https://smba.trafficmanager.net/teams"
    assert _teams.receiver_status(tmp_path, row.id, LAUNCH) == (False, "stopped")
    assert not list(_teams.folder(tmp_path, row.id).glob("*.pid"))


@pytest.mark.parametrize("case", ["timeout", "unconfirmed", "sdk-error"])
def test_teams_channel_write_needs_confirmation(
    tmp_path: Path, claude_channel: Channel, sdk: FakeApp, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str], caplog: pytest.LogCaptureFixture, case: str
) -> None:
    if case == "timeout":

        async def wait_for_confirmation(conversation_id: str, text: object) -> object:
            sdk.calls.append(("send", conversation_id, text))
            await asyncio.Event().wait()
            pytest.fail("send unexpectedly resumed")

        sdk.send = wait_for_confirmation
        monkeypatch.setattr(server, "CALL_BUDGET", 0.3)
    elif case == "unconfirmed":
        sdk.response = SimpleNamespace(id="")
    else:
        sdk.send_error = True
    with (
        _stop_event.registered(tmp_path, account=("claude", "claude-a"), launch_id=LAUNCH, guardian=claude_channel.guardian, repo=_home.repo_key(tmp_path)),
        caplog.at_level(logging.DEBUG, logger="microsoft_teams.apps"),
    ):
        code, result = mcp_call(capsys, "channel_write", "-p", "action", "send", "-p", "text", "reply", home=tmp_path)
    assert code == 1
    assert "message may have arrived" in result["error"]["message"]
    assert VAULT_VALUE not in str(result) + caplog.text
    assert [call[0] for call in sdk.calls] == ["initialize", "send"]


@pytest.mark.parametrize("case", ["files", "empty", "bad-quote", "bad-reaction-id", "unsupported-emoji"])
def test_teams_channel_write_rejects_before_vault(tmp_path: Path, claude_channel: Channel, sdk: FakeApp, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str], case: str) -> None:
    monkeypatch.setattr(_teams, "read_secret", lambda *_: pytest.fail("invalid request accessed the vault"))
    args = {
        "files": ["send", "-p", "text", "reply", "-p", "files", '[{"path":"notes.txt"}]'],
        "empty": ["send", "-p", "text", "  "],
        "bad-quote": ["send", "-p", "text", "reply", "-p", "reply_to", '123"/>'],
        "bad-reaction-id": ["react", "-p", "message", "../other", "-p", "emoji", "👍"],
        "unsupported-emoji": ["react", "-p", "message", "123", "-p", "emoji", "🦄"],
    }
    with _stop_event.registered(tmp_path, account=("claude", "claude-a"), launch_id=LAUNCH, guardian=claude_channel.guardian, repo=_home.repo_key(tmp_path)):
        code, result = mcp_call(capsys, "channel_write", "-p", "action", *args[case], home=tmp_path)
    assert code == 1
    assert "Teams" in result["error"]["message"]
    assert not sdk.calls


@pytest.mark.parametrize("fail", [False, True])
def test_teams_channel_write_reacts_in_bound_chat(tmp_path: Path, claude_channel: Channel, sdk: FakeApp, capsys: pytest.CaptureFixture[str], fail: bool) -> None:
    async def react(chat: str, message: str, reaction: str) -> None:
        sdk.calls.append(("react", chat, message, reaction))
        if fail:
            raise RuntimeError(VAULT_VALUE)

    sdk.api = SimpleNamespace(conversations=SimpleNamespace(add_reaction=react))
    with _stop_event.registered(tmp_path, account=("claude", "claude-a"), launch_id=LAUNCH, guardian=claude_channel.guardian, repo=_home.repo_key(tmp_path)):
        code, result = mcp_call(capsys, "channel_write", "-p", "action", "react", "-p", "message", "123", "-p", "emoji", "👍", home=tmp_path)
    assert sdk.calls == [("initialize",), ("react", "fixture-conversation", "123", "like")]
    if fail:
        assert (code, result["error"]["message"]) == (1, "Teams could not confirm the reaction")
    else:
        assert (code, result["data"]) == (0, {"ids": []})


def change_send_settings(home: Path, case: str) -> None:
    settings = _settings_io.load(home)
    agent = settings.agents[0]
    if case == "account-removed":
        settings.agents.clear()
    elif case == "account-changed":
        agent.tool = "codex"
    elif case == "foundry":
        agent.provider = Provider.model_validate({"kind": "foundry", "endpoint": "https://example.invalid", "default": "a", "deployments": [{"name": "a"}]})
    elif case == "ssh":
        settings.workers = [Worker(id="fixture-worker", identity="b" * 32, os="linux")]
        settings.agents = [Agent.model_validate({"id": agent.id, "tool": agent.tool, "worker": "fixture-worker"})]
    elif case == "wrong-owner":
        settings.channels[0].guardian = "other"
    elif case == "wrong-kind":
        settings.channels[0].kind = "telegram"
    elif case == "wrong-binding-key":
        settings.channels[0].target = "other-key"
    else:
        return
    save_settings(home, settings)


@pytest.mark.parametrize(
    "case",
    [
        "malformed",
        "missing-receipt",
        "linked-receipt",
        "non-guardian",
        "console-only",
        "wrong-receipt-kind",
        "inactive",
        "dead",
        "stopped",
        "wrong-guardian",
        "wrong-account",
        "wrong-registered-repo",
        "account-removed",
        "account-changed",
        "foundry",
        "ssh",
        "unsupported",
        "wrong-owner",
        "wrong-kind",
        "wrong-binding-key",
        "missing-binding",
        "launch-changed",
        "binding-changed",
    ],
)
def test_teams_channel_write_refuses_lost_authorization(tmp_path: Path, claude_channel: Channel, sdk: FakeApp, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str], case: str) -> None:
    change_send_settings(tmp_path, case)
    if case == "unsupported":
        remove_claude_support(tmp_path, monkeypatch)
    receipt = launch_path(tmp_path, LAUNCH)
    if case == "missing-receipt":
        receipt.unlink()
    elif case == "linked-receipt":
        alternate = receipt.rename(receipt.with_suffix(".alternate"))
        try:
            receipt.symlink_to(alternate)
        except OSError:
            pytest.skip("symlinks unavailable")
    elif case in {"non-guardian", "console-only", "wrong-account", "wrong-receipt-kind"}:
        publish_launch(
            receipt,
            "claude",
            "other" if case == "wrong-account" else "claude-a",
            guardian="" if case == "non-guardian" else claude_channel.guardian,
            repo=tmp_path,
            channel="" if case == "console-only" else claude_channel.id,
            channel_kind="telegram" if case == "wrong-receipt-kind" else "teams",
        )
    if case == "missing-binding":
        (_teams.folder(tmp_path, claude_channel.id) / "binding.json").unlink()
    if case == "dead":
        dead = (1 << 31) - 1
        (receipt.parent / f"{dead}.pid").write_text(f"{dead}\nclaude\nclaude-a\n{LAUNCH}\n{claude_channel.guardian}\n{_home.repo_key(tmp_path)}", encoding="utf-8")

    async def change_authorization() -> None:
        sdk.calls.append(("initialize",))
        if case == "launch-changed":
            publish_launch(launch_path(tmp_path, LAUNCH), "claude", "claude-a", guardian="other", repo=tmp_path, channel=claude_channel.id, channel_kind="teams")
        else:
            binding = _teams.read_binding(tmp_path, claude_channel).model_copy(update={"conversation_id": "replacement-conversation"})
            _teams.write_binding(tmp_path, claude_channel.id, binding)

    during_send = case in {"launch-changed", "binding-changed"}
    if during_send:
        sdk.initialize = change_authorization
    else:
        monkeypatch.setattr(_teams, "read_secret", lambda *_: pytest.fail("refused send tried opening the vault"))
    registration = _stop_event.registered(
        tmp_path,
        account=("claude", "claude-a"),
        launch_id=LAUNCH,
        guardian="other" if case == "wrong-guardian" else claude_channel.guardian,
        repo=_home.repo_key(tmp_path / "other" if case == "wrong-registered-repo" else tmp_path),
    )
    with nullcontext() if case in {"inactive", "dead"} else registration:
        if case == "stopped":
            _stop_event.raise_stop(tmp_path)
        if case == "malformed":
            monkeypatch.setenv("LEGION_LAUNCH_ID", "invalid")
        code, result = mcp_call(capsys, "channel_write", "-p", "action", "send", "-p", "text", "reply", home=tmp_path)
    assert code == 1
    assert result["error"]["message"]
    assert sdk.calls == ([("initialize",)] if during_send else [])


@pytest.mark.parametrize(("name", "value"), [("LEGION_LAUNCH_ID", ""), ("LEGION_ROLE", "member"), ("LEGION_TASK", "fixture-task")])
def test_teams_send_requires_active_non_member(
    tmp_path: Path, claude_channel: Channel, sdk: FakeApp, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str], name: str, value: str
) -> None:
    monkeypatch.setenv(name, value)
    with _stop_event.registered(tmp_path, account=("claude", "claude-a"), launch_id=LAUNCH, guardian=claude_channel.guardian, repo=_home.repo_key(tmp_path)):
        code, result = mcp_call(capsys, "channel_write", "-p", "action", "send", "-p", "text", "reply", home=tmp_path)
    assert code == 1
    assert result["error"]["code"] == ("refused" if value else "failed")
    assert not sdk.calls


def test_teams_send_command_is_gone() -> None:
    assert run(["teams", "send", "--help"]) == 2
