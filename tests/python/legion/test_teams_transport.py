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
from types import ModuleType, SimpleNamespace
from typing import Any

import pytest
from click.testing import CliRunner
from lease_fakes import write_lease
from settings_fakes import save_settings
from teams_fakes import write_teams_binding

from legion.cli import main
from legion.core import _home, _settings_io, _stop_event
from legion.core._launch_record import launch_path, publish_launch
from legion.core._run import RunResult
from legion.core._settings_models import Channel, PersonalisationSettings
from legion.services.channels import _bridge, _inbox, _teams

LAUNCH = "a" * 32
VAULT_VALUE = "fixture-secret"


@pytest.fixture
def channel(tmp_path: Path) -> Channel:
    _home.guardian_profile(tmp_path, "keeper").parent.mkdir(parents=True)
    _home.guardian_profile(tmp_path, "keeper").write_text("Fixture", encoding="utf-8")
    settings = PersonalisationSettings.model_validate(
        {
            "schemaVersion": 1,
            "agents": [{"id": "codex-a", "tool": "codex", "configDir": "~/codex"}],
            "channels": [{"id": "chat", "kind": "teams", "target": "fixture-key", "guardian": "keeper"}],
        }
    )
    with _settings_io.writer(tmp_path, require_existing=False):
        _settings_io.save_locked(tmp_path, settings)
    row = settings.channels[0]
    write_teams_binding(tmp_path, row)
    publish_launch(launch_path(tmp_path, LAUNCH), "codex", "codex-a", guardian=row.guardian, repo=tmp_path, channel=row.id)
    return row


class FakeApp:
    def __init__(self, **options: Any) -> None:
        self.options = options
        self.handlers: dict[str, Callable[[Any], None]] = {}
        self.socket_mode = SimpleNamespace(status="idle", events=SimpleNamespace(on=self.handlers.__setitem__))
        self.message: Callable[[Any], Awaitable[None]]
        self.calls: list[tuple[Any, ...]] = []
        self.serve: Callable[[FakeApp], Awaitable[None]] | None = None
        self.response: object = SimpleNamespace(id="confirmation")
        self.send_error = False

    def on_message(self, callback: Callable[[Any], Awaitable[None]]) -> None:
        self.message = callback

    async def start(self, *, port: int) -> None:
        self.calls.append(("start", port))
        assert self.serve is not None
        await self.serve(self)

    async def initialize(self) -> None:
        self.calls.append(("initialize",))

    async def send(self, conversation_id: str, text: Any) -> object:
        self.calls.append(("send", conversation_id, text))
        if self.send_error:
            logging.getLogger("microsoft_teams.apps").error("fixture data %s", VAULT_VALUE)
            raise RuntimeError(VAULT_VALUE)
        return self.response

    async def stop(self) -> None:
        self.calls.append(("stop",))


@pytest.fixture
def sdk(monkeypatch: pytest.MonkeyPatch) -> FakeApp:
    app = FakeApp()
    module = ModuleType("microsoft_teams.apps")
    monkeypatch.setattr(module, "App", lambda **options: _configure(app, options), raising=False)
    monkeypatch.setattr(module, "SocketModeOptions", lambda: SimpleNamespace(geos=("amer", "emea", "apac")), raising=False)
    monkeypatch.setitem(sys.modules, module.__name__, module)
    cloud = ModuleType("microsoft_teams.api.auth.cloud_environment")
    monkeypatch.setattr(cloud, "PUBLIC", "public", raising=False)
    monkeypatch.setitem(sys.modules, cloud.__name__, cloud)
    monkeypatch.setattr(_teams, "read_secret", lambda _home, _channel: VAULT_VALUE)
    return app


def _configure(app: FakeApp, options: dict[str, Any]) -> FakeApp:
    app.options = options
    return app


def activity(**overrides: Any) -> SimpleNamespace:
    return SimpleNamespace(
        activity=SimpleNamespace(
            **(
                {
                    "type": "message",
                    "id": "activity-id",
                    "channel_id": "msteams",
                    "conversation": SimpleNamespace(id="fixture-conversation", tenant_id="fixture-tenant", conversation_type="personal", is_group=False),
                    "from_": SimpleNamespace(aad_object_id="fixture-sender"),
                    "channel_data": None,
                    "text": "  hello\r\nthere  ",
                }
                | overrides
            )
        )
    )


def run_receiver(home: Path, row: Channel, callback: _teams.OnText) -> int:
    with _stop_event.registered(home, account=("codex", "codex-a"), launch_id=LAUNCH, guardian=row.guardian, repo=str(home)):
        return asyncio.run(_teams.run(row.id, home, LAUNCH, callback, home=home))


def test_teams_socket_delivers_once_and_keeps_replies_in_the_bound_chat(tmp_path: Path, channel: Channel, sdk: FakeApp) -> None:
    received = []

    async def deliver(text: str, reply: _teams.Reply) -> None:
        received.append(text)
        await reply("reply")

    async def serve(app: FakeApp) -> None:
        app.socket_mode.status = "ready"
        for geo in app.options["socket_mode"].geos:
            app.handlers["ready"](SimpleNamespace(geo=geo))
        await app.message(activity())
        await app.message(activity())

    sdk.serve = serve
    assert run_receiver(tmp_path, channel, deliver) == 0
    assert received == ["hello\nthere"]
    assert sdk.calls[1] == ("send", "fixture-conversation", "reply")


def test_teams_bridge_delivers_verified_text_and_nudges_codex(tmp_path: Path, channel: Channel, sdk: FakeApp, monkeypatch: pytest.MonkeyPatch) -> None:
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
        await app.message(activity(from_=SimpleNamespace(aad_object_id="wrong-sender")))
        await app.message(activity(service_url="https://wrong.invalid"))
        await app.message(activity())

    sdk.serve = serve
    monkeypatch.setattr(_inbox, "run_command", queue)
    runner = CliRunner()
    words = ["--home", str(tmp_path), "teams", "bridge"]
    assert "Internal" in runner.invoke(main, [*words, "--help"]).output
    with _stop_event.registered(tmp_path, account=("codex", "codex-a"), launch_id=LAUNCH, guardian=channel.guardian, repo=str(tmp_path)):
        result = runner.invoke(main, [*words, "--channel", channel.id, "--repo", str(tmp_path), "--launch", LAUNCH])
    assert result.exit_code == 0, result.output
    [file] = _home.inbox_root(tmp_path).glob("*/new/*.json")
    message = json.loads(file.read_bytes())
    assert message == {"from": "teams", "text": "hello\nthere", "at": message["at"]}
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


@pytest.mark.parametrize(
    "case",
    [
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
    ],
)
def test_teams_socket_refuses_unbound_activities(tmp_path: Path, channel: Channel, sdk: FakeApp, case: dict[str, Any]) -> None:
    async def serve(app: FakeApp) -> None:
        await app.message(activity(**case))

    async def unexpected(_text: str, _reply: _teams.Reply) -> None:
        pytest.fail("unbound activity reached the delivery callback")

    sdk.serve = serve
    assert run_receiver(tmp_path, channel, unexpected) == 0
    assert all(call[0] != "send" for call in sdk.calls)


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

    async def unexpected(_text: str, _reply: _teams.Reply) -> None:
        pytest.fail("unexpected activity")

    sdk.serve = serve
    with pytest.raises(asyncio.CancelledError):
        run_receiver(tmp_path, channel, unexpected)
    assert sdk.calls[-1] == ("stop",)
    assert not (folder / "bridge.pid").exists()
    assert _teams.receiver_status(tmp_path, channel.id, LAUNCH) == (False, "stopped")


def test_teams_socket_checks_claim_before_vault_and_again_before_delivery(tmp_path: Path, channel: Channel, sdk: FakeApp, monkeypatch: pytest.MonkeyPatch) -> None:
    pid_file = _teams.folder(tmp_path, channel.id) / "bridge.pid"
    reads = []

    def secret(_home: Path, channel_id: str) -> str:
        reads.append(channel_id)
        return VAULT_VALUE

    monkeypatch.setattr(_teams, "read_secret", secret)

    async def unexpected(_text: str, _reply: _teams.Reply) -> None:
        pytest.fail("claim was lost before delivery")

    pid_file.write_text(str(os.getpid()), encoding="ascii")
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

    def callback(_text: str, _reply: _teams.Reply) -> None:
        pytest.fail("failed socket delivered a message")

    sdk.serve = serve
    assert run_receiver(tmp_path, channel, callback) == 1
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
    assert run_receiver(tmp_path, channel, lambda *_: pytest.fail("unexpected activity")) == _bridge.REFUSED
    assert cancelled
    assert sdk.calls == [("start", 3978), ("stop",)]
    folder = _teams.folder(tmp_path, channel.id)
    assert not (folder / "bridge.pid").exists()
    assert not (folder / "health.json").exists()
    assert capsys.readouterr().err == "Teams receiver lost socket authorization. Repair the channel with legion --pair chat --kind teams\n"


@pytest.mark.parametrize("change", ["missing", "wrong-account", "wrong-tool", "wrong-repo", "console-only", "foreign-owner", "wrong-channel"])
def test_teams_socket_checks_the_launch_before_opening_the_vault(tmp_path: Path, channel: Channel, sdk: FakeApp, monkeypatch: pytest.MonkeyPatch, change: str) -> None:
    monkeypatch.setattr(_teams, "read_secret", lambda *_: pytest.fail("refused launch tried opening the vault"))
    publish_launch(
        launch_path(tmp_path, LAUNCH),
        "claude" if change == "wrong-tool" else "codex",
        "other" if change == "wrong-account" else "codex-a",
        guardian="other" if change == "foreign-owner" else channel.guardian,
        repo=tmp_path / "other" if change == "wrong-repo" else tmp_path,
        channel={"console-only": "", "wrong-channel": "other"}.get(change, channel.id),
    )

    def callback(_text: str, _reply: _teams.Reply) -> None:
        pytest.fail("refused launch delivered a message")

    if change == "missing":
        assert asyncio.run(_teams.run(channel.id, tmp_path, LAUNCH, callback, home=tmp_path)) == _bridge.REFUSED
    else:
        assert run_receiver(tmp_path, channel, callback) == _bridge.REFUSED
    assert not sdk.calls


def test_teams_socket_rechecks_ownership_for_delayed_delivery_and_reply(tmp_path: Path, channel: Channel, sdk: FakeApp) -> None:
    received = []

    async def deliver(text: str, reply: _teams.Reply) -> None:
        received.append(text)
        publish_launch(launch_path(tmp_path, LAUNCH), "codex", "codex-a", guardian=channel.guardian, repo=tmp_path, channel="")
        with pytest.raises(_teams.TeamsError, match="active launch"):
            await reply("reply")

    async def serve(app: FakeApp) -> None:
        await app.message(activity())
        await app.message(activity(id="next"))

    sdk.serve = serve
    assert run_receiver(tmp_path, channel, deliver) == _bridge.REFUSED
    assert received == ["hello\nthere"]
    assert all(call[0] != "send" for call in sdk.calls)


@pytest.mark.parametrize("path", ["event", "message", "reply"])
def test_teams_socket_stops_serving_when_ownership_is_lost(tmp_path: Path, channel: Channel, sdk: FakeApp, path: str) -> None:
    def lose_ownership() -> None:
        publish_launch(launch_path(tmp_path, LAUNCH), "codex", "codex-a", guardian=channel.guardian, repo=tmp_path, channel="")

    async def deliver(_text: str, reply: _teams.Reply) -> None:
        assert path == "reply"
        lose_ownership()
        with pytest.raises(_teams.TeamsError, match="active launch"):
            await reply("no longer authorized")

    async def serve(app: FakeApp) -> None:
        if path != "reply":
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
    assert run_receiver(tmp_path, channel, deliver) == _bridge.REFUSED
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

    def unexpected(_text: str, _reply: _teams.Reply) -> None:
        pytest.fail("unexpected activity")

    sdk.serve = first_run
    assert run_receiver(tmp_path, channel, unexpected) == _bridge.STOPPED
    assert _teams.receiver_status(tmp_path, channel.id, LAUNCH) == (False, "stopped")
    sdk.serve = restart
    assert run_receiver(tmp_path, channel, unexpected) == _bridge.STOPPED


@pytest.mark.parametrize("changed", ["claim", "record"])
def test_teams_socket_only_cleans_up_health_it_owns(tmp_path: Path, channel: Channel, sdk: FakeApp, changed: str) -> None:
    folder = _teams.folder(tmp_path, channel.id)
    record = folder / "health.json"

    async def serve(app: FakeApp) -> None:
        app.socket_mode.status = "ready"
        app.handlers["ready"](SimpleNamespace(geo=app.options["socket_mode"].geos[0]))
        assert _teams.receiver_status(tmp_path, channel.id, LAUNCH) == (True, "ready")
        if changed == "claim":
            (folder / "bridge.pid").unlink()
        else:
            data = json.loads(record.read_bytes())
            data["launch"] = "b" * 32
            record.write_text(json.dumps(data), encoding="utf-8")

    sdk.serve = serve
    assert run_receiver(tmp_path, channel, lambda *_: pytest.fail("unexpected activity")) == _bridge.STOPPED
    assert record.is_file()
    assert not (folder / "bridge.pid").exists()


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

    def unexpected(_text: str, _reply: _teams.Reply) -> None:
        pytest.fail("unexpected activity")

    sdk.serve = serve
    assert run_receiver(tmp_path, channel, unexpected) == _bridge.STOPPED


def test_teams_send_cli_authorizes_and_requires_confirmation(tmp_path: Path, channel: Channel, sdk: FakeApp, caplog: pytest.LogCaptureFixture, monkeypatch: pytest.MonkeyPatch) -> None:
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
    assert runner.invoke(main, words, input="hello").exit_code == 1
    assert not reads
    with _stop_event.registered(tmp_path, account=("codex", "codex-a"), launch_id=LAUNCH, guardian=channel.guardian, repo=str(tmp_path)):
        assert runner.invoke(main, words, input=b"\xff").exit_code == 1
        assert not reads
        assert not sdk.calls
        assert runner.invoke(main, words, input="snowman \u2603\n".encode()).exit_code == 0
        assert reads == [channel.id]
        assert sdk.calls == [("initialize",), ("send", "fixture-conversation", "snowman \u2603\n")]
        assert sdk.options["service_url"] == "https://smba.trafficmanager.net/teams"
        assert sdk.options["client_secret"] == VAULT_VALUE
        sdk.response = SimpleNamespace(id="")
        assert runner.invoke(main, words, input="hello").exit_code == 1
        sdk.send_error = True
        with caplog.at_level(logging.DEBUG, logger="microsoft_teams.apps"):
            refused = runner.invoke(main, words, input="hello")
    assert refused.exit_code == 1
    assert "Teams send" in refused.output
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
            with _stop_event.registered(tmp_path, account=("codex", "codex-a"), launch_id=LAUNCH, guardian=channel.guardian, repo=str(tmp_path)):
                assert _teams.send(channel.id, "reply", home=tmp_path, launch=(tmp_path, LAUNCH)) == 0
        else:
            assert run_receiver(tmp_path, channel, lambda *_: pytest.fail("unexpected activity")) == _bridge.STOPPED
    assert attempts == [operation]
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
    received = []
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

    async def deliver(text: str, reply: _teams.Reply) -> None:
        received.append(text)
        await reply("reply")

    original_start = sdk.App.start
    inspect.signature(sdk.App.send).bind(None, "fixture-conversation", "hello")
    monkeypatch.setattr(sdk.App, "on_message", on_message)
    monkeypatch.setattr(sdk.App, "start", start_app)
    monkeypatch.setattr(sdk.App, "send", example_send)
    monkeypatch.setattr(sdk.SocketModeAdapter, "start", start)
    monkeypatch.setattr(sdk.SocketModeAdapter, "status", property(lambda _: status))
    assert run_receiver(tmp_path, channel, deliver) == 0
    assert received == ["hello"]
