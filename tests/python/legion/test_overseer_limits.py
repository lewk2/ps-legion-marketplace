import json
import sys
import time
from datetime import UTC, datetime, timedelta
from pathlib import Path
from threading import Barrier

import anyio
import pytest
from cli_runner import run
from dispatch_fakes import reserve
from launch_fakes import register_launch
from mcp.shared.memory import create_connected_server_and_client_session
from mcp.types import TextContent

from legion.core._home import settings_path
from legion.core._run import RunResult
from legion.mcp.server import build
from legion.services import limits, workers
from legion.services.accounts._launch import LaunchResult
from legion.services.dispatch import _journal
from legion.services.dispatch._admit import fingerprint
from legion.services.limits.limit_probes import LimitRow, Measurement


@pytest.fixture
def overseer(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> tuple[Path, Path]:
    repo, home = tmp_path / "repo", tmp_path / "home"
    settings = settings_path(home)
    settings.parent.mkdir(parents=True)
    settings.write_text(
        json.dumps(
            {
                "schemaVersion": 1,
                "agents": [
                    {"id": "codex-a", "tool": "codex", "configDir": "~/codex-a", "command": sys.executable},
                    {"id": "claude-a", "tool": "claude", "configDir": "~/claude-a", "command": sys.executable},
                    {"id": "claude-guest", "tool": "claude", "configDir": "~/claude-guest", "worker": "container"},
                ],
                "channels": [],
            }
        ),
        encoding="utf-8",
    )
    launch = register_launch(home, "codex", "codex-a", repo=repo)
    monkeypatch.setenv("LEGION_LAUNCH_ID", launch)
    monkeypatch.setenv("CODEX_THREAD_ID", "holder-thread")
    monkeypatch.setenv("LEGION_HOME", str(home))
    monkeypatch.setattr("legion.services.repository._repository.run_command", lambda *_args: RunResult(exit_code=0, output=str(repo), error="", timed_out=False))
    return repo, home


def test_takeover_limits_refresh_at_five_minutes(overseer: tuple[Path, Path], monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]) -> None:
    repo, _ = overseer
    observed = datetime(2026, 12, 12, tzinfo=UTC).timestamp()
    now = observed
    probes: list[str] = []
    refresh_started = Barrier(2, timeout=5)

    def probe(tool: str, *_args: object) -> Measurement:
        probes.append(tool)
        if now > observed:
            refresh_started.wait()  # wait-ok: both stale probes must start before either can return
        return Measurement([LimitRow(window="weekly", used="15%" if now == observed else "85%")], now, {})

    monkeypatch.setattr(time, "time", lambda: now)
    monkeypatch.setattr(limits, "probe", probe)
    command = ["mcp", "status", "-p", "view", "takeover", "-p", "repo", str(repo)]
    assert run(command) == 0
    output = capsys.readouterr()
    assert sorted(output.err.splitlines()) == ["Checking limits for claude-a...", "Checking limits for codex-a..."]
    answer = json.loads(output.out)
    first = answer.pop("data")["limits"]
    assert answer == {"ok": True, "warnings": [], "error": None}
    assert len(first) == 2
    assert first[0].startswith("codex-a: weekly 85% left")
    assert first[1].startswith("claude-a: weekly 85% left")
    assert sorted(probes) == ["claude", "codex"]

    now = observed + 299.999
    assert run(command) == 0
    assert json.loads(capsys.readouterr().out)["data"]["limits"] == first
    assert sorted(probes) == ["claude", "codex"]

    now = observed + 300
    assert run(command) == 0
    refreshed = json.loads(capsys.readouterr().out)["data"]["limits"]
    assert refreshed[0].startswith("codex-a: weekly 15% left")
    assert refreshed[1].startswith("claude-a: weekly 15% left")
    assert sorted(probes) == ["claude", "claude", "codex", "codex"]


def test_signin_refreshes_only_that_accounts_reading(overseer: tuple[Path, Path], monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]) -> None:
    repo, home = overseer
    now = datetime(2026, 12, 12, tzinfo=UTC).timestamp()
    used = "15%"
    probes: list[str] = []

    def probe(tool: str, *_args: object) -> Measurement:
        probes.append(tool)
        return Measurement([LimitRow(window="weekly", used=used)], now, {})

    monkeypatch.setattr(time, "time", lambda: now)
    monkeypatch.setattr(limits, "probe", probe)
    monkeypatch.setattr("legion.services.accounts._launch.run_account_result", lambda *_: LaunchResult(code=0, session_id=None, stop_reason=None))
    brief = ["mcp", "status", "-p", "view", "takeover", "-p", "repo", str(repo)]
    assert run(brief) == 0
    output = capsys.readouterr()
    assert sorted(output.err.splitlines()) == ["Checking limits for claude-a...", "Checking limits for codex-a..."]
    assert json.loads(output.out)["data"]["limits"] == ["codex-a: weekly 85% left", "claude-a: weekly 85% left"]
    probes.clear()

    used = "75%"
    assert run(["--home", str(home), "account", "signin", "claude-a"]) == 0
    capsys.readouterr()
    assert run(brief) == 0
    output = capsys.readouterr()
    assert output.err == "Checking limits for claude-a...\n"
    assert json.loads(output.out)["data"]["limits"] == ["codex-a: weekly 85% left", "claude-a: weekly 25% left (low)"]
    assert probes == ["claude"]


def finish_dispatch(repo: Path, home: Path, *, account: str = "claude-a", launch: dict[str, object] | None = None) -> None:
    assert reserve(home, "finished", repo=repo, account=account, launch=launch)
    assert _journal.claim(home, "finished", 1, 1)
    assert _journal.finish(home, "finished", 1, "done", exit_code=0)


def test_close_limits_are_shared_with_the_takeover_brief(overseer: tuple[Path, Path], monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]) -> None:
    repo, home = overseer
    now = datetime(2026, 12, 12, tzinfo=UTC)
    finish_dispatch(repo, home)
    probes: list[str] = []

    def probe(tool: str, *_args: object) -> Measurement:
        probes.append(tool)
        if tool == "codex":
            return Measurement([], now.timestamp(), {}, unlimited=True)
        rows = [
            LimitRow(window="low-window", used="71%", reset_at=now + timedelta(hours=1)),
            LimitRow(window="at-low-threshold", used="70%"),
            LimitRow(window="expiring-window", used="49%", reset_at=now + timedelta(hours=24)),
            LimitRow(window="at-unused-threshold", used="50%", reset_at=now + timedelta(hours=1)),
            LimitRow(window="later-window", used="20%", reset_at=now + timedelta(hours=24, seconds=1)),
            LimitRow(window="past-window", used="20%", reset_at=now - timedelta(seconds=1)),
        ]
        return Measurement(rows, now.timestamp(), {})

    monkeypatch.setattr(time, "time", now.timestamp)
    monkeypatch.setattr(limits, "probe", probe)
    assert run(["mcp", "dispatch", "-p", "action", "close", "-p", "id", "finished"]) == 0
    output = capsys.readouterr()
    assert output.err == "Checking limits for claude-a...\n"
    closed, row = json.loads(output.out)["data"].splitlines()
    assert closed == "closed: dispatch finished"
    assert "low-window 29% left (resets 2026-12-12 01:00:00+00:00, low)" in row
    assert "at-low-threshold 30% left |" in row
    assert "expiring-window 51% left (resets 2026-12-13 00:00:00+00:00, expiring unused)" in row
    assert row.count(", low)") == row.count("expiring unused") == 1
    assert probes == ["claude"]

    async def check() -> None:
        async with create_connected_server_and_client_session(build(home)) as session:
            meta = {"threadId": "holder-thread"}
            result = await session.call_tool("dispatch", {"action": "close", "id": "finished"}, meta=meta)
            assert not result.isError
            assert result.content == [TextContent(type="text", text=f"skip: dispatch finished (already closed)\n{row}")]
            brief = await session.call_tool("status", {"view": "takeover", "repo": str(repo)}, meta=meta)
            assert not brief.isError
            assert brief.structuredContent is not None
            assert brief.structuredContent["result"]["limits"] == ["codex-a: unlimited", row]

    anyio.run(check)
    assert probes == ["claude", "codex"]


def test_close_survives_a_probe_exception(overseer: tuple[Path, Path], monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]) -> None:
    repo, home = overseer
    finish_dispatch(repo, home)

    def broken_probe(*_args: object) -> Measurement:
        raise RuntimeError("private diagnostic")

    monkeypatch.setattr(limits, "probe", broken_probe)
    assert run(["mcp", "dispatch", "-p", "action", "close", "-p", "id", "finished"]) == 0
    first = capsys.readouterr()
    assert json.loads(first.out)["data"].splitlines() == ["closed: dispatch finished", "claude-a: unknown (could not read limit status)"]
    assert "private diagnostic" not in first.err
    assert run(["mcp", "dispatch", "-p", "action", "close", "-p", "id", "finished"]) == 0
    assert json.loads(capsys.readouterr().out)["data"].splitlines() == ["skip: dispatch finished (already closed)", "claude-a: unknown (could not read limit status)"]


def test_close_survives_an_unreachable_ssh_worker(overseer: tuple[Path, Path], monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]) -> None:
    repo, home = overseer
    file = settings_path(home)
    settings = json.loads(file.read_bytes())
    settings["agents"].append({"id": "claude-remote", "tool": "claude", "worker": "build-box"})
    settings["workers"] = [{"id": "build-box", "identity": "a" * 32, "os": "linux"}]
    file.write_text(json.dumps(settings), encoding="utf-8")
    finish_dispatch(repo, home, account="claude-remote")
    calls: list[tuple[str, str]] = []

    def offline(alias: str, _system: str, verb: str, *_args: object, **_kwargs: object) -> workers.Call:
        calls.append((alias, verb))
        raise workers.WorkerError("private diagnostic")

    monkeypatch.setattr(workers, "connect", offline)
    assert run(["mcp", "dispatch", "-p", "action", "close", "-p", "id", "finished"]) == 0
    result = capsys.readouterr()
    assert json.loads(result.out)["data"].splitlines() == ["closed: dispatch finished", "claude-remote: unknown (worker unreachable)"]
    assert "private diagnostic" not in result.err
    assert calls == [("build-box", "probe")]


def test_close_reports_unavailable_contained_quota(overseer: tuple[Path, Path], monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]) -> None:
    repo, home = overseer
    finish_dispatch(repo, home, account="claude-guest")

    def unexpected_probe(*_args: object) -> Measurement:
        pytest.fail("close must not start a guest probe")

    monkeypatch.setattr(limits, "probe", unexpected_probe)
    assert run(["mcp", "dispatch", "-p", "action", "close", "-p", "id", "finished"]) == 0
    assert json.loads(capsys.readouterr().out)["data"].splitlines() == ["closed: dispatch finished", "claude-guest: unknown (container check unavailable)"]


@pytest.mark.parametrize("account_change", ["removed", "rebound"])
def test_close_survives_an_unavailable_account(overseer: tuple[Path, Path], account_change: str, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]) -> None:
    repo, home = overseer
    agent = next(agent for agent in limits.configured_accounts(home) if agent.id == "claude-a")
    finish_dispatch(repo, home, launch={"worker": "local", "fingerprint": fingerprint(home, agent)})
    file = settings_path(home)
    settings = json.loads(file.read_bytes())
    if account_change == "removed":
        settings["agents"] = [agent for agent in settings["agents"] if agent["id"] != "claude-a"]
    else:
        next(agent for agent in settings["agents"] if agent["id"] == "claude-a")["configDir"] = "~/claude-rebound"
    file.write_text(json.dumps(settings), encoding="utf-8")

    def unexpected_probe(*_args: object) -> Measurement:
        pytest.fail("closing a run with a removed or rebound account must not probe")

    monkeypatch.setattr(limits, "probe", unexpected_probe)
    assert run(["mcp", "dispatch", "-p", "action", "close", "-p", "id", "finished"]) == 0
    assert json.loads(capsys.readouterr().out)["data"].splitlines() == ["closed: dispatch finished", "claude-a: unknown (account unavailable)"]
