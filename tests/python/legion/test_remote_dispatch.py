import json
import os
import runpy
import shlex
import shutil
import subprocess
import sys
import time
from collections.abc import Iterator
from concurrent.futures import ThreadPoolExecutor
from contextlib import suppress
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import psutil
import pytest
from click.testing import CliRunner, Result
from dispatch_fakes import reserve
from fake_cli import (
    MARKETPLACE,
    PLUGIN,
    plugin_root,
)
from launch_fakes import authorize
from mcp_protocol_fake import Connection
from strategy_fixtures import write_orchestrated_scaffold
from ssh_fake import (
    SYSTEM,
    Workers,
    proven_copilot_plugin,
    windows_executable,
    write_copilot_shim,
)

from legion.cli import main
from legion.core import _home, _plugin, _stop_event
from legion.core._pack import build_member_pack
from legion.services.dispatch import (
    CollectResult,
    DispatchError,
    Request,
    _attachments,
    _target_git,
    _exchange,
    _journal,
    _remote_run,
    _runner,
    collect,
    progress,
    run_dispatch,
    start,
    wait,
)
from legion.core._lifetime import administrator
from legion.services.limits import _pool
from legion.services.workers import _remote
from waiting import WaitTimeoutError, eventually

ID = "task-1"
INTENT = "Verify dispatch through a remote worker."
WORKER = "build-box"
ACCOUNT = "claude-a"
IDENTITY = "a" * 32
TOKEN = "b" * 32
HOST_LAUNCH = "c" * 32
SESSION = "13131313-1313-1313-1313-131313131313"

WORKER_READER = """
import http.client, json, os, runpy, subprocess, sys, time
from datetime import UTC, datetime, timedelta
from pathlib import Path

class UsageEndpoint:
    status = 200
    def __init__(self, host, **kwargs):
        assert host == 'api.anthropic.com'
        self.folder = Path(os.environ['CLAUDE_CONFIG_DIR'])
    def request(self, method, path, *, headers):
        assert method == 'GET' and path == '/api/oauth/usage'
        assert headers['Authorization'] == 'Bearer worker-fixture'
    def getresponse(self):
        if (self.folder / 'offline').exists():
            raise OSError('private diagnostic')
        if (self.folder / 'unauthorized').exists():
            self.status = 401
        if (self.folder / 'hold-probe').exists():
            (self.folder / 'probing').touch()
            while (self.folder / 'hold-probe').exists():
                time.sleep(0.01)
        return self
    def read(self, size):
        if (self.folder / 'null-windows').exists():
            return b'{"five_hour":null,"seven_day":null}'
        reset = (datetime.now(UTC) + timedelta(hours=1)).isoformat()
        used = 100 if (self.folder / 'blocked').exists() else 40
        return json.dumps({
            'five_hour': {'utilization': used, 'resets_at': reset},
            'limits': [{'kind': 'session', 'model': 'claude-sonnet', 'percent': 100, 'resets_at': reset}],
        }).encode()[:size]
    def close(self):
        pass

def check_process_argv(event, args):
    if event in ('subprocess.Popen', 'os.exec'):
        assert 'worker-fixture' not in repr(args[1])

sys.addaudithook(check_process_argv)
http.client.HTTPSConnection = UsageEndpoint
if sys.platform == 'darwin':
    # This fixture tests the credentials file fallback with SSH's isolated home.
    run = subprocess.run
    def run_without_keychain(words, **kwargs):
        if words[0] == '/usr/bin/security':
            return subprocess.CompletedProcess(words, 44)
        return run(words, **kwargs)
    subprocess.run = run_without_keychain
sys.argv.pop(0)
runpy.run_path(sys.argv[0], run_name="__main__")
"""
WORKER_CLI = """
import os, sys
from pathlib import Path
sys.path.pop(0)
os.environ['LEGION_TEST_USER_PATH_FILE'] = str(Path('empty-user-path').resolve())
from legion.core._skill_limits import load_limits
from legion.core import _validate
if Path("proven-plugin").is_dir():
    _validate.PLUGIN_ROOT = Path("proven-plugin").resolve()
reader = load_limits("claude")
reader.ARGUMENTS = ("-I", str(Path("reader.py").resolve()), reader.__file__)
from legion.cli import main
main()
"""
MEMBER = """
import os, subprocess, sys, time
from pathlib import Path

if sys.argv[1:] == ["auth", "status"]:
    config = Path(os.environ["CLAUDE_CONFIG_DIR"])
    if not (config / "auth-status.json").exists():
        print("private auth diagnostic", file=sys.stderr)
        sys.exit(1)
    print((config / "auth-status.json").read_text(encoding="utf-8"))
    sys.exit(0)

if sys.argv[1:] == ["-p", "/usage", "--output-format", "json", "--no-session-persistence", "--strict-mcp-config"]:
    config = Path(os.environ["CLAUDE_CONFIG_DIR"])
    assert sys.stdin.read() == ""
    assert os.environ["CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC"] == "1"
    if (config / "renew-login").exists():
        (config / ".credentials.json").write_text('{"claudeAiOauth":{"accessToken":"worker-fixture"}}', encoding="utf-8")
    print("private diagnostic")
    sys.exit(0)

root = Path(os.environ['LEGION_TASK']).parent
attachment = Path(os.environ['LEGION_INBOX'], 'attachment.txt')
source = attachment.read_text(encoding='utf-8')
assert subprocess.check_output(['git', 'rev-list', '--count', 'HEAD']).strip() == b'1'
print('member output', flush=True)
if (Path(os.environ['CLAUDE_CONFIG_DIR']) / 'stdout-only').exists():
    print('final response', flush=True)
    sys.exit(0)
config = Path(os.environ['CLAUDE_CONFIG_DIR'])
if 'hold' in sys.argv or (config / 'hold').exists():
    deadline = time.monotonic() + 70
    while not (root / 'release').exists():
        if time.monotonic() >= deadline:
            sys.exit('fixture member did not receive stop or release')
        time.sleep(0.05)
(root / 'out' / 'report.md').write_text(sys.stdin.read() + source, encoding='utf-8')
Path('result.txt').write_text(source, encoding='utf-8')
subprocess.run(['git', 'add', 'result.txt'], check=True)
subprocess.run(['git', '-c', 'user.useConfigOnly=true', '-c', 'core.hooksPath=/dev/null', 'commit', '--allow-empty', '-qm', 'member result'], check=True)
print('session id: 13131313-1313-1313-1313-131313131313', file=sys.stderr, flush=True)
sys.exit(3 if (config / 'fail').exists() else 0)
"""


@pytest.mark.parametrize("reply", [None, "staged", "absent", "unknown", "running 4", "running 3"])
def test_silence_expires_without_a_new_heartbeat(reply: str | None) -> None:
    assert _runner.silence_deadline(reply, 4, 900, 899) == ("waiting", 4, 900)
    assert _runner.silence_deadline(reply, 4, 900, 900) == ("lost", 4, 900)


def test_supervisor_death_before_the_first_heartbeat_waits_for_the_deadline() -> None:
    assert _runner.silence_deadline("unknown", 0, 900, 899) == ("waiting", 0, 900)
    assert _runner.silence_deadline("unknown", 0, 900, 900) == ("lost", 0, 900)


def test_finished_beats_the_deadline_and_only_an_advance_renews_it() -> None:
    assert _runner.silence_deadline("finished", 0, 900, 901) == ("finished", 0, 900)
    assert _runner.silence_deadline("running 1", 0, 900, 60) == ("waiting", 1, 960)


def test_advancing_heartbeats_keep_a_long_run_alive() -> None:
    counter, deadline = 0, 900.0
    for beat in range(1, 121):
        now = beat * 60
        status, counter, deadline = _runner.silence_deadline(f"running {beat}", counter, deadline, now)
        assert (status, counter, deadline) == ("waiting", beat, now + 900)


@dataclass(frozen=True)
class Bench:
    home: Path
    worker_home: Path
    workers: Workers

    @property
    def run(self) -> Path:
        return _home.run_folder(self.worker_home) / "remote" / TOKEN

    @property
    def remote(self) -> _remote_run.RemoteRun:
        return _remote_run.RemoteRun(WORKER, IDENTITY, TOKEN, SYSTEM)

    def row(self) -> _journal.Row:
        row = _journal.get(self.home, ID)
        assert row is not None
        return row

    def verbs(self) -> list[str]:
        return [call[call.index("--") + 4] for call in self.workers.remote_calls()]

    def reserve(self, *args: str, model: str | None = None, tool: str = "claude") -> None:
        worktree = self.home / "wt"
        target = _target_git.capture(worktree)
        attachment = self.home / "attachment.txt"
        attachment.write_text("attachment contents", encoding="utf-8")
        with _attachments.stage(self.home, self.home / "repo", worktree, [attachment]) as snapshot:
            assert reserve(
                self.home,
                tool=tool,
                model=model,
                launch_id=HOST_LAUNCH,
                streams=_exchange.stream_destinations(str(worktree / ".legion/temp/report.md.log")),
                launch={
                    "worker": WORKER,
                    "identity": IDENTITY,
                    "run_token": TOKEN,
                    "remote": "pending",
                    "fingerprint": [tool, None, f"worker:{IDENTITY}:{ACCOUNT}"],
                    "launch_id": HOST_LAUNCH,
                    "commit": target.commit,
                    "ref": target.ref,
                    "args": list(args),
                    "stdin": True,
                    **snapshot.metadata,
                },
            )
            snapshot.reserved = True

    def collect(self) -> CollectResult:
        return collect(self.home, ID)

    def collect_cli(self, *options: str) -> Result:
        return self.cli("mcp", "dispatch", "-p", "action", "collect", "-p", "id", ID, *options)

    def cli(self, *words: str) -> Result:
        return CliRunner().invoke(main, ["--home", str(self.home), *words])

    def wait_for(self, path: Path, text: str = "") -> None:
        try:
            eventually(lambda: path.exists() and (not text or text.encode() in path.read_bytes()), f"worker marker {path.name}", timeout=90)
        except WaitTimeoutError as error:
            pytest.fail(f"{error}; calls {self.verbs()}, state {self.remote.state()}")


@pytest.fixture
def bench(tmp_path_factory: pytest.TempPathFactory, monkeypatch: pytest.MonkeyPatch) -> Iterator[Bench]:
    if administrator():
        pytest.skip("worker success requires an unelevated login")
    # Git on Windows needs room for the private import path, including the settlement directory's hash.
    tmp_path = tmp_path_factory.mktemp("r")
    git = shutil.which("git")
    assert git is not None
    home = tmp_path / "host"
    repo = home / "repo"
    repo.mkdir(parents=True)
    repo_git = [git, "-C", str(repo)]
    subprocess.run([*repo_git, "init", "-q"], check=True)
    subprocess.run([*repo_git, "config", "user.name", "Target Author"], check=True)
    subprocess.run([*repo_git, "config", "user.email", "target@example.invalid"], check=True)
    (repo / ".gitignore").write_text(".legion/temp/\n", encoding="ascii")
    write_orchestrated_scaffold(repo)
    subprocess.run([*repo_git, "add", ".gitignore", ".legion"], check=True)
    subprocess.run([*repo_git, "commit", "-qm", "before admission"], check=True)
    subprocess.run([*repo_git, "commit", "--allow-empty", "-qm", "admitted commit"], check=True)
    subprocess.run([*repo_git, "worktree", "add", "-qb", "lane", str(home / "wt")], check=True)
    output = home / "wt/.legion/temp"
    output.mkdir(parents=True)
    (output / "brief.md").write_text("brief contents + ", encoding="utf-8")
    authorize(repo, monkeypatch, "c")
    monkeypatch.delenv("LEGION_ROLE", raising=False)
    monkeypatch.delenv("LEGION_TASK", raising=False)

    workers = Workers(tmp_path)
    worker_home = workers.add(WORKER, legion=WORKER_CLI, path=(Path(git).parent,))
    (worker_home / "reader.py").write_text(WORKER_READER, encoding="utf-8")
    worker_root = _home.run_folder(worker_home) / "remote"
    worker_root.mkdir(parents=True)
    (worker_root / "identity").write_bytes(f"{IDENTITY}\n".encode("ascii"))
    account = worker_home / ".legion/agents" / ACCOUNT
    account.mkdir(parents=True)
    cache = plugin_root("claude", account)
    cache.mkdir(parents=True)
    shutil.copyfile(_plugin.PLUGIN_ROOT / "plugin.json", cache / "plugin.json")
    (account / "fake-cli.json").write_text(json.dumps({"marketplaces": {MARKETPLACE: str(worker_home)}, "plugins": [PLUGIN]}), encoding="utf-8")
    (account / ".credentials.json").write_text('{"claudeAiOauth":{"accessToken":"worker-fixture"}}', encoding="utf-8")
    for root, placement in [(home, {"worker": WORKER}), (worker_home, {"configDir": f"~/.legion/agents/{ACCOUNT}"})]:
        settings = _home.settings_path(root)
        settings.parent.mkdir(parents=True, exist_ok=True)
        payload = {"schemaVersion": 1, "agents": [{"id": ACCOUNT, "tool": "claude", **placement}], "channels": []}
        if root == home:
            payload["workers"] = [{"id": WORKER, "identity": IDENTITY, "os": SYSTEM}]
        settings.write_text(json.dumps(payload), encoding="utf-8")
    binary = worker_home.parent / "bin"
    script = worker_home.parent / "member.py"
    script.write_text(
        "import sys\n"
        "if sys.argv[1:2] == ['plugin']:\n"
        f"    sys.path.insert(0, {str(Path(__file__).parent)!r})\n"
        "    from fake_cli import main\n"
        "    raise SystemExit(main('claude', sys.argv[1:]))\n" + MEMBER,
        encoding="utf-8",
    )
    if sys.platform == "win32":
        windows_executable(binary / "claude.exe", [sys.executable, str(script)])
    else:
        executable = binary / "claude"
        executable.write_text(f'#!/bin/sh\nexec {shlex.join([sys.executable, str(script)])} "$@"\n', encoding="utf-8")
        executable.chmod(0o700)
    parent_path = os.environ["PATH"]
    workers.on_path(monkeypatch)
    monkeypatch.setenv("PATH", os.pathsep.join([str(workers.bin), parent_path]))
    bench = Bench(home, worker_home, workers)
    try:
        yield bench
    finally:
        if (bench.run / "started").exists() and not (bench.run / "result").exists():
            for marker in workers.state.glob("drop-request-*"):
                marker.unlink()
            bench.remote.stop()
        if workers.failure_log.exists():
            pytest.fail(workers.failure_log.read_text(encoding="utf-8"), pytrace=False)


@pytest.mark.integration
def test_cli_and_mcp_limits_probe_the_worker_and_keep_no_saved_evidence(bench: Bench) -> None:
    result = bench.cli("limits", "--json", "--id", ACCOUNT, "--id", ACCOUNT)
    assert result.exit_code == 0, result.output
    first, repeat = json.loads(result.stdout)["data"]
    assert first == repeat
    assert first["rows"][0]["left"] == "60%"
    assert "worker-fixture" not in result.output
    assert bench.verbs() == ["probe"]

    connection = Connection(bench.home)
    try:
        connection.ready()
        connection.send("tools/call", {"name": "limits", "arguments": {"accounts": [ACCOUNT]}}, request=3)
        payload = connection.receive(3)["result"]
        assert payload["structuredContent"]["result"][0]["rows"][0]["left"] == "60%"
    finally:
        connection.close()
    assert bench.verbs() == ["probe", "probe"]

    bench.workers.mark(f"down-{WORKER}")
    result = bench.cli("limits", "--json", "--id", ACCOUNT)
    assert result.exit_code == 0, result.output
    (offline,) = json.loads(result.stdout)["data"]
    assert offline["reason"] == "worker unreachable"
    assert (offline["state"], offline["observed_at"], offline["rows"][0]["left"]) == ("unknown", None, "unknown")
    assert bench.verbs() == ["probe", "probe", "probe"]


@pytest.mark.integration
def test_claude_guest_auth_status_groups_pools_and_failure_keeps_pool_and_reading(bench: Bench) -> None:
    mate = "claude-mate"
    accounts = bench.worker_home / ".legion/agents"
    auth = {"loggedIn": True, "authMethod": "claude.ai", "email": "member@example.test", "orgId": "example-organization", "subscriptionType": "max"}
    (accounts / ACCOUNT / "auth-status.json").write_text(json.dumps(auth), encoding="utf-8")
    shutil.copytree(accounts / ACCOUNT, accounts / mate)
    (accounts / mate / "auth-status.json").write_text(json.dumps({**auth, "email": "MEMBER@example.test", "subscriptionType": "pro"}), encoding="utf-8")
    for root in (bench.home, bench.worker_home):
        path = _home.settings_path(root)
        settings = json.loads(path.read_text(encoding="utf-8"))
        second = {**settings["agents"][0], "id": mate}
        if root == bench.worker_home:
            second["configDir"] = f"~/.legion/agents/{mate}"
        settings["agents"].append(second)
        path.write_text(json.dumps(settings), encoding="utf-8")

    result = bench.cli("limits", "--json", "--id", ACCOUNT, "--id", mate)
    assert result.exit_code == 0, result.output
    reports = json.loads(result.stdout)["data"]
    assert [report["pool"] for report in reports] == [[ACCOUNT, mate]] * 2
    assert [report["plan"] for report in reports] == ["max", "pro"]
    assert "member@example.test" not in result.output
    assert "example-organization" not in result.output
    assert not (bench.worker_home / ".legion/temp/limits/pool-key").exists()
    connection = Connection(bench.home)
    try:
        connection.ready()
        connection.send("tools/call", {"name": "limits", "arguments": {"accounts": [mate]}}, request=3)
        payload = connection.receive(3)["result"]
        [report] = payload["structuredContent"]["result"]
        assert (report["pool"], report["plan"]) == ([ACCOUNT, mate], "pro")
    finally:
        connection.close()
    (accounts / mate / "auth-status.json").unlink()
    result = bench.cli("limits", "--json", "--id", mate)
    assert result.exit_code == 0, result.output
    [report] = json.loads(result.stdout)["data"]
    assert (report["pool"], report["plan"], report["state"], report["rows"][0]["left"]) == ([ACCOUNT, mate], "pro", "current", "60%")
    assert "private auth diagnostic" not in result.output


@pytest.mark.integration
def test_worker_renews_expired_claude_login_before_reading_limits(bench: Bench) -> None:
    account = bench.worker_home / ".legion/agents" / ACCOUNT
    (account / ".credentials.json").write_text('{"claudeAiOauth":{"accessToken":"stale-fixture","expiresAt":1}}', encoding="utf-8")
    (account / "renew-login").touch()
    result = bench.cli("limits", "--json", "--id", ACCOUNT)
    assert result.exit_code == 0, result.output
    (reading,) = json.loads(result.stdout)["data"]
    assert (reading["state"], reading["rows"][0]["left"]) == ("current", "60%")
    assert "private diagnostic" not in result.output
    assert bench.verbs() == ["probe"]


def test_cli_limits_refuses_an_old_worker_record_without_ssh(bench: Bench) -> None:
    path = _home.settings_path(bench.home)
    settings = json.loads(path.read_text(encoding="utf-8"))
    del settings["workers"][0]["os"]
    path.write_text(json.dumps(settings), encoding="utf-8")
    result = bench.cli("limits", "--json", "--id", ACCOUNT)
    assert result.exit_code == 1
    assert result.stderr == ""
    assert json.loads(result.stdout) == {
        "ok": False,
        "data": None,
        "warnings": [],
        "error": {"code": "failed", "message": f"worker {WORKER} was set up before deploy; run legion remote deploy {WORKER} once."},
    }
    assert bench.workers.calls() == []


@pytest.mark.integration
@pytest.mark.parametrize(
    ("signal", "reason"),
    [("expired", "account login expired"), ("unauthorized", "check unauthorized"), ("offline", "check offline"), ("null-windows", "no limit readout")],
)
def test_worker_reports_current_claude_failure_or_empty_windows(bench: Bench, signal: str, reason: str) -> None:
    account = bench.worker_home / ".legion/agents" / ACCOUNT
    if signal == "expired":
        auth = {"claudeAiOauth": {"accessToken": "worker-fixture", "expiresAt": 1}}
        (account / ".credentials.json").write_text(json.dumps(auth), encoding="utf-8")
    else:
        (account / signal).touch()
    result = bench.cli("limits", "--json", "--id", ACCOUNT)
    assert result.exit_code == 0, result.output
    (reading,) = json.loads(result.stdout)["data"]
    assert (reading["state"], reading["reason"]) == ("unknown", reason)
    assert [(row["window"], row["left"]) for row in reading["rows"]] == [("-", "unknown")]
    assert "worker-fixture" not in result.output
    assert "private diagnostic" not in result.output
    assert bench.verbs() == ["probe"]

    config = bench.home / ".legion/agents/local"
    config.mkdir(parents=True)
    binary = bench.worker_home.parent / "bin" / ("claude.exe" if sys.platform == "win32" else "claude")
    settings = _home.settings_path(bench.home)
    payload = json.loads(settings.read_text(encoding="utf-8"))
    payload["agents"].append({"id": "local", "tool": "claude", "configDir": str(config), "command": str(binary)})
    settings.write_text(json.dumps(payload), encoding="utf-8")
    calls = bench.workers.calls()
    result = bench.cli("limits", "--json", "--id", "local")
    assert result.exit_code == 0, result.output
    (local,) = json.loads(result.stdout)["data"]
    assert local["reason"] == "not signed in"
    assert local["rows"][0]["left"] == "unknown"
    assert bench.workers.calls() == calls


@pytest.mark.integration
@pytest.mark.parametrize("blocked", [False, True], ids=["available", "blocked"])
def test_limits_of_a_replaced_worker_is_unknown(bench: Bench, blocked: bool) -> None:
    account = bench.worker_home / ".legion/agents" / ACCOUNT
    if blocked:
        (account / "blocked").touch()
    hold = account / "hold-probe"
    hold.touch()
    with ThreadPoolExecutor(max_workers=1) as executor:
        limits = executor.submit(bench.cli, "limits", "--json", "--id", ACCOUNT)
        try:
            bench.wait_for(account / "probing")
            settings = _home.settings_path(bench.home)
            payload = json.loads(settings.read_text(encoding="utf-8"))
            payload["workers"][0]["identity"] = "f" * 32
            settings.write_text(json.dumps(payload), encoding="utf-8")
        finally:
            hold.unlink()
        result = limits.result(timeout=15)
    assert result.exit_code == 0, result.output
    (reading,) = json.loads(result.stdout)["data"]
    assert reading["state"] == "unknown"
    assert reading["rows"][0]["left"] == "unknown"
    assert not list((bench.home / ".legion/temp/limits").glob("*.json"))


@pytest.mark.integration
def test_remote_dispatch_wait_collect_and_close(bench: Bench, monkeypatch: pytest.MonkeyPatch) -> None:
    plan_requests: list[dict[str, str]] = []
    real_run = subprocess.run

    def record_plan_request(command: list[str], **kwargs: Any) -> subprocess.CompletedProcess[Any]:
        if str(command[-1]).endswith("plan.py"):
            plan_requests.append(json.loads(kwargs["input"]))
        return real_run(command, **kwargs)

    monkeypatch.setattr(subprocess, "run", record_plan_request)
    worktree = bench.home / "wt"
    output = worktree / ".legion/temp"
    attachment = bench.home / "attachment.txt"
    attachment.write_text("attachment contents", encoding="utf-8")
    bench.workers.mark("drop-reply-discard")
    request = Request(
        id=ID,
        intent=INTENT,
        account=ACCOUNT,
        mode="build",
        brief=output / "brief.md",
        report=output / "report.md",
        repo=bench.home / "repo",
        worktree=worktree,
        attachments=[attachment],
    )
    receipt = start(bench.home, request)
    (plan_request,) = plan_requests
    assert Path(plan_request["run"]).parent == bench.run.parent
    assert Path(plan_request["run"]) == Path(plan_request["brief"]).parent
    assert receipt.guest_check_pending
    waited = bench.cli("wait", ID, "--timeout", "45")
    assert waited.exit_code == 0, waited.output
    assert waited.stdout.startswith(f"done: {ID}"), waited.output
    report = (output / "report.md").read_text(encoding="utf-8")
    assert "Write the report to `../out/report.md`" in report
    assert report.startswith(build_member_pack("claude"))
    assert report.endswith("brief contents + attachment contents")
    assert (worktree / "result.txt").read_text(encoding="utf-8") == "attachment contents"
    git = shutil.which("git")
    assert git is not None
    author = subprocess.check_output([git, "-C", str(worktree), "log", "-1", "--format=%an <%ae>"], text=True).strip()
    assert author == "Target Author <target@example.invalid>"
    bench.wait_for(Path(receipt.log), f"legion mcp dispatch -p action collect -p id {ID} to finish cleanup.")
    unreachable = bench.collect_cli()
    assert unreachable.exit_code == 0, unreachable.output
    data = json.loads(unreachable.stdout)["data"]
    assert data["state"] == "unreachable"
    assert "cannot be reached" in data["message"]
    (bench.workers.state / "drop-reply-discard").unlink()
    collected = bench.collect_cli()
    assert collected.exit_code == 0, collected.output
    assert json.loads(collected.stdout)["data"] == {"state": "settled", "message": f"skip: dispatch {ID} (already collected)"}

    connection = Connection(bench.home)
    try:
        connection.ready()
        connection.send("tools/call", {"name": "dispatch", "arguments": {"action": "close", "id": ID}, "_meta": {"threadId": SESSION}}, request=3)
        payload = connection.receive(3)["result"]
        assert not payload.get("isError"), payload
        result, limits = payload["content"][0]["text"].splitlines()
        assert result == f"closed: dispatch {ID}"
        assert limits.startswith(f"{ACCOUNT}: ")
        assert "60% left" in limits
    finally:
        connection.close()

    calls = bench.verbs()
    assert start(bench.home, request).skip
    assert bench.verbs() == calls
    assert bench.row()["session_id"] == SESSION
    resumed = request.model_copy(update={"id": "resumed", "resume": ID, "report": output / "resumed.md"})
    assert not start(bench.home, resumed).skip
    waited = bench.cli("wait", "resumed", "--timeout", "45")
    assert waited.exit_code == 0, waited.output
    row = _journal.get(bench.home, "resumed")
    assert row is not None
    assert SESSION in json.loads(row["launch"])["args"]

    moved = bench.worker_home.parent / "moved-home"
    shutil.copytree(bench.worker_home, moved)
    (bench.worker_home.parent / "legion.py").write_text(
        f"import os\nos.environ['HOME'] = os.environ['USERPROFILE'] = {str(moved)!r}\n" + WORKER_CLI,
        encoding="utf-8",
    )
    moved_resume = request.model_copy(update={"id": "moved-resume", "resume": ID, "report": output / "moved.md"})
    with pytest.raises(
        DispatchError,
        match=rf"^cannot resume {ID}; the worker checkout path changed\. Start a fresh dispatch with a new id\.$",
    ):
        start(bench.home, moved_resume)
    assert _journal.get(bench.home, "moved-resume") is None


@pytest.mark.integration
def test_wait_returns_the_remote_claude_response_when_no_report_was_written(bench: Bench) -> None:
    (bench.worker_home / ".legion/agents" / ACCOUNT / "stdout-only").touch()
    worktree = bench.home / "wt"
    output = worktree / ".legion/temp"
    attachment = bench.home / "attachment.txt"
    attachment.write_text("attachment contents", encoding="utf-8")
    request = Request(
        id=ID,
        intent=INTENT,
        account=ACCOUNT,
        mode="build",
        brief=output / "brief.md",
        report=output / "report.md",
        repo=bench.home / "repo",
        worktree=worktree,
        attachments=[attachment],
    )
    receipt = start(bench.home, request)
    assert receipt.runner_pid is not None
    try:
        outcome = wait(bench.home, ID, 45)
    finally:
        with suppress(psutil.NoSuchProcess):
            psutil.Process(receipt.runner_pid).wait(timeout=5)
    assert outcome.code == 0, outcome.lines
    assert f"report: {receipt.report} (missing)" in outcome.lines
    fallback = next(line for line in outcome.lines if line.startswith("fallback: "))
    path, status = fallback.removeprefix("fallback: ").rsplit(" ", 1)
    assert (path, status) == (receipt.fallback, "(present)")
    assert Path(path).read_bytes() == b"member output" + os.linesep.encode() + b"final response" + os.linesep.encode()


@pytest.mark.integration
@pytest.mark.parametrize("suffix", [".log.member-stdout", ".log.member-stderr"])
def test_admission_refuses_an_existing_remote_stream_tail(bench: Bench, suffix: str) -> None:
    worktree = bench.home / "wt"
    output = worktree / ".legion/temp"
    tail = output / f"report.md{suffix}"
    tail.write_bytes(b"existing evidence")
    request = Request(id=ID, account=ACCOUNT, mode="build", brief=output / "brief.md", report=output / "report.md", repo=bench.home / "repo", worktree=worktree, intent=INTENT)
    with pytest.raises(DispatchError, match="output exists") as refused:
        start(bench.home, request)
    assert str(tail) in str(refused.value)
    assert tail.read_bytes() == b"existing evidence"
    assert _journal.get(bench.home, ID) is None
    assert bench.verbs() == ["hello", "account"]


@pytest.mark.integration
@pytest.mark.parametrize("model", [None, "claude-sonnet"])
def test_limit_probe_blocks_before_staging(bench: Bench, model: str | None) -> None:
    if model is None:
        (bench.worker_home / ".legion/agents" / ACCOUNT / "blocked").touch()
    bench.reserve(model=model)
    assert run_dispatch(bench.home, ID) == 1
    assert bench.verbs() == ["probe"]
    assert "limit reached on claude-a" in bench.row()["reason"]
    assert bench.row()["state"] == "failed"
    assert _journal.unsettled(bench.home) == []


@pytest.mark.integration
def test_copilot_admission_refuses_an_unproven_worker(bench: Bench) -> None:
    settings = _home.settings_path(bench.home)
    settings.write_text(settings.read_text(encoding="utf-8").replace('"tool": "claude"', '"tool": "copilot"'), encoding="utf-8")
    worktree = bench.home / "wt"
    output = worktree / ".legion/temp"
    request = Request(id=ID, account=ACCOUNT, mode="build", brief=output / "brief.md", report=output / "report.md", repo=bench.home / "repo", worktree=worktree, intent=INTENT)
    with pytest.raises(DispatchError, match="Copilot CLI does not support SSH workers"):
        start(bench.home, request)
    assert _journal.get(bench.home, ID) is None
    assert bench.verbs() == []


@pytest.fixture
def copilot_worker(bench: Bench, monkeypatch: pytest.MonkeyPatch) -> Path:
    proven_copilot_plugin(bench.worker_home, monkeypatch)
    for home in (bench.home, bench.worker_home):
        settings = _home.settings_path(home)
        settings.write_text(settings.read_text(encoding="utf-8").replace('"tool": "claude"', '"tool": "copilot"'), encoding="utf-8")
    write_copilot_shim(bench.worker_home.parent)
    return bench.worker_home / ".legion/agents" / ACCOUNT


@pytest.mark.integration
@pytest.mark.usefixtures("copilot_worker")
@pytest.mark.parametrize(
    ("version", "reason"),
    [
        ("1.0.124", "Copilot CLI 1.0.124 is older than 1.0.125; update it and dispatch again"),
        (None, f"cannot read the Copilot CLI version on worker {WORKER}; check the installation and dispatch again"),
    ],
)
def test_copilot_admission_refuses_old_or_missing_worker_version(bench: Bench, version: str | None, reason: str) -> None:
    if version is not None:
        (bench.worker_home.parent / "copilot-version").write_text(version, encoding="ascii")
    worktree = bench.home / "wt"
    output = worktree / ".legion/temp"
    request = Request(id=ID, account=ACCOUNT, mode="build", brief=output / "brief.md", report=output / "report.md", repo=bench.home / "repo", worktree=worktree, intent=INTENT)
    with pytest.raises(DispatchError) as refused:
        start(bench.home, request)
    assert str(refused.value) == reason
    assert _journal.get(bench.home, ID) is None
    assert bench.verbs() == ["hello", "versions"]
    assert not bench.run.exists()


@pytest.mark.integration
@pytest.mark.parametrize(
    ("login", "probe_error", "reason"),
    [
        (None, False, "is signed out of Copilot"),
        ("sample-user", True, "could not verify Copilot sign-in"),
    ],
)
def test_copilot_login_refusals_precede_quota_and_staging(bench: Bench, copilot_worker: Path, login: str | None, probe_error: bool, reason: str) -> None:
    if login:
        (copilot_worker / "fixture-login").write_text(login, encoding="ascii")
    if probe_error:
        (copilot_worker / "probe-error").touch()
    selected = _runner.account_and_worker(bench.home, ACCOUNT)
    assert selected is not None
    assert _pool.enroll_identity(bench.home, *selected, ("github.com", "sample-user"))
    bench.reserve(tool="copilot")
    assert run_dispatch(bench.home, ID) == 1
    assert reason in bench.row()["reason"]
    assert f"legion account signin {ACCOUNT}" in bench.row()["reason"]
    assert bench.verbs() == ["probe"]
    assert (copilot_worker / "rpc-methods").read_text(encoding="ascii").splitlines() == ["auth.getStatus"]
    assert not bench.run.exists()


@pytest.mark.integration
def test_copilot_reopen_refuses_a_missing_worker_session(bench: Bench, copilot_worker: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    (bench.run / "repo").mkdir(parents=True)
    (bench.run / "brief.md").write_text("reopen the session", encoding="utf-8")
    (bench.run / "staged").write_text("b" * 40, encoding="ascii")
    launch = {"args": [f"--resume={SESSION}"], "stdin": False, "mode": "review", "author": ["Member", "member@example.invalid"], "session": SESSION}
    (bench.run / "launch.json").write_text(json.dumps(launch), encoding="utf-8")
    monkeypatch.setenv("PATH", str(bench.worker_home.parent / "bin"))
    monkeypatch.setattr(sys, "argv", ["_remote.py", str(bench.worker_home), TOKEN, ACCOUNT])
    runpy.run_path(str(Path(_remote.__file__)), run_name="__main__")
    stderr = bench.run / "result/stderr.tail"
    assert f"Copilot session {SESSION} is missing from account {ACCOUNT}; start a fresh dispatch" in stderr.read_text(encoding="utf-8")
    assert not (copilot_worker / "member-started").exists()


@pytest.mark.integration
def test_failed_stage_keeps_cleanup_without_starting(bench: Bench) -> None:
    bench.workers.mark("drop-reply-stage")
    bench.reserve()
    assert run_dispatch(bench.home, ID) == 1
    assert bench.verbs() == ["probe", "stage"]
    assert bench.row()["state"] == "failed"
    assert bench.row()["reason"] == f"Could not send inputs to worker {WORKER}: cannot connect."
    assert json.loads(bench.row()["launch"])["remote"] == "cleanup"
    assert bench.collect().message == f"skip: dispatch {ID} (failed)"
    assert bench.verbs() == ["probe", "stage", "discard"]
    assert _journal.unsettled(bench.home) == []
    assert not bench.run.exists()


@pytest.mark.integration
def test_lost_start_request_is_not_retried(bench: Bench) -> None:
    bench.workers.mark("drop-request-start")
    bench.reserve()
    clock = iter([0.0, 900.0])
    assert run_dispatch(bench.home, ID, monotonic=lambda: next(clock)) == 0
    assert bench.verbs() == ["probe", "stage", "start"]
    assert bench.remote.state() == "staged"
    waited = wait(bench.home, ID, 0).lines[0]
    retry = f"legion mcp dispatch -p action collect -p id {ID}"
    assert waited.startswith(f"lost: {ID}: no heartbeat from worker build-box since ")
    assert f"{retry} later, or {retry} -p abandon true" in waited
    assert json.loads(bench.row()["launch"])["remote"] == "pending"
    result = bench.collect_cli()
    assert result.exit_code == 1, result.output
    error = json.loads(result.stdout)["error"]
    assert error["code"] == "failed"
    assert f"{retry} -p abandon true" in error["message"]
    abandoned = bench.collect_cli("-p", "abandon", "true")
    assert abandoned.exit_code == 0, abandoned.output
    assert json.loads(abandoned.stdout)["data"] == {"state": "abandoned", "message": f"abandoned: dispatch {ID}; remote cleanup done"}
    assert not bench.run.exists()


@pytest.mark.integration
def test_lost_start_reply_still_imports_checked_commit_and_attachment(bench: Bench) -> None:
    bench.workers.mark("drop-reply-start")
    worktree = bench.home / "wt"
    temp = worktree / ".legion/temp"
    attachment = bench.home / "attachment.txt"
    attachment.write_text("attachment contents", encoding="utf-8")
    request = Request(
        id=ID,
        intent=INTENT,
        repo=bench.home / "repo",
        worktree=worktree,
        brief=temp / "brief.md",
        report=temp / "report.md",
        task="Build with an attachment",
        account=ACCOUNT,
        mode="build",
        attachments=[attachment],
    )
    receipt = start(bench.home, request)
    assert receipt.guest_check_pending
    assert receipt.runner_pid is not None
    try:
        assert json.loads(bench.row()["launch"])["stdin"] is True
        outcome = wait(bench.home, ID, 60)
        assert outcome.code == 0, outcome.lines
    finally:
        # The detached runner may still hold fixture directories after recording its outcome.
        with suppress(psutil.NoSuchProcess):
            psutil.Process(receipt.runner_pid).wait(timeout=5)
    assert bench.verbs()[:5] == ["hello", "account", "probe", "stage", "start"]
    assert bench.verbs().count("start") == 1
    assert bench.verbs()[-2:] == ["result", "discard"]
    assert bench.row()["state"] == "done"
    assert _journal.unsettled(bench.home) == []
    assert (bench.home / "wt/result.txt").read_text(encoding="utf-8") == "attachment contents"
    assert (temp / "report.md").read_text(encoding="utf-8").endswith("brief contents + attachment contents")
    assert _target_git.capture(bench.home / "wt").commit != json.loads(bench.row()["launch"])["commit"]


@pytest.mark.integration
def test_silent_run_can_be_collected_later(bench: Bench) -> None:
    bench.workers.mark("drop-request-state")
    bench.reserve("hold")
    now = time.monotonic()
    clock = iter([now, now, now + 900])
    assert run_dispatch(bench.home, ID, monotonic=lambda: next(clock)) == 0
    assert bench.row()["state"] == "lost"
    assert json.loads(bench.row()["launch"])["remote"] == "pending"
    assert not (bench.home / "wt/result.txt").exists()
    (bench.workers.state / "drop-request-state").unlink()
    bench.wait_for(bench.run / "progress.log", "member output")
    heartbeat = bench.run / "heartbeat"
    reply = bench.remote.state()
    assert reply.startswith("running ")
    running = bench.collect_cli()
    assert running.exit_code == 0, running.output
    data = json.loads(running.stdout)["data"]
    assert data["state"] == "active"
    assert "still running" in data["message"]
    # A jump in the worker's wall clock leaves the counter used by the host unchanged.
    wall_time = time.time()
    for stamp in (wall_time + 3600, wall_time - 3600):
        os.utime(heartbeat, (stamp, stamp))
        assert bench.remote.state() == reply
    (bench.run / "release").touch()
    bench.wait_for(bench.run / "result/result.json")
    assert bench.collect().message == f"collected: dispatch {ID}"
    assert bench.row()["state"] == "done"
    assert bench.row()["session_id"] is None
    assert "collected later" in bench.row()["reason"]
    assert _journal.unsettled(bench.home) == []


def test_state_deadline_applies_before_checking_config(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    workers = Workers(tmp_path)
    workers.add(WORKER)
    workers.on_path(monkeypatch)
    remote = _remote_run.RemoteRun(WORKER, IDENTITY, TOKEN, SYSTEM)
    with pytest.raises(_exchange.CollectError, match="SSH deadline"):
        remote.state(deadline=time.monotonic() - 1)
    assert workers.calls() == []


@pytest.mark.integration
@pytest.mark.parametrize(
    ("payload", "error"),
    [
        ("b'skipped 2 bytes\\n' + b'\\xef\\xbf\\xbd' * (64 * 1024)", None),
        ("b'member output only\\n'", "invalid progress reply"),
        ("b'skipped -1 bytes\\nmember output'", "invalid progress reply"),
        ("b'skipped 0 bytes\\n' + b'x' * (256 * 1024)", "progress reply exceeds the transfer limit"),
    ],
)
def test_progress_reply_is_bounded_and_framed(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, payload: str, error: str | None) -> None:
    workers = Workers(tmp_path)
    workers.add(WORKER, legion=f"import sys\nsys.stdout.buffer.write({payload})\n")
    workers.on_path(monkeypatch)
    remote = _remote_run.RemoteRun(WORKER, IDENTITY, TOKEN, SYSTEM)
    if error is None:
        assert remote.progress() == "skipped 2 bytes\n" + "\ufffd" * (64 * 1024)
    else:
        with pytest.raises(_exchange.CollectError, match=error):
            remote.progress()


@pytest.mark.integration
@pytest.mark.parametrize("sealed", [True, False], ids=["sealed", "unknown"])
def test_stop_collects_only_when_the_worker_confirms_the_seal(bench: Bench, sealed: bool) -> None:
    bench.reserve("hold")
    if not sealed:
        bench.workers.mark("drop-request-start")
    with ThreadPoolExecutor(max_workers=1) as executor:
        runner = executor.submit(run_dispatch, bench.home, ID)
        try:
            if sealed:
                bench.wait_for(bench.run / "progress.log", "member output")
                expected = "skipped 0 bytes\nmember output" + os.linesep
                assert progress(bench.home, ID) == expected
                output = bench.cli("mcp", "dispatch", "-p", "action", "progress", "-p", "id", ID)
                assert output.exit_code == 0, output.output
                assert json.loads(output.stdout) == {"ok": True, "data": expected, "warnings": [], "error": None}
                connection = Connection(bench.home)
                try:
                    connection.ready()
                    connection.send("tools/call", {"name": "dispatch", "arguments": {"action": "progress", "id": ID}}, request=3)
                    payload = connection.receive(3)["result"]
                    assert payload["content"][0]["text"] == expected
                finally:
                    connection.close()
            else:
                bench.wait_for(bench.workers.state / "calls.jsonl", '"start"')
                assert bench.remote.state() == "staged"
        finally:
            _stop_event.raise_stop(bench.home)
        assert runner.result(timeout=50) == 0
    row = bench.row()
    assert row["state"] == "stopped"
    assert bench.verbs().count("stop") == 1
    assert ("result" in bench.verbs()) == sealed
    assert json.loads(row["launch"]).get("remote") == (None if sealed else "pending")
    if not sealed:
        assert row["reason"].endswith(f"The member may still run on worker build-box; legion mcp dispatch -p action collect -p id {ID} settles it.")


@pytest.mark.integration
@pytest.mark.parametrize("timing", ["before-collection", "late-collection", "during-import"])
def test_stop_wins_over_a_successful_build_seal(bench: Bench, monkeypatch: pytest.MonkeyPatch, timing: str) -> None:
    if timing == "during-import":
        run = subprocess.run

        def stop_after_git_check(command: list[str], **kwargs: Any) -> subprocess.CompletedProcess[Any]:
            result = run(command, **kwargs)
            if "fsck" in command:
                _stop_event.raise_stop(bench.home)
            return result

        monkeypatch.setattr(subprocess, "run", stop_after_git_check)
    else:
        bench.workers.mark("drop-request-state")
    if timing == "late-collection":
        bench.workers.mark("drop-request-stop")
    bench.reserve("hold")
    with ThreadPoolExecutor(max_workers=1) as executor:
        runner = executor.submit(run_dispatch, bench.home, ID)
        try:
            bench.wait_for(bench.run / "progress.log", "member output")
            if timing == "before-collection":
                assert run_dispatch(bench.home, ID) == 0
                assert bench.verbs().count("start") == 1
            (bench.run / "release").touch()
            if timing != "during-import":
                bench.wait_for(bench.run / "result/result.json")
        finally:
            if timing != "during-import":
                _stop_event.raise_stop(bench.home)
        assert runner.result(timeout=50) == 0

    if timing == "late-collection":
        (bench.workers.state / "drop-request-state").unlink()
        assert bench.collect().message == f"collected: dispatch {ID}"
    outcome = wait(bench.home, ID, 0)
    assert outcome.code == 3
    assert bench.row()["exit_code"] == 0
    assert ("may still run" if timing == "late-collection" else "stopped for an update") in outcome.lines[0]
    worktree = bench.home / "wt"
    assert (worktree / ".legion/temp/report.md").is_file()
    assert not (worktree / "result.txt").exists()
    assert _journal.unsettled(bench.home) == []
