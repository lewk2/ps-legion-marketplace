import json
from pathlib import Path

import anyio
import pytest
from mcp.shared.memory import create_connected_server_and_client_session

from legion.mcp.server import build
from legion.services.dispatch import Receipt, Request


def test_dispatch_lists_optional_attachments(tmp_path: Path) -> None:
    async def check() -> None:
        async with create_connected_server_and_client_session(build(tmp_path)) as session:
            dispatch = next(tool for tool in (await session.list_tools()).tools if tool.name == "dispatch")
            schema = dispatch.inputSchema
            print(json.dumps(schema, indent=2, sort_keys=True))
            assert set(schema["properties"]) == {"request"}
            assert schema["required"] == ["request"]
            assert schema["properties"]["request"]["$ref"] == "#/$defs/Request"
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
            assert not (await session.call_tool("dispatch", {"request": arguments})).isError
            assert not (await session.call_tool("dispatch", {"request": {**arguments, "attachments": [str(attachment)]}})).isError
            assert (await session.call_tool("dispatch", {"request": {**arguments, "attachments": json.dumps([str(attachment)])}})).isError
            assert (await session.call_tool("dispatch", arguments)).isError

    anyio.run(check)
    assert requests == [Request.model_validate(arguments), Request.model_validate({**arguments, "attachments": [str(attachment)]})]


def test_takeover_brief_advertises_the_context_refresh_first(tmp_path: Path) -> None:
    async def check() -> None:
        async with create_connected_server_and_client_session(build(tmp_path)) as session:
            brief = next(tool for tool in (await session.list_tools()).tools if tool.name == "takeover_brief")
            assert brief.description is not None
            assert "legion context refresh" in brief.description
            assert "once per takeover" in brief.description
            assert "after context compaction" in brief.description

    anyio.run(check)


def test_activity_tool_schema_is_the_published_activity_log(tmp_path: Path) -> None:
    async def check() -> None:
        async with create_connected_server_and_client_session(build(tmp_path)) as session:
            activity = next(tool for tool in (await session.list_tools()).tools if tool.name == "activity")
            assert activity.inputSchema["required"] == ["since"]
            assert set(activity.inputSchema["properties"]) == {"since", "repo"}
            assert activity.outputSchema is not None
            assert set(activity.outputSchema["properties"]) == {"entries", "interrupted"}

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
