import json
import subprocess
import threading
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from types import ModuleType
from typing import Any

import pytest
from test_replay import handoff
from test_sources import GH_FIELDS, STATUS, dispatch
from test_watch import (
    LIMITS,
    Commands,
    read,
    settle,
    stamp,
)
from test_watch import snapshot as snapshot_fixture

snapshot = snapshot_fixture
PROSE = {"whatHappened": "Review finished.", "whatNext": None, "waitingOnOwner": None}
INIT = {"type": "system", "subtype": "init", "tools": [], "mcp_servers": [], "skills": ["review"], "slash_commands": ["help"]}


class Client(Commands):
    def __init__(self, repo: Path) -> None:
        super().__init__(repo)
        self.login = repo / "selected-account"
        self.login.mkdir()
        self.responses[STATUS]["accounts"][0]["config_dir"] = str(self.login)
        folder = repo / ".legion/temp/narrator"
        folder.mkdir(parents=True)
        (folder / "config.json").write_text('{"provider":"claude","account":"claude-a"}', encoding="utf-8")
        self.inputs: list[str] = []
        self.directories: list[Path] = []
        self.init: list[dict] = [INIT]
        self.reply: str | None = json.dumps(PROSE)
        self.is_error = False
        self.environments: list[dict] = []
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
        self.environments.append(options["env"])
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
def test_local_haiku_invocation_requires_empty_init_tools_and_mcp(tmp_path: Path, snapshot: ModuleType, client: Client, init: list[dict], capsys: pytest.CaptureFixture) -> None:
    client.init = init
    with ThreadPoolExecutor(max_workers=7) as pool:
        watcher = snapshot.Watcher(tmp_path, pool)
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


def test_only_settled_evidence_starts_one_bounded_call(tmp_path: Path, snapshot: ModuleType, client: Client) -> None:
    client.history[0] += "## Branch\nPR #1\n"
    pr = ("gh", "pr", "view", "1", "--repo", "example/project", "--json", GH_FIELDS)
    client.responses[pr] = {"number": 1, "title": "one", "state": "OPEN", "headRefOid": "a" * 40, "statusCheckRollup": []}
    with ThreadPoolExecutor(max_workers=7) as pool:
        watcher = snapshot.Watcher(tmp_path, pool)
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
def test_reply_after_newer_batch_is_discarded(tmp_path: Path, snapshot: ModuleType, client: Client, change: str) -> None:
    with ThreadPoolExecutor(max_workers=7) as pool:
        watcher = snapshot.Watcher(tmp_path, pool)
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
                client.responses[STATUS]["dispatches"] = [dispatch("running", tmp_path / "report.md")]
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
        assert "Publish?" in client.inputs[0]
        assert ("Publish?" in client.inputs[1]) == (change == "dispatch")
        assert read(tmp_path)["narratedThrough"] == read(tmp_path)["lastEvent"]["key"]


@pytest.mark.parametrize(
    "reply",
    [
        "bad",
        "{}",
        '{"whatHappened":null,' + json.dumps(PROSE)[1:],
        json.dumps({**PROSE, "stage": "Judge"}),
        json.dumps({**PROSE, "whatNext": False}),
        json.dumps({**PROSE, "whatNext": "x" * 241}),
        None,
    ],
)
def test_invalid_reply_keeps_timestamped_prose(tmp_path: Path, snapshot: ModuleType, client: Client, reply: str | None) -> None:
    with ThreadPoolExecutor(max_workers=7) as pool:
        watcher = snapshot.Watcher(tmp_path, pool)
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


@pytest.mark.parametrize("case", ["none", "invalid", "codex", "wrong-model", "missing-account", "container", "ssh", "wrong-tool", "no-directory"])
def test_metrics_survive_unavailable_selection(tmp_path: Path, snapshot: ModuleType, client: Client, case: str, capsys: pytest.CaptureFixture) -> None:
    config = tmp_path / ".legion/temp/narrator/config.json"
    if case in {"none", "codex"}:
        config.write_text(json.dumps({"provider": case}), encoding="utf-8")
    elif case == "invalid":
        config.write_text("{", encoding="utf-8")
    elif case == "wrong-model":
        config.write_text('{"account":"claude-a","model":"other"}', encoding="utf-8")
    else:
        row = client.responses[STATUS]["accounts"][0]
        if case == "missing-account":
            config.write_text('{"provider":"claude","account":"other"}', encoding="utf-8")
        elif case == "wrong-tool":
            row["tool"] = "codex"
        elif case == "no-directory":
            row["config_dir"] = None
        else:
            row["placement"] = case
    with ThreadPoolExecutor(max_workers=7) as pool:
        watcher = snapshot.Watcher(tmp_path, pool)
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


def test_prompt_redacts_work_and_admitted_summary(tmp_path: Path, snapshot: ModuleType, client: Client) -> None:
    report = tmp_path / "report.md"
    report.write_text("## Summary\nTests passed.\n## Details\nBody marker.\n", encoding="utf-8")
    with ThreadPoolExecutor(max_workers=7) as pool:
        watcher = snapshot.Watcher(tmp_path, pool)
        settle(watcher, 0)
        client.commit(handoff("Judge", "- ad hoc | Fixed /private/folder\n- ad hoc | token=test-marker") + "## Next action\nReview check.\n")
        client.responses[STATUS]["dispatches"] = [dispatch("done", report)]
        settle(watcher, 5)
        client.reply = json.dumps({**PROSE, "whatNext": "Review check.", "waitingOnOwner": "Approve?"})
        settle(watcher, 20)
        (prompt,) = client.inputs
        assert all(text in prompt for text in ("Tests passed.", "Review check.", "[path]", "[redacted]"))
        assert all(text not in prompt for text in ("Body marker.", "/private/folder", "test-marker"))
        assert read(tmp_path)["narrative"] == {**PROSE, "whatNext": "Review check."}


def test_changed_decision_without_new_batch_expires_prose(tmp_path: Path, snapshot: ModuleType, client: Client) -> None:
    with ThreadPoolExecutor(max_workers=7) as pool:
        watcher = snapshot.Watcher(tmp_path, pool)
        settle(watcher, 0)
        client.commit(handoff("Judge") + "## Open decisions\nPublish?\n")
        settle(watcher, 5)
        client.reply = json.dumps({**PROSE, "waitingOnOwner": "Publish?"})
        settle(watcher, 20)
        client.commit(handoff("Judge") + "## Open decisions\nArchive?\n")
        settle(watcher, 25)
        settle(watcher, 90)
        data = read(tmp_path)
        assert data["sourceHealth"]["narrator"]["state"] == "stale"
        assert data["work"]["openDecision"] == "Archive?"
        assert len(client.inputs) == 1


def test_watcher_refuses_provider_cwd_inside_repository(tmp_path: Path, snapshot: ModuleType, client: Client, monkeypatch: pytest.MonkeyPatch) -> None:
    tmp = tmp_path / "scratch"
    tmp.mkdir()
    monkeypatch.setattr("tempfile.tempdir", str(tmp))
    with ThreadPoolExecutor(max_workers=7) as pool:
        watcher = snapshot.Watcher(tmp_path, pool)
        settle(watcher, 0)
        client.commit(handoff("Judge"))
        settle(watcher, 5)
        settle(watcher, 20)
        assert read(tmp_path)["mode"] == "metrics-only"
        assert not client.inputs


def test_client_receives_login_user(tmp_path: Path, snapshot: ModuleType, client: Client, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("USER", "user-a")
    monkeypatch.setenv("USERNAME", "user-b")
    with ThreadPoolExecutor(max_workers=7) as pool:
        watcher = snapshot.Watcher(tmp_path, pool)
        settle(watcher, 0)
        client.commit(handoff("Judge"))
        settle(watcher, 5)
        settle(watcher, 20)
        (env,) = client.environments
        assert env.get("USER") == "user-a"
        assert env.get("USERNAME") == "user-b"


def test_client_error_prints_once(tmp_path: Path, snapshot: ModuleType, client: Client, capsys: pytest.CaptureFixture) -> None:
    client.is_error = True
    client.reply = "Not logged in · Please run /login"
    with ThreadPoolExecutor(max_workers=7) as pool:
        watcher = snapshot.Watcher(tmp_path, pool)
        settle(watcher, 0)
        client.commit(handoff("Judge"))
        settle(watcher, 5)
        settle(watcher, 20)
        settle(watcher, 80)
        assert read(tmp_path)["sourceHealth"]["narrator"]["state"] == "unavailable"
        assert capsys.readouterr().out.splitlines() == ["Narration failed: Not logged in · Please run /login"]


def test_claude_requires_configured_account(tmp_path: Path, snapshot: ModuleType, client: Client, capsys: pytest.CaptureFixture) -> None:
    config = tmp_path / ".legion/temp/narrator/config.json"
    config.write_text('{"provider":"claude"}', encoding="utf-8")
    with ThreadPoolExecutor(max_workers=7) as pool:
        watcher = snapshot.Watcher(tmp_path, pool)
        settle(watcher, 0)
        client.commit(handoff("Judge"))
        settle(watcher, 5)
        settle(watcher, 20)
        assert read(tmp_path)["mode"] == "metrics-only"
        assert read(tmp_path)["work"]["stage"] == "Judge"
        assert not client.inputs
        assert capsys.readouterr().out.splitlines() == ["Set account in the Narrator configuration to use Claude. Using metrics only."]
