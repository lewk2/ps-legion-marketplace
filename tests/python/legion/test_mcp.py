import builtins
import json
import os
import shutil
import subprocess
import sys
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import anyio
import pytest
import test_dispatch
from cli_runner import run
from dispatch_fakes import external_dispatch, reserve
from launcher_fakes import only_on_path, write_executable
from lease_fakes import authorize
from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client
from mcp.shared.memory import create_connected_server_and_client_session
from mcp_protocol_fake import TOOLS, Connection
from strategy_fixtures import (
    ITEM_ONE,
    ITEM_TWO,
    SIDE,
    history,
    seed,
    write_scaffold,
)
from test_dispatch import SESSION, DispatchBench
from test_limits import (
    ACCOUNTS,
    Bench,
    copilot_quota,
    copilot_replies,
    write_settings,
)
from test_strategy_writes import call, make_repo

from legion.core._process import process_started_at
from legion.core._run import run_command
from legion.core._strategy_models import TITLE_LIMIT
from legion.mcp.server import build
from legion.services.dispatch import _attachments
from legion.services.strategy import backlog_list, goals_list
from waiting import eventually

pytest_plugins = ["status_parity"]
dispatch = test_dispatch.dispatch
pytestmark = pytest.mark.integration


@pytest.fixture
def bench(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Bench:
    result = Bench(tmp_path, monkeypatch)
    write_settings(result.home, ACCOUNTS)
    return result


@pytest.fixture
def connection(bench: Bench) -> Iterator[Connection]:
    result = Connection(bench.home)
    try:
        result.ready()
        yield result
    finally:
        result.close()


def wait_pid(path: Path) -> int:
    # The writer signals after closing the PID file, so Windows can open it for reading.
    ready = path.with_suffix(".ready")
    eventually(ready.is_file, f"readiness file {ready.name}")
    return int(path.read_text(encoding="utf-8"))


def assert_dead(pid: int) -> None:
    eventually(lambda: process_started_at(pid) is None, f"process {pid} to exit after disconnect", timeout=5)


def test_mcp_lists_status_limits_strategy_and_dispatch_tools(connection: Connection) -> None:
    connection.send("tools/list", request=3)
    tools = connection.receive(3)["result"]["tools"]
    assert {tool["name"] for tool in tools} == TOOLS
    assert all(tool["description"] and "\n" not in tool["description"] for tool in tools)
    assert all(tool["outputSchema"] for tool in tools)
    limits = next(tool for tool in tools if tool["name"] == "limits")
    status = next(tool for tool in tools if tool["name"] == "status")
    assert "accounts" in limits["inputSchema"]["required"]
    assert limits["annotations"]["readOnlyHint"] is False
    assert limits["annotations"]["destructiveHint"] is False
    assert limits["annotations"]["openWorldHint"] is True
    assert status["annotations"]["readOnlyHint"] is True
    takeover = next(tool for tool in tools if tool["name"] == "takeover_brief")
    assert set(takeover["inputSchema"]["properties"]) == {"repo"}
    assert not takeover["inputSchema"].get("required")
    assert takeover["annotations"] == {"readOnlyHint": False, "destructiveHint": False, "openWorldHint": True}
    remember = next(tool["inputSchema"] for tool in tools if tool["name"] == "remember")
    properties = remember["properties"]
    assert set(properties) == {"text", "scope", "repo", "override"}
    assert remember["required"] == ["text"]
    assert properties["scope"]["default"] == "repo"
    assert set(properties["scope"]["enum"]) == {"repo", "global", "team", "knowledge"}
    assert properties["override"]["type"] == "boolean"
    assert properties["override"]["default"] is False
    dispatch = next(tool for tool in tools if tool["name"] == "dispatch")
    schema = dispatch["inputSchema"]
    assert schema["required"] == ["request"]
    assert set(schema["properties"]) == {"request"}
    request = schema["$defs"]["Request"]
    assert set(request["required"]) == {"id", "account", "mode", "brief", "report", "repo", "intent"}
    assert set(request["properties"]) == {"id", "account", "mode", "brief", "report", "repo", "worktree", "intent", "model", "commit", "resume", "expected_minutes", "task", "task_key", "attachments"}
    attachments = request["properties"]["attachments"]
    assert attachments["type"] == "array"
    assert attachments["items"]["type"] == "string"
    assert attachments["default"] == []
    assert dispatch["annotations"] == {"readOnlyHint": False, "destructiveHint": False, "idempotentHint": True, "openWorldHint": True}
    close = next(tool for tool in tools if tool["name"] == "dispatch_close")
    assert close["inputSchema"]["required"] == ["id"]
    assert close["annotations"] == dispatch["annotations"]
    progress = next(tool for tool in tools if tool["name"] == "progress")
    assert progress["inputSchema"]["required"] == ["id"]
    assert progress["annotations"] == {"readOnlyHint": True, "openWorldHint": True}
    for name in ("goals", "backlog"):
        reads = next(tool for tool in tools if tool["name"] == name)
        assert reads["inputSchema"]["required"] == ["action"]
        assert reads["annotations"]["readOnlyHint"] is True
    log = next(tool for tool in tools if tool["name"] == "activity")
    assert log["inputSchema"]["required"] == ["since"]
    assert log["annotations"]["readOnlyHint"] is True
    for name in ("goals", "backlog"):
        assert "without changing anything" not in next(tool for tool in tools if tool["name"] == name)["description"]
    for name in ("goals_write", "backlog_write"):
        changes = next(tool for tool in tools if tool["name"] == name)
        assert changes["inputSchema"]["required"] == ["action", "tags"]
        assert changes["annotations"]["readOnlyHint"] is False
        assert changes["annotations"]["openWorldHint"] is False
    goals_item = next(tool for tool in tools if tool["name"] == "goals_write")["inputSchema"]["properties"]["item"]
    assert goals_item["properties"]["title"]["maxLength"] == TITLE_LIMIT
    assert "required" not in goals_item
    backlog_item = next(tool for tool in tools if tool["name"] == "backlog_write")["inputSchema"]["properties"]["item"]
    assert "properties" not in backlog_item


def test_goals_write_refuses_a_title_over_the_limit_before_the_service_runs(tmp_path: Path) -> None:
    async def check() -> None:
        async with create_connected_server_and_client_session(build(tmp_path)) as session:
            result = await session.call_tool("goals_write", {"action": "add", "item": {"title": "x" * (TITLE_LIMIT + 1)}, "tags": {}})
            assert result.isError
            assert "Input validation error" in str(result.content)
            assert "is too long" in str(result.content)

    anyio.run(check)


def test_all_hosts_register_same_installed_command() -> None:
    root = Path(__file__).resolve().parents[3] / "plugins/legion"
    config = json.loads((root / ".mcp.json").read_text(encoding="utf-8"))
    assert config["mcpServers"] == {
        "legion": {
            "type": "stdio",
            "command": "legion",
            "args": ["mcp"],
            "env": {name: f"${{{name}:-}}" for name in ("LEGION_LAUNCH_ID", "LEGION_ROLE", "LEGION_TASK")},
            "tools": ["status", "takeover_brief", "remember", "limits", "goals", "backlog", "goals_write", "backlog_write", "activity", "dispatch", "dispatch_close", "progress"],
        }
    }
    assert json.loads((root / "plugin.json").read_text(encoding="utf-8"))["mcpServers"] == "./.mcp.json"
    # Codex silently drops a server that carries Copilot's tools list, so it reads its own file with the same command.
    assert json.loads((root / ".codex-plugin/plugin.json").read_text(encoding="utf-8"))["mcpServers"] == "./.codex-plugin/mcp.json"
    codex = json.loads((root / ".codex-plugin/mcp.json").read_text(encoding="utf-8"))
    shared = config["mcpServers"]["legion"]
    assert codex["mcpServers"] == {"legion": {"command": shared["command"], "args": shared["args"], "env_vars": ["LEGION_ROLE", "LEGION_TASK"]}}
    # Claude discovers the strategy server from the root and its channel from the manifest.
    claude = json.loads((root / ".claude-plugin/plugin.json").read_text(encoding="utf-8"))
    assert claude["mcpServers"] == {
        "teams": {"type": "stdio", "command": "legion", "args": ["teams", "channel"], "env": {name: f"${{{name}:-}}" for name in ("LEGION_HOME", "LEGION_LAUNCH_ID", "LEGION_ROLE", "LEGION_TASK")}}
    }
    assert claude["channels"] == [{"server": "teams", "displayName": "Teams"}]
    member = (root / "skills/legion-member/SKILL.md").read_text(encoding="utf-8")
    assert "Never use Legion's MCP tools" in member
    claude_run = (root / "skills/legion-claude/references/run.md").read_text(encoding="utf-8")
    assert "--strict-mcp-config" in claude_run


def test_mcp_status_equals_cli_and_writes_nothing(parity_home: tuple[Path, Path], tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]) -> None:
    repo, home = parity_home
    assert reserve(home, "pending", repo=repo)
    git = shutil.which("git")
    assert git is not None
    only_on_path(monkeypatch, tmp_path, Path(git).parent)
    assert run(["--home", str(home), "status", "--json"]) == 0
    expected = json.loads(capsys.readouterr().out)
    assert expected["repository"]["mode"] == "Shared"
    assert expected["repository"]["lease"] == "free"
    assert expected["repository"]["handoff"] is False
    assert [row["id"] for row in expected["dispatches"]] == ["pending"]
    before = {str(path): path.read_bytes() for path in home.rglob("*") if path.is_file()}

    async def check() -> None:
        async with create_connected_server_and_client_session(build(home)) as session:
            for arguments in ({}, {"repo": str(repo)}):
                result = await session.call_tool("status", arguments)
                assert not result.isError
                assert result.structuredContent == expected
        params = StdioServerParameters(command=sys.executable, args=["-m", "legion.cli", "--home", str(home), "mcp"], env=dict(os.environ))
        async with stdio_client(params) as (read, write), ClientSession(read, write) as session:
            await session.initialize()
            result = await session.call_tool("status", {"repo": str(repo)})
            assert not result.isError
            assert result.structuredContent == expected

    anyio.run(check)
    assert before == {str(path): path.read_bytes() for path in home.rglob("*") if path.is_file()}


def test_stdio_limits_equals_cli_explicit_accounts(bench: Bench, capsys: pytest.CaptureFixture[str]) -> None:
    quota = copilot_quota(
        "premium_interactions",
        budgetMetadata={
            "entitlement": 300,
            "remainingPercentage": 80,
            "overage": 9,
            "overageLimit": 60,
            "overageAllowedWhenExhausted": True,
        },
    )
    bench.metadata("copilot", copilot_replies([quota]))
    assert run(["--home", str(bench.home), "limits", "--id", "copilot-a", "--id", "claude-a", "--json"]) == 0
    expected = json.loads(capsys.readouterr().out)
    assert [account["rows"][0]["left"] for account in expected] == ["80%", "unknown"]

    async def check() -> None:
        params = StdioServerParameters(command=sys.executable, args=["-m", "legion.cli", "--home", str(bench.home), "mcp"], env=dict(os.environ))
        async with stdio_client(params) as (read, write), ClientSession(read, write) as session:
            await session.initialize()
            result = await session.call_tool("limits", {"accounts": ["copilot-a", "claude-a"]})
            assert not result.isError
            # MCP structured output requires an object; the SDK wraps array results.
            assert result.structuredContent is not None
            reports = result.structuredContent["result"]
            paid = reports[0]["rows"][-1]
            assert (paid["window"], paid["left"], paid["unit"], paid["used_amount"], paid["limit_amount"]) == ("paid", "85%", "requests", "9", "60")
            assert all(reports[1]["rows"][0][field] is None for field in ("unit", "used_amount", "limit_amount", "left_amount"))
            assert reports[0]["observed_at"] > expected[0]["observed_at"]
            assert reports == [expected[0] | {"observed_at": reports[0]["observed_at"]}, expected[1]]

    anyio.run(check)
    assert len(bench.calls("copilot")) == 2
    assert bench.calls("claude") == []


@pytest.mark.parametrize(
    ("arguments", "message"),
    [
        ({}, "accounts"),
        ({"accounts": []}, "name at least one account"),
        ({"accounts": ["claude-a", "unknown"]}, "unknown account"),
        ({"accounts": "claude-a"}, "array"),
        ({"accounts": '["claude-a"]'}, "array"),
        ({"accounts": '["codex-a"]'}, "array"),
        ({"accounts": {"0": "claude-a"}}, "array"),
        ({"accounts": [42]}, "string"),
    ],
)
def test_invalid_limits_never_start_probes(connection: Connection, bench: Bench, arguments: dict[str, Any], message: str) -> None:
    connection.send("tools/call", {"name": "limits", "arguments": arguments}, 3)
    result = connection.receive(3)["result"]
    assert result["isError"]
    assert message in str(result["content"])
    assert not list(bench.logs.iterdir())


def test_default_single_account_is_usable(connection: Connection, bench: Bench) -> None:
    connection.send("tools/call", {"name": "limits", "arguments": {"accounts": ["copilot-a"]}}, 3)
    result = connection.receive(3)["result"]
    assert not result.get("isError", False)
    assert result["structuredContent"]["result"][0]["account"] == "copilot-a"
    assert len(bench.calls("copilot")) == 1
    assert bench.calls("claude") == []


def test_default_multi_account_call_returns_results_in_selection_order(connection: Connection, bench: Bench) -> None:
    connection.send("tools/call", {"name": "limits", "arguments": {"accounts": ["copilot-a", "claude-a"]}}, 3)
    result = connection.receive(3)["result"]
    assert not result.get("isError", False), result
    assert [entry["account"] for entry in result["structuredContent"]["result"]] == ["copilot-a", "claude-a"]
    assert len(bench.calls("copilot")) == 1
    assert bench.calls("claude") == []


def test_status_does_not_import_modules_from_the_repository(bench: Bench, tmp_path: Path) -> None:
    repo = tmp_path / "repository"
    (repo / "legion").mkdir(parents=True)
    marker = tmp_path / "shadow-imported"
    (repo / "legion/__init__.py").write_text(f"from pathlib import Path\nPath({str(marker)!r}).write_text('x')\n", encoding="utf-8")

    async def check() -> None:
        async with create_connected_server_and_client_session(build(bench.home)) as session:
            result = await session.call_tool("status", {"repo": str(repo)})
            assert not result.isError

    anyio.run(check)
    assert not marker.exists()


def repo_with_git_probe(bench: Bench, tmp_path: Path) -> Path:
    repo = tmp_path / "repository"
    for name in ("configuration/project.json", "configuration/workflow.md", "scripts/index.md"):
        path = repo / ".legion" / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text("fixture", encoding="utf-8")
    write_executable(bench.path, "git", {"LEGION_FAKE_GIT_SLEEP": "60"})
    return repo


@pytest.mark.parametrize("stop", ["eof", "cancel"])
def test_interrupting_status_cleans_git_probe(connection: Connection, bench: Bench, tmp_path: Path, stop: str) -> None:
    repo = repo_with_git_probe(bench, tmp_path)
    connection.send("tools/call", {"name": "status", "arguments": {"repo": str(repo)}}, 3)
    pid = wait_pid(bench.logs / "grandchild.pid")
    parent = bench.calls("git")[0]["pid"]
    if stop == "eof":
        connection.eof()
        assert connection.process.wait(timeout=5) == 0
    else:
        connection.send("notifications/cancelled", {"requestId": 3})
        connection.send("tools/list", request=4)
        assert "result" in connection.receive(4)
    assert_dead(pid)
    assert_dead(parent)


def test_abrupt_host_loss_cleans_probe_and_reconnects(bench: Bench, tmp_path: Path) -> None:
    repo = repo_with_git_probe(bench, tmp_path)
    marker = bench.logs / "server.pid"
    host = subprocess.Popen([sys.executable, str(Path(__file__).with_name("mcp_protocol_fake.py")), str(bench.home), str(marker), str(repo)], stdin=subprocess.PIPE)
    try:
        server_pid = wait_pid(marker)
        probe_pid = wait_pid(bench.logs / "grandchild.pid")
        host.kill()
        host.wait(timeout=5)
        assert_dead(probe_pid)
        assert_dead(server_pid)
        reconnect = Connection(bench.home)
        try:
            reconnect.ready()
            assert reconnect.process.pid != server_pid
            reconnect.eof()
            assert reconnect.process.wait(timeout=5) == 0
        finally:
            reconnect.close()
    finally:
        if host.poll() is None:
            host.kill()
            host.wait(timeout=5)
        assert host.stdin is not None
        host.stdin.close()


@pytest.mark.parametrize("tool", ["status", "limits"])
def test_member_connection_is_harmless(bench: Bench, monkeypatch: pytest.MonkeyPatch, tool: str) -> None:
    monkeypatch.setenv("LEGION_ROLE", "member")

    async def check() -> None:
        async with create_connected_server_and_client_session(build(bench.home)) as session:
            result = await session.call_tool(tool, {"accounts": ["claude-a"]} if tool == "limits" else {})
            assert result.isError
            assert "members do not use" in str(result.content)

    anyio.run(check)
    assert not list(bench.logs.iterdir())


def test_mcp_dispatch_delivers_attachments_and_repeats(dispatch: DispatchBench, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    source = tmp_path / "input file.bin"
    source.write_bytes(b"\x00\xff\x01")
    arguments = {"request": dispatch.arguments("with-input", attachments=[str(source)])}
    monkeypatch.setattr(_attachments, "WARNING_BYTES", 2)
    updates: list[tuple[float, float | None, str | None]] = []
    expected = [(1, None, "Copying attachments..."), (2, None, "Still copying attachments...")]

    async def on_progress(progress: float, total: float | None, message: str | None) -> None:
        updates.append((progress, total, message))

    async def check() -> None:
        async with create_connected_server_and_client_session(build(dispatch.home)) as session:
            result = await session.call_tool("dispatch", arguments, meta={"threadId": SESSION}, progress_callback=on_progress)
            assert not result.isError, result.content
            receipt = result.structuredContent
            assert receipt is not None
            assert receipt["warning"] == "Warning: attachments exceed 2 bytes in total."
            assert updates == expected
            source.unlink()
            repeat = await session.call_tool("dispatch", arguments, meta={"threadId": SESSION}, progress_callback=on_progress)
            assert not repeat.isError, repeat.content
            assert repeat.structuredContent is not None
            assert repeat.structuredContent["skip"] is True
            for key in ("id", "report", "warning"):
                assert repeat.structuredContent[key] == receipt[key]
            assert updates == expected

    with external_dispatch("slow-source", str(source)):
        anyio.run(check)
    assert dispatch.wait("with-input").returncode == 0
    records = dispatch.member_records()
    assert len(records) == 1
    assert records[0]["inbox_files"] == {source.name: ["00ff01", False]}


def test_mcp_dispatch_omitted_attachments_match_empty_list(dispatch: DispatchBench) -> None:
    with dispatch.connect() as connection:
        receipt = dispatch.start("no-input", connection=connection)
        repeat = dispatch.start("no-input", attachments=[], connection=connection)
    assert receipt["warning"] is None
    assert repeat["skip"] is True
    assert repeat["id"] == receipt["id"]
    assert repeat["report"] == receipt["report"]
    assert dispatch.wait("no-input").returncode == 0
    records = dispatch.member_records()
    assert len(records) == 1
    assert records[0]["inbox"] is None


def test_mcp_dispatch_attachment_refusal_hides_source(dispatch: DispatchBench, tmp_path: Path) -> None:
    source = tmp_path / "private-input.bin"
    result = dispatch.call("bad-input", attachments=[str(source)])
    assert result["isError"]
    assert "Attachment 1 must be a readable regular file" in result["content"][0]["text"]
    assert source.name not in str(result)
    assert not dispatch.snapshots()
    assert not (dispatch.temp / "starts").exists()


@pytest.mark.parametrize("caller", ["other-repo", "member"])
def test_mcp_dispatch_with_attachments_requires_overseer(dispatch: DispatchBench, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, caller: str) -> None:
    source = tmp_path / "input.txt"
    source.touch()
    if caller == "member":
        monkeypatch.setenv("LEGION_ROLE", "member")
        reason = "a member cannot dispatch another member"
    else:
        authorize(dispatch.repo / "other", monkeypatch, "b", home=dispatch.home)
        reason = "no Guardian launch for"
    dispatch.refuse("not-overseer", reason, attachments=[str(source)])
    assert not dispatch.snapshots()
    assert not (dispatch.temp / "starts").exists()


def test_member_strategy_reads_match_cli(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]) -> None:
    repo, home = tmp_path / "repo", tmp_path / "home"
    repo.mkdir()
    state = seed(repo)
    history(state)
    monkeypatch.chdir(repo)
    monkeypatch.setenv("LEGION_TASK", "task.md")
    cases = [
        ("goals", {"action": "list"}, ["goals", "list"]),
        ("goals", {"action": "list", "all": True}, ["goals", "list", "--all"]),
        ("goals", {"action": "show", "id": "build"}, ["goals", "show", "build"]),
        ("backlog", {"action": "list"}, ["backlog", "list"]),
        ("backlog", {"action": "show", "id": ITEM_ONE}, ["backlog", "show", ITEM_ONE]),
    ]
    expected = []
    for _tool, _arguments, words in cases:
        assert run(["--home", str(home), *words, "--json"]) == 0
        expected.append(json.loads(capsys.readouterr().out))
    before = {str(path): path.read_bytes() for path in repo.rglob("*") if path.is_file()}

    async def check() -> None:
        async with create_connected_server_and_client_session(build(home)) as session:
            for (tool, arguments, _words), value in zip(cases, expected, strict=True):
                for extra in ({}, {"repo": str(repo)}):
                    result = await session.call_tool(tool, {**arguments, **extra})
                    assert not result.isError, result.content
                    assert result.structuredContent == value
            for tool, arguments in (("goals", {"action": "show"}), ("goals", {"action": "list", "id": "x"}), ("backlog", {"action": "show", "id": "missing"}), ("goals", {"action": "write"})):
                result = await session.call_tool(tool, arguments)
                assert result.isError
            result = await session.call_tool("status", {})
            assert result.isError
            assert "members do not use" in str(result.content)

    anyio.run(check)
    assert before == {str(path): path.read_bytes() for path in repo.rglob("*") if path.is_file()}


@pytest.mark.parametrize("marker", [("LEGION_ROLE", "member"), ("LEGION_TASK", "task.md")])
def test_strategy_write_role_boundary(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, marker: tuple[str, str]) -> None:
    repo, home = tmp_path / "repo", tmp_path
    repo.mkdir()
    write_scaffold(repo)
    authorize(repo, monkeypatch)
    state = seed(repo)

    def run_git(*args: str) -> str:
        result = run_command("git", ["-C", str(repo), *args])
        assert result.exit_code == 0, result.error
        return result.output

    run_git("init", "--quiet")
    run_git("config", "user.name", "Fixture Owner")
    run_git("config", "user.email", "fixture@example.invalid")
    run_git("add", "-A")
    run_git("commit", "--quiet", "-m", "Fixture")
    head = run_git("rev-parse", "HEAD")
    before = {str(path): path.read_bytes() for path in state.rglob("*") if path.is_file()}
    write = {"action": "add", "item": {"title": "Idea", "origin": "owner", "reason": "Later"}, "intent": "Park the idea.", "tags": {}, "repo": str(repo)}

    async def check(refused: bool) -> None:
        async with create_connected_server_and_client_session(build(home)) as session:
            tools = {tool.name: tool for tool in (await session.list_tools()).tools}
            annotations = tools["goals_write"].annotations
            assert annotations is not None
            assert annotations.readOnlyHint is False
            for tool in ("goals_write", "backlog_write"):
                arguments = write if tool == "backlog_write" else {"action": "add", "item": {"title": "A goal"}, "target": {"kind": "goal"}, "intent": "Start it.", "tags": {}, "repo": str(repo)}
                result = await session.call_tool(tool, arguments)
                if refused:
                    assert result.isError
                    assert "Legion members cannot write strategy items" in str(result.content)
                else:
                    assert not result.isError, result.content
            assert not (await session.call_tool("backlog", {"action": "list", "repo": str(repo)})).isError

    monkeypatch.setenv(*marker)
    anyio.run(check, True)
    assert before == {str(path): path.read_bytes() for path in state.rglob("*") if path.is_file()}
    assert run_git("rev-parse", "HEAD") == head
    # A Guardian with a launch receipt writes.
    monkeypatch.delenv(marker[0])
    anyio.run(check, False)
    assert run_git("rev-parse", "HEAD") != head


def test_mcp_command_without_extra_says_run_setup(monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]) -> None:
    original = builtins.__import__

    def missing(name: str, *args: Any, **kwargs: Any) -> Any:
        if name == "legion.mcp.server":
            raise ModuleNotFoundError("missing SDK", name="mcp")
        return original(name, *args, **kwargs)

    monkeypatch.setattr(builtins, "__import__", missing)
    assert run(["mcp"]) == 1
    assert capsys.readouterr().err == "MCP dependencies are missing; run legion setup.\n"


@pytest.mark.parametrize(("tool", "path", "target"), [("goals_write", "goals/order.json", {"kind": "goal"}), ("backlog_write", "backlog/order.json", {})])
def test_strategy_write_mcp_applies_tags(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, tool: str, path: str, target: dict[str, str]) -> None:
    repo = make_repo(tmp_path, "shared", monkeypatch)
    order = [SIDE] if tool == "goals_write" else [ITEM_TWO, ITEM_ONE]
    request = {"action": "reorder", "target": {**target, "order": order}}
    failed, refusal = call(repo, tool, {**request, "tags": {path: "none"}})
    assert failed
    assert f"changed since you read it:\n{path} (you saw none)\nread fresh" in refusal
    old = goals_list(repo).tags if tool == "goals_write" else backlog_list(repo).tags
    failed, result = call(repo, tool, {**request, "tags": {path: old[path]}})
    assert not failed, result
    assert result["order"] == order
