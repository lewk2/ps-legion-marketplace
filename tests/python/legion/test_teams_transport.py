from __future__ import annotations


import asyncio
import inspect
import json
import logging
import os
import sys
import threading
from collections.abc import Awaitable, Callable
from importlib import import_module
from importlib.metadata import version
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
import teams_fakes
from click.testing import CliRunner
from lease_fakes import write_lease
from settings_fakes import save_settings
from teams_fakes import (
    LAUNCH,
    VAULT_VALUE,
    FakeApp,
    activity,
)

from legion.cli import main
from legion.core import _home, _settings_io, _stop_event
from legion.core._launch_record import launch_path, publish_launch
from legion.core._run import RunResult
from legion.core._settings_models import Channel
from legion.services.channels import _bridge, _inbox, _teams

channel = teams_fakes.channel
sdk = teams_fakes.sdk


def run_receiver(home: Path, row: Channel, callback: _teams.OnText, *, publish_reply: Callable[[_teams.Reply | None], None] | None = None) -> int:
    with _stop_event.registered(home, account=("codex", "codex-a"), launch_id=LAUNCH, guardian=row.guardian, repo=str(home)):
        return asyncio.run(_teams.run(row.id, home, LAUNCH, callback, home=home, publish_reply=publish_reply))


def test_teams_socket_delivers_once_and_keeps_replies_in_the_bound_chat(tmp_path: Path, channel: Channel, sdk: FakeApp) -> None:
    received: list[str] = []
    published: list[_teams.Reply | None] = []

    unbound = (
        {"channel_id": "other"},
        {"type": "event"},
        {"conversation": SimpleNamespace(id="fixture-conversation", tenant_id="other", conversation_type="personal", is_group=False)},
        {"conversation": SimpleNamespace(id="other", tenant_id="fixture-tenant", conversation_type="personal", is_group=False)},
        {"conversation": SimpleNamespace(id="fixture-conversation", tenant_id="fixture-tenant", conversation_type="groupChat", is_group=False)},
        {"conversation": SimpleNamespace(id="fixture-conversation", tenant_id="fixture-tenant", conversation_type="personal", is_group=True)},
        {"conversation": SimpleNamespace(id="fixture-conversation", tenant_id=None, conversation_type="personal", is_group=False)},
        {"channel_data": SimpleNamespace(tenant=SimpleNamespace(id="other"))},
        {"from_": SimpleNamespace(aad_object_id="other")},
        {"from_": SimpleNamespace(aad_object_id=None)},
        {"id": None},
        {"text": " \t\r\n "},
    )

    async def serve(app: FakeApp) -> None:
        app.socket_mode.status = "ready"
        for geo in app.options["socket_mode"].geos:
            app.handlers["ready"](SimpleNamespace(geo=geo))
        await app.message(activity())
        await app.message(activity(id='unsafe"/>', text=" latest\r\nmessage "))
        await app.message(activity(text="duplicate"))
        for index, fields in enumerate(unbound):
            await app.message(activity(**({"id": f"unbound-{index}"} | fields)))
        reply = published[-1]
        assert reply is not None
        await reply("reply")

    sdk.serve = serve
    assert run_receiver(tmp_path, channel, received.append, publish_reply=published.append) == 0
    assert received == ["hello\nthere", "latest\nmessage"]
    assert [call for call in sdk.calls if call[0] == "send"] == [("send", "fixture-conversation", "> latest\n> message\n\nreply")]


def test_teams_bridge_nudges_codex_and_cli_sends_reply(tmp_path: Path, channel: Channel, sdk: FakeApp, monkeypatch: pytest.MonkeyPatch) -> None:
    settings = _settings_io.load(tmp_path)
    settings.agents[0].command = sys.executable
    save_settings(tmp_path, settings)
    write_lease(tmp_path, account="codex-a", launchId=LAUNCH, session="fixture-thread")
    nudges = []

    def queue(_program: str, argv: list[str], **_options: object) -> RunResult:
        assert _inbox.has_pending(tmp_path, tmp_path)
        nudges.append(argv)
        return RunResult(exit_code=0, output="", error="", timed_out=False)

    async def serve(app: FakeApp) -> None:
        await app.message(activity())

    sdk.serve = serve
    monkeypatch.setattr(_inbox, "run_command", queue)
    (tmp_path / ".legion/state").mkdir()
    monkeypatch.chdir(tmp_path)
    runner = CliRunner()
    prefix = ["--home", str(tmp_path)]
    bridge = [*prefix, "teams", "bridge"]
    assert "Internal" in runner.invoke(main, [*bridge, "--help"]).output
    with _stop_event.registered(tmp_path, account=("codex", "codex-a"), launch_id=LAUNCH, guardian=channel.guardian, repo=str(tmp_path)):
        result = runner.invoke(main, [*bridge, "--channel", channel.id, "--repo", str(tmp_path), "--launch", LAUNCH])
        assert result.exit_code == 0, result.output
        [file] = _home.inbox_root(tmp_path).glob("*/new/*.json")
        message = json.loads(file.read_bytes())
        assert message == {"from": "teams", "text": "hello\nthere", "at": message["at"]}
        inbox = runner.invoke(main, [*prefix, "inbox", "read"])
        assert inbox.exit_code == 0, inbox.output
        assert inbox.output.count("from: teams") == 1
        assert "    hello\n    there\n" in inbox.output
        reply = runner.invoke(main, ["teams", "send", "--channel", channel.id], input="Codex reply 🌱\n", env={"LEGION_LAUNCH_ID": LAUNCH, "LEGION_HOME": str(tmp_path)})

    assert reply.exit_code == 0, reply.output
    assert reply.stdout == "Teams confirmed delivery.\n"
    assert [call for call in sdk.calls if call[0] == "send"] == [("send", "fixture-conversation", "Codex reply 🌱\n")]
    assert sdk.options["service_url"] == "https://smba.trafficmanager.net/teams"
    assert sdk.options["client_secret"] == VAULT_VALUE
    assert nudges == [["queue", "--thread", "fixture-thread", "--message", "New legion inbox message from teams; read it as the legion-overseer inbox reference describes (inbox.md)."]]


def test_teams_bridge_refuses_when_the_vault_is_lost_after_admission(tmp_path: Path, channel: Channel, sdk: FakeApp, monkeypatch: pytest.MonkeyPatch) -> None:
    def locked(_home: Path, _channel: str) -> str:
        raise RuntimeError(VAULT_VALUE)

    monkeypatch.setattr(_teams, "read_secret", locked)
    runner = CliRunner()
    with _stop_event.registered(tmp_path, account=("codex", "codex-a"), launch_id=LAUNCH, guardian=channel.guardian, repo=str(tmp_path)):
        result = runner.invoke(main, ["--home", str(tmp_path), "teams", "bridge", "--channel", channel.id, "--repo", str(tmp_path), "--launch", LAUNCH])
    assert result.exit_code == _bridge.REFUSED
    assert result.stderr == "Teams receiver failed during vault check\n"
    assert not sdk.calls
    assert not _inbox.has_pending(tmp_path, tmp_path)
    assert _teams.receiver_status(tmp_path, channel.id, LAUNCH) == (False, "stopped")


def test_teams_socket_tracks_health_and_releases_claim_on_cancel(tmp_path: Path, channel: Channel, sdk: FakeApp) -> None:
    folder = _teams.folder(tmp_path, channel.id)
    record = folder / "receiver.json"

    async def serve(app: FakeApp) -> None:
        assert _teams.receiver_status(tmp_path, channel.id, LAUNCH) == (True, "starting")
        geos = app.options["socket_mode"].geos
        app.socket_mode.status = "ready"
        for geo in geos:
            app.handlers["ready"](SimpleNamespace(geo=geo))
        assert _teams.receiver_status(tmp_path, channel.id, LAUNCH) == (True, "ready")
        first = json.loads(record.read_bytes())
        assert first == {"launch": LAUNCH, "pid": os.getpid(), "since": first["since"], "state": "ready"}
        assert _teams.receiver_status(tmp_path, channel.id, "b" * 32) == (True, "stale")
        event = SimpleNamespace(geo=geos[0])
        app.socket_mode.status = "disconnected"
        app.handlers["disconnected"](event)
        assert _teams.receiver_status(tmp_path, channel.id, LAUNCH) == (True, "disconnected")
        app.socket_mode.status = "ready"
        app.handlers["ready"](event)
        app.handlers["reconnected"](event)
        assert _teams.receiver_status(tmp_path, channel.id, LAUNCH) == (True, "ready")
        raise asyncio.CancelledError

    async def unexpected(_text: str) -> None:
        pytest.fail("unexpected activity")

    sdk.serve = serve
    with pytest.raises(asyncio.CancelledError):
        run_receiver(tmp_path, channel, unexpected)
    assert sdk.calls[-1] == ("stop",)
    assert not record.exists()
    assert _teams.receiver_status(tmp_path, channel.id, LAUNCH) == (False, "stopped")


def test_teams_socket_checks_claim_before_vault_and_again_before_delivery(tmp_path: Path, channel: Channel, sdk: FakeApp, monkeypatch: pytest.MonkeyPatch) -> None:
    pid_file = _teams.folder(tmp_path, channel.id) / "receiver.json"
    reads = []

    def secret(_home: Path, channel_id: str) -> str:
        reads.append(channel_id)
        return VAULT_VALUE

    monkeypatch.setattr(_teams, "read_secret", secret)

    async def unexpected(_text: str) -> None:
        pytest.fail("claim was lost before delivery")

    pid_file.write_text(json.dumps({"pid": os.getpid(), "launch": "b" * 32, "state": "starting"}), encoding="utf-8")
    assert run_receiver(tmp_path, channel, unexpected) == _bridge.CONFLICT
    assert reads == []
    pid_file.unlink()

    async def serve(app: FakeApp) -> None:
        pid_file.unlink()
        await app.message(activity())

    sdk.serve = serve
    assert run_receiver(tmp_path, channel, unexpected) == _bridge.REFUSED
    assert reads == [channel.id]


def test_teams_socket_sanitizes_start_failure_and_releases_claim(tmp_path: Path, channel: Channel, sdk: FakeApp, capsys: pytest.CaptureFixture[str]) -> None:
    async def serve(_app: FakeApp) -> None:
        raise ValueError(VAULT_VALUE)

    def callback(_text: str) -> None:
        pytest.fail("failed socket delivered a message")

    sdk.serve = serve
    assert run_receiver(tmp_path, channel, callback) == 1
    assert _teams.receiver_status(tmp_path, channel.id, LAUNCH) == (False, "stopped")
    assert capsys.readouterr().err == "Teams receiver failed during socket delivery\n"


@pytest.mark.parametrize("publish_reply", [False, True])
def test_teams_socket_refuses_a_terminal_disconnect(tmp_path: Path, channel: Channel, sdk: FakeApp, capsys: pytest.CaptureFixture[str], publish_reply: bool) -> None:
    cancelled = False

    async def serve(app: FakeApp) -> None:
        nonlocal cancelled
        app.socket_mode.status = "ready"
        app.handlers["ready"](SimpleNamespace())
        app.socket_mode.status = "disconnected"
        app.handlers["disconnected"](SimpleNamespace(terminal=False))
        await asyncio.sleep(0)
        assert _teams.receiver_status(tmp_path, channel.id, LAUNCH) == (True, "disconnected")
        app.socket_mode.status = "ready"
        app.handlers["reconnected"](SimpleNamespace())
        assert _teams.receiver_status(tmp_path, channel.id, LAUNCH) == (True, "ready")
        app.socket_mode.status = "disconnected"
        app.handlers["disconnected"](SimpleNamespace(terminal=True, error=RuntimeError(VAULT_VALUE)))
        try:
            await asyncio.sleep(0)
        except asyncio.CancelledError:
            cancelled = True
            raise

    sdk.serve = serve
    hook = (lambda _: None) if publish_reply else None
    assert run_receiver(tmp_path, channel, lambda *_: pytest.fail("unexpected activity"), publish_reply=hook) == _bridge.REFUSED
    assert cancelled
    initialization = [("initialize",)] if publish_reply else []
    assert sdk.calls == [*initialization, ("start", 3978), ("stop",)]
    folder = _teams.folder(tmp_path, channel.id)
    assert not (folder / "receiver.json").exists()
    assert capsys.readouterr().err == "Teams receiver lost socket authorization. Repair the channel with legion --pair chat --kind teams\n"


def test_teams_socket_refuses_a_launch_for_the_wrong_tool(tmp_path: Path, channel: Channel, sdk: FakeApp, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]) -> None:
    monkeypatch.setattr(_teams, "read_secret", lambda *_: pytest.fail("refused launch tried opening the vault"))
    settings = _settings_io.load(tmp_path)
    settings.agents[0].tool = "claude"
    save_settings(tmp_path, settings)
    publish_launch(launch_path(tmp_path, LAUNCH), "claude", "codex-a", guardian=channel.guardian, repo=tmp_path, channel=channel.id)

    def callback(_text: str) -> None:
        pytest.fail("refused launch delivered a message")

    with _stop_event.registered(tmp_path, account=("claude", "codex-a"), launch_id=LAUNCH, guardian=channel.guardian, repo=str(tmp_path)):
        assert asyncio.run(_teams.run(channel.id, tmp_path, LAUNCH, callback, home=tmp_path)) == _bridge.REFUSED
    assert capsys.readouterr().err == "Teams authorization failed for the active launch: receipt\n"
    assert not sdk.calls


def test_teams_socket_matches_registration_repository_alias(tmp_path: Path, channel: Channel, sdk: FakeApp) -> None:
    received: list[str] = []

    async def serve(app: FakeApp) -> None:
        await app.message(activity())

    sdk.serve = serve
    child = tmp_path / "child"
    child.mkdir()
    with _stop_event.registered(tmp_path, account=("codex", "codex-a"), launch_id=LAUNCH, guardian=channel.guardian, repo=str(child / "..")):
        assert asyncio.run(_teams.run(channel.id, tmp_path, LAUNCH, received.append, home=tmp_path)) == _bridge.STOPPED
    assert received == ["hello\nthere"]


def test_teams_socket_rechecks_ownership_for_delayed_delivery_and_reply(tmp_path: Path, channel: Channel, sdk: FakeApp, capsys: pytest.CaptureFixture[str]) -> None:
    received: list[str] = []
    published: list[_teams.Reply | None] = []

    async def serve(app: FakeApp) -> None:
        await app.message(activity())
        publish_launch(launch_path(tmp_path, LAUNCH), "codex", "codex-a", guardian=channel.guardian, repo=tmp_path, channel="")
        reply = published[-1]
        assert reply is not None
        with pytest.raises(_teams.TeamsError, match=r"^Teams receiver is unavailable$"):
            await reply("reply")
        await app.message(activity(id="next"))

    sdk.serve = serve
    assert run_receiver(tmp_path, channel, received.append, publish_reply=published.append) == _bridge.REFUSED
    assert received == ["hello\nthere"]
    assert all(call[0] != "send" for call in sdk.calls)
    assert capsys.readouterr().err == "Teams authorization failed for the active launch: receipt\n"


@pytest.mark.parametrize("path", ["event", "message", "reply"])
def test_teams_socket_stops_serving_when_ownership_is_lost(tmp_path: Path, channel: Channel, sdk: FakeApp, path: str) -> None:
    published: list[_teams.Reply | None] = []

    def lose_ownership() -> None:
        publish_launch(launch_path(tmp_path, LAUNCH), "codex", "codex-a", guardian=channel.guardian, repo=tmp_path, channel="")

    async def serve(app: FakeApp) -> None:
        lose_ownership()
        if path == "event":
            app.socket_mode.status = "ready"
            for geo in app.options["socket_mode"].geos:
                app.handlers["ready"](SimpleNamespace(geo=geo))
        elif path == "message":
            await app.message(activity())
        else:
            reply = published[-1]
            assert reply is not None
            with pytest.raises(_teams.TeamsError, match=r"^Teams receiver is unavailable$"):
                await reply("no longer authorized")
        async with asyncio.timeout(0.2):
            await asyncio.Event().wait()

    sdk.serve = serve
    hook = published.append if path == "reply" else None
    assert run_receiver(tmp_path, channel, lambda _: pytest.fail("ownership was lost"), publish_reply=hook) == _bridge.REFUSED
    assert sdk.calls[-1] == ("stop",)
    assert _teams.receiver_status(tmp_path, channel.id, LAUNCH) == (False, "stopped")


def test_teams_socket_restart_starts_without_the_previous_health_record(tmp_path: Path, channel: Channel, sdk: FakeApp) -> None:
    record = _teams.folder(tmp_path, channel.id) / "receiver.json"

    async def first_run(app: FakeApp) -> None:
        app.socket_mode.status = "ready"
        for geo in app.options["socket_mode"].geos:
            app.handlers["ready"](SimpleNamespace(geo=geo))
        assert _teams.receiver_status(tmp_path, channel.id, LAUNCH) == (True, "ready")

    async def restart(_app: FakeApp) -> None:
        assert _teams.receiver_status(tmp_path, channel.id, LAUNCH) == (True, "starting")
        assert "since" not in json.loads(record.read_bytes())

    def unexpected(_text: str) -> None:
        pytest.fail("unexpected activity")

    sdk.serve = first_run
    assert run_receiver(tmp_path, channel, unexpected) == _bridge.STOPPED
    assert _teams.receiver_status(tmp_path, channel.id, LAUNCH) == (False, "stopped")
    sdk.serve = restart
    assert run_receiver(tmp_path, channel, unexpected) == _bridge.STOPPED


def test_stopped_codex_receiver_frees_the_claim_for_claude(tmp_path: Path, channel: Channel, sdk: FakeApp) -> None:
    claim = _teams.folder(tmp_path, channel.id) / "receiver.json"
    launches = []

    async def serve(app: FakeApp) -> None:
        app.socket_mode.status = "ready"
        app.handlers["ready"](SimpleNamespace())
        launches.append(json.loads(claim.read_bytes())["launch"])

    sdk.serve = serve
    received: list[str] = []
    assert run_receiver(tmp_path, channel, received.append) == _bridge.STOPPED
    assert not claim.exists()

    other_launch = "b" * 32
    settings = _settings_io.load(tmp_path)
    settings.agents.append(settings.agents[0].model_copy(update={"id": "claude-a", "tool": "claude", "config_dir": str(tmp_path / "claude")}))
    save_settings(tmp_path, settings)
    publish_launch(launch_path(tmp_path, other_launch), "claude", "claude-a", guardian=channel.guardian, repo=tmp_path, channel=channel.id)
    with _stop_event.registered(tmp_path, account=("claude", "claude-a"), launch_id=other_launch, guardian=channel.guardian, repo=str(tmp_path)):
        assert asyncio.run(_teams.run(channel.id, tmp_path, other_launch, received.append, tool="claude", home=tmp_path)) == _bridge.STOPPED
    assert launches == [LAUNCH, other_launch]
    assert not claim.exists()


def test_teams_socket_cleanup_preserves_a_successor_with_the_same_pid(tmp_path: Path, channel: Channel, sdk: FakeApp) -> None:
    claim = _teams.folder(tmp_path, channel.id) / "receiver.json"
    successor = {"launch": "b" * 32, "pid": os.getpid(), "state": "ready", "since": "2026-01-01T00:00:00+00:00"}

    async def serve(app: FakeApp) -> None:
        app.socket_mode.status = "ready"
        app.handlers["ready"](SimpleNamespace(geo=app.options["socket_mode"].geos[0]))
        assert _teams.receiver_status(tmp_path, channel.id, LAUNCH) == (True, "ready")
        claim.write_text(json.dumps(successor), encoding="utf-8")

    sdk.serve = serve
    assert run_receiver(tmp_path, channel, lambda *_: pytest.fail("unexpected activity")) == _bridge.STOPPED
    assert _teams.receiver_status(tmp_path, channel.id, successor["launch"]) == (True, "ready")
    assert json.loads(claim.read_bytes()) == successor


def test_teams_socket_health_uses_the_sdk_aggregate_status(tmp_path: Path, channel: Channel, sdk: FakeApp) -> None:
    async def serve(app: FakeApp) -> None:
        event = SimpleNamespace(geo=app.options["socket_mode"].geos[0])
        app.socket_mode.status = "connecting"
        app.handlers["ready"](event)
        assert _teams.receiver_status(tmp_path, channel.id, LAUNCH) == (True, "starting")
        app.socket_mode.status = "ready"
        app.handlers["ready"](event)
        assert _teams.receiver_status(tmp_path, channel.id, LAUNCH) == (True, "ready")
        app.socket_mode.status = "disconnected"
        app.handlers["disconnected"](event)
        app.handlers["reconnected"](event)
        assert _teams.receiver_status(tmp_path, channel.id, LAUNCH) == (True, "disconnected")

    def unexpected(_text: str) -> None:
        pytest.fail("unexpected activity")

    sdk.serve = serve
    assert run_receiver(tmp_path, channel, unexpected) == _bridge.STOPPED


def test_teams_send_cli_rejects_invalid_utf8_and_redacts_sdk_errors(tmp_path: Path, channel: Channel, sdk: FakeApp, caplog: pytest.LogCaptureFixture, monkeypatch: pytest.MonkeyPatch) -> None:
    runner = CliRunner()
    reads = []

    def secret(_home: Path, channel_id: str) -> str:
        reads.append(channel_id)
        return VAULT_VALUE

    monkeypatch.setattr(_teams, "read_secret", secret)
    words = ["--home", str(tmp_path), "teams", "send", "--channel", channel.id]
    (tmp_path / ".legion/state").mkdir()
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("LEGION_LAUNCH_ID", LAUNCH)
    with _stop_event.registered(tmp_path, account=("codex", "codex-a"), launch_id=LAUNCH, guardian=channel.guardian, repo=str(tmp_path)):
        invalid = runner.invoke(main, words, input=b"\xff")
        assert invalid.exit_code == 1
        assert invalid.stderr == "Teams send could not read UTF-8 message text\n"
        assert not reads
        assert not sdk.calls
        sdk.send_error = True
        with caplog.at_level(logging.DEBUG, logger="microsoft_teams.apps"):
            refused = runner.invoke(main, words, input="hello")
    assert refused.exit_code == 1
    assert reads == [channel.id]
    assert "Teams send failed for message delivery" in refused.stderr
    assert VAULT_VALUE not in refused.output
    assert VAULT_VALUE not in caplog.text


def test_teams_send_times_out_during_the_vault_check(tmp_path: Path, channel: Channel, sdk: FakeApp, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]) -> None:
    release = threading.Event()
    readers: list[threading.Thread] = []

    def secret(_home: Path, _channel: str) -> str:
        readers.append(threading.current_thread())
        release.wait(1)
        return VAULT_VALUE

    monkeypatch.setattr(_teams, "read_secret", secret)
    monkeypatch.setattr(_teams, "VAULT_CHECK_TIMEOUT", 0.05)
    try:
        with _stop_event.registered(tmp_path, account=("codex", "codex-a"), launch_id=LAUNCH, guardian=channel.guardian, repo=str(tmp_path)):
            assert _teams.send(channel.id, "reply", home=tmp_path, launch=(tmp_path, LAUNCH)) == 1
        assert readers
        assert readers[0].is_alive()
        assert capsys.readouterr().err.startswith("Teams vault check for client secret timed out")
        assert not sdk.calls
    finally:
        release.set()
        for reader in readers:
            if reader is not threading.current_thread():
                reader.join(1)


@pytest.mark.integration
@pytest.mark.parametrize("operation", ["send", "receive"])
def test_teams_sdk_transport_silences_logs_with_root_at_info(tmp_path: Path, channel: Channel, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture, operation: str) -> None:
    monkeypatch.setenv("PYTHON_DOTENV_DISABLED", "1")
    sdk = import_module("microsoft_teams.apps")
    monkeypatch.setattr(_teams, "read_secret", lambda *_: VAULT_VALUE)
    namespaces = ("microsoft_teams", "microsoft_teams.apps.fixture", "httpx", "httpx2")
    attempts = []
    import_logger = "microsoft_teams.import_fixture"
    monkeypatch.delitem(logging.Logger.manager.loggerDict, import_logger, raising=False)

    def load(name: str) -> Any:
        if name == "microsoft_teams.apps":
            assert import_logger not in logging.Logger.manager.loggerDict
            logger = logging.getLogger(import_logger)
            logger.setLevel(logging.INFO)
            logger.info("fixture SDK import")
        return import_module(name)

    def log_transport() -> None:
        attempts.append(operation)
        for name in namespaces:
            logging.getLogger(name).info("fixture transport")

    async def send(_app: Any, _conversation_id: str, _text: Any) -> SimpleNamespace:
        log_transport()
        return SimpleNamespace(id="sent")

    async def start(_adapter: Any, _port: int) -> None:
        log_transport()

    monkeypatch.setattr(sdk.App, "send", send)
    monkeypatch.setattr(sdk.SocketModeAdapter, "start", start)
    monkeypatch.setattr(_teams, "import_module", load)
    with caplog.at_level(logging.INFO):
        logging.disable(logging.DEBUG)
        if operation == "send":
            with _stop_event.registered(tmp_path, account=("codex", "codex-a"), launch_id=LAUNCH, guardian=channel.guardian, repo=str(tmp_path)):
                assert _teams.send(channel.id, "reply", home=tmp_path, launch=(tmp_path, LAUNCH)) == 0
        else:
            assert run_receiver(tmp_path, channel, lambda *_: pytest.fail("unexpected activity")) == _bridge.STOPPED
        assert logging.Logger.manager.disable == logging.DEBUG
        logging.getLogger("legion.fixture").info("Legion output after Teams SDK")
    assert attempts == [operation]
    assert "Legion output after Teams SDK" in caplog.messages
    assert not [record for record in caplog.records if record.name.split(".")[0] in namespaces]


@pytest.mark.integration
def test_teams_sdk_socket_contract(tmp_path: Path, channel: Channel, monkeypatch: pytest.MonkeyPatch) -> None:
    # The App is real. The test stands in for the adapter's network and status changes.
    monkeypatch.setenv("PYTHON_DOTENV_DISABLED", "1")
    sdk = import_module("microsoft_teams.apps")
    api = import_module("microsoft_teams.api")

    assert version("microsoft-teams-apps") == "2.2.1"
    monkeypatch.setenv("CLIENT_ID", "other")
    monkeypatch.setenv("CLIENT_SECRET", "other")
    monkeypatch.setenv("TENANT_ID", "other")
    monkeypatch.setenv("SERVICE_URL", "https://wrong.invalid")
    monkeypatch.setenv("CLOUD", "wrong")
    monkeypatch.setattr(_teams, "read_secret", lambda *_: VAULT_VALUE)
    received: list[str] = []
    published: list[_teams.Reply | None] = []
    status = sdk.SocketModeStatus.CONNECTING

    async def start(adapter: Any, _port: int) -> None:
        nonlocal status
        event = SimpleNamespace(geo=adapter.options.geos[0])
        adapter.events.emit("ready", event)
        assert _teams.receiver_status(tmp_path, channel.id, LAUNCH) == (True, "starting")
        status = sdk.SocketModeStatus.READY
        adapter.events.emit("ready", event)
        assert _teams.receiver_status(tmp_path, channel.id, LAUNCH) == (True, "ready")
        status = sdk.SocketModeStatus.DISCONNECTED
        adapter.events.emit("disconnected", event)
        assert _teams.receiver_status(tmp_path, channel.id, LAUNCH) == (True, "disconnected")
        status = sdk.SocketModeStatus.READY
        adapter.events.emit("reconnected", event)
        assert _teams.receiver_status(tmp_path, channel.id, LAUNCH) == (True, "ready")

    async def example_send(app: Any, conversation_id: str, text: Any) -> SimpleNamespace:
        assert app.id == "fixture-client"
        assert app.options.tenant_id == "fixture-tenant"
        assert app.options.client_secret == VAULT_VALUE
        assert app.api.service_url == "https://smba.trafficmanager.net/teams"
        assert conversation_id == "fixture-conversation"
        assert text.text == '<quoted messageId="123"/> reply'
        return SimpleNamespace(id="sent")

    original = sdk.App.on_message
    handlers = []

    def on_message(app: Any, handler: Callable[[Any], Awaitable[None]]) -> None:
        handlers.append(handler)
        original(app, handler)

    async def start_app(app: Any, *, port: int) -> None:
        await original_start(app, port=port)
        message = api.MessageActivity.model_validate(
            {
                "type": "message",
                "id": "123",
                "channelId": "msteams",
                "serviceUrl": "https://wrong.invalid",
                "from": {"id": "teams-user", "aadObjectId": "fixture-sender"},
                "recipient": {"id": "fixture-client"},
                "conversation": {"id": "fixture-conversation", "tenantId": "fixture-tenant", "conversationType": "personal", "isGroup": False},
                "text": "hello",
            }
        )
        await handlers[0](SimpleNamespace(activity=message))
        reply = published[-1]
        assert reply is not None
        await reply("reply")

    original_start = sdk.App.start
    inspect.signature(sdk.App.send).bind(None, "fixture-conversation", "hello")
    monkeypatch.setattr(sdk.App, "on_message", on_message)
    monkeypatch.setattr(sdk.App, "start", start_app)
    monkeypatch.setattr(sdk.App, "send", example_send)
    monkeypatch.setattr(sdk.SocketModeAdapter, "start", start)
    monkeypatch.setattr(sdk.SocketModeAdapter, "status", property(lambda _: status))
    assert run_receiver(tmp_path, channel, received.append, publish_reply=published.append) == 0
    assert received == ["hello"]
