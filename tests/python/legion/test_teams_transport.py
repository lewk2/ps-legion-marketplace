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
from settings_fakes import save_settings
from teams_fakes import (
    _teams,
    LAUNCH,
    VAULT_VALUE,
    FakeApp,
    activity,
)
from test_mcp_bridge import mcp_call

from legion.cli import main
from legion.core import _home, _settings_io, _stop_event
from legion.core._launch_record import (
    launch_path,
    publish_launch,
    read_guardian_launch,
    record_thread,
)
from legion.core._run import RunResult
from legion.core._settings_models import Channel
from legion.services.channels import (
    _inbox,
    _listener,
    _queue,
    _receivers,
)

channel = teams_fakes.channel
sdk = teams_fakes.sdk


def run_receiver(home: Path, row: Channel) -> int:
    with _stop_event.registered(home, account=("codex", "codex-a"), launch_id=LAUNCH, guardian=row.guardian, repo=_home.repo_key(home)):
        return _listener.run(row.id, home, LAUNCH, home=home)


def queued(home: Path, channel: Channel) -> list[dict[str, Any]]:
    folder = _home.message_folder(home, channel.guardian, channel.id)
    return [json.loads(path.read_bytes()) for path in (folder / "new").glob("*.json")]


def test_teams_socket_delivers_only_verified_messages_once(tmp_path: Path, channel: Channel, sdk: FakeApp) -> None:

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

    sdk.serve = serve
    assert run_receiver(tmp_path, channel) == 0
    assert run_receiver(tmp_path, channel) == 0
    assert sorted((record["id"], record["text"]) for record in queued(tmp_path, channel)) == [("activity-id", "hello\nthere"), ('unsafe"/>', "latest\nmessage")]


def test_teams_listener_nudges_codex_and_channel_write_replies(capsys: pytest.CaptureFixture[str], tmp_path: Path, channel: Channel, sdk: FakeApp, monkeypatch: pytest.MonkeyPatch) -> None:
    settings = _settings_io.load(tmp_path)
    settings.agents[0].command = sys.executable
    save_settings(tmp_path, settings)
    receipt = read_guardian_launch(tmp_path, LAUNCH)
    assert receipt is not None
    record_thread(tmp_path, receipt, {"hook_event_name": "SessionStart", "session_id": "fixture-thread"})
    nudges = []

    def queue(_program: str, argv: list[str], **_options: object) -> RunResult:
        assert _queue.has_pending(tmp_path, channel.guardian, channel.id)
        nudges.append(argv)
        return RunResult(exit_code=0, output="", error="", timed_out=False)

    async def serve(app: FakeApp) -> None:
        await app.message(activity(id="123"))

    sdk.serve = serve
    monkeypatch.setattr(_inbox, "run_command", queue)
    (tmp_path / ".legion/state").mkdir()
    monkeypatch.chdir(tmp_path)
    runner = CliRunner()
    prefix = ["--home", str(tmp_path)]
    listener = [*prefix, "channel", "listen"]
    with _stop_event.registered(tmp_path, account=("codex", "codex-a"), launch_id=LAUNCH, guardian=channel.guardian, repo=_home.repo_key(tmp_path)):
        result = runner.invoke(main, [*listener, "--channel", channel.id, "--repo", str(tmp_path), "--launch", LAUNCH])
        assert result.exit_code == 0, result.output
        assert not _inbox.has_pending(channel.guardian, tmp_path)
        monkeypatch.setenv("LEGION_LAUNCH_ID", LAUNCH)
        code, batch = mcp_call(capsys, "channel", home=tmp_path)
        [message] = batch["data"]["messages"]
        assert message == {"id": "123", "from": "teams", "text": "hello\nthere", "at": message["at"], "reply_to": None, "files": []}
        assert (code, batch["data"]) == (0, {"channel": channel.id, "kind": "teams", "receiver": "stopped", "messages": [message], "more": False})
        assert _listener.run(channel.id, tmp_path, LAUNCH, home=tmp_path) == 0
        assert not _queue.has_pending(tmp_path, channel.guardian, channel.id)
        code, reply = mcp_call(capsys, "channel_write", "-p", "action", "send", "-p", "text", "Codex reply 🌱", "-p", "reply_to", "123", home=tmp_path)
    assert (code, reply["data"]) == (0, {"ids": ["confirmation"]}), reply
    assert sdk.calls[-1][:2] == ("send", "fixture-conversation")
    assert sdk.calls[-1][2].text == '<quoted messageId="123"/> Codex reply 🌱'
    assert sdk.options["service_url"] == "https://smba.trafficmanager.net/teams"
    assert sdk.options["client_secret"] == VAULT_VALUE
    assert nudges == [["queue", "--thread", "fixture-thread", "--message", "New owner message on channel chat; read it with the channel tool."]]


def test_teams_listener_allows_redelivery_after_a_failed_save(tmp_path: Path, channel: Channel, sdk: FakeApp, capsys: pytest.CaptureFixture[str]) -> None:
    folder = _home.message_folder(tmp_path, channel.guardian, channel.id)
    folder.mkdir(parents=True)
    blocked = folder / "new"

    async def serve(app: FakeApp) -> None:
        blocked.touch()
        await app.message(activity(id="123"))
        blocked.unlink()
        await app.message(activity(id="123"))

    sdk.serve = serve
    assert run_receiver(tmp_path, channel) == _receivers.STOPPED
    assert [record["id"] for record in queued(tmp_path, channel)] == ["123"]
    assert capsys.readouterr().err == "Teams could not deliver the message\n"


@pytest.mark.parametrize("exit_code", [_receivers.REFUSED, 1])
def test_teams_listener_stop_warns_the_bound_chat_once(tmp_path: Path, channel: Channel, sdk: FakeApp, exit_code: int) -> None:
    with _stop_event.registered(tmp_path, account=("codex", "codex-a"), launch_id=LAUNCH, guardian=channel.guardian, repo=_home.repo_key(tmp_path)):
        _receivers.supervise_listener(
            lambda: exit_code,
            lambda: True,
            lambda: False,
            wait=lambda _: False,
            clock=lambda: 0,
            on_warning=lambda reason: _receivers.warn_stopped(channel, tmp_path, reason, launch_id=LAUNCH),
        )
    initialize, send = sdk.calls
    assert initialize == ("initialize",)
    assert send[:2] == ("send", "fixture-conversation")
    assert send[2].text.startswith("Teams stopped listening for this session:")


def test_teams_listener_refuses_when_the_vault_is_lost_after_admission(tmp_path: Path, channel: Channel, sdk: FakeApp, monkeypatch: pytest.MonkeyPatch) -> None:
    def locked(_home: Path, _channel: str) -> str:
        raise RuntimeError(VAULT_VALUE)

    monkeypatch.setattr(_teams, "read_secret", locked)
    runner = CliRunner()
    with _stop_event.registered(tmp_path, account=("codex", "codex-a"), launch_id=LAUNCH, guardian=channel.guardian, repo=_home.repo_key(tmp_path)):
        result = runner.invoke(main, ["--home", str(tmp_path), "channel", "listen", "--channel", channel.id, "--repo", str(tmp_path), "--launch", LAUNCH])
    assert result.exit_code == _receivers.REFUSED
    assert result.stderr == "Teams receiver failed during vault check\n"
    assert not sdk.calls
    assert not _inbox.has_pending(channel.guardian, tmp_path)
    assert _teams.receiver_status(tmp_path, channel.id, LAUNCH) == (False, "stopped")


def test_teams_socket_tracks_health_and_releases_claim_on_cancel(tmp_path: Path, channel: Channel, sdk: FakeApp) -> None:
    folder = _teams.folder(tmp_path, channel.id)
    record = folder / "health.json"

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

    sdk.serve = serve
    with pytest.raises(asyncio.CancelledError):
        run_receiver(tmp_path, channel)
    assert not queued(tmp_path, channel)
    assert sdk.calls[-1] == ("stop",)
    assert not (folder / "listener.pid").exists()
    assert _teams.receiver_status(tmp_path, channel.id, LAUNCH) == (False, "stopped")


def test_teams_socket_checks_claim_before_vault_and_again_before_delivery(tmp_path: Path, channel: Channel, sdk: FakeApp, monkeypatch: pytest.MonkeyPatch) -> None:
    pid_file = _teams.folder(tmp_path, channel.id) / "listener.pid"
    reads = []

    def secret(_home: Path, channel_id: str) -> str:
        reads.append(channel_id)
        return VAULT_VALUE

    monkeypatch.setattr(_teams, "read_secret", secret)

    pid_file.write_text(str(os.getpid()), encoding="ascii")
    assert run_receiver(tmp_path, channel) == _receivers.CONFLICT
    assert reads == []
    pid_file.unlink()

    async def serve(app: FakeApp) -> None:
        pid_file.unlink()
        await app.message(activity())

    sdk.serve = serve
    assert run_receiver(tmp_path, channel) == _receivers.REFUSED
    assert reads == [channel.id]
    assert not queued(tmp_path, channel)


def test_teams_socket_sanitizes_start_failure_and_releases_claim(tmp_path: Path, channel: Channel, sdk: FakeApp, capsys: pytest.CaptureFixture[str]) -> None:
    async def serve(_app: FakeApp) -> None:
        raise ValueError(VAULT_VALUE)

    sdk.serve = serve
    assert run_receiver(tmp_path, channel) == 1
    assert _teams.receiver_status(tmp_path, channel.id, LAUNCH) == (False, "stopped")
    assert capsys.readouterr().err == "Teams receiver failed during socket delivery\n"


def test_teams_socket_refuses_a_terminal_disconnect(tmp_path: Path, channel: Channel, sdk: FakeApp, capsys: pytest.CaptureFixture[str]) -> None:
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
    assert run_receiver(tmp_path, channel) == _receivers.REFUSED
    assert cancelled
    assert sdk.calls == [("start", 3978), ("stop",)]
    folder = _teams.folder(tmp_path, channel.id)
    assert not (folder / "listener.pid").exists()
    assert not (folder / "health.json").exists()
    assert capsys.readouterr().err == "Teams receiver lost socket authorization. Repair the channel with legion --pair chat --kind teams\n"


def test_teams_socket_refuses_a_launch_for_the_wrong_tool(tmp_path: Path, channel: Channel, sdk: FakeApp, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]) -> None:
    monkeypatch.setattr(_teams, "read_secret", lambda *_: pytest.fail("refused launch tried opening the vault"))
    settings = _settings_io.load(tmp_path)
    settings.agents[0].tool = "claude"
    save_settings(tmp_path, settings)
    publish_launch(launch_path(tmp_path, LAUNCH), "claude", "codex-a", guardian=channel.guardian, repo=tmp_path, channel=channel.id, channel_kind="teams")

    with _stop_event.registered(tmp_path, account=("claude", "codex-a"), launch_id=LAUNCH, guardian=channel.guardian, repo=_home.repo_key(tmp_path)):
        assert _listener.run(channel.id, tmp_path, LAUNCH, home=tmp_path) == _receivers.REFUSED
    assert "does not own channel 'chat'" in capsys.readouterr().err
    assert not sdk.calls


def test_teams_socket_matches_registration_repository_alias(tmp_path: Path, channel: Channel, sdk: FakeApp) -> None:

    async def serve(app: FakeApp) -> None:
        await app.message(activity())

    sdk.serve = serve
    child = tmp_path / "child"
    child.mkdir()
    with _stop_event.registered(tmp_path, account=("codex", "codex-a"), launch_id=LAUNCH, guardian=channel.guardian, repo=_home.repo_key(child / "..")):
        assert _listener.run(channel.id, tmp_path, LAUNCH, home=tmp_path) == _receivers.STOPPED
    assert [record["text"] for record in queued(tmp_path, channel)] == ["hello\nthere"]


def test_teams_socket_rechecks_ownership_for_delayed_delivery(tmp_path: Path, channel: Channel, sdk: FakeApp, capsys: pytest.CaptureFixture[str]) -> None:

    async def serve(app: FakeApp) -> None:
        await app.message(activity())
        publish_launch(launch_path(tmp_path, LAUNCH), "codex", "codex-a", guardian=channel.guardian, repo=tmp_path, channel="")
        await app.message(activity(id="next"))

    sdk.serve = serve
    assert run_receiver(tmp_path, channel) == _receivers.REFUSED
    assert [record["text"] for record in queued(tmp_path, channel)] == ["hello\nthere"]
    assert all(call[0] != "send" for call in sdk.calls)
    assert capsys.readouterr().err == "Teams authorization failed for the active launch: receipt\n"


@pytest.mark.parametrize("path", ["event", "message"])
def test_teams_socket_stops_serving_when_ownership_is_lost(tmp_path: Path, channel: Channel, sdk: FakeApp, path: str) -> None:

    def lose_ownership() -> None:
        publish_launch(launch_path(tmp_path, LAUNCH), "codex", "codex-a", guardian=channel.guardian, repo=tmp_path, channel="")

    async def serve(app: FakeApp) -> None:
        lose_ownership()
        if path == "event":
            app.socket_mode.status = "ready"
            for geo in app.options["socket_mode"].geos:
                app.handlers["ready"](SimpleNamespace(geo=geo))
        else:
            await app.message(activity())
        async with asyncio.timeout(0.2):
            await asyncio.Event().wait()

    sdk.serve = serve
    assert run_receiver(tmp_path, channel) == _receivers.REFUSED
    assert not queued(tmp_path, channel)
    assert sdk.calls[-1] == ("stop",)
    assert _teams.receiver_status(tmp_path, channel.id, LAUNCH) == (False, "stopped")


def test_teams_socket_restart_starts_without_the_previous_health_record(tmp_path: Path, channel: Channel, sdk: FakeApp) -> None:
    record = _teams.folder(tmp_path, channel.id) / "health.json"

    async def first_run(app: FakeApp) -> None:
        app.socket_mode.status = "ready"
        for geo in app.options["socket_mode"].geos:
            app.handlers["ready"](SimpleNamespace(geo=geo))
        assert _teams.receiver_status(tmp_path, channel.id, LAUNCH) == (True, "ready")

    async def restart(_app: FakeApp) -> None:
        assert _teams.receiver_status(tmp_path, channel.id, LAUNCH) == (True, "starting")
        assert not record.exists()

    sdk.serve = first_run
    assert run_receiver(tmp_path, channel) == _receivers.STOPPED
    assert _teams.receiver_status(tmp_path, channel.id, LAUNCH) == (False, "stopped")
    sdk.serve = restart
    assert run_receiver(tmp_path, channel) == _receivers.STOPPED


@pytest.mark.parametrize("changed", ["claim", "record"])
def test_teams_socket_only_cleans_up_health_it_owns(tmp_path: Path, channel: Channel, sdk: FakeApp, changed: str) -> None:
    folder = _teams.folder(tmp_path, channel.id)
    record = folder / "health.json"

    async def serve(app: FakeApp) -> None:
        app.socket_mode.status = "ready"
        app.handlers["ready"](SimpleNamespace(geo=app.options["socket_mode"].geos[0]))
        assert _teams.receiver_status(tmp_path, channel.id, LAUNCH) == (True, "ready")
        if changed == "claim":
            (folder / "listener.pid").unlink()
        else:
            data = json.loads(record.read_bytes())
            data["launch"] = "b" * 32
            record.write_text(json.dumps(data), encoding="utf-8")

    sdk.serve = serve
    assert run_receiver(tmp_path, channel) == _receivers.STOPPED
    assert record.is_file()
    assert not (folder / "listener.pid").exists()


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

    sdk.serve = serve
    assert run_receiver(tmp_path, channel) == _receivers.STOPPED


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
        with _stop_event.registered(tmp_path, account=("codex", "codex-a"), launch_id=LAUNCH, guardian=channel.guardian, repo=_home.repo_key(tmp_path)):
            monkeypatch.setenv("LEGION_LAUNCH_ID", LAUNCH)
            code, result = mcp_call(capsys, "channel_write", "-p", "action", "send", "-p", "text", "reply", home=tmp_path)
            assert code == 1
        assert readers
        assert readers[0].is_alive()
        assert result["error"]["message"].startswith("Teams vault check for client secret timed out")
        assert not sdk.calls
    finally:
        release.set()
        for reader in readers:
            if reader is not threading.current_thread():
                reader.join(1)


@pytest.mark.integration
@pytest.mark.parametrize("operation", ["send", "receive"])
def test_teams_sdk_transport_silences_logs_with_root_at_info(
    capsys: pytest.CaptureFixture[str], tmp_path: Path, channel: Channel, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture, operation: str
) -> None:
    monkeypatch.setenv("PYTHON_DOTENV_DISABLED", "1")
    sdk = import_module("microsoft_teams.apps")
    # Simulate the first import, when the SDK's HTTP client logger is absent from the initial snapshot.
    monkeypatch.delitem(logging.Logger.manager.loggerDict, "microsoft_teams.common.http.client")
    monkeypatch.setattr(_teams, "read_secret", lambda *_: VAULT_VALUE)
    namespaces = ("microsoft_teams", "microsoft_teams.apps.fixture", "httpx", "httpx2")
    attempts = []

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
    with caplog.at_level(logging.INFO):
        if operation == "send":
            with _stop_event.registered(tmp_path, account=("codex", "codex-a"), launch_id=LAUNCH, guardian=channel.guardian, repo=_home.repo_key(tmp_path)):
                monkeypatch.setenv("LEGION_LAUNCH_ID", LAUNCH)
                code, result = mcp_call(capsys, "channel_write", "-p", "action", "send", "-p", "text", "reply", home=tmp_path)
                assert (code, result["data"]) == (0, {"ids": ["sent"]}), result
        else:
            assert run_receiver(tmp_path, channel) == _receivers.STOPPED
    assert attempts == [operation]
    assert not [record for record in caplog.records if record.name.split(".")[0] in namespaces]


@pytest.mark.integration
def test_teams_sdk_socket_contract(capsys: pytest.CaptureFixture[str], tmp_path: Path, channel: Channel, monkeypatch: pytest.MonkeyPatch) -> None:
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
        assert text.text_format == "markdown"
        return SimpleNamespace(id="sent")

    reactions = []

    async def put(_client: Any, url: str) -> None:
        reactions.append(url)

    monkeypatch.setattr(import_module("microsoft_teams.common.http").Client, "put", put)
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

    original_start = sdk.App.start
    inspect.signature(sdk.App.send).bind(None, "fixture-conversation", "hello")
    monkeypatch.setattr(sdk.App, "on_message", on_message)
    monkeypatch.setattr(sdk.App, "start", start_app)
    monkeypatch.setattr(sdk.App, "send", example_send)
    monkeypatch.setattr(sdk.SocketModeAdapter, "start", start)
    monkeypatch.setattr(sdk.SocketModeAdapter, "status", property(lambda _: status))
    assert run_receiver(tmp_path, channel) == 0
    assert [(record["id"], record["text"]) for record in queued(tmp_path, channel)] == [("123", "hello")]
    monkeypatch.setenv("LEGION_LAUNCH_ID", LAUNCH)
    with _stop_event.registered(tmp_path, account=("codex", "codex-a"), launch_id=LAUNCH, guardian=channel.guardian, repo=_home.repo_key(tmp_path)):
        code, result = mcp_call(capsys, "channel_write", "-p", "action", "send", "-p", "text", "reply", "-p", "reply_to", "123", "-p", "format", "markdown", home=tmp_path)
        assert (code, result["data"]) == (0, {"ids": ["sent"]}), result
        code, result = mcp_call(capsys, "channel_write", "-p", "action", "react", "-p", "message", "123", "-p", "emoji", "❤️", home=tmp_path)
        assert (code, result["data"]) == (0, {"ids": []}), result
    assert reactions == ["https://smba.trafficmanager.net/teams/v3/conversations/fixture-conversation/activities/123/reactions/heart"]
