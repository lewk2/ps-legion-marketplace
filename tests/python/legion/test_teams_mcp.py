from __future__ import annotations

import asyncio
import json
import os
import subprocess
import sys
import threading
import time
from collections.abc import Iterator
from concurrent.futures import Future, ThreadPoolExecutor
from contextlib import AbstractContextManager, contextmanager, nullcontext
from pathlib import Path
from queue import Queue
from types import SimpleNamespace
from typing import IO, Any, TextIO

import pytest
import teams_fakes
from click.testing import CliRunner
from teams_fakes import (
    LAUNCH,
    FakeApp,
    activity,
    bind_launch,
)

from waiting import eventually

from legion.cli import main
from legion.core import (
    _home,
    _stop_event,
)
from legion.core._launch_record import launch_path
from legion.services.channels import _bridge, _inbox, _teams

sdk = teams_fakes.sdk

OTHER_LAUNCH = "b" * 32
TIMEOUT = 5
CHANNEL_CAPABILITIES = {"experimental": {"claude/channel": {}}, "tools": {"listChanged": False}}
INSTRUCTIONS = "Teams messages arrive as channel events. Answer in the verified chat with the reply tool."
REPLY_SCHEMA = {"type": "object", "properties": {"text": {"type": "string"}}, "required": ["text"], "additionalProperties": False}


class Peer:
    def __init__(self, requests: IO[str], responses: IO[str]) -> None:
        self.requests = requests
        self.frames: Queue[str] = Queue()

        def read() -> None:
            for line in responses:
                self.frames.put(line)
            self.frames.put("")

        self.reader = threading.Thread(target=read, daemon=True)
        self.reader.start()
        self.next_id = 0

    def send(self, method: str, params: dict[str, Any] | None = None, *, request: bool = True) -> None:
        frame: dict[str, Any] = {"jsonrpc": "2.0", "method": method}
        if request:
            self.next_id += 1
            frame["id"] = self.next_id
        if params is not None:
            frame["params"] = params
        self.requests.write(json.dumps(frame) + "\n")
        self.requests.flush()

    def receive(self) -> dict[str, Any]:
        line = self.frames.get(timeout=TIMEOUT)
        assert line, "MCP stdio closed before the expected frame"
        return json.loads(line)

    def request(self, method: str, params: dict[str, Any] | None = None) -> dict[str, Any]:
        self.send(method, params, request=True)
        frame = self.receive()
        assert frame["id"] == self.next_id, frame
        return frame

    def initialize(self) -> dict[str, Any]:
        frame = self.request("initialize", {"protocolVersion": "2026-07-28", "clientInfo": {"name": "fixture-claude", "version": "1"}, "capabilities": {}})
        return frame["result"]

    def initialized(self) -> None:
        self.send("notifications/initialized", request=False)

    def reply(self, text: str, **extra: str) -> dict[str, Any]:
        return self.request("tools/call", {"name": "reply", "arguments": {"text": text, **extra}})["result"]

    def close(self) -> None:
        self.requests.close()

    def expect_eof(self) -> None:
        line = self.frames.get(timeout=TIMEOUT)
        if line:
            pytest.fail(f"Unexpected MCP frame before EOF: {json.loads(line)}")


def pipe() -> tuple[TextIO, TextIO]:
    read, write = os.pipe()
    return os.fdopen(read, "r", encoding="utf-8"), os.fdopen(write, "w", encoding="utf-8")


@contextmanager
def local_peer(monkeypatch: pytest.MonkeyPatch, args: list[str] | None = None) -> Iterator[Peer]:
    requests, request_writer = pipe()
    responses, response_writer = pipe()
    saved_stdout = os.dup(1)
    try:
        with requests, request_writer, responses, response_writer, monkeypatch.context() as patch, ThreadPoolExecutor(max_workers=1) as executor:
            patch.setattr(sys, "stdin", requests)
            patch.setattr(sys, "stdout", response_writer)
            os.dup2(response_writer.fileno(), 1)
            peer = Peer(request_writer, responses)
            command = executor.submit(main.main, args or ["teams", "channel"], standalone_mode=False)
            try:
                yield peer
            finally:
                peer.close()
                try:
                    assert command.result(timeout=TIMEOUT) == 0
                finally:
                    os.dup2(saved_stdout, 1)
                    response_writer.close()
                    peer.reader.join(TIMEOUT)
    finally:
        os.close(saved_stdout)


@pytest.fixture
def session(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> tuple[Path, Path]:
    home, repo, cwd = (tmp_path / name for name in ("legion-home", "project", "unrelated"))
    for folder in (home, repo, cwd):
        folder.mkdir()
    monkeypatch.setenv("LEGION_HOME", str(home))
    monkeypatch.setenv("LEGION_LAUNCH_ID", LAUNCH)
    monkeypatch.chdir(cwd)
    return home, repo


def registration(home: Path, repo: Path) -> AbstractContextManager[None]:
    return _stop_event.registered(home, account=("claude", "claude-a"), launch_id=LAUNCH, guardian="keeper", repo=_home.repo_key(repo))


def assert_empty(peer: Peer, initialized: dict[str, Any]) -> None:
    assert initialized["capabilities"] == {}
    assert "instructions" not in initialized
    peer.initialized()
    assert peer.request("ping")["result"] == {}
    assert peer.request("tools/list")["error"]["code"] == -32601


@pytest.mark.parametrize("case", ["direct", "malformed", "member-role", "member-task", "unsafe-receipt", "receipt-only"])
def test_ineligible_worker_initializes_empty_without_teams_access(case: str, session: tuple[Path, Path], monkeypatch: pytest.MonkeyPatch, request: pytest.FixtureRequest) -> None:
    home, repo = session
    bind_launch(home, repo, tool="claude")
    if case == "direct":
        monkeypatch.delenv("LEGION_LAUNCH_ID")
    elif case == "unsafe-receipt":
        path = launch_path(home, LAUNCH)
        target = path.rename(path.with_suffix(".other"))
        try:
            path.symlink_to(target)
        except OSError as error:
            if sys.platform == "win32" and error.winerror == 1314:
                pytest.skip("Windows user does not have symlink privileges")
            raise
    elif case != "receipt-only":
        name, value = {
            "malformed": ("LEGION_LAUNCH_ID", "../fixture"),
            "member-role": ("LEGION_ROLE", "member"),
            "member-task": ("LEGION_TASK", "fixture-task"),
        }[case]
        monkeypatch.setenv(name, value)
    register = nullcontext() if case == "receipt-only" else registration(home, repo)

    def check_open(self: Path, *args: Any, **kwargs: Any) -> Any:
        if self == _home.settings_path(home):
            settings_reads.append(self)
        return real_open(self, *args, **kwargs)

    settings_reads: list[Path] = []
    real_open = Path.open
    monkeypatch.setattr(Path, "open", check_open)
    monkeypatch.setattr(_teams, "read_secret", lambda *_: pytest.fail("ineligible worker accessed the vault"))
    optional_modules = ("microsoft_teams", "keyring")
    for name in list(sys.modules):
        if name.split(".")[0] in optional_modules:
            monkeypatch.delitem(sys.modules, name)
    loaded_modules = set(sys.modules)
    with register:
        before = set(home.rglob("*"))
        if case == "direct":
            assert "Internal Claude channel for verified Teams messages" in CliRunner().invoke(main, ["teams", "channel", "--help"]).output
            assert CliRunner().invoke(main, ["teams", "channel", "--channel", "chat"]).exit_code == 2
        if case in {"member-role", "member-task"}:
            result = CliRunner().invoke(main, ["teams", "channel"])
            assert result.exit_code == 1
            assert result.stderr == "Error: Legion members cannot run legion commands\n"
        else:
            start = time.monotonic()
            with local_peer(monkeypatch) as peer:
                initialized = peer.initialize()
                elapsed = time.monotonic() - start
                assert_empty(peer, initialized)
            peer.expect_eof()
            if case == "direct":
                request.node.user_properties.append(("teams_inert_seconds", elapsed))
        assert set(home.rglob("*")) == before
    assert not any(name.split(".")[0] in optional_modules for name in sys.modules)
    assert "legion.mcp.server" not in sys.modules.keys() - loaded_modules
    if case in {"direct", "malformed", "member-role", "member-task"}:
        assert settings_reads == []
    if case == "direct":
        start = time.monotonic()
        with local_peer(monkeypatch, ["--home", str(home), "mcp"]) as strategy:
            assert "tools" in strategy.initialize()["capabilities"]
            baseline = time.monotonic() - start
        request.node.user_properties.append(("legion_mcp_seconds", baseline))


@pytest.mark.parametrize("winner", ["maintenance", "codex", "claude"])
def test_competing_worker_initializes_empty_and_preserves_winner(winner: str, session: tuple[Path, Path], monkeypatch: pytest.MonkeyPatch, capfd: pytest.CaptureFixture[str]) -> None:
    home, repo = session
    row = bind_launch(home, repo, tool="claude")
    folder = _teams.folder(home, row.id)
    tool = "claude" if winner == "claude" else "codex"
    claim = _teams.claim_receiver(home, "chat", tool)
    assert claim is not None
    assert claim == folder / ("bot.pid" if tool == "claude" else "bridge.pid")
    health = folder / "health.json"
    state = None
    if winner != "maintenance":
        state = json.dumps({"launch": LAUNCH if winner == "claude" else OTHER_LAUNCH, "pid": os.getpid(), "state": "ready"}).encode("utf-8")
        health.write_bytes(state)
    monkeypatch.setattr(_teams, "read_secret", lambda *_: pytest.fail("competing worker accessed the vault"))
    with registration(home, repo), local_peer(monkeypatch) as peer:
        assert_empty(peer, peer.initialize())
    assert capfd.readouterr().err == "Teams receiver claim is already held\n"
    assert claim.read_text(encoding="ascii") == str(os.getpid())
    assert (health.read_bytes() if health.is_file() else None) == state
    assert list(folder.glob("*.pid")) == [claim]


class LiveSocket:
    def __init__(self, sdk: FakeApp) -> None:
        self.sdk = sdk
        self.started: Future[asyncio.AbstractEventLoop] = Future()
        self.stopped = threading.Event()
        sdk.serve = self.serve
        self.original_stop = sdk.stop
        sdk.stop = self.stop

    async def serve(self, app: FakeApp) -> None:
        app.socket_mode.status = "ready"
        app.handlers["ready"](SimpleNamespace())
        self.started.set_result(asyncio.get_running_loop())
        await asyncio.Event().wait()

    async def stop(self) -> None:
        await self.original_stop()
        self.stopped.set()

    def message(self, **fields: Any) -> None:
        async def deliver() -> None:
            await self.sdk.message(activity(**fields))

        loop = self.started.result(TIMEOUT)
        asyncio.run_coroutine_threadsafe(deliver(), loop).result(TIMEOUT)


def assert_confirmation(result: dict[str, Any]) -> None:
    assert result["isError"] is False, result
    assert result["content"] == [{"type": "text", "text": "Teams confirmed delivery."}]


def assert_tool_error(result: dict[str, Any], message: str) -> None:
    assert result["isError"] is True
    assert result["content"] == [{"type": "text", "text": message}]


def notification(text: str) -> dict[str, Any]:
    return {"jsonrpc": "2.0", "method": "notifications/claude/channel", "params": {"content": text}}


def test_reply_validates_arguments_and_can_send_before_a_dm(session: tuple[Path, Path], monkeypatch: pytest.MonkeyPatch, sdk: FakeApp) -> None:
    home, repo = session
    bind_launch(home, repo, tool="claude")
    with registration(home, repo):
        live = LiveSocket(sdk)
        with local_peer(monkeypatch) as peer:
            peer.initialize()
            peer.initialized()
            live.started.result(TIMEOUT)
            assert_tool_error(peer.reply(" \t"), "Teams reply requires message text")
            assert_tool_error(peer.reply("hello", destination="other-chat"), "Teams reply accepts only a text string")
            assert_confirmation(peer.reply("before any DM"))
            live.message(text="first session DM")
        restarted = LiveSocket(sdk)
        with local_peer(monkeypatch) as peer:
            peer.initialize()
            peer.initialized()
            restarted.started.result(TIMEOUT)
            assert_confirmation(peer.reply("after restart"))
    assert [call for call in sdk.calls if call[0] == "send"] == [
        ("send", "fixture-conversation", "before any DM"),
        ("send", "fixture-conversation", "after restart"),
    ]


def test_reply_snapshots_quote_and_requires_confirmation(session: tuple[Path, Path], monkeypatch: pytest.MonkeyPatch, sdk: FakeApp) -> None:
    home, repo = session
    bind_launch(home, repo, tool="claude")
    live = LiveSocket(sdk)
    sending = threading.Event()
    release = asyncio.Event()
    send = sdk.send

    async def delayed(conversation_id: str, text: Any) -> object:
        confirmation = await send(conversation_id, text)
        sending.set()
        await release.wait()
        return confirmation

    sdk.send = delayed
    with registration(home, repo), local_peer(monkeypatch) as peer:
        peer.initialize()
        peer.initialized()
        loop = live.started.result(TIMEOUT)
        live.message(id="first", text="first DM")
        assert peer.receive() == notification("first DM")
        sdk.response = SimpleNamespace(id="")
        peer.send("tools/call", {"name": "reply", "arguments": {"text": "one attempt"}})
        assert sending.wait(TIMEOUT)
        live.message(id="second", text="second DM")
        assert peer.receive() == notification("second DM")
        loop.call_soon_threadsafe(release.set)
        assert_tool_error(peer.receive()["result"], "Teams send did not confirm message delivery")
        assert [call for call in sdk.calls if call[0] == "send"] == [("send", "fixture-conversation", "> first DM\n\none attempt")]


def test_reply_confirms_delivery_if_receiver_stops_during_send(session: tuple[Path, Path], monkeypatch: pytest.MonkeyPatch, sdk: FakeApp) -> None:
    home, repo = session
    bind_launch(home, repo, tool="claude")
    live = LiveSocket(sdk)
    sending = threading.Event()
    release = asyncio.Event()
    send = sdk.send

    async def delayed(conversation_id: str, text: Any) -> object:
        confirmation = await send(conversation_id, text)
        sending.set()
        await release.wait()
        return confirmation

    sdk.send = delayed
    with registration(home, repo), local_peer(monkeypatch) as peer:
        peer.initialize()
        peer.initialized()
        loop = live.started.result(TIMEOUT)
        peer.send("tools/call", {"name": "reply", "arguments": {"text": "one attempt"}})
        assert sending.wait(TIMEOUT)
        loop.call_soon_threadsafe(sdk.handlers["disconnected"], SimpleNamespace(terminal=True))
        assert live.stopped.wait(TIMEOUT)
        loop.call_soon_threadsafe(release.set)
        assert_confirmation(peer.receive()["result"])
    assert [call for call in sdk.calls if call[0] == "send"] == [("send", "fixture-conversation", "one attempt")]


@pytest.mark.parametrize("loss", ["claim", "registration", "stop", "terminal"])
def test_idle_worker_losing_claim_or_registration_disables_reply(loss: str, session: tuple[Path, Path], monkeypatch: pytest.MonkeyPatch, sdk: FakeApp) -> None:
    home, repo = session
    row = bind_launch(home, repo, tool="claude")
    folder = _teams.folder(home, row.id)
    live = LiveSocket(sdk)
    clock = asyncio.Event()
    waiting = threading.Event()
    sleep = asyncio.sleep

    async def controlled_sleep(delay: float) -> None:
        if delay == 1:
            waiting.set()
            await clock.wait()
            clock.clear()
        else:
            await sleep(delay)

    monkeypatch.setattr(asyncio, "sleep", controlled_sleep)
    claim = folder / "bot.pid"
    health = folder / "health.json"
    replacement = b'{"launch":"replacement","pid":1,"state":"ready"}'
    with registration(home, repo), local_peer(monkeypatch) as peer:
        peer.initialize()
        peer.initialized()
        loop = live.started.result(TIMEOUT)
        assert _teams.receiver_status(home, "chat", LAUNCH) == (True, "ready")
        assert waiting.wait(TIMEOUT)
        if loss == "claim":
            claim.write_text("1", encoding="ascii")
        elif loss == "registration":
            (_home.run_folder(home) / f"{os.getpid()}.pid").unlink()
        elif loss == "stop":
            _stop_event.raise_stop(home)
        else:
            loop.call_soon_threadsafe(sdk.handlers["disconnected"], SimpleNamespace(terminal=True, error=ValueError("sensitive fixture")))
        if loss == "claim":
            health.write_bytes(replacement)
        loop.call_soon_threadsafe(clock.set)
        assert live.stopped.wait(TIMEOUT)
        assert_tool_error(peer.reply("too late"), "Teams receiver is unavailable")
    assert all(call[0] != "send" for call in sdk.calls)
    if loss == "claim":
        assert claim.read_text(encoding="ascii") == "1"
        assert health.read_bytes() == replacement
    else:
        assert not claim.exists()
        assert not health.exists()


@pytest.mark.integration
def test_claude_teams_stdio_round_trip(session: tuple[Path, Path], tmp_path: Path, request: pytest.FixtureRequest) -> None:
    home, repo = session
    row = bind_launch(home, repo, tool="claude")
    folder = _teams.folder(home, row.id)
    fixture = tmp_path / "sdk"
    fixture.mkdir()
    child = Path(__file__).with_name("teams_mcp_child.py").resolve()
    diagnostics = fixture / "stderr"
    with (
        registration(home, repo),
        diagnostics.open("wb") as stderr,
        subprocess.Popen([sys.executable, str(child), str(fixture)], stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=stderr, cwd=Path.cwd(), encoding="utf-8") as process,
    ):
        assert process.stdin is not None
        assert process.stdout is not None
        peer = Peer(process.stdin, process.stdout)
        try:
            started = time.monotonic()
            result = peer.initialize()
            elapsed = time.monotonic() - started
            assert result["protocolVersion"] == "2025-11-25"
            assert result["capabilities"] == CHANNEL_CAPABILITIES
            assert result["instructions"] == INSTRUCTIONS
            assert not (fixture / "ready").exists()
            assert not (fixture / "vault").exists()
            # Windows virtual environments can run the worker through a launcher with its own PID.
            worker_pid = int((fixture / "worker.pid").read_text(encoding="ascii"))
            assert _bridge.live_pid_file(folder / "bot.pid", home) == worker_pid
            peer.initialized()
            expected_tools = peer.request("tools/list")["result"]["tools"]
            [reply] = expected_tools
            assert (reply["name"], reply["inputSchema"]) == ("reply", REPLY_SCHEMA)
            eventually((fixture / "ready").is_file, "Teams fixture to signal readiness", timeout=TIMEOUT)
            assert _teams.receiver_status(home, "chat", LAUNCH) == (True, "ready")
            (fixture / "dm").touch()
            assert peer.receive() == notification("Hello from Teams")
            assert_confirmation(peer.reply("Hello back ☃"))
            assert_tool_error(peer.reply("trigger fixture error"), "Teams send failed for message delivery")
            assert json.loads((fixture / "sent.json").read_bytes()) == ["fixture-conversation", '<quoted messageId="123"/> Hello back ☃']
            peer.close()
            assert process.wait(timeout=TIMEOUT) == 0
            peer.expect_eof()
        finally:
            if process.poll() is None:
                peer.close()
                process.kill()
                process.wait(timeout=TIMEOUT)
            peer.reader.join(TIMEOUT)

    assert (fixture / "stopped").is_file()
    assert not (folder / "bot.pid").exists()
    assert not (folder / "health.json").exists()
    assert not _inbox.has_pending("keeper", home)
    assert "sensitive fixture" not in diagnostics.read_text(encoding="utf-8")
    request.node.user_properties.append(("teams_stdio_initialize_seconds", elapsed))
