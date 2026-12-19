import asyncio
import io
import shutil
import sys
from contextlib import nullcontext
from pathlib import Path
from types import SimpleNamespace

import pytest
import teams_fakes
from click.testing import CliRunner
from settings_fakes import save_settings
from teams_fakes import LAUNCH, FakeApp, bind_launch

from legion.cli import main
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
from legion.services.channels import _teams

sdk = teams_fakes.sdk


def remove_claude_support(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    plugin = tmp_path / "plugin"
    shutil.copytree(_validate.PLUGIN_ROOT / "skills", plugin / "skills")
    shutil.copyfile(_validate.PLUGIN_ROOT / "tools.json", plugin / "tools.json")
    (plugin / "skills/legion-teams/references/tools/claude.md").unlink()
    monkeypatch.setattr(_validate, "PLUGIN_ROOT", plugin)


@pytest.fixture
def claude_channel(tmp_path: Path) -> Channel:
    return bind_launch(tmp_path, tmp_path, tool="claude")


@pytest.fixture
def claude_send(tmp_path: Path, claude_channel: Channel, monkeypatch: pytest.MonkeyPatch) -> list[str]:
    (tmp_path / ".legion/state").mkdir()
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("LEGION_LAUNCH_ID", LAUNCH)
    return ["--home", str(tmp_path), "teams", "send", "--channel", claude_channel.id]


@pytest.mark.parametrize("case", ["timeout", "unconfirmed", "ready", "alias"])
def test_teams_reply_checks_launch_owner_and_binding_before_sending(tmp_path: Path, claude_channel: Channel, sdk: FakeApp, monkeypatch: pytest.MonkeyPatch, claude_send: list[str], case: str) -> None:
    if case == "unconfirmed":
        sdk.response = SimpleNamespace(id="")
    if case == "timeout":

        async def wait_for_confirmation(conversation_id: str, text: str) -> object:
            sdk.calls.append(("send", conversation_id, text))
            await asyncio.Event().wait()
            pytest.fail("send unexpectedly resumed")

        sdk.send = wait_for_confirmation
        monkeypatch.setattr(_teams, "SEND_TIMEOUT", 0.05)
    repo = tmp_path
    if case == "alias":
        child = tmp_path / "child"
        child.mkdir()
        monkeypatch.chdir(child)
        repo = child / ".."

    message = "Proactive reply 🌱\r\nsecond line\r\n\n"
    with _stop_event.registered(tmp_path, account=("claude", "claude-a"), launch_id=LAUNCH, guardian=claude_channel.guardian, repo=_home.repo_key(repo)):
        result = CliRunner().invoke(main, claude_send, input=message.encode("utf-8"))

    confirmed = case in {"ready", "alias"}
    assert result.exit_code == (0 if confirmed else 1), result.output
    assert result.stdout == ("Teams confirmed delivery.\n" if confirmed else "")
    failure = {
        "timeout": "Teams send failed during message setup or delivery\n",
        "unconfirmed": "Teams send did not confirm message delivery\n",
    }.get(case, "")
    assert result.stderr == "Sending to the verified Teams chat...\n" + failure
    sends = [("send", "fixture-conversation", message)] if case in {"timeout", "unconfirmed", "ready", "alias"} else []
    assert sdk.calls == [("initialize",), *sends]
    if confirmed:
        assert sdk.options["service_url"] == "https://smba.trafficmanager.net/teams"
        assert _teams.receiver_status(tmp_path, claude_channel.id, LAUNCH) == (False, "stopped")
        assert not list(_teams.folder(tmp_path, claude_channel.id).glob("*.pid"))
    if case == "ready":
        help_text = CliRunner().invoke(main, [*claude_send, "--help"]).stdout
        assert "from its active Claude or Codex Guardian" in " ".join(help_text.split())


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
    ("case", "stage"),
    [
        ("malformed", "launch ID"),
        ("missing-receipt", "receipt"),
        ("non-guardian", "receipt"),
        ("console-only", "receipt"),
        ("wrong-channel", "receipt"),
        ("wrong-receipt-kind", "receipt"),
        ("inactive", "registration"),
        ("dead", "registration"),
        ("stopped", "registration"),
        ("wrong-guardian", "receipt"),
        ("wrong-account", "registration"),
        ("wrong-repo", "repository"),
        ("wrong-registered-repo", "repository"),
        ("account-removed", "account"),
        ("account-changed", "account"),
        ("foundry", "account"),
        ("ssh", "account"),
        ("unsupported", "account"),
        ("wrong-owner", "channel row"),
        ("wrong-kind", "channel row"),
        ("wrong-binding-key", "binding"),
        ("missing-binding", "binding"),
        ("launch-changed", "changed during send"),
        ("binding-changed", "changed during send"),
    ],
)
def test_teams_send_reports_authorization_stage(tmp_path: Path, claude_channel: Channel, sdk: FakeApp, monkeypatch: pytest.MonkeyPatch, claude_send: list[str], case: str, stage: str) -> None:
    change_send_settings(tmp_path, case)
    if case == "unsupported":
        remove_claude_support(tmp_path, monkeypatch)
    if case == "wrong-repo":
        child = tmp_path / "child"
        (child / ".git").mkdir(parents=True)
        monkeypatch.chdir(child)
    if case == "wrong-channel":
        claude_send[-1] = "other"
    receipt = launch_path(tmp_path, LAUNCH)
    if case == "missing-receipt":
        receipt.unlink()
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

    if stage == "changed during send":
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
        launch_id = "fixture-invalid" if case == "malformed" else LAUNCH
        result = CliRunner().invoke(main, claude_send, input="Proactive reply", env={"LEGION_LAUNCH_ID": launch_id})

    assert result.exit_code == 1, result.output
    assert result.stdout == ""
    assert result.stderr == f"Sending to the verified Teams chat...\nTeams authorization failed for the active launch: {stage}\n"
    assert sdk.calls == ([("initialize",)] if stage == "changed during send" else [])


def test_teams_send_refuses_linked_receipt_before_vault(tmp_path: Path, claude_channel: Channel, sdk: FakeApp, monkeypatch: pytest.MonkeyPatch, claude_send: list[str]) -> None:
    receipt = launch_path(tmp_path, LAUNCH)
    alternate = receipt.rename(receipt.with_suffix(".alternate"))
    try:
        receipt.symlink_to(alternate)
    except OSError as error:
        if sys.platform == "win32" and error.winerror == 1314:
            pytest.skip("Windows user does not have symlink privileges")
        raise

    monkeypatch.setattr(_teams, "read_secret", lambda *_: pytest.fail("linked receipt authorized vault access"))
    with _stop_event.registered(tmp_path, account=("claude", "claude-a"), launch_id=LAUNCH, guardian=claude_channel.guardian, repo=_home.repo_key(tmp_path)):
        result = CliRunner().invoke(main, claude_send, input="Proactive reply")

    assert result.exit_code == 1, result.output
    assert result.stdout == ""
    assert result.stderr == "Sending to the verified Teams chat...\nTeams authorization failed for the active launch: receipt\n"
    assert not sdk.calls


@pytest.mark.parametrize("environment", [{"LEGION_LAUNCH_ID": None}, {"LEGION_ROLE": "member"}, {"LEGION_TASK": "fixture-task"}])
def test_teams_send_requires_active_non_member(tmp_path: Path, claude_channel: Channel, sdk: FakeApp, claude_send: list[str], environment: dict[str, str | None]) -> None:
    with _stop_event.registered(tmp_path, account=("claude", "claude-a"), launch_id=LAUNCH, guardian=claude_channel.guardian, repo=_home.repo_key(tmp_path)):
        result = CliRunner().invoke(main, claude_send, input="Proactive reply", env=environment)

    assert result.exit_code == 1, result.output
    assert result.stdout == ""
    if "LEGION_LAUNCH_ID" in environment:
        assert result.stderr == "Error: Teams send requires an active Claude or Codex Guardian\n"
    else:
        assert result.stderr == "Error: Legion members cannot run legion commands\n"
    assert not sdk.calls


def test_teams_send_requires_piped_text(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]) -> None:
    (tmp_path / ".legion/state").mkdir(parents=True)
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("LEGION_LAUNCH_ID", LAUNCH)
    with io.TextIOWrapper(io.BytesIO()) as terminal:
        monkeypatch.setattr(terminal, "isatty", lambda: True)
        monkeypatch.setattr(sys, "stdin", terminal)
        with pytest.raises(SystemExit) as result:
            main(["--home", str(tmp_path), "teams", "send", "--channel", "chat"], prog_name="legion")

    assert result.value.code == 2
    assert "Pipe the message text to legion teams send on standard input." in capsys.readouterr().err
