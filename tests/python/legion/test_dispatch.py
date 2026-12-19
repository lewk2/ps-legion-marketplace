import json
import os
import re
import shlex
import shutil
import sqlite3
import stat
import subprocess
import sys
from collections.abc import Iterator
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager, suppress
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any
from uuid import UUID

import psutil
import pytest
from click.testing import CliRunner
from dispatch_fakes import MEMBER_INBOX_RECORD, external_dispatch
from fake_cli import write_shim
from foundry_fakes import ACCESS_CALL, TOKEN_ANSWER, foundry
from launch_fakes import authorize
from launcher_fakes import only_on_path, write_executable
from mcp_protocol_fake import Connection
from ssh_fake import Workers
from strategy_fixtures import write_orchestrated_scaffold

from legion.cli import main
from legion.core import (
    _home,
    _settings_io,
    _stop_event,
    _validate,
)
from legion.core._exchange_archive import EXCHANGE_PROTOCOL
from legion.core._launch_record import launch_path
from legion.core._pack import build_member_pack
from legion.core._plugin import PLUGIN_ROOT
from legion.core._settings_models import PersonalisationSettings
from legion.core._stop_event import stop_path
from legion.services.dispatch import (
    DispatchError,
    Receipt,
    Request,
    _admit,
    _attachments,
    _exchange,
    _journal,
    _wait,
    close_dispatch as close_run,
    collect as collect_run,
    progress,
    start,
)
from legion.services.dispatch._admit import fingerprint
from legion.services.installation._uv_tool import plugin_version
from legion.services.limits import (
    configured_accounts,
    limit_reached_line,
)
from legion.services.strategy import goals_list
from waiting import WaitTimeoutError, eventually

if sys.platform == "win32":
    import _winapi

pytestmark = pytest.mark.integration

SESSION = "13131313-1313-1313-1313-131313131313"
BRIEF_TEXT = "private brief contents — test sentinel"
TASK = "Task 5 · Dispatch"
TASK_KEY = "20261217-094500-c3d4/2"
OTHER_TASK_KEY = "20261217-094500-c3d4/3"
INTENT = "The dashboard needs a run summary. Record the reason for each dispatch."
# Starting a container member runs Git and two detached Python processes.
MEMBER_START_TIMEOUT = 75


def git(repo: Path, *args: str) -> str:
    command = shutil.which("git")
    assert command is not None
    return subprocess.check_output([command, "-C", str(repo), *args], encoding="utf-8").strip()


def invoke(command: list[str], timeout: int = 20) -> subprocess.CompletedProcess[str]:
    return subprocess.run(command, capture_output=True, encoding="utf-8", timeout=timeout, check=False)


def unlink_when_released(path: Path) -> None:
    # Windows keeps the brief locked for a moment after the finished runner's tool exits.
    def removed() -> bool:
        with suppress(PermissionError):
            path.unlink()
            return True
        return False

    eventually(removed, f"brief {path.name} to unlock for deletion")


@dataclass(frozen=True)
class Result:
    returncode: int
    stdout: str


@dataclass(frozen=True)
class DispatchBench:
    home: Path
    repo: Path
    worktree: Path
    launch: str

    @property
    def temp(self) -> Path:
        return self.worktree / ".legion" / "temp"

    @property
    def private(self) -> Path:
        # The member's private folder: its checkout is private/repo and its brief private/brief.md.
        return _home.run_folder(self.home) / "local" / _exchange.run_token(os.path.normcase(str(self.worktree)))

    def arguments(self, id: str, *, tool: str = "claude", worktree: Path | None = None, **options: Any) -> dict[str, Any]:
        root = self.worktree if worktree is None else worktree
        return {
            "id": id,
            "repo": str(self.repo),
            "worktree": str(root),
            "account": f"{tool}-a",
            "mode": "build",
            "brief": str(root / ".legion/temp/brief-é.md"),
            "report": str(root / f".legion/temp/{id}.md"),
            "task": TASK,
            "intent": INTENT,
            **options,
        }

    @contextmanager
    def connect(self, command: list[str] | None = None) -> Iterator[Connection]:
        connection = Connection(self.home, command)
        try:
            connection.ready()
            yield connection
        finally:
            connection.close()

    def call(self, id: str, *, server: list[str] | None = None, connection: Connection | None = None, **options: Any) -> dict[str, Any]:
        # A caller that makes several calls passes one connection and skips a server start-up per call.
        if connection is not None:
            send_dispatch(connection, self.arguments(id, **options), 3)
            return connection.receive(3)["result"]
        with self.connect(server) as opened:
            return self.call(id, connection=opened, **options)

    def start(self, id: str, **options: Any) -> dict[str, Any]:
        result = self.call(id, **options)
        assert not result["isError"], result["content"]
        return result["structuredContent"]["result"]

    def admit(self, id: str, **options: Any) -> Receipt:
        return start(self.home, Request(**self.arguments(id, **options)))

    def member_records(self) -> list[dict[str, Any]]:
        return [json.loads(line) for line in (self.temp / "starts").read_text(encoding="utf-8").splitlines()]

    def snapshots(self) -> list[Path]:
        return list(_home.run_folder(self.home).glob("attachments-*"))

    def refuse(self, id: str, reason: str, **options: Any) -> None:
        result = self.call(id, **options)
        assert result["isError"]
        assert reason in result["content"][0]["text"]

    def close_dispatch(self, id: str) -> dict[str, Any]:
        with self.connect() as connection:
            return close_dispatch(connection, id, 3)

    def fake_server(self, action: str, value: str) -> list[str]:
        return [sys.executable, str(Path(__file__).with_name("dispatch_fakes.py")), str(self.home), action, value]

    def cli(self, *args: str) -> list[str]:
        return [sys.executable, "-I", "-m", "legion.cli", "--home", str(self.home), *args]

    def wait(self, id: str, timeout: str = "40") -> Result:
        # In process with a short poll: the runner stays a real process, only the reader skips interpreter start-up.
        result = CliRunner().invoke(main, ["--home", str(self.home), "wait", id, "--timeout", timeout])
        self.wait_for_settlement(id)
        return Result(result.exit_code, result.output)

    def wait_for_settlement(self, id: str) -> None:
        # The runner discards the private folder and releases the target after it records the outcome.
        def settled() -> bool:
            row = _journal.get(self.home, id)
            return row is None or json.loads(row["launch"]).get("remote") != "cleanup"

        with suppress(WaitTimeoutError):
            eventually(settled, f"dispatch {id} to settle", timeout=20)

    @contextmanager
    def held_dispatch(self, id: str, connection: Connection) -> Iterator[dict[str, Any]]:
        hold = self.temp / "hold"
        hold.touch()
        runner = None
        try:
            receipt = self.start(id, connection=connection)
            assert receipt["runner_pid"] is not None
            runner = psutil.Process(receipt["runner_pid"])
            yield receipt
        finally:
            hold.unlink()
            if runner is not None:
                # A terminal journal entry can precede process exit and Windows handle release.
                runner.wait(timeout=20)
                assert self.wait(id).returncode == 0

    def wait_for_start(self) -> None:
        starts = self.temp / "starts"
        # The fake creates the file before it writes the first record.
        eventually(lambda: starts.is_file() and starts.read_bytes().endswith(b"\n"), "fake to record its start", timeout=MEMBER_START_TIMEOUT)

    def wait_for_file(self, path: Path) -> None:
        eventually(path.is_file, f"fake to create {path.name}", timeout=MEMBER_START_TIMEOUT)


@pytest.fixture
def dispatch(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, request: pytest.FixtureRequest) -> Iterator[DispatchBench]:
    home, repo, worktree = (tmp_path / name for name in ("home", "repo", "worktree-é"))
    repo.mkdir()
    checkout = getattr(request, "param", None)
    git(repo, "init", "--quiet", *(["--object-format=sha256"] if checkout == "sha256" else []))
    (repo / ".gitignore").write_text("/.legion/temp/\n", encoding="utf-8")
    write_orchestrated_scaffold(repo)
    git(repo, "add", ".gitignore", ".legion")
    git(repo, "config", "user.name", "Fixture")
    git(repo, "config", "user.email", "fixture@example.invalid")
    git(repo, "commit", "-qm", "initial")
    git(repo, "worktree", "add", "-qb", "fixture", str(worktree))
    if checkout in ("repo", "worktree"):
        home = (repo if checkout == "repo" else worktree) / ".legion/temp/home"
    fake = tmp_path / "tool.py"
    fake.write_text(
        "import hashlib, json, os, stat, subprocess, sys, time\n"
        "from pathlib import Path\n"
        "tool, *args = sys.argv[1:]\n"
        'if tool == "copilot" and "--version" in args:\n'
        f"    version_file = Path({str(tmp_path / 'version')!r})\n"
        '    print(version_file.read_text(encoding="utf-8") if version_file.is_file() else "GitHub Copilot CLI 1.0.125.")\n'
        "    raise SystemExit(0)\n"
        'if "app-server" in args or "--stdio" in args:\n'
        '    probe = Path(__file__).parent / "probe"\n'
        '    with (probe / "calls").open("a", encoding="utf-8") as log:\n'
        '        log.write(tool + "\\n")\n'
        '    if (probe / "hold-first").exists():\n'
        '        (probe / "hold-first").unlink()\n'
        '        (probe / "probing").touch()\n'
        '        while not (probe / "release").exists():\n'
        "            time.sleep(0.02)\n"
        '    fixture = probe / "reply.json"\n'
        "    if not fixture.exists():\n"
        "        raise SystemExit(1)\n"
        f"    sys.path.insert(0, {str(Path(__file__).parent)!r})\n"
        "    from limits_fake_cli import metadata\n"
        '    os.environ["LEGION_FAKE_LOG"] = str(probe)\n'
        "    raise SystemExit(metadata(tool, str(fixture)))\n"
        f"temp = Path({str(worktree / '.legion/temp')!r})\n"
        'record = dict(args=args, cwd=str(Path.cwd()), stdin=sys.stdin.buffer.read().decode("utf-8"), '
        'role=os.environ.get("LEGION_ROLE"), task=os.environ.get("LEGION_TASK"), '
        'launch=os.environ.get("LEGION_LAUNCH_ID"), thread=os.environ.get("CODEX_THREAD_ID"))\n'
        f"{MEMBER_INBOX_RECORD}"
        'if (temp / "history").exists():\n'
        '    record["history"] = subprocess.run(["git", "rev-list", "--count", "HEAD"], capture_output=True, text=True).stdout.strip()\n'
        '    record["legion_folder"] = Path(".legion/temp").exists()\n'
        'if (temp / "read-launch").exists():\n'
        '    record["launch_plan"] = json.loads((Path.cwd().parent / "launch.json").read_text(encoding="utf-8"))\n'
        'with (temp / "starts").open("a", encoding="utf-8") as starts:\n'
        '    starts.write(json.dumps(record) + "\\n")\n'
        f"sessions = Path({str(tmp_path / 'sessions')!r}) / hashlib.sha256(os.getcwd().encode()).hexdigest()\n"
        'if "--resume" in args and not (sessions / args[args.index("--resume") + 1]).exists():\n'
        "    raise SystemExit(4)\n"
        "sessions.mkdir(parents=True, exist_ok=True)\n"
        f"(sessions / {SESSION!r}).touch()\n"
        'if tool == "copilot":\n'
        "    for argument in args:\n"
        '        if argument.startswith("--session-id="):\n'
        '            (Path(os.environ["COPILOT_HOME"]) / "session-state" / argument.split("=", 1)[1]).mkdir(parents=True)\n'
        "output = json.dumps(record)\n"
        f'print(json.dumps(dict(type="result", result=output, session_id={SESSION!r})) if tool == "claude" else output, flush=True)\n'
        f'print("session id: {SESSION}", file=sys.stderr, flush=True)\n'
        'for name, stream in (("emit-out", sys.stdout), ("emit-err", sys.stderr)):\n'
        "    if (temp / name).exists():\n"
        '        stream.write((temp / name).read_text(encoding="utf-8"))\n'
        "        stream.flush()\n"
        "for _ in range(1500):\n"
        '    if not (temp / "hold").exists():\n'
        "        break\n"
        "    time.sleep(0.02)\n"
        'if (temp / "commit").exists():\n'
        '    if (temp / "side-branch").exists():\n'
        '        if (temp / "also-result").exists():\n'
        '            subprocess.run(["git", "-c", "core.hooksPath=/dev/null", "commit", "--allow-empty", "-qm", "result first"], check=True)\n'
        '        if (temp / "tag-side").exists():\n'
        '            subprocess.run(["git", "tag", "side"], check=True)\n'
        '        subprocess.run(["git", "switch", "-qc", "side"], check=True)\n'
        '        if (temp / "drop-result").exists():\n'
        '            subprocess.run(["git", "branch", "-qD", "legion-result"], check=True)\n'
        '    Path("result.txt").write_text("member result", encoding="utf-8")\n'
        '    subprocess.run(["git", "add", "result.txt"], check=True)\n'
        '    subprocess.run(["git", "-c", "core.hooksPath=/dev/null", "commit", "-qm", "member result"], check=True)\n'
        '    if (temp / "two-branches").exists():\n'
        '        subprocess.run(["git", "switch", "-qc", "other"], check=True)\n'
        '        subprocess.run(["git", "-c", "core.hooksPath=/dev/null", "commit", "--allow-empty", "-qm", "other result"], check=True)\n'
        'if (temp / "hold-after-commit").exists():\n'
        '    (temp / "committed").touch()\n'
        "    for _ in range(1500):\n"
        '        if not (temp / "hold-after-commit").exists():\n'
        "            break\n"
        "        time.sleep(0.02)\n"
        'if (temp / "report").exists():\n'
        '    (Path(os.environ["LEGION_TASK"]).parent / "out" / "report.md").write_text("member report", encoding="utf-8")\n'
        'if (temp / "follow-brief").exists():\n'
        '    brief = record["stdin"] or Path(record["task"]).read_text(encoding="utf-8")\n'
        '    instruction = next(line for line in brief.splitlines() if line.startswith("Write the report to `"))\n'
        '    report = Path(instruction.split("`")[1])\n'
        "    report.parent.mkdir(parents=True, exist_ok=True)\n"
        '    report.write_text("member report", encoding="utf-8")\n'
        'raise SystemExit(3 if (temp / "fail").exists() else 0)\n',
        encoding="utf-8",
    )
    agents = []
    for tool in ("claude", "codex", "copilot"):
        program = tmp_path / (f"{tool}.cmd" if os.name == "nt" else tool)
        if os.name == "nt":
            program.write_text(f'@echo off\n"{sys.executable}" "{fake}" {tool} %*\n', encoding="utf-8")
        else:
            program.write_text(f'#!/bin/sh\nexec {shlex.quote(sys.executable)} {shlex.quote(str(fake))} {tool} "$@"\n', encoding="utf-8")
            program.chmod(0o700)
        agents.append({"id": f"{tool}-a", "tool": tool, "configDir": str(home / tool), "command": str(program)})
    settings = _home.settings_path(home)
    settings.parent.mkdir(parents=True)
    settings.write_text(json.dumps({"schemaVersion": 1, "agents": agents, "channels": []}), encoding="utf-8")
    monkeypatch.setattr(_wait, "POLL_SECONDS", 0.05)
    monkeypatch.delenv("LEGION_ROLE", raising=False)
    monkeypatch.delenv("LEGION_TASK", raising=False)
    authorize(repo, monkeypatch, home=home)
    bench = DispatchBench(home, repo, worktree, os.environ["LEGION_LAUNCH_ID"])
    (tmp_path / "probe").mkdir()
    bench.temp.mkdir(parents=True, exist_ok=True)
    (bench.temp / "brief-é.md").write_bytes(BRIEF_TEXT.encode("utf-8"))
    yield bench
    (bench.temp / "hold").unlink(missing_ok=True)
    if (home / ".legion/dispatch.sqlite3").is_file():
        with sqlite3.connect(home / ".legion/dispatch.sqlite3") as db:
            active = db.execute("SELECT id FROM dispatches WHERE state = 'running'").fetchall()
        for (id,) in active:
            bench.wait(id, "12")


@pytest.fixture
def orchestrated_repo(dispatch: DispatchBench) -> DispatchBench:
    (dispatch.repo / ".legion/state").mkdir()
    goals_list(dispatch.repo)
    return dispatch


def test_dispatch_start_logs_inside_the_admission_guard(orchestrated_repo: DispatchBench) -> None:
    bench = orchestrated_repo
    assert not bench.admit("run-1").skip
    bench.wait_for_start()
    log = json.loads((bench.repo / ".legion/temp/activity.json").read_bytes())
    assert log["entries"][-1]["what"] == "dispatch: started run-1"


def test_failed_spawn_logs_nothing(orchestrated_repo: DispatchBench) -> None:
    bench = orchestrated_repo
    log = bench.repo / ".legion/temp/activity.json"
    before = log.read_bytes()
    with external_dispatch("spawner", "failed fake spawn failure"), pytest.raises(DispatchError, match="runner did not start: fake spawn failure"):
        bench.admit("run-1")
    row = _journal.get(bench.home, "run-1")
    assert row is not None
    assert row["state"] == "failed"
    assert log.read_bytes() == before


def test_start_entry_names_task_key(orchestrated_repo: DispatchBench) -> None:
    bench = orchestrated_repo
    assert not bench.admit("run-1", task_key=TASK_KEY).skip
    log = json.loads((bench.repo / ".legion/temp/activity.json").read_bytes())
    assert log["entries"][-1]["what"] == "dispatch: started run-1 for 20261217-094500-c3d4/2"


@pytest.mark.parametrize("unreadable_log", [False, True], ids=["recorded", "warning"])
def test_detached_runner_collects_after_guardian_exits(orchestrated_repo: DispatchBench, unreadable_log: bool) -> None:
    bench = orchestrated_repo
    log = bench.repo / ".legion/temp/activity.json"
    hold = bench.temp / "hold"
    hold.touch()
    try:
        receipt = bench.admit("run-1")
        assert not receipt.skip
        bench.wait_for_start()
        member = bench.member_records()[0]
        assert member["role"] == "member"
        assert member["task"]
        assert not member["launch"]
        launch_path(bench.home, bench.launch).unlink()
        if unreadable_log:
            log.unlink()
            log.mkdir()
    finally:
        hold.unlink()
    result = bench.wait("run-1")
    assert result.returncode == 0, result.stdout
    if unreadable_log:
        warning = "warning: activity log not updated:"
        assert warning not in result.stdout
        assert Path(receipt.log).read_text(encoding="utf-8").count(warning) == 1
    else:
        entry = json.loads(log.read_bytes())["entries"][-1]
        assert (entry["what"], entry["by"], entry["files"]) == ("dispatch: collected run-1 done", "", [])


def test_activity_bridge_shows_dispatch_start_collect_and_close(orchestrated_repo: DispatchBench, monkeypatch: pytest.MonkeyPatch) -> None:
    bench = orchestrated_repo
    initial = json.loads((bench.repo / ".legion/temp/activity.json").read_bytes())["entries"][-1]["tag"]
    assert not bench.admit("run-1").skip
    assert bench.wait("run-1").returncode == 0
    monkeypatch.chdir(bench.repo)
    cli = CliRunner()
    assert cli.invoke(main, ["--home", str(bench.home), "mcp", "dispatch", "-p", "action", "close", "-p", "id", "run-1"]).exit_code == 0
    result = cli.invoke(main, ["--home", str(bench.home), "mcp", "activity", "-p", "since", initial])
    assert result.exit_code == 0, result.output
    entries = json.loads(result.stdout)["data"]["entries"]
    assert [(entry["by"], entry["what"]) for entry in entries if entry["what"].startswith("dispatch:")] == [
        ("guardian-a", "dispatch: started run-1"),
        ("", "dispatch: collected run-1 done"),
        ("guardian-a", "dispatch: closed run-1"),
    ]


def send_dispatch(connection: Connection, arguments: dict[str, Any], request: int) -> None:
    connection.send("tools/call", {"name": "dispatch", "arguments": {"action": "start", "request": arguments}}, request)


@pytest.mark.parametrize(
    ("banner", "reason"),
    [
        ("unexpected output", "cannot read the Copilot CLI version on local; check the installation and dispatch again"),
        ("GitHub Copilot CLI 1.0.124.", "Copilot CLI 1.0.124 is older than 1.0.125; update it and dispatch again"),
    ],
)
def test_local_copilot_refuses_before_reservation(dispatch: DispatchBench, tmp_path: Path, banner: str, reason: str) -> None:
    (tmp_path / "version").write_text(banner, encoding="utf-8")
    with pytest.raises(DispatchError, match=re.escape(reason)):
        dispatch.admit("copilot-version", tool="copilot")
    assert _journal.get(dispatch.home, "copilot-version") is None
    assert not dispatch.private.exists()


def test_local_copilot_missing_stock_cli_keeps_install_hint(dispatch: DispatchBench, monkeypatch: pytest.MonkeyPatch) -> None:
    settings_path = _home.settings_path(dispatch.home)
    settings = json.loads(settings_path.read_text(encoding="utf-8"))
    copilot = next(agent for agent in settings["agents"] if agent["tool"] == "copilot")
    Path(copilot.pop("command")).unlink()
    settings_path.write_text(json.dumps(settings), encoding="utf-8")
    which = shutil.which
    monkeypatch.setattr(shutil, "which", lambda command, *args, **kwargs: None if command == "copilot" else which(command, *args, **kwargs))

    with pytest.raises(DispatchError, match=r"^copilot is not installed; run legion tool install --tool copilot$"):
        dispatch.admit("copilot-missing", tool="copilot")
    assert _journal.get(dispatch.home, "copilot-missing") is None
    assert not dispatch.private.exists()


def close_dispatch(connection: Connection, id: str, request: int) -> dict[str, Any]:
    connection.send("tools/call", {"name": "dispatch", "arguments": {"action": "close", "id": id}}, request)
    return connection.receive(request)["result"]


@pytest.mark.parametrize("arguments", [{"expected_minutes": 0}, {"attachments": '["/input.txt"]'}, {"attachments": [{"path": "/input.txt"}]}])
def test_mcp_schema_refusal_creates_no_journal(dispatch: DispatchBench, arguments: dict[str, object]) -> None:
    dispatch.refuse("invalid", "Input validation error", **arguments)
    assert not _home.dispatch_journal(dispatch.home).exists()


@pytest.mark.parametrize("mode", ["build", "review"])
def test_mcp_dispatch_requires_a_short_single_line_intent(dispatch: DispatchBench, mode: str) -> None:
    arguments = dispatch.arguments("invalid", mode=mode)
    del arguments["intent"]
    with dispatch.connect() as connection:
        send_dispatch(connection, arguments, 3)
        result = connection.receive(3)["result"]
        assert result["isError"]
        assert "intent" in result["content"][0]["text"]
        for invalid in ["", "x" * 201, "First line.\nSecond line.", "First line.\rSecond line."]:
            dispatch.refuse("invalid", "Input validation error", mode=mode, intent=invalid, connection=connection)
    assert not _home.dispatch_journal(dispatch.home).exists()


def assert_attention_payload(payload: dict[str, Any], *, wait: list[str], collect: list[str]) -> None:
    if "error" in payload:
        assert payload["error"]
        assert payload == {"wait": [], "collect": [], "error": payload["error"]}
    else:
        assert payload == {"wait": wait, "collect": collect}


def test_mcp_dispatch_receipts_include_current_attention(dispatch: DispatchBench) -> None:
    with dispatch.connect() as connection:
        with dispatch.held_dispatch("first", connection) as first:
            assert not first["skip"]
            assert_attention_payload(first["attention"], wait=["first"], collect=[])
            replay = dispatch.start("first", connection=connection)
            assert replay["skip"]
            assert_attention_payload(replay["attention"], wait=["first"], collect=[])
        with dispatch.held_dispatch("second", connection) as fresh:
            assert not fresh["skip"]
            assert_attention_payload(fresh["attention"], wait=["second"], collect=["first"])


def test_dispatch_service_keeps_successful_receipt_when_process_observation_fails(dispatch: DispatchBench, monkeypatch: pytest.MonkeyPatch) -> None:
    (dispatch.temp / "hold").touch()

    def denied() -> None:
        raise psutil.AccessDenied

    monkeypatch.setattr(psutil, "process_iter", denied)
    receipt = start(dispatch.home, Request.model_validate(dispatch.arguments("first")))
    assert receipt.id == "first"
    assert not receipt.skip
    assert receipt.attention["wait"] == ()
    assert receipt.attention["collect"] == ()
    assert receipt.attention.get("error")
    dispatch.wait_for_start()


def test_mcp_close_reconciles_and_remembers_closure(dispatch: DispatchBench, monkeypatch: pytest.MonkeyPatch) -> None:
    with dispatch.connect() as connection:
        unknown = close_dispatch(connection, "first", 3)
        assert unknown["isError"]
        assert "unknown dispatch first" in unknown["content"][0]["text"]
        (dispatch.temp / "hold").touch()
        send_dispatch(connection, dispatch.arguments("first"), 4)
        assert not connection.receive(4)["result"]["isError"]
        dispatch.wait_for_start()
        running = close_dispatch(connection, "first", 5)
        assert running["isError"]
        assert "dispatch first is still running" in running["content"][0]["text"]
        (dispatch.temp / "hold").unlink()
        assert dispatch.wait("first").returncode == 0
    authorize(dispatch.repo, monkeypatch, "b", home=dispatch.home)
    monkeypatch.setenv("LEGION_HOME", str(dispatch.home))
    with dispatch.connect([sys.executable, "-m", "legion.cli", "mcp"]) as connection:
        assert not close_dispatch(connection, "first", 8)["isError"]
        assert close_dispatch(connection, "first", 9)["content"][0]["text"].splitlines()[0] == "skip: dispatch first (already closed)"
    assert dispatch.wait("first").returncode == 0
    with dispatch.connect() as connection:
        assert dispatch.start("first", connection=connection)["skip"]


def test_mcp_close_refuses_starting_then_reconciles_an_expired_claim(dispatch: DispatchBench) -> None:
    dispatch.start("first", server=dispatch.fake_server("spawner", ""))
    result = dispatch.close_dispatch("first")
    assert result["isError"]
    assert "dispatch first is still starting" in result["content"][0]["text"]
    with sqlite3.connect(_home.dispatch_journal(dispatch.home)) as db:
        db.execute("UPDATE dispatches SET claim_by = 0 WHERE id = 'first'")
    assert not dispatch.close_dispatch("first")["isError"]
    result = dispatch.wait("first")
    assert result.returncode == 1
    assert "runner did not claim in time" in result.stdout


def test_mcp_dispatch_refuses_a_missing_account_executable(dispatch: DispatchBench) -> None:
    settings_path = _home.settings_path(dispatch.home)
    settings = json.loads(settings_path.read_text(encoding="utf-8"))
    Path(settings["agents"][0]["command"]).unlink()
    dispatch.refuse("first", "target needed: claude-a")
    assert dispatch.wait("first", "0").returncode == 2
    assert not _home.dispatch_journal(dispatch.home).exists()


@pytest.mark.parametrize("finishes_during_stop", [False, True], ids=["unregistered", "finishes-during-stop"])
def test_approved_update_force_stops_an_unregistered_runner_and_holds_its_worktree(dispatch: DispatchBench, monkeypatch: pytest.MonkeyPatch, finishes_during_stop: bool) -> None:
    ready = dispatch.temp / "unregistered-runner"
    release = dispatch.temp / "release"
    script = """
import os, sys, time
from pathlib import Path

ready, release, *finish_home = map(Path, sys.argv[1:])
marker = ready.with_suffix('.tmp')
marker.write_text(str(os.getpid()), encoding='utf-8')
marker.replace(ready)
while not release.exists():
    time.sleep(0.02)
if finish_home:
    from legion.services.dispatch import _journal

    _journal.finish(finish_home[0], "first", os.getpid(), "done", exit_code=0)
"""
    command = [sys.executable, "-c", script, str(ready), str(release)]
    if finishes_during_stop:
        command.append(str(dispatch.home))
    with subprocess.Popen(command) as barrier:
        try:
            dispatch.wait_for_file(ready)
            pid = int(ready.read_text(encoding="utf-8"))
            receipt = dispatch.start("first", server=dispatch.fake_server("spawner", f"started {pid}"))
            assert receipt["state"] == "starting"
            assert not (_home.run_folder(dispatch.home) / f"{pid}.pid").exists()
            if finishes_during_stop:
                assert _journal.claim(dispatch.home, "first", pid, psutil.Process(pid).create_time())

                def finish_runner(process: psutil.Process) -> None:
                    # Let the runner attempt its journal write during termination.
                    assert process.pid == pid
                    release.touch()
                    assert barrier.wait(timeout=5) == 0

                monkeypatch.setattr(psutil.Process, "terminate", finish_runner)
            source = dispatch.repo.parent / "source"
            root = Path(__file__).resolve().parents[3]
            for relative in (".claude-plugin/marketplace.json", "plugins/legion/tools.json", "plugins/legion/plugin.json"):
                dest = source / relative
                dest.parent.mkdir(parents=True, exist_ok=True)
                shutil.copyfile(root / relative, dest)
            fake_bin = dispatch.repo.parent / "bin"
            write_shim(fake_bin, "uv", Path(__file__).with_name("fake_uv.py"))
            settings_path = _home.settings_path(dispatch.home)
            settings = settings_path.read_bytes()
            settings_path.unlink()
            try:
                with monkeypatch.context() as scoped:
                    only_on_path(scoped, fake_bin)
                    scoped.setenv("FAKE_UV_STATE", str(dispatch.temp / "fake-uv.json"))
                    scoped.setenv("UV_TOOL_BIN_DIR", str(fake_bin))
                    scoped.setattr(_stop_event, "WAIT_SECONDS", 0.5)
                    cli = ["--home", str(dispatch.home), "update", "--source", str(source)]
                    declined = CliRunner().invoke(main, cli, input="n\n")
                    assert declined.exit_code == 0, declined.output
                    assert "dispatch first" in declined.output.split("Apply?")[0]
                    assert barrier.poll() is None
                    approved = CliRunner().invoke(main, cli, input="y\n")
                    assert approved.exit_code == 0, approved.output
            finally:
                settings_path.write_bytes(settings)

            barrier.wait(timeout=5)
            result = dispatch.wait("first", "0")
            assert result.returncode == 3, result.stdout
            assert "stopped: first: force-stopped by legion update" in result.stdout
            dispatch.refuse("next", "unsettled dispatch first")
        finally:
            release.touch()


def test_mcp_eof_leaves_the_runner_running(dispatch: DispatchBench) -> None:
    hold = dispatch.temp / "hold"
    hold.touch()
    with dispatch.connect() as connection:
        send_dispatch(connection, dispatch.arguments("disconnected"), 3)
        receipt = connection.receive(3)["result"]
        assert not receipt["isError"], receipt["content"]
        dispatch.wait_for_start()
        connection.eof()
        assert connection.process.wait(timeout=8) == 0
    assert dispatch.wait("disconnected", "0").returncode == 5
    hold.unlink()
    assert dispatch.wait("disconnected").returncode == 0


def test_mcp_cancelled_admission_can_be_retried_with_the_same_id(dispatch: DispatchBench) -> None:
    plan = dispatch.temp / "hold-plan.py"
    plan.write_text(
        "import json, sys, time\n"
        "from pathlib import Path\n"
        "request = json.load(sys.stdin)\n"
        "temp = Path('.legion/temp')\n"
        "(temp / 'planner-started').touch()\n"
        "while (temp / 'hold-plan').exists():\n"
        "    time.sleep(0.01)\n"
        "print(json.dumps(dict(args=[], stdin='brief', fallback=request['report'])))\n",
        encoding="utf-8",
    )
    barrier = dispatch.temp / "hold-plan"
    barrier.touch()
    with dispatch.connect(dispatch.fake_server("planner", str(plan))) as connection:
        arguments = dispatch.arguments("cancelled")
        send_dispatch(connection, arguments, 3)
        try:
            dispatch.wait_for_file(dispatch.temp / "planner-started")
            connection.send("notifications/cancelled", {"requestId": 3, "reason": "fixture cancellation"})
            assert connection.receive(3)["error"]["message"] == "Request cancelled"
        finally:
            barrier.unlink()
        # Collect first so this proves the cancelled admission started the runner.
        dispatch.wait_for_start()
        assert dispatch.wait("cancelled").returncode == 0
        send_dispatch(connection, arguments, 4)
        receipt = connection.receive(4)["result"]
        assert not receipt["isError"], receipt["content"]
        assert receipt["structuredContent"]["result"]["skip"]
    assert len((dispatch.temp / "starts").read_text(encoding="utf-8").splitlines()) == 1


@pytest.mark.parametrize("tool", ["claude", "codex", "copilot"])
def test_dispatch_runs_each_tool_and_persists_evidence(dispatch: DispatchBench, tool: str) -> None:
    member_triggers(dispatch, "read-launch")
    if tool == "copilot":
        member_triggers(dispatch, "commit")
    receipt = dispatch.start("first", expected_minutes=15, model="fixture-model", tool=tool)
    assert receipt["id"] == "first"
    assert receipt["tool"] == tool
    assert not receipt["skip"]
    assert receipt["guest_check_pending"]
    result = dispatch.wait("first")
    assert result.returncode == 0, result.stdout
    record = json.loads((dispatch.temp / "starts").read_text(encoding="utf-8"))
    launch_plan = record["launch_plan"]
    keys = {"args", "stdin", "mode", "author"}
    if tool == "copilot":
        assert launch_plan.keys() == keys | {"session"}
        session = launch_plan["session"]
        assert UUID(session).version == 4
        assert (dispatch.worktree / "result.txt").read_text(encoding="utf-8") == "member result"
    else:
        assert launch_plan.keys() == keys
        session = SESSION
    assert f"session: {session}" in result.stdout
    assert Path(record["cwd"]) == dispatch.private / "repo"
    assert record["role"] == "member"
    assert Path(record["task"]) == dispatch.private / "brief.md"
    assert record["launch"] is None
    assert record["thread"] is None
    if tool == "copilot":
        assert record["stdin"] == ""
    else:
        assert record["stdin"].startswith(build_member_pack(tool))
        assert record["stdin"].endswith(BRIEF_TEXT)
    assert (
        record["args"]
        == {
            "claude": ["-p", "--model", "fixture-model", "--permission-mode", "bypassPermissions", "--strict-mcp-config", "--output-format", "stream-json", "--verbose"],
            "codex": [
                "-c",
                'mcp_servers.legion.command="legion"',
                "-c",
                'mcp_servers.legion.args=["mcp"]',
                "-c",
                "mcp_servers.legion.enabled=false",
                "exec",
                "-m",
                "fixture-model",
                "--dangerously-bypass-approvals-and-sandbox",
                "-C",
                str(dispatch.private / "repo"),
                "-o",
                str(dispatch.private / "out" / "report.md.last.md"),
                "-",
            ],
            "copilot": [
                f"--session-id={session}",
                "--model",
                "fixture-model",
                "-p",
                f"Read and follow the task in {dispatch.private / 'brief.md'}. If a read is refused, name the refused path in the report at {dispatch.private / 'out' / 'report.md'}.",
                "-s",
                "--allow-all-tools",
                "--deny-tool=shell(git push)",
                f"--add-dir={dispatch.private}",
                "--disable-mcp-server",
                "legion",
            ],
        }[tool]
    )
    printed = json.loads(Path(receipt["log"] + ".member-stdout").read_text(encoding="utf-8").splitlines()[0])
    assert (json.loads(printed["result"]) if tool == "claude" else printed) == record
    assert f"session id: {SESSION}" in Path(receipt["log"] + ".member-stderr").read_text(encoding="utf-8")
    with sqlite3.connect(_home.dispatch_journal(dispatch.home)) as db:
        request, launch, runner, started = db.execute("SELECT request, launch, runner_pid, runner_started FROM dispatches").fetchone()
        assert BRIEF_TEXT not in request + launch
        assert "test sentinel" not in request + launch
        metadata = json.loads(request)
        assert INTENT not in launch
        assert metadata == {
            "repo": str(dispatch.repo),
            "worktree": str(dispatch.worktree),
            "brief": str(dispatch.temp / "brief-é.md"),
            "task": TASK,
            "intent": INTENT,
            "report": receipt["report"],
            "stdout": receipt["stdout"],
            "log": receipt["log"],
            "fallback": receipt["fallback"],
            "temp": str(dispatch.temp),
            "account": f"{tool}-a",
            "tool": tool,
            "model": "fixture-model",
            "mode": "build",
            "caller": "guardian-a",
            "expected_minutes": 15,
            "streams": _exchange.stream_destinations(receipt["log"], stdout_fallback=receipt["stdout"] if receipt["fallback"] == receipt["stdout"] else None),
        }
        assert json.loads(launch)["launch_id"] == dispatch.launch
        assert json.loads(launch).get("session") == (session if tool == "copilot" else None)
        assert runner
        assert started


def test_planner_receives_only_the_explicit_environment_and_utf8(dispatch: DispatchBench, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    plan = tmp_path / "check-plan-é.py"
    plan.write_text(
        "import json, os, sys\n"
        "from pathlib import Path\n"
        'request = json.loads(sys.stdin.buffer.read().decode("utf-8"))\n'
        'assert "intent" not in request, "planner received the dispatch intent"\n'
        'if sys.flags.utf8_mode != 1: raise SystemExit("planner Python must use UTF-8 mode")\n'
        'if "FIXTURE_PARENT_ONLY" in os.environ: raise SystemExit("planner inherited the caller environment")\n'
        'if not Path(".legion/temp/brief-é.md").is_file(): raise SystemExit("planner ran outside the host worktree")\n'
        'if Path(request["worktree"]).name != "repo" or Path(request["brief"]).name != "brief.md": raise SystemExit("planner did not receive the member paths")\n'
        'if Path(request["run"]) != Path(request["brief"]).parent: raise SystemExit("planner did not receive the run folder")\n'
        f'sys.stdout.buffer.write(json.dumps(dict(args=["modèle"], stdin="none", fallback=request["report"], session={SESSION!r}), ensure_ascii=False).encode("utf-8"))\n',
        encoding="utf-8",
    )
    monkeypatch.setenv("FIXTURE_PARENT_ONLY", "private")
    dispatch.start("isolation", tool="copilot", server=dispatch.fake_server("planner", str(plan)))
    assert dispatch.wait("isolation").returncode == 0
    assert json.loads((dispatch.temp / "starts").read_text(encoding="utf-8"))["args"] == ["modèle"]


@pytest.mark.parametrize(
    ("tool", "fields"),
    [
        ("copilot", {}),
        ("copilot", {"session": "../../outside"}),
        ("copilot", {"session": 13}),
        ("claude", {"session": SESSION}),
        ("codex", {"session": None}),
    ],
)
def test_admission_validates_the_plan_session(dispatch: DispatchBench, tmp_path: Path, tool: str, fields: dict[str, object]) -> None:
    plan = tmp_path / "session-plan.py"
    plan.write_text(
        f'import json, sys\nprint(json.dumps(dict(args=[], stdin="none", fallback=json.load(sys.stdin)["report"], **{fields!r})))\n',
        encoding="utf-8",
    )
    result = dispatch.call("session-plan", tool=tool, server=dispatch.fake_server("planner", str(plan)))
    assert result["isError"]
    assert f"{tool} plan failed: invalid plan" in result["content"][0]["text"]
    assert _journal.get(dispatch.home, "session-plan") is None


def test_concurrent_repeat_and_changed_inputs(dispatch: DispatchBench) -> None:
    (dispatch.temp / "hold").touch()
    with ThreadPoolExecutor(max_workers=2) as executor:
        results = list(executor.map(dispatch.start, ["same", "same"]))
    assert sorted(result["skip"] for result in results) == [False, True]
    (dispatch.temp / "hold").unlink()
    assert dispatch.wait("same").returncode == 0
    unlink_when_released(dispatch.temp / "brief-é.md")
    with dispatch.connect() as connection:
        assert dispatch.start("same", connection=connection)["skip"]
        dispatch.refuse("same", "exists with other inputs", model="other", connection=connection)
        dispatch.refuse("same", "exists with other inputs", intent="Review the existing dashboard output.", connection=connection)
        _home.settings_path(dispatch.home).unlink()
        dispatch.refuse("same", "No legion settings yet", connection=connection)
    assert len((dispatch.temp / "starts").read_text(encoding="utf-8").splitlines()) == 1


@pytest.mark.parametrize("tool", ["claude", "codex", "copilot"])
def test_dispatch_collects_report_from_staged_brief(dispatch: DispatchBench, tool: str) -> None:
    report = dispatch.temp / "lane" / "report.md"
    report.parent.mkdir()
    brief = dispatch.temp / "brief-é.md"
    body = "Write the report to `.legion/temp/lane/report.md`.\n"
    brief.write_text(body, encoding="utf-8")
    (dispatch.temp / "follow-brief").touch()

    dispatch.start("brief-report", tool=tool, report=str(report))
    result = dispatch.wait("brief-report")

    assert result.returncode == 0, result.stdout
    assert f"report: {report} (present)" in result.stdout
    assert report.read_text(encoding="utf-8") == "member report"
    assert brief.read_text(encoding="utf-8") == body


@pytest.mark.parametrize(("mode", "tool"), [("build", "claude"), ("review", "copilot")])
def test_member_reads_private_attachment_copies(dispatch: DispatchBench, tmp_path: Path, mode: str, tool: str) -> None:
    binary = tmp_path / "binary.dat"
    spaced = tmp_path / "with spaces.txt"
    original = b"\x00\xff\x01private attachment sentinel"
    binary.write_bytes(original)
    spaced.write_bytes(b"note")
    commit = None
    if mode == "review":
        commit = git(dispatch.worktree, "rev-parse", "HEAD")
        git(dispatch.worktree, "checkout", "--quiet", "--detach", commit)
    receipt = dispatch.admit("first", tool=tool, mode=mode, commit=commit, attachments=[binary, spaced])
    binary.write_bytes(b"changed")
    spaced.unlink()
    assert dispatch.wait("first").returncode == 0
    (record,) = dispatch.member_records()
    assert record["task"] == str(dispatch.private / "brief.md")
    if mode == "build":
        assert record["stdin"].endswith(BRIEF_TEXT)
    else:
        assert record["stdin"] == ""
    inbox = Path(record["inbox"])
    assert inbox.is_absolute()
    assert inbox.parent == dispatch.private
    assert not inbox.is_relative_to(dispatch.worktree)
    assert not inbox.is_relative_to(dispatch.repo)
    assert record["inbox_files"] == {"binary.dat": [original.hex(), False], "with spaces.txt": [b"note".hex(), False]}
    if os.name != "nt":
        assert record["inbox_mode"] == 0o555
    assert binary.read_bytes() == b"changed"
    assert not git(dispatch.worktree, "status", "--porcelain", "--untracked-files=all")
    assert receipt.warning is None
    row = _journal.get(dispatch.home, "first")
    assert row is not None
    for output in (receipt.model_dump_json(), row["request"], row["launch"]):
        assert binary.name not in output
        assert str(tmp_path / "binary.dat") not in output
        assert "private attachment sentinel" not in output
    assert close_run(dispatch.home, "first").splitlines()[0] == "closed: dispatch first"
    assert not inbox.parent.exists()


def test_admission_refuses_brief_paths_missing_from_the_member_checkout(dispatch: DispatchBench) -> None:
    brief = Path(dispatch.arguments("first")["brief"])
    ignored = dispatch.temp / "prior notes.md"
    ignored.write_text("fixture notes", encoding="utf-8")
    untracked = dispatch.repo / "loose.md"
    untracked.touch()
    lane_draft = dispatch.worktree / "lane.md"
    lane_draft.touch()
    for reference, expected, attachments in (
        ('".legion/temp/prior notes.md"', ".legion/temp/prior notes.md", []),
        (f"[notes](<{untracked}>)", "loose.md", []),
        ("./lane.md", "lane.md", []),
        ('".legion/temp/prior notes.md"', ".legion/temp/prior notes.md", [ignored]),
    ):
        brief.write_text(f"Read {reference}.", encoding="utf-8")
        with pytest.raises(DispatchError) as refusal:
            dispatch.admit("first", attachments=attachments)
        assert str(refusal.value) == f"The member cannot see {expected}. Add it to attachments and refer to it by inbox basename."
        assert not _home.dispatch_journal(dispatch.home).exists()
    lane_draft.unlink()
    assert dispatch.snapshots() == []

    brief.write_text("Read [rules](.gitignore) and `prior notes.md` from LEGION_INBOX.", encoding="utf-8")
    member_triggers(dispatch, "hold")
    receipt = dispatch.admit("first", attachments=[ignored])
    brief.write_text('Read ".legion/temp/prior notes.md".', encoding="utf-8")
    repeated = dispatch.admit("first", attachments=[ignored])
    assert repeated.skip
    assert repeated.id == receipt.id
    (dispatch.temp / "hold").unlink()
    assert dispatch.wait("first").returncode == 0


def test_concurrent_attachment_replay_survives_source_removal_and_close(dispatch: DispatchBench, tmp_path: Path) -> None:
    first, second = (tmp_path / name for name in ("first.txt", "second.txt"))
    first.touch()
    second.touch()
    hold = dispatch.temp / "hold"
    hold.touch()
    try:
        with ThreadPoolExecutor(max_workers=2) as executor:
            pending = [executor.submit(dispatch.admit, "same", attachments=sources) for sources in ([first, second], [second, first])]
            assert sorted(call.result().skip for call in pending) == [False, True]
        dispatch.wait_for_start()
        (snapshot,) = dispatch.snapshots()
        with pytest.raises(DispatchError, match="dispatch same is still running"):
            close_run(dispatch.home, "same")
        assert snapshot.is_dir()
    finally:
        hold.unlink()
    assert dispatch.wait("same").returncode == 0
    first.unlink()
    second.unlink()
    assert dispatch.admit("same", attachments=[second, first]).skip
    with pytest.raises(DispatchError, match="exists with other inputs"):
        dispatch.admit("same", attachments=[first])
    assert close_run(dispatch.home, "same").splitlines()[0] == "closed: dispatch same"
    assert close_run(dispatch.home, "same").splitlines()[0] == "skip: dispatch same (already closed)"
    assert dispatch.admit("same", attachments=[first, second]).skip
    assert not dispatch.snapshots()
    assert len(dispatch.member_records()) == 1


def test_resume_has_only_the_new_attachment_snapshot(dispatch: DispatchBench, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    source, retired = (tmp_path / name for name in ("input.txt", "previous.txt"))
    source.write_bytes(b"original")
    retired.touch()
    dispatch.admit("first", attachments=[source, retired])
    assert dispatch.wait("first").returncode == 0
    source.write_bytes(b"fresh")
    second_brief = dispatch.temp / "second-brief.md"
    second_brief.write_bytes(b"Read input.txt in LEGION_INBOX.")
    dispatch.admit("second", brief=second_brief, resume="first", attachments=[source])
    assert dispatch.wait("second").returncode == 0
    first, second = dispatch.member_records()
    assert first["inbox_files"] == {"input.txt": [b"original".hex(), False], "previous.txt": ["", False]}
    assert second["inbox_files"] == {"input.txt": [b"fresh".hex(), False]}
    monkeypatch.setenv("LEGION_INBOX", first["inbox"])
    third_brief = dispatch.temp / "third-brief.md"
    third_brief.write_bytes(b"This turn has no extra inputs.")
    dispatch.admit("third", brief=third_brief, resume="second")
    assert dispatch.wait("third").returncode == 0
    assert dispatch.member_records()[-1]["inbox"] is None
    row = _journal.get(dispatch.home, "third")
    assert row is not None
    assert "attachment_identity" not in json.loads(row["launch"])
    assert dispatch.admit("third", brief=third_brief, resume="second", attachments=[]).skip
    assert len(dispatch.snapshots()) == 2
    for id in ("first", "second", "third"):
        assert close_run(dispatch.home, id).splitlines()[0] == f"closed: dispatch {id}"
    assert not dispatch.snapshots()


def test_attachment_size_warning_is_above_the_threshold(
    dispatch: DispatchBench,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    monkeypatch.setattr(_attachments, "WARNING_BYTES", 4)
    first, second = (tmp_path / name for name in ("movie.dat", "sound.dat"))
    first.write_bytes(b"abc")
    second.write_bytes(b"d")
    assert dispatch.admit("boundary", attachments=[first, second]).warning is None
    assert dispatch.wait("boundary").returncode == 0
    second.write_bytes(b"de")
    warning = "Warning: attachments exceed 4 bytes in total."
    with external_dispatch("slow-source", str(first)):
        assert dispatch.admit("over", attachments=[first, second]).warning == warning
    progress = capsys.readouterr().err.splitlines()
    assert "Copying attachments..." in progress
    assert "Still copying attachments..." in progress
    assert dispatch.wait("over").returncode == 0
    assert dispatch.member_records()[-1]["inbox_files"] == {"movie.dat": [b"abc".hex(), False], "sound.dat": [b"de".hex(), False]}
    assert dispatch.admit("over", attachments=[second, first]).warning == warning
    for id in ("boundary", "over"):
        close_run(dispatch.home, id)


def attachment_symlink(link: Path, target: Path, *, directory: bool = False) -> None:
    try:
        link.symlink_to(target, target_is_directory=directory)
    except OSError as error:
        if sys.platform == "win32" and error.winerror == 1314:
            pytest.skip("Windows requires symlink privileges")
        raise


def invalid_attachment(folder: Path, first: Path, case: str) -> Path:
    if case in {"link", "dangling", "parent-link", "junction", "hardlink", "fifo", "casefold"}:
        special = folder / "special"
        if case in {"parent-link", "junction"}:
            target = folder / "parent-target.txt"
            target.touch()
            if case == "junction":
                if sys.platform != "win32":
                    pytest.skip("junctions are Windows reparse points")
                _winapi.CreateJunction(str(folder), str(special))
            else:
                attachment_symlink(special, folder, directory=True)
            return special / target.name
        if case in {"link", "dangling"}:
            attachment_symlink(special, first if case == "link" else folder / "absent")
        elif case == "hardlink":
            target = folder / "target"
            target.touch()
            special.hardlink_to(target)
        elif case == "fifo":
            if sys.platform == "win32":
                pytest.skip("FIFOs are POSIX special files")
            os.mkfifo(special)
        else:
            special.mkdir()
            special /= first.name.upper()
            special.touch()
        return special
    return {
        "relative": Path("relative.txt"),
        "missing": folder / "absent",
        "directory": folder,
        "traversal": folder / "child" / ".." / first.name,
        "stream": folder / "input.txt:stream",
        "device": Path(f"\\\\?\\{first}") if os.name == "nt" else folder / r"\??\C\input.txt",
        "reserved": folder / "LPT1.txt",
        "dot": folder / "bad.",
        "space": folder / "bad ",
        "long": folder / ("a" * 129),
        "unicode": folder / "é.txt",
        "duplicate": first,
    }[case]


@pytest.mark.parametrize(
    ("case", "message"),
    [
        *[
            (case, "must be a readable regular file at an absolute path without links")
            for case in (
                "relative",
                "missing",
                "directory",
                "hardlink",
                "link",
                "dangling",
                "parent-link",
                "junction",
                "fifo",
            )
        ],
        *[(case, "needs a portable file name and path") for case in ("traversal", "stream", "device", "reserved", "dot", "space", "long", "unicode")],
        ("duplicate", "repeats an inbox file name"),
        ("casefold", "repeats an inbox file name"),
    ],
)
def test_bad_attachment_refusal_cleans_the_partial_snapshot(
    dispatch: DispatchBench,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
    case: str,
    message: str,
) -> None:
    first = tmp_path / "private-source.txt"
    first.write_bytes(b"private attachment sentinel")
    invalid = invalid_attachment(tmp_path, first, case)
    with pytest.raises(DispatchError, match=rf"^Attachment 2 {message}\.$") as refused:
        dispatch.admit("bad", attachments=[first, invalid])
    assert not dispatch.snapshots()
    assert _journal.get(dispatch.home, "bad") is None
    assert not (dispatch.temp / "starts").exists()
    output = str(refused.value) + capsys.readouterr().err
    for private in (str(first), str(invalid), first.name, "private attachment sentinel"):
        assert private not in output


@pytest.mark.parametrize("action", ["deny-source", "replace-source"])
def test_attachment_has_to_open_as_the_checked_file(dispatch: DispatchBench, tmp_path: Path, action: str) -> None:
    first = tmp_path / "first.txt"
    first.touch()
    source = tmp_path / "private-source.txt"
    source.write_bytes(b"original")
    source.with_suffix(".replacement").write_bytes(b"replacement")
    with (
        external_dispatch(action, str(source)),
        pytest.raises(
            DispatchError,
            match=r"^Attachment 2 must be a readable regular file at an absolute path without links\.$",
        ),
    ):
        dispatch.admit("bad", attachments=[first, source])
    assert not dispatch.snapshots()
    assert _journal.get(dispatch.home, "bad") is None
    assert not (dispatch.temp / "starts").exists()


@pytest.mark.parametrize("dispatch", ["repo", "worktree"], indirect=True)
def test_attachment_home_must_be_outside_both_checkouts(dispatch: DispatchBench, tmp_path: Path) -> None:
    source = tmp_path / "extra.txt"
    source.touch()
    with pytest.raises(DispatchError, match=r"^Could not prepare the private attachment inbox outside the repository\.$"):
        dispatch.admit("internal", attachments=[source])
    assert not dispatch.snapshots()
    assert _journal.get(dispatch.home, "internal") is None


def test_start_failure_leaves_snapshot_for_terminal_close(dispatch: DispatchBench, tmp_path: Path) -> None:
    source = tmp_path / "input.txt"
    source.touch()
    with external_dispatch("spawner", "failed fake spawn failure"), pytest.raises(DispatchError, match="runner did not start: fake spawn failure"):
        dispatch.admit("failed", attachments=[source])
    assert dispatch.wait("failed").returncode == 1
    assert not (dispatch.temp / "starts").exists()
    (snapshot,) = dispatch.snapshots()
    assert (snapshot / "inbox/input.txt").is_file()
    assert dispatch.admit("failed", attachments=[source]).skip
    assert close_run(dispatch.home, "failed").splitlines()[0] == "closed: dispatch failed"
    assert not snapshot.exists()


def test_attachment_snapshot_accepts_an_aliased_legion_home(dispatch: DispatchBench, tmp_path: Path) -> None:
    alias = tmp_path / "redirected-home"
    if sys.platform == "win32":
        _winapi.CreateJunction(str(dispatch.home), str(alias))
    else:
        attachment_symlink(alias, dispatch.home, directory=True)
    source = tmp_path / "input.txt"
    source.write_bytes(b"attachment")
    try:
        start(alias, Request(**dispatch.arguments("aliased", attachments=[source])))
        assert dispatch.wait("aliased").returncode == 0
        (snapshot,) = dispatch.snapshots()
        assert (snapshot / "inbox/input.txt").read_bytes() == b"attachment"
        assert close_run(alias, "aliased").splitlines()[0] == "closed: dispatch aliased"
        assert not snapshot.exists()
    finally:
        if sys.platform == "win32":
            alias.rmdir()
        else:
            alias.unlink()


@pytest.mark.parametrize("component", ["inbox", "leaf", "hardlink", "subfolder", "absent"])
def test_attachment_close_leaves_replacement_links_and_unrelated_files_alone(dispatch: DispatchBench, tmp_path: Path, component: str) -> None:
    source = tmp_path / "input.txt"
    source.write_bytes(b"original")
    receipt = dispatch.admit("first", attachments=[source])
    assert receipt.runner_pid is not None
    assert dispatch.wait("first").returncode == 0
    # The journal can show completion while the runner still holds the repository guard.
    with suppress(psutil.NoSuchProcess):
        psutil.Process(receipt.runner_pid).wait(timeout=20)
    (snapshot,) = dispatch.snapshots()
    inbox = snapshot / "inbox"
    saved = snapshot.with_name("saved-inbox")
    leaf = inbox / source.name
    leftover = inbox / "scratch" / "leftover.txt"
    if os.name != "nt":
        inbox.chmod(0o700)
    outside = tmp_path / "unrelated"
    outside.mkdir()
    target = outside / source.name
    target.write_bytes(b"unrelated")
    target.chmod(0o444)
    if component == "absent":
        leaf.chmod(0o600)
        leaf.unlink()
        inbox.rmdir()
        snapshot.rmdir()
    elif component == "inbox":
        inbox.rename(saved)
        if sys.platform == "win32":
            _winapi.CreateJunction(str(outside), str(inbox))
        else:
            attachment_symlink(inbox, outside, directory=True)
    elif component == "subfolder":
        leftover.parent.mkdir()
        leftover.write_bytes(b"keep")
    else:
        leaf.chmod(0o600)
        leaf.unlink()
        if component == "leaf":
            attachment_symlink(leaf, target)
        else:
            leaf.hardlink_to(target)
    can_close = component == "absent" or (component == "hardlink" and os.name != "nt")
    try:
        if can_close:
            assert close_run(dispatch.home, "first").splitlines()[0] == "closed: dispatch first"
        else:
            with pytest.raises(DispatchError, match=r"Remove the leftover files in the run's attachment folder, then close again\.$"):
                close_run(dispatch.home, "first")
        assert target.read_bytes() == b"unrelated"
        assert not target.stat().st_mode & stat.S_IWRITE
        if component == "subfolder":
            assert leftover.read_bytes() == b"keep"
    finally:
        if component == "inbox":
            if sys.platform == "win32":
                inbox.rmdir()
            else:
                inbox.unlink()
            saved.rename(inbox)
        elif component == "subfolder":
            leftover.unlink()
            leftover.parent.rmdir()
        elif component in ("leaf", "hardlink") and not can_close:
            # On Windows a hard link shares the read-only attribute with its target.
            if component == "hardlink":
                target.chmod(0o600)
            leaf.unlink()
        target.chmod(0o600)
    if not can_close:
        assert close_run(dispatch.home, "first").splitlines()[0] == "closed: dispatch first"
    assert not snapshot.exists()


def codex_metadata(path: Path, used: float, reset: datetime | None, *, limit_id: str = "codex") -> None:
    primary = {"usedPercent": used, "resetsAt": reset.timestamp() if reset else None}
    path.write_text(
        json.dumps(
            {
                "initialize": {"result": {}},
                "account/read": {"result": {"account": {"type": "chatgpt", "email": "fixture@example.invalid"}}},
                "account/rateLimits/read": {"result": {"rateLimitsByLimitId": {limit_id: {"primary": primary}}}},
            }
        ),
        encoding="utf-8",
    )


def test_a_live_block_fails_the_reserved_run_and_the_next_dispatch_checks_again(dispatch: DispatchBench) -> None:
    reset = datetime.now(UTC) + timedelta(hours=1)
    probe = dispatch.home.parent / "probe"
    with dispatch.connect() as connection:
        dispatch.refuse("wrong-worktree", "builds run in a linked worktree", tool="codex", worktree=dispatch.repo, connection=connection)
        assert not (probe / "calls").exists()
        codex_metadata(probe / "reply.json", 100, reset)
        receipt = dispatch.start("blocked", tool="codex", connection=connection)
        assert receipt["guest_check_pending"]
        result = dispatch.wait("blocked")
        assert result.returncode == 1
        assert limit_reached_line("codex-a", reset) in result.stdout
        assert not (dispatch.temp / "starts").exists()
        assert not dispatch.private.exists()
        # Nothing was kept: the very next dispatch reads the account again, before the earlier reset.
        codex_metadata(probe / "reply.json", 50, reset)
        dispatch.start("recovered", tool="codex", connection=connection)
    assert dispatch.wait("recovered").returncode == 0
    assert not (dispatch.home / ".legion/temp/limits").exists()


def test_dispatch_limits_probe_records_subscription_pool(dispatch: DispatchBench) -> None:
    probe = dispatch.home.parent / "probe"
    fixture = probe / "reply.json"
    codex_metadata(fixture, 50, datetime.now(UTC) + timedelta(hours=1))
    replies = json.loads(fixture.read_text(encoding="utf-8"))
    replies["account/read"]["result"]["account"]["planType"] = "plus"
    fixture.write_text(json.dumps(replies), encoding="utf-8")
    dispatch.start("learn-pool", tool="codex")
    assert dispatch.wait("learn-pool").returncode == 0

    fixture.unlink()
    result = CliRunner().invoke(main, ["--home", str(dispatch.home), "limits", "--id", "codex-a", "--json"])
    assert result.exit_code == 0
    [report] = json.loads(result.stdout)["data"]
    assert (report["pool"], report["plan"], report["state"], report["rows"][0]["left"]) == (["codex-a"], "plus", "unknown", "unknown")


@pytest.mark.parametrize(
    ("used", "dated", "limit_id", "model", "blocked"),
    [
        (100, True, "codex", "chosen-model", True),
        (99.9, True, "codex", "chosen-model", False),
        (100, False, "codex", "chosen-model", False),
        (100, True, "chosen-model", "chosen-model", True),
        (99.9, True, "chosen-model", "chosen-model", False),
        (100, True, "other-model", "chosen-model", False),
        (100, True, "chosen-model", None, False),
    ],
)
def test_dispatch_uses_provider_precision_and_bucket_scope(dispatch: DispatchBench, used: float, dated: bool, limit_id: str, model: str | None, blocked: bool) -> None:
    probe = dispatch.home.parent / "probe"
    reset = datetime.now(UTC) + timedelta(hours=1) if dated else None
    codex_metadata(probe / "reply.json", used, reset, limit_id=limit_id)
    dispatch.start("quota", tool="codex", model=model)
    result = dispatch.wait("quota")
    if blocked:
        assert result.returncode == 1
        assert limit_reached_line("codex-a", reset) in result.stdout
        assert not (dispatch.temp / "starts").exists()
    else:
        assert result.returncode == 0, result.stdout
    assert (probe / "calls").read_text(encoding="utf-8").splitlines() == ["codex"]


def test_the_runner_rechecks_the_account_after_the_probe(dispatch: DispatchBench) -> None:
    probe = dispatch.home.parent / "probe"
    codex_metadata(probe / "reply.json", 50, datetime.now(UTC) + timedelta(hours=1))
    (probe / "hold-first").touch()
    dispatch.start("race", tool="codex")
    dispatch.wait_for_file(probe / "probing")
    try:
        settings = _home.settings_path(dispatch.home)
        data = json.loads(settings.read_text(encoding="utf-8"))
        data["agents"][1]["configDir"] = str(dispatch.home / "replacement")
        settings.write_text(json.dumps(data), encoding="utf-8")
    finally:
        (probe / "release").touch()
    result = dispatch.wait("race")
    assert result.returncode == 1
    assert "account codex-a changed since dispatch" in result.stdout
    assert not (dispatch.temp / "starts").exists()


def test_spawn_identity_write_failure_keeps_the_started_and_repeat_receipts(dispatch: DispatchBench) -> None:
    dispatch.start("seed")
    assert dispatch.wait("seed").returncode == 0
    with sqlite3.connect(_home.dispatch_journal(dispatch.home)) as db:
        db.execute("CREATE TRIGGER deny_identity BEFORE UPDATE OF runner_started ON dispatches WHEN NEW.state = 'starting' BEGIN SELECT RAISE(ABORT, 'denied'); END")
    pid = os.getpid()
    receipt = dispatch.start("first", server=dispatch.fake_server("spawner", f"started {pid}"))
    assert receipt["runner_pid"] == pid
    assert not receipt["skip"]
    assert invoke(dispatch.cli("_dispatch-run", "first")).returncode == 0
    repeated = dispatch.start("first")
    assert repeated["skip"]
    assert repeated["state"] == "done"


def test_admission_refuses_in_order_without_creating_a_journal(dispatch: DispatchBench, monkeypatch: pytest.MonkeyPatch) -> None:
    with monkeypatch.context() as changed:
        changed.setenv("LEGION_ROLE", "member")
        with pytest.raises(DispatchError, match="a member cannot dispatch another member"):
            dispatch.admit("member")
    marker = stop_path(dispatch.home)
    invalid_repo = dispatch.repo / "missing"
    log = dispatch.temp / "existing.md.log"
    with dispatch.connect() as connection:
        marker.touch()
        dispatch.refuse("stop", "an update is running", connection=connection)
        marker.unlink()
        dispatch.refuse("main", "builds run in a linked worktree", worktree=dispatch.repo, connection=connection)
        log.write_bytes(b"untouched")
        dispatch.refuse("existing", "output exists", connection=connection)
    authorize(invalid_repo, monkeypatch, "b", home=dispatch.home)
    dispatch.refuse("non-git", f"{invalid_repo} is not a Git repository", repo=str(invalid_repo))
    assert log.read_bytes() == b"untouched"
    assert not (dispatch.temp / "starts").exists()
    assert not _home.dispatch_journal(dispatch.home).exists()


def admit_without_running(dispatch: DispatchBench, id: str, **options: Any) -> Receipt:
    with external_dispatch("spawner", f"started {os.getpid()}"):
        return dispatch.admit(id, **options)


def finish_for_resume(dispatch: DispatchBench, *, cleanup: bool, key: str | None = TASK_KEY) -> None:
    admit_without_running(dispatch, "run-1", task_key=key)
    pid = os.getpid()
    assert _journal.claim(dispatch.home, "run-1", pid, psutil.Process().create_time())
    assert _journal.finish(dispatch.home, "run-1", pid, "done", exit_code=0, session_id=SESSION, settlement_cleanup=True)
    if not cleanup:
        assert _journal.clear_cleanup(dispatch.home, "run-1")


def test_dispatch_refuses_task_key_held_by_active_dispatch(dispatch: DispatchBench) -> None:
    admit_without_running(dispatch, "run-1", task_key=TASK_KEY)
    with pytest.raises(DispatchError, match=r"^active dispatch for this task: run-1$"):
        dispatch.admit("run-2", task_key=TASK_KEY)
    assert _journal.get(dispatch.home, "run-2") is None


@pytest.mark.parametrize("state", ["lost", "done"])
def test_unsettled_dispatch_holds_task_key(dispatch: DispatchBench, state: str) -> None:
    admit_without_running(dispatch, "run-1", task_key=TASK_KEY)
    pid = os.getpid()
    assert _journal.claim(dispatch.home, "run-1", pid, psutil.Process().create_time())
    assert _journal.finish(dispatch.home, "run-1", pid, state, exit_code=None, settlement_cleanup=state == "done")
    with pytest.raises(DispatchError, match=r"^active dispatch for this task: run-1$"):
        dispatch.admit("run-2", task_key=TASK_KEY)


def test_expired_starting_row_frees_task_key(dispatch: DispatchBench) -> None:
    admit_without_running(dispatch, "run-1", task_key=TASK_KEY)
    with pytest.raises(DispatchError, match=r"^active dispatch for this task: run-1$"):
        dispatch.admit("run-2", task_key=TASK_KEY)
    with sqlite3.connect(_home.dispatch_journal(dispatch.home)) as db:
        db.execute("UPDATE dispatches SET claim_by = 0 WHERE id = 'run-1'")
    assert not admit_without_running(dispatch, "run-2", task_key=TASK_KEY).skip
    expired = _journal.get(dispatch.home, "run-1")
    assert expired is not None
    assert expired["state"] == "failed"


@pytest.mark.parametrize("abandon", [False, True], ids=["settled", "abandoned"])
def test_settled_and_abandoned_dispatches_free_task_key(dispatch: DispatchBench, abandon: bool) -> None:
    admit_without_running(dispatch, "run-1", task_key=TASK_KEY)
    pid = os.getpid()
    assert _journal.claim(dispatch.home, "run-1", pid, psutil.Process().create_time())
    if abandon:
        assert _journal.finish(dispatch.home, "run-1", pid, "lost", exit_code=None)
    else:
        assert _journal.finish(dispatch.home, "run-1", pid, "done", exit_code=0, settlement_cleanup=True)
    with pytest.raises(DispatchError, match=r"^active dispatch for this task: run-1$"):
        dispatch.admit("run-2", task_key=TASK_KEY)
    if abandon:
        assert _journal.abandon_result(dispatch.home, "run-1", "abandoned by fixture")
    else:
        assert _journal.clear_cleanup(dispatch.home, "run-1")
    assert not admit_without_running(dispatch, "run-2", task_key=TASK_KEY).skip


@pytest.mark.parametrize("key", [None, OTHER_TASK_KEY], ids=["unkeyed", "different-key"])
def test_dispatch_allows_unkeyed_and_different_key_with_held_task(dispatch: DispatchBench, key: str | None) -> None:
    admit_without_running(dispatch, "run-1", task_key=TASK_KEY)
    other = dispatch.worktree.with_name("other-worktree")
    git(dispatch.repo, "worktree", "add", "-qb", "other", str(other))
    temp = other / ".legion/temp"
    temp.mkdir(parents=True)
    (temp / "brief-é.md").write_text(BRIEF_TEXT, encoding="utf-8")
    assert not admit_without_running(dispatch, "run-2", worktree=other, task_key=key).skip


def test_resume_keeps_task_key_after_cleanup_clears(dispatch: DispatchBench) -> None:
    finish_for_resume(dispatch, cleanup=True)
    with pytest.raises(DispatchError, match=r"has unsettled dispatch run-1$"):
        dispatch.admit("run-2", resume="run-1")
    assert _journal.clear_cleanup(dispatch.home, "run-1")
    assert not admit_without_running(dispatch, "run-2", resume="run-1").skip
    resumed = _journal.get(dispatch.home, "run-2")
    assert resumed is not None
    assert json.loads(resumed["request"]).get("task_key") == TASK_KEY


def test_identical_retry_of_keyed_resume_without_key_replays(dispatch: DispatchBench) -> None:
    finish_for_resume(dispatch, cleanup=False)
    assert not admit_without_running(dispatch, "run-2", resume="run-1").skip
    assert dispatch.admit("run-2", resume="run-1").skip
    assert dispatch.admit("run-2", resume="run-1", task_key=TASK_KEY).skip
    with pytest.raises(DispatchError, match=r"^dispatch run-2 exists with other inputs; choose a new id$"):
        dispatch.admit("run-2", resume="run-1", task_key=OTHER_TASK_KEY)


def test_resume_with_other_task_key_is_refused(dispatch: DispatchBench) -> None:
    finish_for_resume(dispatch, cleanup=False)
    with pytest.raises(DispatchError, match=f"^resume keeps task key {TASK_KEY}$"):
        admit_without_running(dispatch, "run-2", resume="run-1", task_key=OTHER_TASK_KEY)


def test_resume_of_unkeyed_run_cannot_add_task_key(dispatch: DispatchBench) -> None:
    finish_for_resume(dispatch, cleanup=False, key=None)
    with pytest.raises(DispatchError, match=f"^resume cannot add task key {TASK_KEY}; start a fresh dispatch$"):
        admit_without_running(dispatch, "run-2", resume="run-1", task_key=TASK_KEY)


def test_third_run_refused_by_inherited_key(dispatch: DispatchBench) -> None:
    finish_for_resume(dispatch, cleanup=False)
    admit_without_running(dispatch, "run-2", resume="run-1")
    assert _journal.claim(dispatch.home, "run-2", os.getpid(), psutil.Process().create_time())
    try:
        with pytest.raises(DispatchError, match=r"^active dispatch for this task: run-2$"):
            dispatch.admit("run-3", task_key=TASK_KEY)
    finally:
        assert _journal.finish(dispatch.home, "run-2", os.getpid(), "done", exit_code=0, clear_pending=True)


def test_repeat_with_other_task_key_reports_other_inputs(dispatch: DispatchBench) -> None:
    admit_without_running(dispatch, "run-1", task_key=TASK_KEY)
    with pytest.raises(DispatchError, match=r"^dispatch run-1 exists with other inputs; choose a new id$"):
        dispatch.admit("run-1", task_key=OTHER_TASK_KEY)


def test_preflight_failures_come_before_key_refusal(dispatch: DispatchBench) -> None:
    admit_without_running(dispatch, "run-1", task_key=TASK_KEY)
    with dispatch.connect() as connection:
        dispatch.refuse("run-2", "unknown account 'missing'", account="missing", task_key=TASK_KEY, connection=connection)
        dispatch.refuse("run-2", "active dispatch for this task: run-1", task_key=TASK_KEY, connection=connection)


def test_second_dispatch_for_same_task_is_refused_through_mcp(dispatch: DispatchBench) -> None:
    with dispatch.connect(dispatch.fake_server("spawner", f"started {os.getpid()}")) as connection:
        assert not dispatch.start("run-1", task_key=TASK_KEY, connection=connection)["skip"]
        dispatch.refuse("run-2", "active dispatch for this task: run-1", task_key=TASK_KEY, connection=connection)


@pytest.mark.parametrize("resume", [None, "earlier"])
def test_a_tool_without_the_member_role_is_refused_before_any_preparation(dispatch: DispatchBench, monkeypatch: pytest.MonkeyPatch, resume: str | None) -> None:
    get_tool = _admit.get_tool
    monkeypatch.setattr(_admit, "get_tool", lambda tool: get_tool(tool).model_copy(update={"roles": ["overseer"]}))
    with pytest.raises(DispatchError, match=re.escape("Tool claude cannot run as a member. Choose a member account.")):
        dispatch.admit("fresh", resume=resume)
    assert _journal.get(dispatch.home, "fresh") is None
    assert not (dispatch.temp / "starts").exists()
    assert not dispatch.private.exists()


def test_a_member_only_tool_runs_and_its_repeat_receipt_ignores_the_role(dispatch: DispatchBench, monkeypatch: pytest.MonkeyPatch) -> None:
    get_tool = _admit.get_tool
    monkeypatch.setattr(_admit, "get_tool", lambda tool: get_tool(tool).model_copy(update={"roles": ["member"]}))
    assert not dispatch.admit("only").skip
    assert dispatch.wait("only").returncode == 0
    monkeypatch.setattr(_admit, "get_tool", lambda tool: get_tool(tool).model_copy(update={"roles": ["overseer"]}))
    assert dispatch.admit("only").skip


def test_active_build_and_second_runner_then_resume(dispatch: DispatchBench) -> None:
    (dispatch.temp / "hold").touch()
    with dispatch.connect() as connection:
        assert dispatch.start("first", connection=connection)["state"] in {"starting", "running"}
        assert dispatch.wait("first", "0").returncode == 5
        dispatch.refuse("blocked", "first", connection=connection)
    dispatch.wait_for_start()
    second = invoke(dispatch.cli("_dispatch-run", "first"), timeout=10)
    assert second.returncode == 0
    assert "claim" in second.stderr
    (dispatch.temp / "hold").unlink()
    assert dispatch.wait("first").returncode == 0
    (dispatch.temp / "fail").touch()
    dispatch.start("resume", resume="first")
    result = dispatch.wait("resume")
    assert result.returncode == 1
    assert "exit 3" in result.stdout
    first, resumed = [json.loads(line) for line in (dispatch.temp / "starts").read_text(encoding="utf-8").splitlines()]
    assert "--resume" not in first["args"]
    assert resumed["args"][-2:] == ["--resume", SESSION]


def test_resume_needs_the_same_account_id_even_when_the_folder_is_shared(dispatch: DispatchBench) -> None:
    settings = _home.settings_path(dispatch.home)
    data = json.loads(settings.read_text(encoding="utf-8"))
    first = next(agent for agent in data["agents"] if agent["id"] == "claude-a")
    data["agents"].append({**first, "id": "claude-b"})
    settings.write_text(json.dumps(data), encoding="utf-8")
    dispatch.start("first")
    assert dispatch.wait("first").returncode == 0
    dispatch.refuse("other", "cannot resume", account="claude-b", resume="first")
    assert not dispatch.start("same", resume="first")["skip"]
    assert dispatch.wait("same").returncode == 0


def test_resume_checks_the_selected_account_live(dispatch: DispatchBench) -> None:
    agent = configured_accounts(dispatch.home)[1]
    probe = dispatch.home.parent / "probe"
    with dispatch.connect() as connection:
        dispatch.start("first", tool="codex", connection=connection)
        assert dispatch.wait("first").returncode == 0
        dispatch.start("undated", tool="codex", resume="first", connection=connection)
        assert dispatch.wait("undated").returncode == 0
        reset = datetime.now(UTC) + timedelta(hours=1)
        codex_metadata(probe / "reply.json", 100, reset)
        dispatch.start("dated", tool="codex", resume="undated", connection=connection)
    blocked = dispatch.wait("dated")
    assert blocked.returncode == 1
    assert limit_reached_line(agent.id, reset) in blocked.stdout
    assert (probe / "calls").read_text(encoding="utf-8").splitlines() == ["codex"] * 3


def test_review_requires_frozen_checkout_and_reserves_its_outputs(dispatch: DispatchBench) -> None:
    commit = git(dispatch.worktree, "rev-parse", "HEAD")
    short_commit = commit[:12]
    with dispatch.connect() as connection:
        dispatch.refuse("attached", "clean, detached", commit=commit, mode="review", connection=connection)
        git(dispatch.worktree, "checkout", "--quiet", "--detach", commit)
        (dispatch.temp / "hold").touch()
        dispatch.start("first", commit=short_commit, mode="review", connection=connection)
        assert dispatch.start("first", commit=short_commit, mode="review", connection=connection)["skip"]
        with sqlite3.connect(_home.dispatch_journal(dispatch.home)) as db:
            (launch,) = db.execute("SELECT launch FROM dispatches WHERE id = 'first'").fetchone()
        assert json.loads(launch)["commit"] == commit
        # One target has one run until it settles, so a second review waits for the first.
        dispatch.refuse("collision", "unsettled dispatch first", commit=commit, report=str(dispatch.temp / "first.md"), mode="review", connection=connection)
        dispatch.refuse("second", "unsettled dispatch first", commit=commit, mode="review", connection=connection)
        dispatch.wait_for_start()
        (dispatch.worktree / "edited-while-reviewing").touch()
    (dispatch.temp / "hold").unlink()
    result = dispatch.wait("first")
    assert result.returncode == 0
    assert "checkout: changed" in result.stdout
    (dispatch.worktree / "edited-while-reviewing").unlink()
    dispatch.start("second", commit=commit, mode="review")
    result = dispatch.wait("second")
    assert result.returncode == 0
    assert "checkout: unchanged" in result.stdout
    assert not dispatch.close_dispatch("second")["isError"]
    assert dispatch.worktree.is_dir()


@pytest.mark.parametrize("changed", [False, True])
def test_fresh_review_owns_its_checkout(dispatch: DispatchBench, changed: bool) -> None:
    repo = dispatch.repo
    old_commit = git(repo, "rev-parse", "HEAD")
    git(repo, "commit", "--allow-empty", "-qm", "newer")
    temp = repo / ".legion/temp"
    temp.mkdir(parents=True, exist_ok=True)
    brief = temp / "review.md"
    brief.write_text(BRIEF_TEXT, encoding="utf-8")
    report = temp / "result.md"
    (dispatch.temp / "report").touch()
    inputs = dispatch.arguments("automatic", mode="review", commit=old_commit[:12], brief=str(brief), report=str(report))
    del inputs["worktree"]
    request = Request.model_validate(inputs)
    before = git(repo, "worktree", "list", "--porcelain")
    with pytest.raises(DispatchError, match="must be inside"):
        start(dispatch.home, request.model_copy(update={"report": dispatch.temp / "outside.md"}))
    assert git(repo, "worktree", "list", "--porcelain") == before
    report.touch()
    with pytest.raises(DispatchError, match="output exists"):
        start(dispatch.home, request)
    assert git(repo, "worktree", "list", "--porcelain") == before
    report.unlink()
    (temp / "extra.md").touch()
    brief.write_text("Read `.legion/temp/extra.md`.", encoding="utf-8")
    with pytest.raises(DispatchError, match=r"The member cannot see \.legion/temp/extra\.md"):
        start(dispatch.home, request)
    assert git(repo, "worktree", "list", "--porcelain") == before
    brief.write_text(BRIEF_TEXT, encoding="utf-8")
    receipt = start(dispatch.home, request)
    worktrees = git(repo, "worktree", "list", "--porcelain")
    (checkout,) = temp.glob("review-*")
    assert f"HEAD {old_commit}\ndetached" in worktrees
    assert git(checkout, "rev-parse", "HEAD") == old_commit
    assert start(dispatch.home, request).skip
    assert git(repo, "worktree", "list", "--porcelain") == worktrees
    assert dispatch.wait(receipt.id).returncode == 0
    scratch = checkout / ".legion/temp/keep.txt"
    if changed:
        scratch.parent.mkdir(parents=True)
        scratch.write_text("keep", encoding="utf-8")
    closed = close_run(dispatch.home, receipt.id)
    assert closed.startswith("closed: dispatch automatic")
    if changed:
        assert str(checkout) in closed
        assert scratch.read_text(encoding="utf-8") == "keep"
    else:
        assert not checkout.exists()
        assert git(repo, "worktree", "list", "--porcelain") == before
        git(repo, "worktree", "add", "--quiet", "--detach", str(checkout), old_commit)
        assert close_run(dispatch.home, receipt.id).startswith("skip: dispatch automatic")
        assert checkout.is_dir()
    assert report.read_text(encoding="utf-8") == "member report"
    assert brief.read_text(encoding="utf-8") == BRIEF_TEXT


@pytest.mark.parametrize(("commit", "reason"), [("filtered", "without Git filters"), ("missing-review", "commit .* not found")])
def test_fresh_review_refuses_invalid_snapshot_without_leaving_a_checkout(dispatch: DispatchBench, commit: str, reason: str) -> None:
    repo = dispatch.repo
    (repo / ".gitattributes").write_text("*.txt filter=lfs\n", encoding="utf-8")
    (repo / "fixture.txt").touch()
    git(repo, "add", ".gitattributes", "fixture.txt")
    git(repo, "commit", "-qm", "filtered snapshot")
    # Only the pinned tree has filters. The repository's current files and index are clean.
    filtered = git(repo, "rev-parse", "HEAD")
    git(repo, "rm", "--quiet", ".gitattributes")
    git(repo, "commit", "-qm", "unfiltered snapshot")
    temp = repo / ".legion/temp"
    temp.mkdir(parents=True, exist_ok=True)
    brief = temp / "review.md"
    brief.write_text(BRIEF_TEXT, encoding="utf-8")
    inputs = dispatch.arguments("automatic", mode="review", commit=filtered if commit == "filtered" else commit, brief=str(brief), report=str(temp / "result.md"))
    del inputs["worktree"]
    before = git(repo, "worktree", "list", "--porcelain")
    with pytest.raises(DispatchError, match=reason):
        start(dispatch.home, Request.model_validate(inputs))
    assert git(repo, "worktree", "list", "--porcelain") == before
    assert not list(temp.glob("review-*"))
    assert not git(repo, "status", "--porcelain")


def test_queued_review_is_refused_after_the_repository_was_dismissed(dispatch: DispatchBench) -> None:
    repo = dispatch.repo
    commit = git(repo, "rev-parse", "HEAD")
    temp = repo / ".legion/temp"
    temp.mkdir(parents=True, exist_ok=True)
    brief = temp / "review.md"
    brief.write_text(BRIEF_TEXT, encoding="utf-8")
    inputs = dispatch.arguments("automatic", mode="review", commit=commit, brief=str(brief), report=str(temp / "result.md"))
    del inputs["worktree"]
    request = Request.model_validate(inputs)
    before = git(repo, "worktree", "list", "--porcelain")
    shutil.rmtree(repo / ".legion")  # What dismiss leaves behind; the caller's home receipt stays valid.
    with pytest.raises(DispatchError, match="not orchestrated"):
        start(dispatch.home, request)
    assert git(repo, "worktree", "list", "--porcelain") == before
    assert _journal.get(dispatch.home, "automatic") is None
    assert not (repo / ".legion").exists()


def test_review_reports_an_attached_checkout_as_changed(dispatch: DispatchBench) -> None:
    commit = git(dispatch.worktree, "rev-parse", "HEAD")
    git(dispatch.worktree, "checkout", "--quiet", "--detach", commit)
    (dispatch.temp / "hold").touch()
    dispatch.start("reattached", mode="review", commit=commit)
    dispatch.wait_for_start()
    git(dispatch.worktree, "switch", "--quiet", "fixture")
    (dispatch.temp / "hold").unlink()
    result = dispatch.wait("reattached")
    assert result.returncode == 0
    assert git(dispatch.worktree, "symbolic-ref", "--short", "HEAD") == "fixture"
    assert git(dispatch.worktree, "rev-parse", "HEAD") == commit
    assert not git(dispatch.worktree, "status", "--porcelain")
    assert "checkout: changed" in result.stdout


def collect_when_sealed(dispatch: DispatchBench, id: str) -> str:
    # The supervisor outlives the runner and seals the result when the member ends.
    def collect() -> str:
        result = collect_run(dispatch.home, id)
        if result.state == "active":
            return ""
        assert result.state == "settled", result.message
        return result.message

    return eventually(collect, f"dispatch {id} to seal its result")


@pytest.mark.parametrize("kind", ["update", "lost"])
def test_running_dispatch_stops_or_holds_its_worktree_for_collection(dispatch: DispatchBench, kind: str) -> None:
    (dispatch.temp / "hold").touch()
    if kind == "lost":
        source = dispatch.home.parent / "input.txt"
        source.touch()
        dispatch.admit("first", attachments=[source])
        assert dispatch.snapshots()
    else:
        dispatch.start("first")
    dispatch.wait_for_start()
    with sqlite3.connect(_home.dispatch_journal(dispatch.home)) as db:
        pid, started = db.execute("SELECT runner_pid, runner_started FROM dispatches").fetchone()
    runner = psutil.Process(pid)
    assert runner.create_time() == started
    if kind == "lost":
        runner.kill()
        runner.wait(timeout=8)
        (dispatch.temp / "hold").unlink()
        result = dispatch.wait("first")
        assert result.returncode == 4
        assert "legion mcp dispatch -p action collect -p id first" in result.stdout
        # The target and the inputs stay reserved until the result is settled.
        assert dispatch.close_dispatch("first")["isError"]
        dispatch.refuse("busy", "unsettled dispatch first")
        assert dispatch.snapshots()
        assert collect_when_sealed(dispatch, "first").startswith("collected: dispatch first")
        assert not dispatch.close_dispatch("first")["isError"]
        assert not dispatch.snapshots()
        assert dispatch.wait("first").returncode == 0
        dispatch.start("again")
        assert dispatch.wait("again").returncode == 0
    else:
        marker = stop_path(dispatch.home)
        marker.touch()
        try:
            result = dispatch.wait("first")
            assert result.returncode == 3
            assert "stopped: first:" in result.stdout
        finally:
            marker.unlink()


@pytest.mark.parametrize("failure", ["open", "spawn"])
def test_failed_start_is_terminal_and_leaves_worktree_available(dispatch: DispatchBench, failure: str) -> None:
    server = dispatch.fake_server("deny-open", str(dispatch.temp / "first.md.log")) if failure == "open" else dispatch.fake_server("spawner", "failed fake spawn failure")
    reason = "output exists" if failure == "open" else "runner did not start: fake spawn failure"
    dispatch.refuse("first", reason, server=server)
    result = dispatch.wait("first")
    assert result.returncode == 1
    assert reason in result.stdout
    assert not (dispatch.temp / "starts").exists()
    assert not (dispatch.temp / "first.md.stdout.md").exists()
    assert not (dispatch.temp / "first.md.log").exists()
    dispatch.start("next", report=str(dispatch.temp / "first.md"))
    assert dispatch.wait("next").returncode == 0


@pytest.mark.parametrize("failure", ["expired", "account changed", "launcher error", "before-start stop"])
def test_runner_rechecks_its_reservation(
    dispatch: DispatchBench,
    failure: str,
) -> None:
    receipt_pid = os.getpid()
    dispatch.start("first", server=dispatch.fake_server("spawner", f"started {receipt_pid}"))
    assert dispatch.wait("first", "0").returncode == 5
    settings_file = _home.settings_path(dispatch.home)
    settings = json.loads(settings_file.read_text(encoding="utf-8"))
    with sqlite3.connect(_home.dispatch_journal(dispatch.home)) as db:
        assert db.execute("SELECT runner_pid FROM dispatches").fetchone() == (receipt_pid,)
    if failure == "expired":
        with sqlite3.connect(_home.dispatch_journal(dispatch.home)) as db:
            db.execute("UPDATE dispatches SET claim_by = 0, runner_pid = NULL, runner_started = NULL WHERE id = 'first'")
        expected = "runner did not claim in time"
    elif failure == "account changed":
        settings["agents"][0]["configDir"] = str(dispatch.home / "replacement")
        settings_file.write_text(json.dumps(settings), encoding="utf-8")
        expected = "account claude-a changed since dispatch; dispatch again"
    elif failure == "launcher error":
        Path(settings["agents"][0]["command"]).unlink()
        expected = "could not prepare the member"
    else:
        stop_path(dispatch.home).touch()
        expected = "stopped for an update"
    invoke(dispatch.cli("_dispatch-run", "first"))
    result = dispatch.wait("first")
    assert result.returncode == (3 if failure == "before-start stop" else 1)
    if failure == "launcher error":
        # The supervisor prepares the program where the member runs; the owner reads the reason in the member's error stream.
        assert expected in Path(dispatch.arguments("first")["report"] + ".log.member-stderr").read_text(encoding="utf-8")
    else:
        assert expected in result.stdout
    assert not (dispatch.temp / "starts").exists()
    if failure != "expired":
        with sqlite3.connect(_home.dispatch_journal(dispatch.home)) as db:
            identity = db.execute("SELECT runner_pid, runner_started FROM dispatches").fetchone()
        assert identity[0] != receipt_pid
        assert identity[1] is not None


def test_admission_refuses_a_linked_temp_folder(dispatch: DispatchBench, tmp_path: Path) -> None:
    target = tmp_path / "outside"
    dispatch.temp.rename(target)
    if sys.platform == "win32":
        _winapi.CreateJunction(str(target), str(dispatch.temp))
    else:
        dispatch.temp.symlink_to(target, target_is_directory=True)
    try:
        dispatch.refuse("unsafe", "contains a link")
        assert sorted(path.name for path in target.iterdir()) == ["brief-é.md"]
    finally:
        if sys.platform == "win32":
            dispatch.temp.rmdir()
        else:
            dispatch.temp.unlink()


def test_admission_refuses_a_dangling_output(dispatch: DispatchBench) -> None:
    link = dispatch.temp / "unsafe.md.log"
    target = dispatch.temp / "missing"
    try:
        link.symlink_to(target)
    except OSError:
        if sys.platform != "win32":
            raise
        pytest.skip("Windows requires symlink privileges")
    dispatch.refuse("unsafe", "contains a link")
    assert not target.exists()
    assert not (dispatch.temp / "unsafe.md.stdout.md").exists()


def test_foundry_runner_fails_without_interactive_login(dispatch: DispatchBench, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    settings_file = _home.settings_path(dispatch.home)
    settings = json.loads(settings_file.read_text(encoding="utf-8"))
    settings["agents"].append(foundry("foundry-a", "copilot", "fixture-model", [{"name": "fixture-model"}]))
    settings_file.write_text(json.dumps(settings), encoding="utf-8")
    write_executable(tmp_path, "az", {})
    write_executable(tmp_path, "copilot", {})
    git_exe = shutil.which("git")
    assert git_exe is not None
    monkeypatch.setenv("PATH", os.pathsep.join((str(tmp_path), str(Path(git_exe).parent))))
    if os.name == "nt":
        monkeypatch.setenv("PATHEXT", ".EXE;.CMD")
    monkeypatch.setenv("LEGION_FAKE_LOG", str(dispatch.temp))
    answers = tmp_path / "answers.json"
    answers.write_text(json.dumps({ACCESS_CALL: {"exit": 1, "stderr": "fake sign-in required"}}), encoding="utf-8")
    monkeypatch.setenv("LEGION_FAKE_AZ_ANSWERS", str(answers))
    dispatch.start("foundry", account="foundry-a", tool="copilot")
    result = dispatch.wait("foundry")
    assert result.returncode == 1
    assert "foundry sign-in needed: run az login, then dispatch again" in result.stdout
    [call] = (dispatch.temp / "az.jsonl").read_text(encoding="utf-8").splitlines()
    assert json.loads(call)["arguments"] == ACCESS_CALL.split()
    assert not (dispatch.temp / "copilot.jsonl").exists()


def write_workers(home: Path, identity: str, system: str = "macos") -> None:
    accounts = [{"id": id, "tool": id.split("-")[0], "worker": "build-box"} for id in ("claude-one", "claude-two", "codex-one")]
    file = home / ".legion" / "configuration" / "personalisation.json"
    file.parent.mkdir(parents=True, exist_ok=True)
    file.write_text(json.dumps({"schemaVersion": 1, "agents": accounts, "channels": [], "workers": [{"id": "build-box", "identity": identity, "os": system}]}), encoding="utf-8")


def test_a_remote_fingerprint_binds_the_worker_identity_the_account_and_the_tool(tmp_path: Path) -> None:
    write_workers(tmp_path, "a" * 32)
    agents = {agent.id: agent for agent in configured_accounts(tmp_path)}
    prints = {name: fingerprint(tmp_path, agent) for name, agent in agents.items()}
    assert prints["claude-one"] == ["claude", None, "worker:" + "a" * 32 + ":claude-one"]
    # Two accounts of one tool on one worker never share a binding, so neither can resume the other's runs.
    assert len({tuple(value) for value in prints.values()}) == 3
    write_workers(tmp_path, "b" * 32)
    assert fingerprint(tmp_path, agents["claude-one"]) == ["claude", None, "worker:" + "b" * 32 + ":claude-one"]


@pytest.fixture
def remote_dispatch(dispatch: DispatchBench, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Workers:
    command = shutil.which("git")
    assert command is not None
    write_workers(dispatch.home, "a" * 32)
    workers = Workers(tmp_path)
    only_on_path(monkeypatch, workers.bin, Path(command).parent)
    return workers


@pytest.mark.parametrize(("os_name", "root", "sep"), [("windows", r"C:\worker folder\remote", "\\"), ("linux", "/worker folder/remote", "/"), ("macos", "/worker folder/remote", "/")])
def test_remote_admission_records_the_plan_and_repeats_without_ssh(dispatch: DispatchBench, remote_dispatch: Workers, monkeypatch: pytest.MonkeyPatch, os_name: str, root: str, sep: str) -> None:
    write_workers(dispatch.home, "a" * 32, os_name)
    hello = {
        "protocol": EXCHANGE_PROTOCOL,
        "os": os_name,
        "root": root,
        "identity": "a" * 32,
        "version": plugin_version(PLUGIN_ROOT),
        "programs": {"claude": False, "codex": True, "copilot": False, "git": True},
    }
    account = {"state": "ok", "tool": "codex"}
    remote_dispatch.add("build-box", legion=f"import json, sys\nprint(json.dumps({hello!r} if sys.argv[2] == 'hello' else {account!r}))\n")
    request = Request.model_validate(dispatch.arguments("remote", account="codex-one"))
    receipt = start(dispatch.home, request)
    assert receipt.guest_check_pending
    assert not receipt.skip
    assert receipt.fallback == str(request.report) + ".last.md"
    row = _journal.get(dispatch.home, "remote")
    assert row is not None
    launch = json.loads(row["launch"])
    assert (launch["worker"], launch["identity"], launch["root"], launch["remote"], launch["os"]) == ("build-box", "a" * 32, root, "pending", os_name)
    assert (launch["commit"], launch["ref"]) == (git(dispatch.worktree, "rev-parse", "HEAD"), "refs/heads/fixture")
    assert launch["stdin"] is True
    token = launch["run_token"]
    assert token == dispatch.private.name
    args = launch["args"]
    run_folder = root + sep + token + sep
    assert args[args.index("-C") + 1] == run_folder + "repo"
    assert args[args.index("-o") + 1] == run_folder + sep.join(("out", "report.md.last.md"))
    calls = remote_dispatch.calls()
    assert len(calls) == 4
    program = r".local\bin\legion.exe" if os_name == "windows" else ".local/bin/legion"
    assert [argv[argv.index("--") + 2] for argv in remote_dispatch.remote_calls()] == [program, program]
    operands = [argv[argv.index("--") + 4 :] for argv in remote_dispatch.remote_calls()]
    assert operands == [["hello", str(EXCHANGE_PROTOCOL)], ["account", str(EXCHANGE_PROTOCOL), "a" * 32, "codex-one"]]
    remote_dispatch.mark("down-build-box")
    with monkeypatch.context() as caller:
        caller.delenv("LEGION_LAUNCH_ID")
        with pytest.raises(DispatchError, match="no Guardian launch for"):
            start(dispatch.home, request)
    assert start(dispatch.home, request).skip
    assert remote_dispatch.calls() == calls


@pytest.mark.parametrize(
    ("case", "reason", "verbs"),
    [
        ("unknown-system", "run legion remote deploy build-box once", []),
        ("old-version", "Codex 1.0.0 is older than 2.0.0", ["hello", "versions"]),
        ("changed-evidence", "Codex does not support SSH workers running macos", []),
    ],
)
def test_remote_admission_checks_placement_before_the_minimum_version(
    dispatch: DispatchBench, remote_dispatch: Workers, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, case: str, reason: str, verbs: list[str]
) -> None:
    plugin = tmp_path / "plugin"
    shutil.copytree(PLUGIN_ROOT / "skills", plugin / "skills")
    shutil.copyfile(PLUGIN_ROOT / "tools.json", plugin / "tools.json")
    descriptor = plugin / "skills/legion-codex/tool.json"
    data = json.loads(descriptor.read_bytes())
    data["minimumMemberVersion"] = "2.0.0"
    descriptor.write_text(json.dumps(data), encoding="utf-8")
    monkeypatch.setattr(_validate, "PLUGIN_ROOT", plugin)
    if case == "unknown-system":
        path = _home.settings_path(dispatch.home)
        settings = json.loads(path.read_bytes())
        del settings["workers"][0]["os"]
        path.write_text(json.dumps(settings), encoding="utf-8")
    elif case == "changed-evidence":
        load = _settings_io.load

        def load_before_evidence_changes(home: Path) -> PersonalisationSettings:
            settings = load(home)
            data["install"]["sshSystems"] = ["windows"]
            descriptor.write_text(json.dumps(data), encoding="utf-8")
            return settings

        monkeypatch.setattr(_settings_io, "load", load_before_evidence_changes)
    hello = {
        "protocol": EXCHANGE_PROTOCOL,
        "os": "macos",
        "root": "/worker/remote",
        "identity": "a" * 32,
        "version": plugin_version(PLUGIN_ROOT),
        "programs": {"claude": False, "codex": True, "copilot": False, "git": True},
    }
    replies = {"hello": hello, "versions": {"codex": "1.0.0"}}
    remote_dispatch.add("build-box", legion=f"import json, sys\nprint(json.dumps({replies!r}[sys.argv[2]]))\n")
    request = Request.model_validate(dispatch.arguments("remote", account="codex-one"))
    with pytest.raises(DispatchError, match=re.escape(reason)):
        start(dispatch.home, request)
    assert [argv[argv.index("--") + 4] for argv in remote_dispatch.remote_calls()] == verbs
    assert _journal.get(dispatch.home, "remote") is None


@pytest.mark.parametrize(
    ("case", "reason"),
    [
        ("contained", "Remove securityLevel from project.json"),
        ("guardian", "no Guardian launch for"),
        ("update", "an update is running; try again after it"),
        ("resume", "cannot resume earlier"),
    ],
)
def test_remote_admission_checks_the_repository_before_ssh(dispatch: DispatchBench, remote_dispatch: Workers, monkeypatch: pytest.MonkeyPatch, case: str, reason: str) -> None:
    if case == "contained":
        project = dispatch.repo / ".legion/configuration/project.json"
        project.parent.mkdir(parents=True, exist_ok=True)
        project.write_text('{"schemaVersion":1,"securityLevel":"contained"}', encoding="utf-8")
    elif case == "guardian":
        authorize(dispatch.repo / "other", monkeypatch, "b", home=dispatch.home)
    elif case == "update":
        stop_path(dispatch.home).touch()
    request = Request.model_validate(dispatch.arguments("remote", account="codex-one", resume="earlier" if case == "resume" else None))
    with pytest.raises(DispatchError, match=reason):
        start(dispatch.home, request)
    assert _journal.get(dispatch.home, "remote") is None
    assert remote_dispatch.calls() == []


@pytest.mark.parametrize(
    ("case", "reason"),
    [
        ("config", "your SSH config sets SetEnv"),
        ("untrusted", "the host key is not trusted; check it yourself with ssh build-box"),
        ("down", "cannot connect over ssh; check Host build-box in your SSH config"),
        ("missing", "run legion remote deploy build-box"),
        ("missing-os", "worker build-box was set up before deploy; run legion remote deploy build-box once."),
        ("admin", "the SSH login is an administrator; use a dedicated standard login"),
        ("protocol", f"exchange protocol {EXCHANGE_PROTOCOL} expected, worker speaks {EXCHANGE_PROTOCOL + 1}; update Legion on the side that is older."),
        ("unsupported", "Legion workers on this operating system are not supported yet"),
        ("unknown", "the worker refused the request."),
        ("identity", "now reaches a different machine or login"),
        ("identity-after-hello", "now reaches a different machine or login"),
        ("root", "invalid hello reply"),
        ("absent", "account codex-one on build-box is not ready; run legion account add codex codex-one --remote build-box."),
        ("mismatch", "account codex-one on build-box is not ready"),
        ("wrong-tool", "account codex-one on build-box is not ready"),
        ("dirty", "needs a clean Git worktree"),
    ],
)
def test_remote_admission_refusals_leave_no_reservation(dispatch: DispatchBench, remote_dispatch: Workers, case: str, reason: str) -> None:
    hello = {
        "protocol": EXCHANGE_PROTOCOL,
        "os": "macos",
        "root": "/worker/remote",
        "identity": "a" * 32,
        "version": plugin_version(PLUGIN_ROOT),
        "programs": {"claude": False, "codex": True, "copilot": False, "git": True},
    }
    account = {"state": "ok", "tool": "codex"}
    refusal = {
        "admin": "Legion does not run as an administrator on a worker; use a dedicated login.",
        "protocol": f"exchange protocol {EXCHANGE_PROTOCOL} expected, worker speaks {EXCHANGE_PROTOCOL + 1}; update Legion on the side that is older.",
        "unsupported": "this worker operating system is not supported",
        "unknown": "arbitrary worker refusal text",
    }.get(case)
    if case == "identity":
        hello["identity"] = "b" * 32
    if case == "root":
        hello["root"] = "relative"
    if case in ("absent", "mismatch"):
        account["state"] = case
    if case == "wrong-tool":
        account["tool"] = "claude"
    script = f"import json, sys\nprint(json.dumps({hello!r} if sys.argv[2] == 'hello' else {account!r}))\n"
    if refusal:
        script = f"print({refusal!r})\nraise SystemExit(2)\n"
    if case == "identity-after-hello":
        script = f"import json, sys\nif sys.argv[2] == 'hello':\n    print(json.dumps({hello!r}))\nelse:\n    print('worker identity does not match')\n    raise SystemExit(2)\n"
    remote_dispatch.add("build-box", legion=None if case == "missing" else script)
    if case in ("untrusted", "down"):
        remote_dispatch.mark(f"{case}-build-box")
    if case == "missing-os":
        path = dispatch.home / ".legion/configuration/personalisation.json"
        settings = json.loads(path.read_text(encoding="utf-8"))
        del settings["workers"][0]["os"]
        path.write_text(json.dumps(settings), encoding="utf-8")
    if case == "config":
        remote_dispatch.configure("build-box", "setenv TOKEN=synthetic-secret")
    if case == "dirty":
        (dispatch.worktree / "untracked").touch()
    request = Request.model_validate(dispatch.arguments("remote", account="codex-one"))
    with pytest.raises(DispatchError) as refused:
        start(dispatch.home, request)
    assert reason in str(refused.value)
    assert "synthetic-secret" not in str(refused.value)
    assert _journal.get(dispatch.home, "remote") is None
    if case in ("config", "missing-os"):
        assert remote_dispatch.remote_calls() == []


def head(dispatch: DispatchBench) -> str:
    return git(dispatch.worktree, "rev-parse", "HEAD")


def member_triggers(dispatch: DispatchBench, *names: str) -> None:
    for name in ("history", *names):
        (dispatch.temp / name).touch()


def test_a_private_checkout_keeps_the_target_author_when_git_needs_a_configured_one(dispatch: DispatchBench, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    config = tmp_path / "global.gitconfig"
    config.write_text("[user]\n\tuseConfigOnly = true\n", encoding="utf-8")
    monkeypatch.setenv("GIT_CONFIG_GLOBAL", str(config))
    monkeypatch.setenv("GIT_CONFIG_NOSYSTEM", "1")
    git(dispatch.worktree, "config", "user.name", "Project Author")
    git(dispatch.worktree, "config", "user.email", "project@example.invalid")
    member_triggers(dispatch, "commit")
    dispatch.start("first")
    assert dispatch.wait("first").returncode == 0
    assert git(dispatch.worktree, "log", "-1", "--format=%an <%ae>") == "Project Author <project@example.invalid>"


@pytest.mark.parametrize(
    ("variant", "kept"),
    [
        (["drop-result"], {"side": "member result"}),
        (["tag-side", "two-branches"], {"side": "member result", "other": "other result"}),
        (["also-result"], {"side": "member result"}),
    ],
)
def test_commits_on_other_branches_come_back_as_kept_refs(dispatch: DispatchBench, variant: list[str], kept: dict[str, str]) -> None:
    member_triggers(dispatch, "commit", "side-branch", *variant)
    admitted = head(dispatch)
    dispatch.start("first")
    waited = dispatch.wait("first")
    assert waited.returncode == 0, waited.stdout
    # The result branch is applied as usual; the run settled and its copy is gone.
    if "also-result" in variant:
        assert git(dispatch.worktree, "log", "-1", "--format=%s %P") == f"result first {admitted}"
    else:
        assert head(dispatch) == admitted
    assert not dispatch.private.exists()
    log = Path(next(line for line in waited.stdout.splitlines() if line.startswith("log: ")).removeprefix("log: ")).read_text(encoding="utf-8")
    for name, subject in kept.items():
        ref = f"refs/legion/kept/first/{name}"
        tip = git(dispatch.worktree, "rev-parse", "--verify", ref)
        assert git(dispatch.worktree, "log", "-1", "--format=%s", tip) == subject
        assert f"kept: {ref} {tip}" in log
    assert git(dispatch.worktree, "for-each-ref", "--format=%(refname)", "refs/legion/kept/") == "\n".join(sorted(f"refs/legion/kept/first/{name}" for name in kept))
    assert not git(dispatch.worktree, "tag", "--list", "side")


@pytest.mark.parametrize("dispatch", ["sha1", "sha256"], indirect=True)
def test_a_build_works_from_one_commit_in_a_fresh_checkout_and_returns_checked_commits(dispatch: DispatchBench) -> None:
    (dispatch.worktree / "notes.txt").write_text("history the member must not see", encoding="utf-8")
    git(dispatch.worktree, "add", "notes.txt")
    git(dispatch.worktree, "-c", "user.name=Fixture", "-c", "user.email=fixture@example.invalid", "commit", "-qm", "second")
    admitted = head(dispatch)
    assert git(dispatch.worktree, "rev-list", "--count", "HEAD") == "2"
    member_triggers(dispatch, "commit", "report")
    with dispatch.connect() as connection, dispatch.held_dispatch("first", connection):
        dispatch.wait_for_start()

        def progress_with_session() -> str:
            output = progress(dispatch.home, "first")
            return output if SESSION in output else ""

        output = eventually(progress_with_session, "dispatch progress with the member session ID")
        assert output.startswith("skipped 0 bytes\n")
        assert SESSION in output
    (record,) = dispatch.member_records()
    # The member never saw the host checkout or its history, and its folder is gone after settlement.
    assert Path(record["cwd"]) == dispatch.private / "repo"
    assert record["history"] == "1"
    assert not record["legion_folder"]
    assert not dispatch.private.exists()
    assert len(admitted) == (64 if git(dispatch.repo, "rev-parse", "--show-object-format") == "sha256" else 40)
    # Its commit came back on top of the admitted one, and the target is clean.
    assert git(dispatch.worktree, "rev-parse", "HEAD^") == admitted
    assert git(dispatch.worktree, "log", "-1", "--format=%s") == "member result"
    assert (dispatch.worktree / "result.txt").read_text(encoding="utf-8") == "member result"
    assert (dispatch.temp / "first.md").read_text(encoding="utf-8") == "member report"
    assert not git(dispatch.worktree, "status", "--porcelain", "--untracked-files=all")


@pytest.mark.parametrize("linked", [False, True])
def test_local_admission_refuses_an_existing_run_or_linked_base(dispatch: DispatchBench, tmp_path: Path, linked: bool) -> None:
    if linked:
        sentinel = tmp_path / "outside-run-base"
        sentinel.mkdir()
        base = dispatch.private.parent
        if sys.platform == "win32":
            _winapi.CreateJunction(str(sentinel), str(base))
        else:
            base.symlink_to(sentinel, target_is_directory=True)
        refusal = "contains a link; use a real path"
    else:
        dispatch.private.mkdir(parents=True)
        sentinel = dispatch.private
        refusal = "is left from an earlier run; remove it before dispatching again"
    with pytest.raises(DispatchError, match=refusal):
        dispatch.admit("first")
    assert not _home.dispatch_journal(dispatch.home).exists()
    assert list(sentinel.iterdir()) == []


@pytest.mark.parametrize("tool", ["claude", "copilot"])
def test_a_dirty_target_is_refused_at_admission_and_import_naming_the_paths(dispatch: DispatchBench, tool: str) -> None:
    (dispatch.worktree / "draft.txt").write_text("owner edit", encoding="utf-8")
    dispatch.refuse("first", "draft.txt")
    assert not _home.dispatch_journal(dispatch.home).exists()
    (dispatch.worktree / "draft.txt").unlink()
    admitted = head(dispatch)
    member_triggers(dispatch, "commit", "hold")
    dispatch.start("first", tool=tool)
    dispatch.wait_for_start()
    (dispatch.worktree / "late.txt").write_text("owner edit while the member works", encoding="utf-8")
    (dispatch.temp / "hold").unlink()
    result = dispatch.wait("first")
    assert result.returncode == 4
    assert "late.txt" in result.stdout
    assert "session:" not in result.stdout
    assert head(dispatch) == admitted
    assert (dispatch.worktree / "late.txt").read_text(encoding="utf-8") == "owner edit while the member works"
    (dispatch.worktree / "late.txt").unlink()
    assert collect_when_sealed(dispatch, "first").startswith("collected: dispatch first")
    assert git(dispatch.worktree, "rev-parse", "HEAD^") == admitted
    late = dispatch.wait("first")
    assert late.returncode == 0
    assert "session:" not in late.stdout


def test_resume_reopens_the_session_in_a_fresh_checkout(dispatch: DispatchBench) -> None:
    dispatch.start("first")
    assert dispatch.wait("first").returncode == 0
    assert not dispatch.private.exists()
    dispatch.start("second", resume="first")
    # The fixture tool keeps sessions per working folder and exits 4 when it cannot reopen one.
    assert dispatch.wait("second").returncode == 0
    first, second = dispatch.member_records()
    assert second["args"][-2:] == ["--resume", SESSION]
    assert first["cwd"] == second["cwd"]


def test_resume_refuses_a_plan_without_the_recorded_session_argument(dispatch: DispatchBench) -> None:
    dispatch.start("first")
    assert dispatch.wait("first").returncode == 0
    plan = dispatch.temp / "rival-plan.py"
    plan.write_text(
        'import json, sys\nrequest = json.load(sys.stdin)\nprint(json.dumps(dict(args=["--resume", "rival"], stdin="brief", fallback=request["report"] + ".last", session=request["resume"])))\n',
        encoding="utf-8",
    )
    result = dispatch.call("second", resume="first", server=dispatch.fake_server("planner", str(plan)))
    assert result["isError"]
    assert "claude plan failed: invalid plan" in result["content"][0]["text"]
    assert _journal.get(dispatch.home, "second") is None


def test_copilot_resume_requires_the_exact_session_folder(dispatch: DispatchBench, tmp_path: Path) -> None:
    dispatch.start("first", tool="copilot")
    first_result = dispatch.wait("first")
    assert first_result.returncode == 0
    (first,) = dispatch.member_records()
    session = first["args"][0].removeprefix("--session-id=")
    assert f"session: {session}" in first_result.stdout

    dispatch.start("reopen", tool="copilot", resume="first")
    reopened = dispatch.wait("reopen")
    assert reopened.returncode == 0
    assert f"session: {session}" in reopened.stdout
    _, second = dispatch.member_records()
    assert second["args"][0] == f"--resume={session}"

    folder = dispatch.home / "copilot" / "session-state" / session
    folder.rename(folder.with_name("other-session"))
    folder.touch()  # A file with the right name is insufficient.
    probes = tmp_path / "probe" / "calls"
    previous_probes = probes.read_bytes()
    dispatch.start("missing", tool="copilot", resume="first")
    missing = dispatch.wait("missing")
    assert missing.returncode == 1
    assert f"Copilot session {session} is missing from account copilot-a; start a fresh dispatch" in missing.stdout
    assert probes.read_bytes() == previous_probes
    assert dispatch.member_records() == [first, second]


@pytest.mark.parametrize("code", [0, 3])
def test_a_foundry_member_gets_its_provider_file_and_it_is_removed_afterwards(dispatch: DispatchBench, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, code: int) -> None:
    settings_file = _home.settings_path(dispatch.home)
    settings = json.loads(settings_file.read_text(encoding="utf-8"))
    settings["agents"].append(foundry("foundry-a", "copilot", "fixture-model", [{"name": "fixture-model"}]))
    settings_file.write_text(json.dumps(settings), encoding="utf-8")
    logs = tmp_path / "logs"
    logs.mkdir()
    write_executable(tmp_path, "az", {})
    write_executable(tmp_path, "copilot", {"LEGION_FAKE_COPILOT_EXIT": str(code)})
    git_exe = shutil.which("git")
    assert git_exe is not None
    monkeypatch.setenv("PATH", os.pathsep.join((str(tmp_path), str(Path(git_exe).parent))))
    if os.name == "nt":
        monkeypatch.setenv("PATHEXT", ".EXE;.CMD")
    monkeypatch.setenv("LEGION_FAKE_LOG", str(logs))
    monkeypatch.setenv("LEGION_FAKE_HOME", str(dispatch.home))
    answers = tmp_path / "answers.json"
    answers.write_text(json.dumps({ACCESS_CALL: TOKEN_ANSWER}), encoding="utf-8")
    monkeypatch.setenv("LEGION_FAKE_AZ_ANSWERS", str(answers))
    dispatch.start("foundry", account="foundry-a", tool="copilot")
    result = dispatch.wait("foundry")
    assert result.returncode == (1 if code else 0), result.stdout
    if code:
        assert f"failed: foundry exit {code}" in result.stdout
    (call,) = (json.loads(line) for line in (logs / "copilot.jsonl").read_text(encoding="utf-8").splitlines())
    assert Path(call["folder"]) == dispatch.private / "repo"
    assert call["providers"] is not None
    assert "fake-token" in call["providers"]
    assert not list((dispatch.home / ".legion" / "temp").glob("copilot-providers-*.json"))
