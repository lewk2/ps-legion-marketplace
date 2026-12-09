import io
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest
import test_teams_transport as transport
from click.testing import CliRunner
from settings_fakes import save_settings
from teams_fakes import write_teams_binding
from test_teams_transport import LAUNCH, FakeApp, activity

from legion.cli import main
from legion.core import _settings_io, _stop_event
from legion.core._launch_record import launch_path, publish_launch
from legion.core._settings_models import Channel

channel = transport.channel
sdk = transport.sdk


def test_teams_dm_and_codex_reply_round_trip(tmp_path: Path, channel: Channel, sdk: FakeApp, monkeypatch: pytest.MonkeyPatch) -> None:
    async def serve(app: FakeApp) -> None:
        await app.message(activity())
        await app.message(activity())

    sdk.serve = serve
    (tmp_path / ".legion/state").mkdir()
    monkeypatch.chdir(tmp_path)
    runner = CliRunner()
    prefix = ["--home", str(tmp_path)]
    with _stop_event.registered(tmp_path, account=("codex", "codex-a"), launch_id=LAUNCH, guardian=channel.guardian, repo=str(tmp_path)):
        received = runner.invoke(main, [*prefix, "teams", "bridge", "--channel", channel.id, "--repo", str(tmp_path), "--launch", LAUNCH])
        assert received.exit_code == 0, received.output
        inbox = runner.invoke(main, [*prefix, "inbox", "read"])
        assert inbox.exit_code == 0
        assert inbox.output.count("from: teams") == 1
        assert "    hello\n    there\n" in inbox.output
        reply = runner.invoke(main, ["teams", "send", "--channel", channel.id], input="Codex reply 🌱\n", env={"LEGION_LAUNCH_ID": LAUNCH, "LEGION_HOME": str(tmp_path)})

    assert reply.exit_code == 0, reply.output
    assert reply.stdout == "Teams confirmed delivery.\n"
    assert [call for call in sdk.calls if call[0] == "send"] == [("send", "fixture-conversation", "Codex reply 🌱\n")]


@pytest.mark.parametrize("case", ["inactive", "wrong-owner", "launch-changed", "binding-changed", "member", "unconfirmed", "ready"])
def test_teams_reply_checks_launch_owner_and_binding_before_sending(tmp_path: Path, channel: Channel, sdk: FakeApp, monkeypatch: pytest.MonkeyPatch, case: str) -> None:
    settings = _settings_io.load(tmp_path)
    if case == "wrong-owner":
        settings.channels[0].guardian = "other"
        save_settings(tmp_path, settings)
    if case == "unconfirmed":
        sdk.response = SimpleNamespace(id="")
    if case == "launch-changed":

        async def change_launch_owner() -> None:
            publish_launch(launch_path(tmp_path, LAUNCH), "codex", "codex-a", guardian="other", repo=tmp_path, channel=channel.id)

        sdk.initialize = change_launch_owner
    if case == "binding-changed":

        async def initialize() -> None:
            settings.channels[0].target = "new-fixture-key"
            write_teams_binding(tmp_path, settings.channels[0])
            save_settings(tmp_path, settings)

        sdk.initialize = initialize

    (tmp_path / ".legion/state").mkdir()
    monkeypatch.chdir(tmp_path)
    runner = CliRunner()
    words = ["--home", str(tmp_path), "teams", "send", "--channel", channel.id]
    assert "Internal" not in runner.invoke(main, [*words, "--help"]).output
    environment = {"LEGION_LAUNCH_ID": LAUNCH}
    if case == "member":
        environment["LEGION_ROLE"] = "member"
    if case == "inactive":
        result = runner.invoke(main, words, input="Proactive reply", env=environment)
    else:
        with _stop_event.registered(tmp_path, account=("codex", "codex-a"), launch_id=LAUNCH, guardian=channel.guardian, repo=str(tmp_path)):
            result = runner.invoke(main, words, input="Proactive reply", env=environment)

    assert result.exit_code == (0 if case == "ready" else 1), result.output
    assert ("Teams confirmed delivery." in result.output) is (case == "ready")
    if case in {"inactive", "wrong-owner", "member"}:
        assert not sdk.calls
    if case == "member":
        assert "Teams send requires an active Codex Guardian" in result.stderr
    if case == "launch-changed":
        assert "Teams authorization failed for the active launch" in result.stderr
    sends = [call for call in sdk.calls if call[0] == "send"]
    assert sends == ([("send", "fixture-conversation", "Proactive reply")] if case in {"unconfirmed", "ready"} else [])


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
