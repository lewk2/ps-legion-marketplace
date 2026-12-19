import io
import json
import re
import shutil
from hashlib import sha256
from pathlib import Path
from typing import Any, Literal

import anyio
import pytest
import strategy_fixtures
import test_strategy_writes
from cli_runner import run
from dispatch_fakes import reserve
from launcher_fakes import only_on_path
from launch_fakes import register_launch
from mcp.server.fastmcp import FastMCP
from mcp.shared.memory import create_connected_server_and_client_session
from mcp_protocol_fake import TOOLS
from strategy_fixtures import (
    GOAL,
    ITEM_ONE,
    history,
    seed,
)
from test_limits import (
    ACCOUNTS,
    Bench,
    copilot_quota,
    copilot_replies,
    write_settings,
)
from test_strategy_writes import make_repo

from legion.core._launch_record import launch_path
from legion.mcp import server
from legion.mcp.server import build
from legion.services.status import _takeover
from legion.services.strategy import backlog_list

paging_repo = strategy_fixtures.paging_repo
shared_repo = test_strategy_writes.shared_repo


@pytest.fixture(autouse=True)
def owner_shell(monkeypatch: pytest.MonkeyPatch) -> None:
    for name in ("LEGION_ROLE", "LEGION_TASK", "LEGION_LAUNCH_ID", "LEGION_HOME"):
        monkeypatch.delenv(name, raising=False)


@pytest.fixture
def echo(monkeypatch: pytest.MonkeyPatch) -> list[str]:
    # Record each call and return the received arguments.
    entered: list[str] = []

    def with_echo(home: Path | None) -> FastMCP:
        mcp = build(home)

        @mcp.tool()
        async def echo(count: int, flag: bool, mode: Literal["fast", "slow"], payload: dict[str, object], names: list[str], ratio: float = 1.0) -> dict[str, object]:
            entered.append("echo")
            return {"count": count, "flag": flag, "mode": mode, "payload": payload, "names": names, "ratio": ratio}

        return mcp

    monkeypatch.setattr(server, "build", with_echo)
    return entered


def answer(capsys: pytest.CaptureFixture[str]) -> dict[str, Any]:
    # Exactly one JSON object on standard output.
    value = json.loads(capsys.readouterr().out)
    assert set(value) == {"ok", "data", "warnings", "error"}
    return value


def mcp_call(capsys: pytest.CaptureFixture[str], *words: str, home: Path | None = None) -> tuple[int, dict[str, Any]]:
    code = run([*(["--home", str(home)] if home is not None else []), "mcp", *words])
    return code, answer(capsys)


def test_dispatch_collect_refuses_missing_runs_and_other_actions(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    code, result = mcp_call(capsys, "dispatch", "-p", "action", "collect", "-p", "id", "missing", home=tmp_path)
    assert (code, result["error"]) == (1, {"code": "failed", "message": "unknown dispatch missing"})
    for action in ("start", "progress", "close", "forget"):
        code, result = mcp_call(capsys, "dispatch", "-p", "action", action, "-p", "id", "missing", "-p", "abandon", "false", home=tmp_path)
        assert (code, result["error"]["code"]) == (2, "usage")
    assert run(["--home", str(tmp_path), "collect", "missing"]) == 2


DEFAULTS = {"count": "1", "flag": "true", "mode": "fast", "payload": "{}", "names": "[]"}


def complete(words: list[str]) -> list[str]:
    # Valid values for every echo field the words do not set, so a failure can only come from the words.
    given = {match.group(1) for path in words[1::2] if (match := re.match(r"\$?(?:\.|\[')?(\w+)", path))}
    return ["echo", *words, *(part for name, text in DEFAULTS.items() if name not in given for part in ("-p", name, text))]


@pytest.mark.usefixtures("echo")
def test_typing_follows_the_input_schema(capsys: pytest.CaptureFixture[str], tmp_path: Path) -> None:
    code, result = mcp_call(
        capsys,
        *("echo", "-p", "count", "42", "-p", "flag", "false", "-p", "mode", "slow", "-p", "ratio", "0.5"),
        *("-p", "payload", '{"a": [1, 2]}', "-p", "names", '["x"]'),
        home=tmp_path,
    )
    assert code == 0
    assert result["data"] == {"count": 42, "flag": False, "mode": "slow", "payload": {"a": [1, 2]}, "names": ["x"], "ratio": 0.5}
    assert result["error"] is None
    assert result["warnings"] == []


@pytest.mark.usefixtures("echo")
@pytest.mark.parametrize(
    ("words", "payload", "names"),
    [
        (["-p", "names[0]", "a", "-p", "names[1]", "b"], {}, ["a", "b"]),
        (["-p", "names", "[]", "-p", "names[0]", "a"], {}, ["a"]),
        (["-p", "$.names[0]", "a"], {}, ["a"]),
        (["-p", "$['names'][0]", "a"], {}, ["a"]),
        (["-p", "payload.count", "3"], {"count": "3"}, []),
        (["-p", "payload.inner.deep", "x"], {"inner": {"deep": "x"}}, []),
        (["-p", "payload.items[0].id", "7", "-p", "payload.items[0].name", "n"], {"items": [{"id": "7", "name": "n"}]}, []),
        (["-p", "payload['goals/x.json']", "tag"], {"goals/x.json": "tag"}, []),
        (["-p", "payload['a.b c']", "1", "-p", "payload.other-key", "2"], {"a.b c": "1", "other-key": "2"}, []),
    ],
)
def test_path_forms_and_untyped_values_stay_text(capsys: pytest.CaptureFixture[str], tmp_path: Path, words: list[str], payload: dict[str, Any], names: list[str]) -> None:
    code, result = mcp_call(capsys, *complete(words), home=tmp_path)
    assert code == 0, result
    assert result["data"]["payload"] == payload
    assert result["data"]["names"] == names


@pytest.mark.usefixtures("echo")
@pytest.mark.parametrize(
    "path",
    ["$.", "a..b", "..a", "a.*", "*", "a[*]", "a[?(@.x)]", "a[1:2]", "a[-1]", "a[x]", "$a", "a.", "a b", "a['x'", '$["x"]', "a[1.5]", "1a"],
)
def test_unsupported_paths_are_refused_by_the_parser(capsys: pytest.CaptureFixture[str], tmp_path: Path, path: str) -> None:
    code, result = mcp_call(capsys, *complete(["-p", path, "1"]), home=tmp_path)
    assert code == 2
    assert result["ok"] is False
    assert result["data"] is None
    assert result["error"]["code"] == "usage"
    assert result["error"]["message"].startswith(f"unsupported path {path!r}")


@pytest.mark.usefixtures("echo")
@pytest.mark.parametrize("path", ["", "$"])
def test_an_empty_path_is_refused_by_the_parser(capsys: pytest.CaptureFixture[str], tmp_path: Path, path: str) -> None:
    code, result = mcp_call(capsys, *complete(["-p", path, "1"]), home=tmp_path)
    assert (code, result["error"]) == (2, {"code": "usage", "message": "a path cannot be empty"})


@pytest.mark.usefixtures("echo")
@pytest.mark.parametrize(
    ("words", "message"),
    [
        (["-p", "count", "many"], "'many' is not an integer"),
        (["-p", "ratio", "half"], "'half' is not a number"),
        (["-p", "flag", "yes"], "'yes' is not true or false"),
        (["-p", "payload", "[1]"], "'[1]' is not a JSON object"),
        (["-p", "names", '{"a": 1}'], "is not a JSON array"),
        (["-p", "names", "not json"], "'not json' is not JSON"),
        (["-p", "count", "1", "-p", "count", "2"], "count: set twice"),
        (["-p", "names[1]", "b"], "names[1]: set an array from [0] and in order"),
        (["-p", "names[0]", "a", "-p", "names.x", "b"], "'names' already holds a value of another kind"),
        (["-p", "payload.a", "1", "-p", "payload", "{}"], "payload: set twice"),
    ],
)
def test_values_that_do_not_fit_are_refused_by_the_parser(capsys: pytest.CaptureFixture[str], tmp_path: Path, words: list[str], message: str) -> None:
    code, result = mcp_call(capsys, *complete(words), home=tmp_path)
    assert code == 2
    assert result["error"]["code"] == "usage"
    assert message in result["error"]["message"]
    assert "Input validation error" not in result["error"]["message"]


def test_the_schema_check_runs_before_the_tool(echo: list[str], capsys: pytest.CaptureFixture[str], tmp_path: Path) -> None:
    code, result = mcp_call(capsys, *complete(["-p", "mode", "medium"]), home=tmp_path)
    assert code == 2
    assert result["error"]["code"] == "usage"
    assert "Input validation error" in result["error"]["message"]
    assert echo == []


@pytest.mark.usefixtures("echo")
def test_input_from_a_file_and_standard_input(capsys: pytest.CaptureFixture[str], tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    arguments = {"count": 3, "flag": True, "mode": "fast", "payload": {"n": 1}, "names": ["z"]}
    file = tmp_path / "args.json"
    file.write_text(json.dumps(arguments), encoding="utf-8")
    code, result = mcp_call(capsys, "echo", "--input", str(file), home=tmp_path)
    assert code == 0
    assert result["data"] == {**arguments, "ratio": 1.0}
    monkeypatch.setattr("sys.stdin", io.TextIOWrapper(io.BytesIO(json.dumps(arguments).encode()), encoding="utf-8"))
    code, from_input = mcp_call(capsys, "echo", "--input", "-", home=tmp_path)
    assert code == 0
    assert from_input["data"] == result["data"]


@pytest.mark.usefixtures("echo")
def test_standard_input_is_read_as_utf8_like_a_file(capsys: pytest.CaptureFixture[str], tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    raw = json.dumps({"count": 1, "flag": True, "mode": "fast", "payload": {"text": "café"}, "names": ["z"]}, ensure_ascii=False).encode("utf-8")
    file = tmp_path / "args.json"
    file.write_bytes(raw)
    _, from_file = mcp_call(capsys, "echo", "--input", str(file), home=tmp_path)
    monkeypatch.setattr("sys.stdin", io.TextIOWrapper(io.BytesIO(raw), encoding="cp1252"))
    code, from_input = mcp_call(capsys, "echo", "--input", "-", home=tmp_path)
    assert code == 0
    assert from_input["data"]["payload"] == {"text": "café"}
    assert from_input["data"] == from_file["data"]


@pytest.mark.usefixtures("echo")
@pytest.mark.parametrize("content", ["not json", "[1, 2]"])
def test_input_must_be_one_json_object(capsys: pytest.CaptureFixture[str], tmp_path: Path, content: str) -> None:
    file = tmp_path / "args.json"
    file.write_text(content, encoding="utf-8")
    code, result = mcp_call(capsys, "echo", "--input", str(file), home=tmp_path)
    assert code == 2
    assert result["error"]["code"] == "usage"


@pytest.mark.usefixtures("echo")
def test_input_cannot_mix_with_assignments_or_be_missing(capsys: pytest.CaptureFixture[str], tmp_path: Path) -> None:
    file = tmp_path / "args.json"
    file.write_text("{}", encoding="utf-8")
    code, result = mcp_call(capsys, "echo", "--input", str(file), "-p", "count", "1", home=tmp_path)
    assert (code, result["error"]["code"]) == (2, "usage")
    code, result = mcp_call(capsys, "echo", "--input", str(tmp_path / "missing.json"), home=tmp_path)
    assert (code, result["error"]["code"]) == (2, "usage")


def test_unknown_tool_and_arguments_without_a_tool_are_usage_errors(capsys: pytest.CaptureFixture[str], tmp_path: Path) -> None:
    code, result = mcp_call(capsys, "nothing", home=tmp_path)
    assert (code, result["error"]["code"]) == (2, "usage")
    assert "unknown tool 'nothing'" in result["error"]["message"]
    code, result = mcp_call(capsys, "-p", "action", "list", home=tmp_path)
    assert (code, result["error"]["code"]) == (2, "usage")
    code, result = mcp_call(capsys, "nothing", "--help", home=tmp_path)
    assert (code, result["error"]["code"]) == (2, "usage")


def test_help_lists_every_tool(capsys: pytest.CaptureFixture[str], tmp_path: Path) -> None:
    async def listed() -> list[Any]:
        async with create_connected_server_and_client_session(build(tmp_path)) as session:
            return (await session.list_tools()).tools

    tools = anyio.run(listed)
    assert run(["--home", str(tmp_path), "mcp", "--help"]) == 0
    overview = capsys.readouterr().out
    for tool in tools:
        assert f"\n  {tool.name}  " in overview
        assert run(["--home", str(tmp_path), "mcp", tool.name, "--help"]) == 0
        text = capsys.readouterr().out
        assert text.startswith(f"{tool.name}\n\n{tool.description}\n\nInput schema:\n")
        assert json.loads(text.split("Input schema:\n", 1)[1]) == tool.inputSchema


def test_limits_equals_mcp_and_is_a_fresh_array(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]) -> None:
    bench = Bench(tmp_path, monkeypatch)
    write_settings(bench.home, ACCOUNTS)
    quota = copilot_quota("premium_interactions", budgetMetadata={"entitlement": 300, "remainingPercentage": 80, "overage": 9, "overageLimit": 60, "overageAllowedWhenExhausted": True})
    bench.metadata("copilot", copilot_replies([quota]))

    async def over_mcp() -> Any:
        async with create_connected_server_and_client_session(build(bench.home)) as session:
            result = await session.call_tool("limits", {"accounts": ["copilot-a", "claude-a"]})
            assert not result.isError
            assert result.structuredContent is not None
            return result.structuredContent["result"]

    reports = anyio.run(over_mcp)
    code, result = mcp_call(capsys, "limits", "-p", "accounts[0]", "copilot-a", "-p", "accounts[1]", "claude-a", home=bench.home)
    assert code == 0
    assert isinstance(result["data"], list)
    assert result["data"][0]["observed_at"] > reports[0]["observed_at"]
    assert result["data"] == [reports[0] | {"observed_at": result["data"][0]["observed_at"]}, reports[1]]
    assert [account["rows"][0]["left"] for account in result["data"]] == ["80%", "unknown"]


@pytest.mark.parametrize(
    ("action", "service", "text"),
    [("progress", "dispatch_progress", "skipped 3 bytes\nmember output"), ("close", "close_dispatch", "closed: dispatch run-1")],
)
def test_string_results_are_the_unwrapped_value(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str], action: str, service: str, text: str) -> None:
    monkeypatch.setattr(server, service, lambda _home, _id, **_kwargs: text)
    code, result = mcp_call(capsys, "dispatch", "-p", "action", action, "-p", "id", "run-1", home=tmp_path)
    assert code == 0
    assert result == {"ok": True, "data": text, "warnings": [], "error": None}


def test_strategy_read_equals_the_cli_answer(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]) -> None:
    repo, home = tmp_path / "repo", tmp_path / "home"
    repo.mkdir()
    history(seed(repo))
    monkeypatch.chdir(repo)
    assert run(["--home", str(home), "backlog", "show", ITEM_ONE, "--json"]) == 0
    expected = answer(capsys)
    code, result = mcp_call(capsys, "backlog", "-p", "action", "show", "-p", "id", ITEM_ONE, home=home)
    assert code == 0
    assert result == expected
    code, result = mcp_call(capsys, "goals", "-p", "action", "list", "-p", "all", "true", home=home)
    assert code == 0
    assert result["data"]["goals"]


@pytest.mark.parametrize(("tool", "identifier"), [("goals", GOAL), ("backlog", None)])
def test_strategy_pages_round_trip_with_file_tags(paging_repo: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str], tool: str, identifier: str | None) -> None:
    monkeypatch.chdir(paging_repo)
    home = tmp_path / "home"
    action = "list" if identifier is None else "show"
    ids = [] if identifier is None else [identifier]
    assert run(["--home", str(home), tool, action, *ids, "--all", "--json"]) == 0
    expected = answer(capsys)["data"]
    assert expected["tags"]
    assert expected["counts"]
    words = [tool, "-p", "action", action, "-p", "all", "true", *(["-p", "id", identifier] if identifier is not None else [])]
    code, first = mcp_call(capsys, *words, "-p", "max_tokens", "1", home=home)
    assert code == 0, first
    page = first["data"]
    assert page["pages"] > 1
    tag = page["tag"]
    pieces = []
    for number in range(1, page["pages"] + 1):
        if number > 1:
            code, result = mcp_call(capsys, *words, "-p", "max_tokens", "1", "-p", "page", str(number), "-p", "tag", tag, home=home)
            assert code == 0, result
            page = result["data"]
        assert set(page) == {"text", "page", "pages", "tag", "next"}
        assert (page["page"], page["tag"]) == (number, tag)
        if number < page["pages"]:
            assert all(value in page["next"] for value in (tool, str(number + 1), tag, "max_tokens"))
        else:
            assert page["next"] == ""
        pieces.append(page["text"])
    rendered = "".join(pieces)
    assert rendered == json.dumps(expected, ensure_ascii=False, indent=2)
    assert json.loads(rendered) == expected


@pytest.mark.integration
@pytest.mark.parametrize("view", ["overview", "takeover"])
def test_status_pages_reassemble_both_views(shared_repo: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str], view: str) -> None:
    home = tmp_path / "home"
    repo = shared_repo
    git = shutil.which("git")
    assert git is not None
    only_on_path(monkeypatch, Path(git).parent)
    launch = register_launch(home, repo=repo)
    monkeypatch.setenv("LEGION_LAUNCH_ID", launch)
    backlog_list(repo)
    if view == "overview":
        (repo / ".git/legion/head.json").write_text("{broken", encoding="utf-8")
    preview = "é" * 8192
    handoff = repo / ".legion/state/handoff/fixture-guardian.md"
    handoff.parent.mkdir(exist_ok=True)
    handoff.write_text(preview + "omitted", encoding="utf-8")
    local = {**ACCOUNTS[0], "command": str(home / "missing-fixture-agent")}
    accounts = [local, *({"id": f"codex-{number:02}", "tool": "codex", "worker": "ssh:worker-a"} for number in range(50))]
    write_settings(home, accounts)
    for number in range(51):
        assert reserve(home, f"dispatch-{number:02}", repo=repo)

    words = ["status", "-p", "view", view, "-p", "repo", str(repo)]
    code, whole = mcp_call(capsys, *words, home=home)
    assert code == 0, whole
    expected = whole["data"]

    code, result = mcp_call(capsys, *words, "-p", "max_tokens", "1", home=home)
    assert code == 0, result
    first = result["data"]
    assert first["pages"] > 2
    tag = first["tag"]
    assert mcp_call(capsys, *words, "-p", "max_tokens", "0", home=home) == (0, whole)
    assert mcp_call(capsys, *words, "-p", "max_tokens", "100000", home=home) == (0, whole)

    monkeypatch.chdir(repo)
    assert run(["--home", str(home), "status", "--json"]) == 0
    cli = answer(capsys)["data"]
    assert len(cli["accounts"]) == len(cli["dispatches"]) == 51
    if view == "overview":
        assert any("tag record" in warning for warning in cli["warnings"])
        assert expected == cli

    handoff.write_text("Updated handoff", encoding="utf-8")
    write_settings(home, accounts[:1])

    def unexpected_probe(*_args: object, **_kwargs: object) -> Any:
        pytest.fail("a status continuation ran a probe")

    monkeypatch.setattr(anyio, "open_process", unexpected_probe)
    monkeypatch.setattr(_takeover, "limit_summary", unexpected_probe)
    paged_words = [*words, "-p", "max_tokens", "1"]
    unknown_tag = "0" * 64

    def continuation(page_tag: str, page: int = 2) -> tuple[int, dict[str, Any]]:
        return mcp_call(capsys, *paged_words, "-p", "page", str(page), "-p", "tag", page_tag, home=home)

    if view == "takeover":
        receipt = launch_path(home, launch)
        original = receipt.read_bytes()
        receipt.unlink()
        for page_tag in (tag, unknown_tag):
            code, refused = continuation(page_tag)
            assert code == 1
            assert "no Guardian launch" in refused["error"]["message"]
        receipt.write_bytes(original)
        with monkeypatch.context() as other_launch:
            other_launch.setenv("LEGION_LAUNCH_ID", register_launch(home, repo=repo))
            code, refused = continuation(tag)
            assert code == 1
            assert "read again from page 1" in refused["error"]["message"]

    pieces = [first["text"]]
    for number in range(2, first["pages"] + 1):
        code, result = continuation(tag, number)
        assert code == 0, result
        page = result["data"]
        assert (page["page"], page["pages"], page["tag"]) == (number, first["pages"], tag)
        assert bool(page["next"]) == (number < first["pages"])
        pieces.append(page["text"])
    rendered = "".join(pieces)
    assert tag == sha256(rendered.encode()).hexdigest()
    assert rendered == json.dumps(expected, ensure_ascii=False, indent=2)
    if view == "takeover":
        brief = json.loads(rendered)
        for name in ("accounts", "dispatches"):
            collection = brief[name]
            assert len(collection["items"]) == 50
            assert collection["partial"] is True
            assert collection["full_read"] == "legion status --json"
        assert brief["strategy"]["tags"]
        assert brief["files"]["handoff"] == {"path": str(handoff.resolve()), "state": "ok", "text": preview, "truncated": True}


def test_a_tool_failure_keeps_its_message(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]) -> None:
    monkeypatch.chdir(tmp_path)
    code, result = mcp_call(capsys, "goals", "-p", "action", "show", home=tmp_path)
    assert code == 1
    assert result["error"] == {"code": "failed", "message": "id is required for show and not allowed for list"}


def test_a_write_without_a_launch_fails_with_the_guardian_message(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]) -> None:
    repo = make_repo(tmp_path, "shared", monkeypatch)
    monkeypatch.delenv("LEGION_LAUNCH_ID")
    arguments = {"action": "add", "item": {"title": "Idea", "origin": "owner", "reason": "Later"}, "intent": "Park it.", "tags": {}, "repo": str(repo)}
    code, result = mcp_call(capsys, "backlog_write", "--input", _write_json(tmp_path, arguments), home=tmp_path)
    assert code == 1
    assert result["error"]["code"] == "failed"
    assert "no Guardian launch" in result["error"]["message"]


def _write_json(folder: Path, value: object) -> str:
    file = folder / "write.json"
    file.write_text(json.dumps(value), encoding="utf-8")
    return str(file)


def test_a_write_with_a_launch_changes_state(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]) -> None:
    repo = make_repo(tmp_path, "shared", monkeypatch)
    words = ["-p", "action", "add", "-p", "intent", "Park the idea.", "-p", "item", '{"title": "Idea", "origin": "owner", "reason": "Later"}', "-p", "tags", "{}", "-p", "repo", str(repo)]
    code, result = mcp_call(capsys, "backlog_write", *words, home=tmp_path)
    assert code == 0, result
    assert result["data"]["item"]["title"] == "Idea"


@pytest.mark.parametrize("marker", [("LEGION_ROLE", "member"), ("LEGION_TASK", "task.md")])
def test_member_marker_refuses_every_bridge_tool(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str], marker: tuple[str, str]) -> None:
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv(*marker)
    expected = {"ok": False, "data": None, "warnings": [], "error": {"code": "refused", "message": "The Legion bridge refuses member sessions"}}
    assert mcp_call(capsys, "goals", "-p", "action", "list", home=tmp_path) == (1, expected)
    for tool in sorted(TOOLS | {"unknown"}):
        assert mcp_call(capsys, tool, "--input", "-", home=tmp_path) == (1, expected)
    assert not list(tmp_path.iterdir())

    invalid_home = tmp_path / ".legion"
    (invalid_home / "configuration").mkdir(parents=True)
    assert mcp_call(capsys, "backlog", "--input", "missing.json", "-p", "action", "list", home=invalid_home) == (1, expected)

    def unexpected(*_args: object) -> Any:
        pytest.fail("a member call reached tool setup or argument loading")

    monkeypatch.setattr(server, "build", unexpected)
    assert anyio.run(server.call, invalid_home, "goals", unexpected).model_dump() == expected
