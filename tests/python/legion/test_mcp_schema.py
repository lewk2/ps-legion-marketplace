import json
from pathlib import Path

import anyio
import pytest
from click.testing import CliRunner
from cli_runner import run
from launch_fakes import register_launch
from mcp.shared.memory import create_connected_server_and_client_session
from mcp.types import TextContent

from legion.cli import main
from legion.core._home import settings_path
from legion.mcp.server import build
from legion.services.dispatch import Receipt, Request

pytest_plugins = ["status_parity"]


def test_tool_input_schemas_have_no_top_level_combinators(tmp_path: Path) -> None:
    async def check() -> None:
        async with create_connected_server_and_client_session(build(tmp_path)) as session:
            for tool in (await session.list_tools()).tools:
                assert {"oneOf", "anyOf", "allOf", "not"}.isdisjoint(tool.inputSchema), tool.name

    anyio.run(check)


def test_dispatch_action_arguments(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]) -> None:
    request = {
        "id": "fixture",
        "account": "claude-a",
        "mode": "build",
        "brief": str(tmp_path / "brief.md"),
        "report": str(tmp_path / "report.md"),
        "repo": str(tmp_path),
        "worktree": str(tmp_path),
        "intent": "Verify dispatch argument validation through both entry points.",
        "attachments": [str(tmp_path / "input.txt")],
    }
    receipt = Receipt(
        id="fixture",
        state="starting",
        runner_pid=None,
        account="claude-a",
        tool="claude",
        model="fixture-model",
        report=str(tmp_path / "report.md"),
        fallback="",
        stdout="",
        log="",
        guest_check_pending=False,
        skip=False,
    )
    entered: list[Request] = []

    def record(_home: Path, value: Request, **_kwargs: object) -> Receipt:
        entered.append(value)
        return receipt

    monkeypatch.setattr("legion.mcp.server.start", record)
    invalid = [
        {"request": request},
        {"action": "start"},
        {"action": "start", "request": None},
        {"action": "start", "request": request, "id": None},
        {"action": "start", "request": request, "abandon": False},
        {"action": "progress"},
        {"action": "progress", "id": None},
        {"action": "progress", "id": "fixture", "request": request},
        {"action": "close"},
        {"action": "close", "id": "fixture", "request": None},
        {"action": "forget", "id": "fixture"},
    ]

    async def check() -> None:
        async with create_connected_server_and_client_session(build(tmp_path)) as session:
            for arguments in invalid:
                result = await session.call_tool("dispatch", arguments)
                assert result.isError, arguments
                assert "Input validation error" in result.content[0].model_dump().get("text", "")

    anyio.run(check)
    command = ["--home", str(tmp_path), "mcp", "dispatch"]
    file = tmp_path / "start.json"
    for arguments in ({"request": request}, {"action": "start", "request": request, "id": None}):
        file.write_text(json.dumps(arguments), encoding="utf-8")
        assert run([*command, "--input", str(file)]) == 2
        assert json.loads(capsys.readouterr().out)["error"]["code"] == "usage"
    assert entered == []

    file.write_text(json.dumps({"action": "start", "request": request}), encoding="utf-8")
    paths = [(f"request.{key}", value) for key, value in request.items() if isinstance(value, str)]
    paths.append(("request.attachments[0]", str(tmp_path / "input.txt")))
    for options in (["--input", str(file)], ["-p", "action", "start", *(part for path, value in paths for part in ("-p", path, value))]):
        assert run([*command, *options]) == 0
        assert json.loads(capsys.readouterr().out) == {"ok": True, "data": receipt.model_dump(mode="json"), "warnings": [], "error": None}
    assert entered == [Request.model_validate(request)] * 2


def test_dispatch_lists_optional_attachments(tmp_path: Path) -> None:
    async def check() -> None:
        async with create_connected_server_and_client_session(build(tmp_path)) as session:
            dispatch = next(tool for tool in (await session.list_tools()).tools if tool.name == "dispatch")
            schema = dispatch.inputSchema
            print(json.dumps(schema, indent=2, sort_keys=True))
            assert set(schema["properties"]) == {"action", "request", "id", "abandon"}
            assert schema["required"] == ["action"]
            assert {"$ref": "#/$defs/Request"} in schema["properties"]["request"]["anyOf"]
            request = schema["$defs"]["Request"]
            attachments = request["properties"]["attachments"]
            assert attachments["type"] == "array"
            assert attachments["items"]["type"] == "string"
            assert attachments["items"]["format"] == "path"
            assert attachments["default"] == []
            assert "attachments" not in request["required"]
            assert request == Request.model_json_schema()

    anyio.run(check)


def test_dispatch_schema_exposes_optional_task_key(tmp_path: Path) -> None:
    async def check() -> None:
        async with create_connected_server_and_client_session(build(tmp_path)) as session:
            dispatch = next(tool for tool in (await session.list_tools()).tools if tool.name == "dispatch")
            request = dispatch.inputSchema["$defs"]["Request"]
            assert "task_key" not in request["required"]
            key = request["properties"]["task_key"]
            assert key["default"] is None
            assert any(option.get("type") == "string" and "pattern" in option for option in key["anyOf"])

    anyio.run(check)


def test_dispatch_accepts_request_object(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    requests: list[Request] = []

    def record(_home: Path, request: Request, **_kwargs: object) -> Receipt:
        requests.append(request)
        return Receipt(
            id=request.id,
            state="starting",
            runner_pid=None,
            account=request.account,
            tool="claude",
            model=request.model,
            report=str(request.report),
            fallback="",
            stdout="",
            log="",
            guest_check_pending=False,
            skip=False,
        )

    monkeypatch.setattr("legion.mcp.server.start", record)
    attachment = tmp_path / "input.txt"
    arguments = {
        "id": "fixture",
        "account": "claude-a",
        "mode": "build",
        "brief": str(tmp_path / "brief.md"),
        "report": str(tmp_path / "report.md"),
        "repo": str(tmp_path),
        "worktree": str(tmp_path),
        "intent": "Verify dispatch accepts a request object.",
    }

    async def check() -> None:
        async with create_connected_server_and_client_session(build(tmp_path)) as session:
            assert not (await session.call_tool("dispatch", {"action": "start", "request": arguments})).isError
            assert not (await session.call_tool("dispatch", {"action": "start", "request": {**arguments, "attachments": [str(attachment)]}})).isError
            assert (await session.call_tool("dispatch", {"action": "start", "request": {**arguments, "attachments": json.dumps([str(attachment)])}})).isError

    anyio.run(check)
    assert requests == [Request.model_validate(arguments), Request.model_validate({**arguments, "attachments": [str(attachment)]})]


def test_status_advertises_both_views_and_the_context_read_first(tmp_path: Path) -> None:
    async def check() -> None:
        async with create_connected_server_and_client_session(build(tmp_path)) as session:
            tools = {tool.name: tool for tool in (await session.list_tools()).tools}
            status = tools["status"]
            assert status.description is not None
            for phrase in ("overview", "takeover", "reading all of `context`", "once per takeover", "after context compaction", "Guardian launch"):
                assert phrase in status.description
            assert "takeover_brief" not in tools

    anyio.run(check)


@pytest.mark.integration
def test_status_views_and_takeover_receipt(parity_home: tuple[Path, Path], monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]) -> None:
    repo, home = parity_home
    settings_path(home).unlink()  # This check needs no accounts or live probes.
    command = ["--home", str(home), "mcp", "status"]
    takeover = [*command, "-p", "view", "takeover", "-p", "repo", str(repo)]

    assert run(command) == 0
    overview = json.loads(capsys.readouterr().out)
    assert run([*command, "-p", "view", "overview"]) == 0
    assert json.loads(capsys.readouterr().out) == overview
    assert "repository" in overview["data"]

    assert run([*command, "-p", "view", "unknown"]) == 2
    assert json.loads(capsys.readouterr().out)["error"]["code"] == "usage"
    for tool in ("takeover_brief", "takeover-brief"):
        assert run([*command[:-1], tool]) == 2
        assert json.loads(capsys.readouterr().out)["error"]["code"] == "usage"
    assert CliRunner().invoke(main, ["takeover-brief", "--json"]).exit_code == 2

    monkeypatch.setenv("LEGION_LAUNCH_ID", register_launch(home, "codex", "codex-a", repo=repo))
    assert run(takeover) == 0
    brief = json.loads(capsys.readouterr().out)["data"]
    assert brief["launch"]["account"] == "codex-a"
    assert brief["warnings"] == []


def test_activity_tool_schema_is_the_published_activity_log(tmp_path: Path) -> None:
    path = Path(__file__).resolve().parents[3] / "plugins/legion/schemas/activity.schema.json"
    published = json.loads(path.read_bytes())

    async def check() -> None:
        async with create_connected_server_and_client_session(build(tmp_path)) as session:
            activity = next(tool for tool in (await session.list_tools()).tools if tool.name == "activity")
            assert activity.inputSchema["required"] == ["since"]
            assert set(activity.inputSchema["properties"]) == {"since", "repo", "page", "tag", "max_tokens"}
            assert activity.outputSchema is not None
            schema = activity.outputSchema
            assert schema["properties"]["result"]["anyOf"] == [{"$ref": "#/$defs/ActivityLog"}, {"$ref": "#/$defs/Page"}]
            for name, expected in (("ActivityLog", published), ("ActivityEntry", published["$defs"]["ActivityEntry"])):
                native = schema["$defs"][name]
                assert native["required"] == expected["required"]
                assert {field: {key: value for key, value in prop.items() if key != "title"} for field, prop in native["properties"].items()} == expected["properties"]

    anyio.run(check)


def test_write_schema_requires_tags(tmp_path: Path) -> None:
    async def check() -> None:
        async with create_connected_server_and_client_session(build(tmp_path)) as session:
            tools = {tool.name: tool for tool in (await session.list_tools()).tools}
            for name in ("goals_write", "backlog_write"):
                schema = tools[name].inputSchema
                assert "tags" in schema["required"]
                tags = schema["properties"]["tags"]
                assert "default" not in tags
                assert "anyOf" not in tags
                assert tags["type"] == "object"
                assert tags["additionalProperties"] == {"type": "string"}

    anyio.run(check)


def test_context_read_takes_no_write_fields(tmp_path: Path) -> None:
    async def check() -> None:
        async with create_connected_server_and_client_session(build(tmp_path)) as session:
            tools = {tool.name: tool for tool in (await session.list_tools()).tools}
            read, write = tools["context"], tools["context_write"]
            assert "remember" not in tools
            assert set(read.inputSchema["properties"]) == {"page", "tag", "max_tokens"}
            assert set(write.inputSchema["properties"]) == {"action", "text", "repo", "scope", "override"}
            assert set(write.inputSchema["required"]) == {"action", "text"}
            assert read.annotations is not None
            assert read.annotations.readOnlyHint is True
            assert write.annotations is not None
            assert not write.annotations.readOnlyHint
            for tool in (read, write):
                assert not ({"anyOf", "oneOf", "allOf"} & tool.inputSchema.keys())
            result = await session.call_tool("context", {"text": "write this"})
            assert result.isError
            assert any(isinstance(part, TextContent) and "Input validation error" in part.text for part in result.content)

    anyio.run(check)
