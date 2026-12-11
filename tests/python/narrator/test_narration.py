import json
import subprocess
import threading
from collections.abc import Callable
from pathlib import Path
from types import ModuleType
from typing import Any

import pytest
from test_sources import GH_FIELDS, STATUS, dispatch
from test_watch import (
    GOALS,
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
        self.inputs: list[str] = []
        self.directories: list[Path] = []
        self.init: list[dict] = [INIT]
        self.reply: str | None = json.dumps(PROSE)
        self.is_error = False
        self.started = threading.Event()
        self.block = threading.Event()
        self.block.set()

    def close(self, intent: str, *, outcome: str = "done", report: Path | None = None) -> None:
        prior = self.responses[STATUS]["recent_dispatches"]
        run = dispatch(outcome, f"closed-{len(prior)}")
        prior.insert(0, {**run, "intent": intent, "ended": stamp(len(prior)), "report": str(report) if report else ""})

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
    watcher = start_watcher(account="claude-a")
    settle(watcher, 0)
    client.close("Judge the work")
    settle(watcher, 5)
    settle(watcher, 20)
    data = read(tmp_path)
    assert len(client.inputs) == 1
    assert not client.directories[0].exists()
    if init == [INIT]:
        assert data["mode"] == "narration"
        assert data["narrative"] == PROSE
        assert data["narratedThrough"] == data["recent"][0]["id"]
    else:
        assert data["mode"] == "metrics-only"
        assert data["sourceHealth"]["narrator"]["state"] == "unavailable"
        assert "isolation" in capsys.readouterr().out.lower()
        assert data["narratedAt"] is None
        client.close("Reflect on the work")
        settle(watcher, 30)
        settle(watcher, 90)
        assert len(client.inputs) == 1
        assert read(tmp_path)["recent"][0]["intent"] == "Reflect on the work"


def test_only_settled_evidence_starts_one_bounded_call(tmp_path: Path, start_watcher: Callable, client: Client) -> None:
    client.handoff += "## Branch\nPR #1\n"
    pr = ("gh", "pr", "view", "1", "--repo", "example/project", "--json", GH_FIELDS)
    client.responses[pr] = {"number": 1, "title": "one", "state": "OPEN", "headRefOid": "a" * 40, "statusCheckRollup": []}
    watcher = start_watcher(account="claude-a")
    settle(watcher, 0)
    client.responses[pr]["statusCheckRollup"] = [{"name": "lint", "conclusion": "FAILURE"}]
    client.responses[LIMITS][0]["running"] = 2
    client.responses[STATUS]["dispatches"] = [dispatch("running")]
    settle(watcher, 270)
    settle(watcher, 300)
    data = read(tmp_path)
    assert data["pr"][0]["checks"][0]["state"] == "FAILURE"
    assert data["counts"]["activeRuns"] == 1
    assert data["recent"] == []
    assert not client.inputs
    client.close("Verified checks at /private/path")
    client.close("api_key=test-marker", outcome="failed")
    settle(watcher, 305)
    for i in range(18):
        client.close(f"{i} {'文' * 650}")
    settle(watcher, 315)
    settle(watcher, 329)
    assert not client.inputs
    settle(watcher, 330)
    assert len(client.inputs) == 1
    prompt = client.inputs[0]
    assert len(prompt.encode()) <= 8192
    assert "whatHappened" in prompt
    assert "17 文" in prompt
    assert "project instruction marker" not in prompt
    assert "/private/path" not in prompt
    assert "test-marker" not in prompt
    assert read(tmp_path)["narratedAt"] == stamp(330)
    settle(watcher, 600)
    assert len(client.inputs) == 1


def test_reply_after_newer_batch_is_discarded(tmp_path: Path, start_watcher: Callable, client: Client) -> None:
    watcher = start_watcher(account="claude-a")
    settle(watcher, 0)
    client.close("Judge the work")
    client.commit("## Open decisions\nPublish?\n")
    settle(watcher, 5)
    client.block.clear()
    try:
        settle(watcher, 20, slow="narrator")
        assert client.started.wait(3)
        client.close("Reflect on the work")
        settle(watcher, 25, slow="narrator")
        settle(watcher, 55, slow="narrator")
        assert read(tmp_path)["updatedAt"] == stamp(55)
        assert read(tmp_path)["recent"][0]["intent"] == "Reflect on the work"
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
    assert "Reflect" in client.inputs[1]
    assert read(tmp_path)["narratedThrough"] == read(tmp_path)["recent"][0]["id"]


def test_context_changes_keep_in_flight_and_published_narration(tmp_path: Path, start_watcher: Callable, client: Client) -> None:
    watcher = start_watcher(account="claude-a")
    settle(watcher, 0)
    client.close("Verify the result")
    settle(watcher, 5)
    client.block.clear()
    try:
        settle(watcher, 20, slow="narrator")
        assert client.started.wait(3)
        client.responses[GOALS]["goals"][0]["milestones"][0]["stage"] = "Judge"
        client.commit("## State\nActivity: Reviewing the result.\n")
        settle(watcher, 60, slow="narrator")
        assert read(tmp_path)["work"]["stage"] == "Judge"
        assert read(tmp_path)["work"]["activity"] == "Reviewing the result."
    finally:
        client.block.set()
    settle(watcher, 65)
    assert read(tmp_path)["narrative"] == PROSE
    assert read(tmp_path)["narratedThrough"] == "closed-0"
    client.responses[GOALS]["goals"][0]["milestones"][0]["stage"] = "Reflect"
    client.commit("## State\nActivity: Closing the milestone.\n")
    settle(watcher, 130)
    data = read(tmp_path)
    assert data["work"]["stage"] == "Reflect"
    assert data["work"]["activity"] == "Closing the milestone."
    assert data["sourceHealth"]["narrator"] == {"state": "current", "observedAt": stamp(65)}
    assert len(client.inputs) == 1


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
    watcher = start_watcher(account="claude-a")
    settle(watcher, 0)
    client.close("Judge the work")
    settle(watcher, 5)
    settle(watcher, 20)
    previous = read(tmp_path)
    client.reply = reply
    client.close("Reflect on the work")
    settle(watcher, 30)
    settle(watcher, 80)
    data = read(tmp_path)
    assert previous["narrative"] == data["narrative"] == PROSE
    assert previous["narratedAt"] == data["narratedAt"] == stamp(20)
    assert previous["narratedThrough"] == data["narratedThrough"] != data["recent"][0]["id"]
    assert data["sourceHealth"]["narrator"] == {"state": "stale", "observedAt": stamp(20)}
    settle(watcher, 180)
    assert len(client.inputs) == 2


@pytest.mark.parametrize("case", ["missing-account", "container", "ssh", "wrong-tool", "no-directory"])
def test_metrics_survive_unavailable_selection(tmp_path: Path, start_watcher: Callable, client: Client, case: str, capsys: pytest.CaptureFixture) -> None:
    row = client.responses[STATUS]["accounts"][0]
    if case == "wrong-tool":
        row["tool"] = "codex"
    elif case == "no-directory":
        row["config_dir"] = None
    elif case in {"container", "ssh"}:
        row["placement"] = case
    watcher = start_watcher(account="other" if case == "missing-account" else "claude-a")
    settle(watcher, 0)
    client.close("Judge the work")
    settle(watcher, 5)
    settle(watcher, 20)
    data = read(tmp_path)
    assert not client.inputs
    assert data["mode"] == "metrics-only"
    assert data["work"]["stage"] == "Tasks"
    assert data["recent"][0]["intent"] == "Judge the work"
    assert data["sourceHealth"]["narrator"]["state"] == "unavailable"
    assert "metrics only" in capsys.readouterr().out.lower()


def test_closed_report_summary_reaches_snapshot_and_prompt(tmp_path: Path, start_watcher: Callable, client: Client) -> None:
    report = tmp_path / "report.md"
    report.write_text("## Summary\nTests passed.\n## Details\nBody marker.\n", encoding="utf-8")
    watcher = start_watcher(account="claude-a")
    settle(watcher, 0)
    client.commit("## State\nActivity: Fixed /private/folder\n## Next action\nReview check.\n")
    client.responses[STATUS]["dispatches"] = [{**dispatch("done", "closed-0"), "report": str(report), "intent": "token=test-marker"}]
    settle(watcher, 5)
    settle(watcher, 20)
    assert not client.inputs
    assert read(tmp_path)["counts"]["finishedOpen"] == 1
    client.responses[STATUS]["dispatches"] = []
    client.close("Check the fix", report=report)
    settle(watcher, 25)
    settle(watcher, 40)
    (prompt,) = client.inputs
    assert all(text in prompt for text in ("Fixed [path]", "Tests passed.", "Tasks"))
    snapshot = read(tmp_path)
    assert snapshot["recent"][0]["summary"] == "Tests passed."
    assert snapshot["recent"][0]["intent"] == "Check the fix"
    assert snapshot["work"]["nextAction"] == "Review check."
    assert all(text not in prompt + json.dumps(snapshot) for text in ("Body marker.", str(report), "test-marker"))
    assert "/private/folder" not in prompt


def test_changed_decision_is_verbatim_with_current_prose(tmp_path: Path, start_watcher: Callable, client: Client) -> None:
    watcher = start_watcher(account="claude-a")
    settle(watcher, 0)
    client.close("Judge the work")
    client.commit("## Open decisions\nPublish?\n")
    settle(watcher, 5)
    settle(watcher, 20)
    client.commit("## Open decisions\nArchive?\n")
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
    watcher = start_watcher(account="claude-a")
    settle(watcher, 0)
    client.close("Judge the work")
    settle(watcher, 5)
    settle(watcher, 20)
    assert read(tmp_path)["mode"] == "metrics-only"
    assert not client.inputs


def test_distinct_narration_failures_print_once(tmp_path: Path, start_watcher: Callable, client: Client, capsys: pytest.CaptureFixture) -> None:
    replies = ["private rejection", "private malformed reply", None, "different rejection", None, "{}"]
    watcher = start_watcher(account="claude-a")
    settle(watcher, 0)
    for i, reply in enumerate(replies):
        client.is_error = i in (0, 3)
        client.reply = reply
        client.close(f"Review attempt {i}")
        settle(watcher, 5 + 60 * i)
        settle(watcher, 20 + 60 * i)
    assert len(client.inputs) == len(replies)
    assert read(tmp_path)["sourceHealth"]["narrator"]["state"] == "unavailable"
    assert capsys.readouterr().out.splitlines() == [
        "Narration failed: the provider rejected the request",
        "Narration failed: the reply was malformed",
        "Narration failed: timed out",
    ]


def test_closed_history_at_startup_and_restart_is_silent(tmp_path: Path, start_watcher: Callable, client: Client) -> None:
    client.close("Already closed")
    client.responses[STATUS]["warnings"] = ["partial"]
    watcher = start_watcher(account="claude-a")
    settle(watcher, 0)
    assert read(tmp_path)["sourceHealth"]["status"]["state"] == "unavailable"
    client.responses[STATUS]["warnings"] = []
    settle(watcher, 5)
    client.responses[STATUS]["dispatches"] = [dispatch("running")]
    client.responses[GOALS]["goals"][0]["milestones"][0]["stage"] = "Judge"
    client.commit("## State\nActivity: Reviewing.\nMilestone stage: legacy\n## Recent evidence\n- legacy | Closed ad hoc work.\n")
    settle(watcher, 60)
    data = read(tmp_path)
    assert [row["intent"] for row in data["recent"]] == ["Already closed"]
    assert data["counts"]["activeRuns"] == 1
    assert data["work"]["stage"] == "Judge"
    assert not client.inputs

    client.close("Newly closed")
    settle(watcher, 65)
    settle(watcher, 80)
    (prompt,) = client.inputs
    assert "Newly closed" in prompt
    assert "Already closed" not in prompt
    assert "legacy" not in prompt

    restarted = start_watcher(account="claude-a")
    settle(restarted, 85)
    settle(restarted, 150)
    data = read(tmp_path)
    assert [row["intent"] for row in data["recent"]] == ["Newly closed", "Already closed"]
    assert len(client.inputs) == 1
    assert data["narratedAt"] is None
    assert not (tmp_path / ".legion/temp/narrator/state.json").exists()
