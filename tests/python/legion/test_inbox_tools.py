import asyncio
import io
import json
import sys
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path

import pytest
from cli_runner import run
from launch_fakes import register_launch
from legion.core._home import repo_key
from legion.core._launch_record import read_guardian_launch, record_thread
from legion.core._stop_event import registered
from legion.mcp._bridge import JsonObject
from legion.mcp.server import build, call
from legion.services.channels import _inbox


@contextmanager
def guardian_launch(home: Path, guardian: str, monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
    launch = register_launch(home, guardian=guardian)
    monkeypatch.setenv("LEGION_LAUNCH_ID", launch)
    with registered(home, account=("claude", "owner"), launch_id=launch, guardian=guardian, repo=repo_key(home)):
        yield


def profile(home: Path, guardian: str) -> None:
    file = home / ".legion/guardians" / guardian / "profile.md"
    file.parent.mkdir(parents=True)
    file.touch()


@pytest.mark.parametrize("by_repo", [False, True])
def test_inbox_tools_send_and_read_for_this_guardian(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, by_repo: bool) -> None:
    guardian = "guardian-a"
    profile(tmp_path, guardian)
    body = "Hello\nfrom: someone else"
    _inbox.send("guardian-c", "Guardian guardian-b", "For someone else", tmp_path)
    repo = tmp_path / "other" / "repo"
    assignment = repo / ".legion/guardian"
    assignment.parent.mkdir(parents=True)
    assignment.write_text(f"{guardian}\n", encoding="utf-8")
    monkeypatch.chdir(tmp_path)
    address = {"repo": "other/repo"} if by_repo else {"guardian": guardian}

    with guardian_launch(tmp_path, "guardian-b", monkeypatch):
        sent = asyncio.run(call(tmp_path, "inbox_write", lambda _: {"action": "send", "text": body, **address}))
    assert sent.ok, sent
    assert isinstance(sent.data, dict)
    assert sent.data == {"id": sent.data["id"], "to": guardian}

    with guardian_launch(tmp_path, guardian, monkeypatch):
        read = asyncio.run(call(tmp_path, "inbox", lambda _: {}))
        assert asyncio.run(call(tmp_path, "inbox", lambda _: {})).data == {"messages": [], "more": False}
    assert read.ok, read
    assert isinstance(read.data, dict)
    assert read.data["more"] is False
    assert isinstance(read.data["messages"], list)
    [message] = read.data["messages"]
    assert isinstance(message, dict)
    at = message["at"]
    assert isinstance(at, str)
    assert at.endswith("+00:00")
    expected = {"id": sent.data["id"], "from": "Guardian guardian-b", "at": at, "text": body}
    if by_repo:
        expected["repo"] = str(repo.resolve())
    assert message == expected
    assert _inbox.has_pending("guardian-c", tmp_path)


@pytest.mark.parametrize("explicit_home", [False, True])
def test_inbox_send_read_roundtrip_via_click(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
    explicit_home: bool,
) -> None:
    home = tmp_path / "alternate home"
    repo = tmp_path / "repo"
    profile(home, "keeper")
    assignment = repo / ".legion/guardian"
    assignment.parent.mkdir(parents=True)
    assignment.write_text("keeper\n", encoding="utf-8")
    monkeypatch.setenv("LEGION_HOME", str(tmp_path if explicit_home else home))
    options = ["--home", str(home)] if explicit_home else []
    monkeypatch.chdir(tmp_path)
    text = "Привіт 👋"
    with guardian_launch(home, "sender", monkeypatch):
        assert run([*options, "mcp", "inbox_write", "-p", "action", "send", "-p", "repo", "repo", "-p", "text", text]) == 0
    sent = json.loads(capsys.readouterr().out)
    assert sent["warnings"] == []
    folder = home / ".legion/inbox/keeper"
    name = f"{sent['data']['id']}.json"
    assert (folder / "new" / name).is_file()
    assert not (tmp_path / ".legion/inbox").exists()

    with guardian_launch(home, "keeper", monkeypatch):
        raw = io.BytesIO()
        with io.TextIOWrapper(raw, encoding="cp1252", errors="strict") as pipe, monkeypatch.context() as patch:
            patch.setattr(sys, "stdout", pipe)
            assert run([*options, "mcp", "inbox"]) == 0
            pipe.flush()
            read = json.loads(raw.getvalue().decode("utf-8"))
    [message] = read["data"]["messages"]
    assert (message["from"], message["text"]) == ("Guardian sender", text)
    assert message.get("repo") == str(repo.resolve())
    assert json.loads((folder / "done" / name).read_bytes())["repo"] == str(repo.resolve())


def test_inbox_batch_marks_only_returned_messages(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    with monkeypatch.context() as clock:
        clock.setattr(_inbox.time, "time_ns", iter((1, 2, 3)).__next__)
        ids = [_inbox.send("keeper", "Guardian sender", text, tmp_path) for text in ("x" * 2500, "next", "last")]
    folder = tmp_path / ".legion/inbox/keeper"
    with guardian_launch(tmp_path, "keeper", monkeypatch):
        first = asyncio.run(call(tmp_path, "inbox", lambda _: {"max_tokens": 1}))
        assert isinstance(first.data, dict)
        assert first.data["more"] is True
        assert [file.stem for file in (folder / "done").glob("*.json")] == ids[:1]
        assert sorted(file.stem for file in (folder / "new").glob("*.json")) == ids[1:]
        rest = asyncio.run(call(tmp_path, "inbox", lambda _: {}))
        assert isinstance(rest.data, dict)
        assert rest.data["more"] is False
    assert sorted(file.stem for file in (folder / "done").glob("*.json")) == ids


@pytest.mark.parametrize(
    ("tool", "fields", "live", "code", "message"),
    [
        ("inbox_write", {}, True, "usage", "inbox_write send takes exactly one of guardian or repo"),
        ("inbox_write", {"guardian": "keeper", "repo": "."}, True, "usage", "inbox_write send takes exactly one of guardian or repo"),
        ("inbox_write", {"guardian": "unknown"}, True, "failed", "unknown Guardian unknown"),
        ("inbox_write", {"guardian": "../outside"}, True, "failed", "unknown Guardian ../outside"),
        ("inbox_write", {"repo": "missing"}, True, "failed", "missing is not an existing folder"),
        ("inbox_write", {"repo": "."}, True, "failed", ". has no assigned Guardian"),
        ("inbox_write", {"guardian": "keeper"}, False, "failed", "inbox_write needs a Guardian launch; open this repository through Legion"),
        ("inbox", {}, False, "failed", "inbox needs a Guardian launch; open this repository through Legion"),
        ("inbox_write", {"guardian": "keeper", "text": ""}, True, "usage", "should be non-empty"),
        ("inbox_write", {"guardian": "keeper", "sender": "someone else"}, True, "usage", "Additional properties are not allowed"),
        ("inbox", {"repo": "."}, True, "usage", "Additional properties are not allowed"),
    ],
)
def test_inbox_write_refusals(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    tool: str,
    fields: dict[str, str],
    live: bool,
    code: str,
    message: str,
) -> None:
    monkeypatch.chdir(tmp_path)
    profile(tmp_path, "keeper")
    arguments: JsonObject = {"action": "send", "text": "hello"} if tool == "inbox_write" else {}
    arguments.update(fields)
    if live:
        with guardian_launch(tmp_path, "keeper", monkeypatch):
            result = asyncio.run(call(tmp_path, tool, lambda _: arguments))
    else:
        monkeypatch.setenv("LEGION_LAUNCH_ID", register_launch(tmp_path, guardian="keeper"))
        result = asyncio.run(call(tmp_path, tool, lambda _: arguments))
    assert not result.ok
    assert result.error is not None
    assert result.error["code"] == code
    error = result.error["message"]
    assert isinstance(error, str)
    assert message in error
    if code == "usage":
        assert error.startswith("Input validation error:")
    assert not (tmp_path / ".legion/inbox").exists()


def test_inbox_write_reports_nudge_failure_with_saved_receipt(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    guardian = "keeper"
    profile(tmp_path, guardian)
    launch_id = register_launch(tmp_path, "codex", "codex-a", guardian=guardian)
    launch = read_guardian_launch(tmp_path, launch_id)
    assert launch is not None
    record_thread(tmp_path, launch, {"hook_event_name": "SessionStart", "session_id": "fixture-thread"})
    monkeypatch.setenv("LEGION_LAUNCH_ID", launch_id)
    with registered(tmp_path, account=("codex", "codex-a"), launch_id=launch_id, guardian=guardian, repo=repo_key(tmp_path)):
        sent = asyncio.run(call(tmp_path, "inbox_write", lambda _: {"action": "send", "guardian": guardian, "text": "hello"}))
    assert sent.ok
    assert sent.warnings == ["message saved; Codex nudge failed."]
    assert _inbox.has_pending(guardian, tmp_path)


def test_inbox_schema_has_no_sender(tmp_path: Path) -> None:
    tools = {tool.name: tool for tool in asyncio.run(build(tmp_path).list_tools())}
    write = tools["inbox_write"]
    assert write.annotations is not None
    assert write.annotations.openWorldHint
    assert set(write.inputSchema["properties"]) == {"action", "text", "guardian", "repo"}
    read = tools["inbox"]
    assert read.annotations is not None
    assert read.annotations.readOnlyHint
    assert set(read.inputSchema["properties"]) == {"max_tokens"}
    for name in ("context", "context_write", "inbox", "inbox_write"):
        assert tools[name].inputSchema["additionalProperties"] is False


@pytest.mark.parametrize(("guardian", "tool"), [("other", "claude"), ("keeper", "codex")])
def test_inbox_refuses_a_registration_that_disagrees_with_the_receipt(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    guardian: str,
    tool: str,
) -> None:
    launch = register_launch(tmp_path, guardian="keeper")
    monkeypatch.setenv("LEGION_LAUNCH_ID", launch)
    with registered(tmp_path, account=(tool, "owner"), launch_id=launch, guardian=guardian, repo=repo_key(tmp_path)):
        result = asyncio.run(call(tmp_path, "inbox", lambda _: {}))
    assert not result.ok
    assert result.error == {"code": "failed", "message": "inbox needs a Guardian launch; open this repository through Legion"}
