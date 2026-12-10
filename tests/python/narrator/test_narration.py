import json
import subprocess
import threading
from collections.abc import Callable
from pathlib import Path
from types import ModuleType
from typing import Any

import pytest
from test_replay import handoff
from test_sources import GH_FIELDS, STATUS, dispatch
from test_watch import (
    HEAD,
    LIMITS,
    Commands,
    read,
    settle,
    stamp,
)
from test_watch import start_watcher as start_watcher_fixture
from test_watch import watch as watch_fixture

start_watcher = start_watcher_fixture
watch = watch_fixture
PROSE = {"whatHappened": "Review finished."}
INIT = {"type": "system", "subtype": "init", "tools": [], "mcp_servers": [], "skills": ["review"], "slash_commands": ["help"]}


class Client(Commands):
    def __init__(self, repo: Path) -> None:
        super().__init__(repo)
        self.login = repo / "selected-account"
        self.login.mkdir()
        self.responses[STATUS]["accounts"][0]["config_dir"] = str(self.login)
        folder = repo / ".legion/temp/narrator"
        folder.mkdir(parents=True)
        (folder / "config.json").write_text('{"account":"claude-a"}', encoding="utf-8")
        self.inputs: list[str] = []
        self.directories: list[Path] = []
        self.init: list[dict] = [INIT]
        self.reply: str | None = json.dumps(PROSE)
        self.is_error = False
        self.started = threading.Event()
        self.block = threading.Event()
        self.block.set()

    def run(self, argv: list[str], **options: Any) -> subprocess.CompletedProcess:
        if argv[0] != "claude":
            return super().run(argv, **options)
        assert argv[1:] == [
            "-p",
            "--model",
            "haiku",
            "--tools",
            "",
            "--strict-mcp-config",
            "--mcp-config",
            '{"mcpServers":{}}',
            "--no-session-persistence",
            "--setting-sources",
            "",
            "--verbose",
            "--output-format",
            "stream-json",
        ]
        assert options["env"]["CLAUDE_CONFIG_DIR"] == str(self.login)
        assert not {"ANTHROPIC_API_KEY", "CLAUDECODE", "CODEX_HOME", "LEGION_TASK"} & options["env"].keys()
        cwd = Path(options["cwd"])
        assert not list(cwd.iterdir())
        assert self.login.parent not in cwd.parents
        assert cwd not in self.directories
        assert 0 < options["timeout"] <= 60
        assert options["env"]["USER"] == "user-a"
        assert options["env"]["USERNAME"] == "user-b"
        self.directories.append(cwd)
        self.inputs.append(options["input"].decode("utf-8"))
        self.started.set()
        assert self.block.wait(5)
        if self.reply is None:
            raise subprocess.TimeoutExpired(argv, options["timeout"])
        result = {"type": "result", "subtype": "success", "is_error": self.is_error, "result": self.reply}
        transcript = [*self.init, {"type": "assistant", "message": {"content": [{"type": "text", "text": "I have no tools."}]}}, result]
        return subprocess.CompletedProcess(argv, int(self.is_error), "\n".join(map(json.dumps, transcript)).encode())


@pytest.fixture
def client(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Client:
    fake = Client(tmp_path)
    (tmp_path / "CLAUDE.md").write_text("project instruction marker", encoding="utf-8")
    monkeypatch.setenv("ANTHROPIC_API_KEY", "test-marker")
    monkeypatch.setenv("CLAUDECODE", "1")
    monkeypatch.setenv("USER", "user-a")
    monkeypatch.setenv("USERNAME", "user-b")
    monkeypatch.setattr(subprocess, "run", fake.run)
    return fake


@pytest.mark.parametrize(
    "init",
    [
        [INIT],
        [],
        [{**INIT, "tools": ["Write"]}],
        [{**INIT, "mcp_servers": ["other"]}],
        [{"type": "system", "subtype": "init"}],
        [INIT, {**INIT, "tools": ["Bash"]}],
        [INIT, {"type": "assistant", "message": {"content": [{"type": "tool_use", "name": "Bash"}]}}],
    ],
)
def test_local_haiku_invocation_requires_empty_init_tools_and_mcp(tmp_path: Path, start_watcher: Callable, client: Client, init: list[dict], capsys: pytest.CaptureFixture) -> None:
    client.init = init
    watcher = start_watcher()
    settle(watcher, 0)
    client.commit(handoff("Judge"))
    settle(watcher, 5)
    settle(watcher, 20)
    data = read(tmp_path)
    assert len(client.inputs) == 1
    assert not client.directories[0].exists()
    if init == [INIT]:
        assert data["mode"] == "narration"
        assert data["narrative"] == PROSE
        assert data["narratedThrough"] == data["lastEvent"]["key"]
    else:
        assert data["mode"] == "metrics-only"
        assert data["sourceHealth"]["narrator"]["state"] == "unavailable"
        assert "isolation" in capsys.readouterr().out.lower()
        assert data["narratedAt"] is None
        client.commit(handoff("Reflect"))
        settle(watcher, 30)
        settle(watcher, 90)
        assert len(client.inputs) == 1
        assert read(tmp_path)["work"]["stage"] == "Reflect"


def test_only_settled_evidence_starts_one_bounded_call(tmp_path: Path, start_watcher: Callable, client: Client) -> None:
    client.history[0] += "## Branch\nPR #1\n"
    pr = ("gh", "pr", "view", "1", "--repo", "example/project", "--json", GH_FIELDS)
    client.responses[pr] = {"number": 1, "title": "one", "state": "OPEN", "headRefOid": "a" * 40, "statusCheckRollup": []}
    watcher = start_watcher()
    settle(watcher, 0)
    client.responses[pr]["statusCheckRollup"] = [{"name": "lint", "conclusion": "FAILURE"}]
    client.responses[LIMITS][0]["running"] = 2
    settle(watcher, 300)
    assert read(tmp_path)["checks"][0]["state"] == "FAILURE"
    assert not client.inputs
    client.commit(handoff("Judge", "- ad hoc | Verified checks at /private/path\n- ad hoc | api_key=test-marker"))
    settle(watcher, 305)
    client.commit(handoff("Reflect", "- ad hoc | Reviewed fixes.\n" + "\n".join(f"- ad hoc | {i} {'文' * 300}" for i in range(50))))
    settle(watcher, 315)
    settle(watcher, 329)
    assert not client.inputs
    settle(watcher, 330)
    assert len(client.inputs) == 1
    prompt = client.inputs[0]
    assert len(prompt.encode()) <= 8192
    assert "whatHappened" in prompt
    assert "49 文" in prompt
    assert "project instruction marker" not in prompt
    assert "/private/path" not in prompt
    assert "test-marker" not in prompt
    assert read(tmp_path)["narratedAt"] == stamp(330)
    settle(watcher, 600)
    assert len(client.inputs) == 1


@pytest.mark.parametrize("change", ["stage", "dispatch"])
def test_reply_after_newer_batch_is_discarded(tmp_path: Path, start_watcher: Callable, client: Client, change: str) -> None:
    watcher = start_watcher()
    settle(watcher, 0)
    client.commit(handoff("Judge") + "## Open decisions\nPublish?\n")
    settle(watcher, 5)
    client.block.clear()
    try:
        settle(watcher, 20, slow="narrator")
        assert client.started.wait(3)
        if change == "stage":
            client.commit(handoff("Reflect"))
        else:
            client.responses[STATUS]["dispatches"] = [dispatch("running")]
        settle(watcher, 25, slow="narrator")
        settle(watcher, 55, slow="narrator")
        assert read(tmp_path)["updatedAt"] == stamp(55)
        if change == "stage":
            assert read(tmp_path)["work"]["stage"] == "Reflect"
        else:
            assert read(tmp_path)["counts"]["activeRuns"] == 1
        assert len(client.inputs) == 1
    finally:
        client.block.set()
    settle(watcher, 56)
    assert read(tmp_path)["narratedThrough"] is read(tmp_path)["narratedAt"] is None
    settle(watcher, 79)
    assert len(client.inputs) == 1
    settle(watcher, 80)
    assert len(client.inputs) == 2
    assert "Judge" in client.inputs[0]
    assert ("Reflect" in client.inputs[1]) == (change == "stage")
    assert read(tmp_path)["narratedThrough"] == read(tmp_path)["lastEvent"]["key"]


@pytest.mark.parametrize("opening", ["```", "```json"])
def test_fenced_reply(watch: ModuleType, opening: str) -> None:
    raw = f"  \r\n{opening}\r\n{json.dumps(PROSE)}\r\n```\n  "
    assert watch.narration.validate_reply(raw) == PROSE


@pytest.mark.parametrize("template", ["Here it is:\n{}", "{}\nDone.", "{}\n{}"])
def test_fence_with_extra_text_is_rejected(watch: ModuleType, template: str) -> None:
    block = f"```json\n{json.dumps(PROSE)}\n```"
    with pytest.raises(ValueError):
        watch.narration.validate_reply(template.format(block, block))


@pytest.mark.parametrize(
    "reply",
    [
        "bad",
        "{}",
        '{"whatHappened":null,' + json.dumps(PROSE)[1:],
        json.dumps({**PROSE, "stage": "Judge"}),
        json.dumps({**PROSE, "whatHappened": False}),
        json.dumps({**PROSE, "whatHappened": "x" * 241}),
        None,
    ],
)
def test_invalid_reply_keeps_timestamped_prose(tmp_path: Path, start_watcher: Callable, client: Client, reply: str | None) -> None:
    watcher = start_watcher()
    settle(watcher, 0)
    client.commit(handoff("Judge"))
    settle(watcher, 5)
    settle(watcher, 20)
    previous = read(tmp_path)
    client.reply = reply
    client.commit(handoff("Reflect"))
    settle(watcher, 30)
    settle(watcher, 80)
    data = read(tmp_path)
    assert previous["narrative"] == data["narrative"] == PROSE
    assert previous["narratedAt"] == data["narratedAt"] == stamp(20)
    assert previous["narratedThrough"] == data["narratedThrough"] != data["lastEvent"]["key"]
    assert data["sourceHealth"]["narrator"] == {"state": "stale", "observedAt": stamp(20)}
    settle(watcher, 180)
    assert len(client.inputs) == 2


@pytest.mark.parametrize("case", ["none", "invalid", "unknown-key", "empty-account", "missing-account", "container", "ssh", "wrong-tool", "no-directory"])
def test_metrics_survive_unavailable_selection(tmp_path: Path, start_watcher: Callable, client: Client, case: str, capsys: pytest.CaptureFixture) -> None:
    config = tmp_path / ".legion/temp/narrator/config.json"
    if case == "none":
        config.write_text("{}", encoding="utf-8")
    elif case == "invalid":
        config.write_text("{", encoding="utf-8")
    elif case == "empty-account":
        config.write_text('{"account":""}', encoding="utf-8")
    elif case == "unknown-key":
        config.write_text('{"account":"claude-a","model":"other"}', encoding="utf-8")
    else:
        row = client.responses[STATUS]["accounts"][0]
        if case == "missing-account":
            config.write_text('{"account":"other"}', encoding="utf-8")
        elif case == "wrong-tool":
            row["tool"] = "codex"
        elif case == "no-directory":
            row["config_dir"] = None
        else:
            row["placement"] = case
    watcher = start_watcher()
    settle(watcher, 0)
    client.commit(handoff("Judge"))
    settle(watcher, 5)
    settle(watcher, 20)
    data = read(tmp_path)
    assert not client.inputs
    assert data["mode"] == "metrics-only"
    assert data["work"]["stage"] == "Judge"
    if case != "none":
        assert data["sourceHealth"]["narrator"]["state"] == "unavailable"
        assert "metrics only" in capsys.readouterr().out.lower()


def test_prompt_redacts_handoff_and_ignores_report(tmp_path: Path, start_watcher: Callable, client: Client) -> None:
    report = tmp_path / "report.md"
    report.write_text("## Summary\nTests passed.\n## Details\nBody marker.\n", encoding="utf-8")
    watcher = start_watcher()
    settle(watcher, 0)
    client.commit(handoff("Judge", "- ad hoc | Fixed /private/folder\n- ad hoc | token=test-marker") + "## Next action\nReview check.\n")
    client.responses[STATUS]["dispatches"] = [{**dispatch("done"), "report": str(report)}]
    settle(watcher, 5)
    settle(watcher, 20)
    (prompt,) = client.inputs
    assert all(text in prompt for text in ("Fixed [path]", "[redacted]"))
    assert all(text not in prompt for text in ("Tests passed.", "Body marker.", "/private/folder", "test-marker"))
    assert read(tmp_path)["work"]["nextAction"] == "Review check."


def test_changed_decision_is_verbatim_with_current_prose(tmp_path: Path, start_watcher: Callable, client: Client) -> None:
    watcher = start_watcher()
    settle(watcher, 0)
    client.commit(handoff("Judge") + "## Open decisions\nPublish?\n")
    settle(watcher, 5)
    settle(watcher, 20)
    client.commit(handoff("Judge") + "## Open decisions\nArchive?\n")
    settle(watcher, 25)
    settle(watcher, 90)
    data = read(tmp_path)
    assert data["sourceHealth"]["narrator"]["state"] == "current"
    assert data["work"]["openDecision"] == "Archive?"
    assert len(client.inputs) == 1


def test_watcher_refuses_provider_cwd_inside_repository(tmp_path: Path, start_watcher: Callable, client: Client, monkeypatch: pytest.MonkeyPatch) -> None:
    tmp = tmp_path / "scratch"
    tmp.mkdir()
    monkeypatch.setattr("tempfile.tempdir", str(tmp))
    watcher = start_watcher()
    settle(watcher, 0)
    client.commit(handoff("Judge"))
    settle(watcher, 5)
    settle(watcher, 20)
    assert read(tmp_path)["mode"] == "metrics-only"
    assert not client.inputs


def test_distinct_narration_failures_print_once(tmp_path: Path, start_watcher: Callable, client: Client, capsys: pytest.CaptureFixture) -> None:
    login_error = "Not logged in · Please run /login"
    replies = [login_error, "private malformed reply", None, login_error, None, "another malformed reply"]
    watcher = start_watcher()
    settle(watcher, 0)
    for i, reply in enumerate(replies):
        client.is_error = reply == login_error
        client.reply = reply
        client.commit(handoff("Judge" if i % 2 == 0 else "Reflect"))
        settle(watcher, 5 + 60 * i)
        settle(watcher, 20 + 60 * i)
    assert len(client.inputs) == len(replies)
    assert read(tmp_path)["sourceHealth"]["narrator"]["state"] == "unavailable"
    assert capsys.readouterr().out.splitlines() == [
        f"Narration failed: {login_error}",
        "Narration failed: the reply was not valid JSON",
        "Narration failed: timed out",
    ]


@pytest.mark.parametrize(
    ("detail", "expected"),
    [
        ("Not logged in\n" + "x" * 150, "Not logged in " + "x" * 106),
        ("x" * 125 + " token=test-marker", "[redacted]"),
        ("Rejected input: internal review detail", "[redacted]"),
    ],
)
def test_client_diagnostic_is_bounded_and_safe(start_watcher: Callable, client: Client, capsys: pytest.CaptureFixture, detail: str, expected: str) -> None:
    client.is_error = True
    client.reply = detail
    watcher = start_watcher()
    settle(watcher, 0)
    client.commit(handoff("Judge", activity="internal review detail"))
    settle(watcher, 5)
    settle(watcher, 20)
    assert capsys.readouterr().out.splitlines() == [f"Narration failed: {expected}"]


@pytest.mark.parametrize("rebuild", ["restart", "divergent"])
def test_history_rebuild_is_silent(tmp_path: Path, start_watcher: Callable, client: Client, rebuild: str) -> None:
    watcher = start_watcher()
    settle(watcher, 0)
    client.responses[STATUS]["dispatches"] = [dispatch("running")]
    client.commit(handoff("Judge"))
    settle(watcher, 5)
    if rebuild == "restart":
        watcher = start_watcher()
    else:
        client.timeline.clear()
    client.commit(handoff("Reflect"))
    settle(watcher, 10)
    settle(watcher, 90)
    data = read(tmp_path)
    stages = ["Reflect", "Judge", "Tasks"] if rebuild == "restart" else ["Reflect"]
    assert [e["detail"].split(" | ")[-1] for e in data["recent"]] == stages
    assert data["counts"]["activeRuns"] == 1
    assert data["narratedAt"] is None
    assert not client.inputs
    assert not (tmp_path / ".legion/temp/narrator/state.json").exists()


def test_dispatch_during_initial_replay_is_live(tmp_path: Path, start_watcher: Callable, client: Client) -> None:
    client.gates[HEAD] = threading.Event()
    watcher = start_watcher()
    try:
        settle(watcher, 0, slow="git")
        client.responses[STATUS]["dispatches"] = [dispatch("done")]
        settle(watcher, 5, slow="git")
    finally:
        client.gates[HEAD].set()
    settle(watcher, 6)
    settle(watcher, 21)
    assert len(client.inputs) == 1
    assert {event["type"] for event in read(tmp_path)["recent"]} == {"stage", "dispatched", "done"}
