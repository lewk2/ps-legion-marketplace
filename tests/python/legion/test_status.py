import json
import shutil
import sqlite3
import subprocess
import time
from contextlib import closing
from datetime import UTC, datetime
from pathlib import Path

import pytest
from cli_runner import run
from dispatch_fakes import JOURNAL_INTENT, reserve
from launch_fakes import register_launch
from strategy_fixtures import GOAL, seed
from legion.core._stop_event import registered
from legion.core._run import RunResult
from legion.core._home import dispatch_journal, repo_key
from legion.services.dispatch import _journal

from legion.services.repository import _guard, _repository
from legion.services.lifecycle import _targets
from legion.services.status import _status
from legion.core import _validate
from legion.core._settings_models import ChannelDescriptor, PersonalisationSettings, ToolDescriptor
from legion.services.status import status
from legion.services import status as status_service

pytest_plugins = ["status_parity"]

REPO = Path(__file__).resolve().parents[3]
REQUIRED = ("configuration/project.json", "configuration/workflow.md", "scripts/index.md")


@pytest.mark.integration
def test_status_shows_no_saved_quota_even_when_a_reading_file_exists(parity_home: tuple[Path, Path], capsys: pytest.CaptureFixture[str]) -> None:
    _, home = parity_home
    path = home / ".legion/temp/limits/codex-a.json"
    write(path, json.dumps({"observed_at": time.time(), "rows": [{"window": "5h", "used": "50%"}]}))
    before = path.read_bytes()
    args = ["--home", str(home), "status"]
    assert run(args) == 0
    output = capsys.readouterr().out
    assert "limits" not in output
    assert "left" not in output
    assert run([*args, "--json"]) == 0
    [account] = [row for row in json.loads(capsys.readouterr().out)["data"]["accounts"] if row["id"] == "codex-a"]
    assert "limits" not in account
    assert path.read_bytes() == before


@pytest.mark.integration
def test_status_omits_dispatches_text_when_the_journal_is_missing(parity_home: tuple[Path, Path], capsys: pytest.CaptureFixture[str]) -> None:
    _, home = parity_home
    args = ["--home", str(home), "status"]
    assert run([*args, "--json"]) == 0
    report = json.loads(capsys.readouterr().out)["data"]
    assert report["dispatches"] == report["recent_dispatches"] == []
    assert run(args) == 0
    assert "dispatches" not in capsys.readouterr().out.splitlines()
    assert not dispatch_journal(home).exists()


@pytest.mark.integration
@pytest.mark.parametrize("request_json", ["{}", "[]", "{broken"])
def test_status_reports_a_malformed_dispatch_without_losing_the_report(parity_home: tuple[Path, Path], capsys: pytest.CaptureFixture[str], request_json: str) -> None:
    repo, home = parity_home
    assert reserve(home, repo=repo)
    path = dispatch_journal(home)
    with closing(sqlite3.connect(path)) as db, db:
        db.execute("UPDATE dispatches SET request = ?", (request_json,))
    assert run(["--home", str(home), "status", "--json"]) == 0
    report = json.loads(capsys.readouterr().out)["data"]
    assert report["dispatches"] == []
    assert report["warnings"] == [f"{path} is not a readable journal; move it aside"]


@pytest.mark.integration
def test_status_reports_busy_when_sqlite_needs_write_access_to_recover(parity_home: tuple[Path, Path], monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]) -> None:
    repo, home = parity_home
    assert reserve(home, repo=repo)

    def recovery_required(*_args: object, **_options: object) -> sqlite3.Connection:
        error = sqlite3.OperationalError("attempt to write a readonly database")
        error.sqlite_errorcode = sqlite3.SQLITE_READONLY_ROLLBACK
        raise error

    monkeypatch.setattr(sqlite3, "connect", recovery_required)
    assert run(["--home", str(home), "status", "--json"]) == 0
    report = json.loads(capsys.readouterr().out)["data"]
    assert report["dispatches"] == []
    assert report["warnings"] == ["dispatch journal is busy; try again"]


def test_status_shows_remote_accounts_with_their_worker(parity_home: tuple[Path, Path], capsys: pytest.CaptureFixture[str]) -> None:
    _, home = parity_home
    path = home / ".legion/configuration/personalisation.json"
    saved = json.loads(path.read_text(encoding="utf-8"))
    saved["workers"] = [{"id": "build-box", "identity": "5b1e" * 8}]
    saved["agents"].append({"id": "claude-remote", "tool": "claude", "worker": "build-box"})
    path.write_text(json.dumps(saved), encoding="utf-8")
    args = ["--home", str(home), "status"]
    assert run([*args, "--json"]) == 0
    answer = json.loads(capsys.readouterr().out)
    rows = {row["id"]: row for row in answer.pop("data")["accounts"]}
    assert answer == {"ok": True, "warnings": [], "error": None}
    assert sorted(rows) == ["claude-a", "claude-remote", "codex-a", "copilot-box"]
    remote = rows["claude-remote"]
    assert (remote["tool"], remote["worker"], remote.get("config_dir"), remote.get("legion_version")) == ("claude", "build-box", None, None)
    assert run(args) == 0
    assert "  claude-remote  claude  SSH worker build-box" in capsys.readouterr().out.splitlines()


@pytest.mark.parametrize(("tool", "ready"), [("claude", False), ("claude", True), ("copilot", None)])
@pytest.mark.parametrize("selector", ["container", "container:analysis"])
def test_status_reports_container_login_without_inspecting_host_plugins_or_channel_tokens(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, tool: str, ready: bool | None, selector: str) -> None:
    home = tmp_path / "home"
    folder = home / ".legion/agents" / f"{tool}-box"
    folder.mkdir(parents=True)
    if ready:
        (folder / ".credentials.json").touch()
    channels = _validate.load_descriptors(ChannelDescriptor, "channel.json")
    telegram = next(channel for channel in channels if channel.id == "telegram")
    state = telegram.states["claude"]
    assert state.token_file is not None
    write(folder / state.folder / state.token_file, "fixture")
    write(
        home / ".legion/configuration/personalisation.json",
        json.dumps({"schemaVersion": 1, "agents": [{"id": f"{tool}-box", "tool": tool, "worker": selector, "configDir": str(folder)}], "channels": []}),
    )
    monkeypatch.setenv("PATH", str(tmp_path))
    report = status(tmp_path, home)
    [account] = report.accounts
    assert account.placement == "container"
    assert account.login_file_present is ready
    assert account.legion_version is None
    assert report.warnings == []
    account_line = {True: "login file present", False: "sign-in needed", None: "login checked at run"}[ready]
    assert f"  {tool}-box  {tool}  container  {account_line}" in _status.status_lines(report)


@pytest.mark.integration
def test_status_reads_active_and_unclosed_dispatches_for_this_repository(parity_home: tuple[Path, Path], capsys: pytest.CaptureFixture[str]) -> None:
    repo, home = parity_home
    args = ["--home", str(home), "status"]
    now = time.time()
    assert reserve(home, "active", repo=repo, requested_at=now - 10)
    assert _journal.claim(home, "active", 234, now)
    assert reserve(home, "recent", repo=repo, requested_at=now - 5)
    assert _journal.claim(home, "recent", 235, now)
    assert _journal.finish(home, "recent", 235, "done", exit_code=0)
    assert reserve(home, "old", repo=repo)
    assert _journal.claim(home, "old", 236, now)
    assert _journal.finish(home, "old", 236, "done", exit_code=0)
    assert reserve(home, "closed", repo=repo)
    assert _journal.claim(home, "closed", 237, now)
    assert _journal.finish(home, "closed", 237, "done", exit_code=0)
    assert reserve(home, "elsewhere", repo=repo.with_name("other"))
    with closing(sqlite3.connect(dispatch_journal(home))) as db, db:
        db.execute("UPDATE dispatches SET ended_at = ?, request = json_remove(request, '$.intent') WHERE id = 'old'", (now - 86_401,))
        db.execute("UPDATE dispatches SET closed_at = ? WHERE id = 'closed'", (now,))
    expected = []
    for id, state in (("active", "running"), ("recent", "done"), ("old", "done")):
        stored = _journal.get(home, id)
        assert stored is not None
        started = datetime.fromtimestamp(stored["started_at"], UTC).isoformat().replace("+00:00", "Z")
        expected.append(
            {
                "id": id,
                "task": "Task 4 · Journal",
                "intent": None if id == "old" else JOURNAL_INTENT,
                "account": "claude-a",
                "mode": "build",
                "state": state,
                "started": started,
                "report": str(home / "wt/.legion/temp/report.md"),
            }
        )
    before = snapshot(home)
    assert run([*args, "--json"]) == 0
    report = json.loads(capsys.readouterr().out)["data"]
    [recent] = report["recent_dispatches"]
    assert recent["id"] == "closed"
    assert recent["intent"] == JOURNAL_INTENT
    rows = report["dispatches"]
    assert rows == expected
    assert run(args) == 0
    lines = capsys.readouterr().out.splitlines()
    assert "dispatches" in lines
    assert JOURNAL_INTENT not in "\n".join(lines)
    assert not any(line.startswith("  closed  ") for line in lines)
    for row in rows:
        assert any(all(value in line for key, value in row.items() if key != "intent") for line in lines)
    assert snapshot(home) == before


def test_recent_dispatches_use_the_end_time_and_require_closure(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    home, repo = tmp_path / "home", tmp_path / "repo"
    monkeypatch.setenv("PATH", str(tmp_path))
    now = datetime(2024, 1, 3, tzinfo=UTC).timestamp()
    monkeypatch.setattr(time, "time", lambda: now)
    for id in ("boundary", "expired", "unclosed", "active"):
        assert reserve(home, id, repo=repo, requested_at=now - 90_001)
    with closing(sqlite3.connect(dispatch_journal(home))) as db, db:
        db.executemany(
            "UPDATE dispatches SET state = 'done', started_at = ?, ended_at = ?, closed_at = ? WHERE id = ?",
            [(now - 90_000, now - 86_400, now, "boundary"), (now - 90_000, now - 86_401, now, "expired"), (now - 60, now, None, "unclosed")],
        )
        db.execute("UPDATE dispatches SET request = json_remove(request, '$.intent') WHERE id = 'boundary'")
    before = snapshot(home)
    report = status(repo, home).model_dump()
    assert [row["id"] for row in report["dispatches"]] == ["active", "unclosed"]
    assert all("ended" not in row for row in report["dispatches"])
    assert report["recent_dispatches"] == [
        {
            "id": "boundary",
            "task": "Task 4 · Journal",
            "intent": None,
            "account": "claude-a",
            "mode": "build",
            "state": "done",
            "started": "2024-01-01T23:00:00Z",
            "report": str(home / "wt/.legion/temp/report.md"),
            "ended": "2024-01-02T00:00:00Z",
        }
    ]
    assert snapshot(home) == before


def test_status_keeps_open_dispatches_when_recent_history_is_unreadable(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    home, repo = tmp_path / "home", tmp_path / "repo"
    monkeypatch.setenv("PATH", str(tmp_path))
    assert reserve(home, "open", repo=repo)
    assert reserve(home, "closed", repo=repo)
    path = dispatch_journal(home)
    now = time.time()
    with closing(sqlite3.connect(path)) as db, db:
        db.execute("UPDATE dispatches SET state = 'done', ended_at = ?, closed_at = ?, request = '{}' WHERE id = 'closed'", (now, now))
    report = status(repo, home)
    assert [row.id for row in report.dispatches] == ["open"]
    assert report.recent_dispatches == []
    assert report.warnings == [f"{path} is not a readable journal; move it aside"]


def test_recent_dispatches_keep_the_newest_twenty_for_this_repo(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    home, repo = tmp_path / "home", tmp_path / "repo"
    monkeypatch.setenv("PATH", str(tmp_path))
    now = int(time.time())
    for index in range(22):
        assert reserve(home, f"run-{index}", repo=repo if index < 21 else tmp_path / "other", requested_at=now - 60)
    with closing(sqlite3.connect(dispatch_journal(home))) as db, db:
        db.executemany(
            "UPDATE dispatches SET state = 'failed', ended_at = ?, closed_at = ? WHERE id = ?",
            [(now - 22 + index, now, f"run-{index}") for index in range(22)],
        )
    report = status(repo, home).model_dump()
    assert report["dispatches"] == []
    assert [row["id"] for row in report["recent_dispatches"]] == [f"run-{index}" for index in range(20, 0, -1)]


@pytest.mark.integration
def test_status_lists_channel_to_guardian_in_text_and_json(parity_home: tuple[Path, Path], capsys: pytest.CaptureFixture[str]) -> None:
    _, home = parity_home
    assert run(["--home", str(home), "status"]) == 0
    assert "channels main (telegram) -> keeper  supports: claude, codex" in capsys.readouterr().out.splitlines()
    assert run(["--home", str(home), "status", "--json"]) == 0
    assert json.loads(capsys.readouterr().out)["data"]["channels"] == [{"id": "main", "kind": "telegram", "guardian": "keeper", "tools": ["claude", "codex"]}]


@pytest.mark.integration
@pytest.mark.parametrize("channel", ["other-chat", ""])
def test_awake_guardian_shows_its_admitted_channel_in_text_and_json(parity_home: tuple[Path, Path], capsys: pytest.CaptureFixture[str], channel: str) -> None:
    repo, home = parity_home
    write(home / ".legion/guardians/keeper/profile.md", "# Keeper\n")
    launch_id = register_launch(home, tool="codex", account="codex-a", repo=repo, guardian="keeper")
    path = home / ".legion/run" / f"{launch_id}.launch"
    receipt = json.loads(path.read_text(encoding="utf-8"))
    path.write_text(json.dumps(receipt | {"channel": channel}), encoding="utf-8")
    location = str(repo.resolve())
    with registered(home, account=("codex", "codex-a"), launch_id=launch_id, guardian="keeper", repo=repo_key(repo)):
        assert run(["--home", str(home), "status", "--json"]) == 0
        assert json.loads(capsys.readouterr().out)["data"]["guardians"] == [{"id": "keeper", "awake_in": location, "channel": channel}]
        assert run(["--home", str(home), "status"]) == 0
        choice = f"channel {channel}" if channel else "console only"
        assert f"  keeper  awake in {location}  {choice}" in capsys.readouterr().out.splitlines()


@pytest.mark.integration
def test_old_rows_show_the_line_on_stdout_and_outdated_in_valid_json(parity_home: tuple[Path, Path], capsys: pytest.CaptureFixture[str]) -> None:
    _, home = parity_home
    args = ["--home", str(home), "status"]
    assert run([*args, "--json"]) == 0
    keys = json.loads(capsys.readouterr().out)["data"].keys()
    path = home / ".legion/configuration/personalisation.json"
    data = json.loads(path.read_text(encoding="utf-8"))
    data["channels"] = [{"id": "main", "kind": "telegram", "target": "1", "accounts": ["claude-a"]}]
    path.write_text(json.dumps(data), encoding="utf-8")
    before = path.read_bytes()
    assert run(args) == 0
    output = capsys.readouterr()
    line = "Replace accounts in each channel row with its guardian in personalisation.json, then run legion validate."
    assert output.out.splitlines().count(line) == 1
    assert output.err == ""
    assert "repo Shared" in output.out
    assert "guardians: none" in output.out
    assert run([*args, "--json"]) == 0
    report = json.loads(capsys.readouterr().out)["data"]
    assert report.keys() == keys
    assert report["settings"]["state"] == "outdated"
    assert path.read_bytes() == before


@pytest.mark.integration
def test_status_report_matches_status_lines(parity_home: tuple[Path, Path]) -> None:
    repo, home = parity_home
    before = snapshot(home), snapshot(repo)
    report = status(repo, home)
    assert (snapshot(home), snapshot(repo)) == before
    assert _status.status_lines(report) == [
        "accounts",
        "  claude-a  claude  local  ~/.claude  legion missing",
        "  codex-a  codex  local  ~/.codex  legion missing",
        "  copilot-box  copilot  container  login checked at run",
        *(["outlanders", *(f"  {row.tool}  {row.config_dir}  legion missing" for row in report.outlanders)] if report.outlanders else []),
        "channels main (telegram) -> keeper  supports: claude, codex",
        "guardians: none",
        "knowledge: off (not asked)",
        "repo Shared   newest tag: none   handoff: no",
        "assigned Guardian: none",
        "strategy: no current work | backlog: 0",
    ]
    assert report.repository.mode == "Shared"
    assert report.repository.newest_tag is None


@pytest.mark.integration
@pytest.mark.parametrize("case", ["none", "asleep", "here", "elsewhere", "missing"])
def test_status_lists_valid_guardians_and_current_assignment(parity_home: tuple[Path, Path], tmp_path: Path, capsys: pytest.CaptureFixture[str], case: str) -> None:
    repo, home = parity_home
    guardians = home / ".legion/guardians"
    write(guardians / "Bad-ID/profile.md", "# Invalid\n")
    (guardians / "incomplete").mkdir()
    if case != "none":
        write(guardians / "keeper/profile.md", "# Keeper\n")
        _repository.write_guardian(repo, "vanished" if case == "missing" else "keeper")
    location = repo if case == "here" else tmp_path / "other repo"
    if case in ("here", "elsewhere"):
        launch_id = register_launch(home, tool="codex", account="codex-a", repo=location, guardian="keeper")
        registration = registered(home, account=("codex", "codex-a"), launch_id=launch_id, guardian="keeper", repo=repo_key(location))
    else:
        registration = registered(home, account=("codex", "codex-a", "member"))
    write(home / ".legion/run/0.pid", f"0\ncodex\ncodex-a\nstale\nkeeper\n{repo_key(location)}")
    version = json.loads((REPO / "plugins/legion/plugin.json").read_text(encoding="utf-8-sig"))["version"]
    write(home / ".legion/version", f"{version}\n")
    assigned = "keeper" if case in ("asleep", "here", "elsewhere") else None
    awake_in = str(location.resolve()) if case in ("here", "elsewhere") else None
    with registration:
        before = snapshot(home), snapshot(repo)
        assert run(["--home", str(home), "status", "--json"]) == 0
        report = json.loads(capsys.readouterr().out)["data"]
        assert report["guardians"] == ([] if case == "none" else [{"id": "keeper", "awake_in": awake_in, "channel": "" if awake_in else None}])
        assert report["repository"]["guardian"] == assigned
        assert (snapshot(home), snapshot(repo)) == before
        assert run(["--home", str(home), "status"]) == 0
        lines = capsys.readouterr().out.splitlines()
        assert f"assigned Guardian: {assigned or 'none'}" in lines
        assert ("guardians: none" if case == "none" else f"  keeper  {f'awake in {awake_in}  console only' if awake_in else 'asleep'}") in lines
        assert (snapshot(home), snapshot(repo)) == before


@pytest.mark.integration
def test_status_handoff_reports_assigned_guardian_file(parity_home: tuple[Path, Path]) -> None:
    repo, home = parity_home
    (repo / ".legion/state/handoff/keeper.md").unlink()
    assert status(repo, home).repository.handoff is False
    write(home / ".legion/guardians/keeper/profile.md", "# Keeper\n")
    write(home / ".legion/guardians/other/profile.md", "# Other\n")
    _repository.write_guardian(repo, "keeper")
    assert status(repo, home).repository.handoff is False
    write(repo / ".legion/state/handoff/other.md", "peer")
    assert status(repo, home).repository.handoff is False
    write(repo / ".legion/state/handoff/keeper.md", "mine")
    report = status(repo, home)
    assert report.repository.handoff is True
    assert "repo Shared   newest tag: none   handoff: yes" in _status.status_lines(report)


@pytest.mark.integration
@pytest.mark.parametrize("broken", ["invalid", "unreadable"])
def test_status_report_broken_settings_names_file_without_content(tmp_path: Path, broken: str) -> None:
    file = tmp_path / ".legion/configuration/personalisation.json"
    if broken == "invalid":
        write(file, '{"private-sentinel":')
    else:
        file.mkdir(parents=True)
    report = status(tmp_path, tmp_path)
    assert report.settings.state == broken
    assert report.settings.path == str(file)
    assert "private-sentinel" not in report.model_dump_json()


def write(path: Path, text: str) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")
    return path


def settings(home: Path) -> PersonalisationSettings:
    data = {
        "schemaVersion": 1,
        "agents": [{"id": "claude-a", "tool": "claude", "configDir": "~/.claude"}, {"id": "codex-a", "tool": "codex", "configDir": "~/.codex-work"}],
        "channels": [{"id": "my-telegram", "kind": "telegram", "target": "123", "guardian": "keeper"}],
    }
    write(home / ".legion/configuration/personalisation.json", json.dumps(data))
    return PersonalisationSettings.model_validate(data)


def git(repo: Path, *words: str) -> None:
    executable = shutil.which("git")
    assert executable is not None
    result = subprocess.run([executable, "-C", str(repo), *words], stdin=subprocess.DEVNULL, capture_output=True, check=False)
    assert result.returncode == 0, result.stderr


def scaffold(repo: Path) -> Path:
    legion = repo / ".legion"
    for file in REQUIRED:
        write(legion / file, "fixture")
    return legion


# Status output, settings, PATH, ownership, tracking and read-only behavior.
def test_status_without_settings_is_native_and_exits_zero(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]) -> None:
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("PATH", str(tmp_path / "empty"))
    home = tmp_path / "home"
    assert run(["--home", str(home), "status"]) == 0
    assert capsys.readouterr().out.splitlines() == [
        f'No legion settings yet at "{home / ".legion/configuration/personalisation.json"}". Run legion account add <tool> to add an account.',
        "guardians: none",
        "knowledge: off (not asked)",
        "repo none",
        "assigned Guardian: none",
    ]


@pytest.mark.parametrize("broken", ["invalid", "extra", "unreadable"])
def test_status_tells_broken_settings_from_missing_ones(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str], broken: str) -> None:
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("PATH", str(tmp_path / "empty"))
    home = tmp_path / "home"
    file = home / ".legion/configuration/personalisation.json"
    if broken == "invalid":
        write(file, '{"private-sentinel": ')
    elif broken == "extra":
        write(file, json.dumps({"schemaVersion": 1, "agents": [], "channels": [], "private-sentinel": "private-sentinel"}))
    else:
        (file / "private-sentinel").mkdir(parents=True)
    assert run(["--home", str(home), "status"]) == 0
    output = capsys.readouterr()
    problem = "cannot be read" if broken == "unreadable" else "are not valid"
    expected = f"legion settings {problem}: {file}; run legion setup"
    assert output.out.splitlines() == [expected, "guardians: none", "knowledge: off (not asked)", "repo none", "assigned Guardian: none"]
    assert "private-sentinel" not in output.out + output.err


@pytest.mark.parametrize("guest", [True, False])
def test_status_explains_removed_guest_without_echoing_account_values(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str], guest: bool) -> None:
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("PATH", str(tmp_path / "empty"))
    home = tmp_path / "home"
    write(
        home / ".legion/configuration/personalisation.json",
        json.dumps({"schemaVersion": 1, "agents": [{"id": "private\nsentinel", "tool": "codex", "guest": guest}], "channels": []}),
    )

    assert run(["--home", str(home), "status"]) == 0
    output = capsys.readouterr()
    assert "Remove guest from local account records in personalisation.json." in output.out
    assert "re-add it with --container default" in output.out
    assert "sentinel" not in output.out + output.err
    assert "legion setup" not in output.out


@pytest.mark.parametrize("value", ["contained", None])
def test_status_warns_about_removed_project_security_level(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str], value: str | None) -> None:
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("PATH", str(tmp_path / "empty"))
    home = tmp_path / "home"
    write(tmp_path / _repository.PROJECT_FILE, json.dumps({"schemaVersion": 1, "securityLevel": value}))

    assert run(["--home", str(home), "status", "--json"]) == 0
    assert json.loads(capsys.readouterr().out)["data"]["warnings"] == ["Remove securityLevel from project.json. Choose where a member runs with its account's worker."]


def snapshot(home: Path) -> dict[Path, tuple[bytes, int]]:
    return {path: (path.read_bytes(), path.stat().st_mtime_ns) for path in home.rglob("*") if path.is_file()}


def test_configured_status_preserves_home_and_never_launches_a_cli(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]) -> None:
    home = tmp_path / "home"
    configured = settings(home)
    configured.knowledge_enabled = True
    write(home / ".legion/configuration/personalisation.json", configured.model_dump_json(by_alias=True, exclude_none=True))
    write(home / ".claude/plugins/cache/ps-legion-marketplace/legion/0.6.0/plugin.json", '{"name":"legion","version":"0.6.0"}')
    write(home / ".claude/plugins/cache/llm-wiki/wiki/1.0.0/.claude-plugin/plugin.json", '{"name":"wiki","version":"1.0.0"}')
    monkeypatch.setenv("PATH", str(tmp_path / "empty"))
    monkeypatch.chdir(tmp_path)

    def refuse(*_args: object, **_kwargs: object) -> None:
        pytest.fail("status started a process without a tracked repository")

    monkeypatch.setattr(_repository, "run_command", refuse)
    before = snapshot(home)
    assert run(["--home", str(home), "status"]) == 0
    assert capsys.readouterr().out.splitlines() == [
        "accounts",
        "  claude-a  claude  local  ~/.claude  legion 0.6.0",
        "  codex-a  codex  local  ~/.codex-work  legion missing",
        "channels my-telegram (telegram) -> keeper  supports: claude, codex",
        "guardians: none",
        "knowledge: on",
        "  knowledge hub missing: ~/.legion/knowledge",
        "  wiki plugin missing in: codex-a",
        "repo none",
        "assigned Guardian: none",
    ]
    assert snapshot(home) == before


@pytest.mark.parametrize("words", [["--yes"], ["extra"], ["--repo", "elsewhere"]])
def test_status_rejects_unknown_arguments(words: list[str]) -> None:
    assert run(["status", *words]) == 2


def test_status_defaults_to_fenced_home(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    home = Path.home()
    settings(home)
    monkeypatch.setenv("PATH", str(tmp_path / "empty"))
    assert _status.status_lines(status(tmp_path))[0] == "accounts"


@pytest.mark.integration
def test_repository_requires_complete_tracked_scaffold_and_inner_private_history(tmp_path: Path) -> None:
    write(tmp_path / ".legion/temp/scratch", "fixture")
    assert _status.repository_line(status_service.repository_status(tmp_path)) == "repo none"
    legion = scaffold(tmp_path)
    assert _status.repository_line(status_service.repository_status(tmp_path)) == "repo none"
    git(tmp_path, "init", "--quiet")
    git(tmp_path, "add", "--", *[f".legion/{file}" for file in REQUIRED])
    assert _status.repository_line(status_service.repository_status(tmp_path)) == "repo Shared   newest tag: none   handoff: no"
    git(tmp_path, "rm", "--cached", "--quiet", "--", ".legion/scripts/index.md")
    assert _status.repository_line(status_service.repository_status(tmp_path)) == "repo none"
    git(tmp_path, "add", "--", ".legion/scripts/index.md")
    for file in REQUIRED:
        path = legion / file
        path.unlink()
        assert _status.repository_line(status_service.repository_status(tmp_path)) == "repo none"
        write(path, "fixture")
    git(legion, "init", "--quiet")
    assert _status.repository_line(status_service.repository_status(tmp_path)) == "repo none"
    git(legion, "add", "--", *REQUIRED)
    assert _status.repository_line(status_service.repository_status(tmp_path)) == "repo Private   newest tag: none   handoff: no"
    before = snapshot(legion)
    assert _status.repository_line(status_service.repository_status(tmp_path)) == "repo Private   newest tag: none   handoff: no"
    assert snapshot(legion) == before


def head_file(repo: Path) -> Path:
    return _guard.guard_path(repo).parent / "legion/head.json"


def test_status_shows_the_newest_tag_and_writes_nothing(parity_home: tuple[Path, Path]) -> None:
    repo, home = parity_home
    assert not head_file(repo).parent.exists()
    before = snapshot(home), snapshot(repo), sorted(head_file(repo).parent.parent.iterdir())
    assert status(repo, home).repository.newest_tag is None
    assert (snapshot(home), snapshot(repo), sorted(head_file(repo).parent.parent.iterdir())) == before
    write(head_file(repo), '{"last":"0abcdefghi","pending":null}')
    before = snapshot(home), snapshot(repo), head_file(repo).read_bytes()
    report = status(repo, home)
    assert report.repository.newest_tag == "0abcdefghi"
    assert "repo Shared   newest tag: 0abcdefghi   handoff: no" in _status.status_lines(report)
    assert (snapshot(home), snapshot(repo), head_file(repo).read_bytes()) == before


@pytest.mark.parametrize(
    ("head", "warned"),
    [
        ('{"last":"","pending":null}', False),
        ('{"last":"0abcdefghi","pending":{"tag":"0abcdefghj","by":"","what":"edit","files":[]}}', False),
        ("{broken", True),
    ],
)
def test_status_has_no_newest_tag_when_the_head_is_empty_interrupted_or_damaged(parity_home: tuple[Path, Path], head: str, warned: bool) -> None:
    repo, home = parity_home
    write(head_file(repo), head)
    report = status(repo, home)
    assert report.repository.newest_tag is None
    assert any("tag record" in warning for warning in report.warnings) is warned


def tracked_repo(path: Path) -> None:
    scaffold(path)
    git(path, "init", "--quiet")
    git(path, "add", "--", *[f".legion/{file}" for file in REQUIRED])


def test_status_warns_and_has_no_tag_when_the_git_marker_is_not_text(tmp_path: Path) -> None:
    legion = scaffold(tmp_path)
    git(legion, "init", "--quiet")
    git(legion, "add", "--", *REQUIRED)
    (tmp_path / ".git").write_bytes(b"\xff\xfe")
    report = status(tmp_path, tmp_path / "home")
    assert report.repository.mode == "Private"
    assert report.repository.newest_tag is None
    assert any("not readable text" in warning for warning in report.warnings)


def test_status_warns_and_has_no_tag_when_the_head_is_a_link(tmp_path: Path) -> None:
    tracked_repo(tmp_path)
    target = write(tmp_path / "elsewhere.json", '{"last":"0abcdefghi","pending":null}')
    head = head_file(tmp_path)
    head.parent.mkdir(parents=True)
    try:
        head.symlink_to(target)
    except OSError:
        pytest.skip("links are unavailable")
    report = status(tmp_path, tmp_path / "home")
    assert report.repository.newest_tag is None
    assert "links are not followed" in report.warnings


def test_a_linked_checkout_shows_no_tag_while_the_main_head_has_one(tmp_path: Path) -> None:
    main, linked = tmp_path / "main", tmp_path / "linked"
    main.mkdir()
    tracked_repo(main)
    git(main, "-c", "user.name=Fixture", "-c", "user.email=fixture@example.invalid", "commit", "--quiet", "-m", "scaffold")
    git(main, "worktree", "add", "--quiet", str(linked))
    write(head_file(main), '{"last":"0abcdefghi","pending":null}')
    assert status(main, tmp_path / "home").repository.newest_tag == "0abcdefghi"
    report = status(linked, tmp_path / "home")
    assert report.repository.mode == "Shared"
    assert report.repository.newest_tag is None


def test_repository_git_probe_is_read_only(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    scaffold(tmp_path)
    executable = shutil.which("git")
    assert executable is not None

    def probe(command: str, words: list[str], timeout: float) -> RunResult:
        assert command == executable
        assert words == ["-C", str(tmp_path), "ls-files", "--error-unmatch", "--", *[f".legion/{file}" for file in REQUIRED]]
        assert timeout == 5
        return RunResult(exit_code=0, output="", error="", timed_out=False)

    monkeypatch.setattr(_repository, "run_command", probe)
    assert _status.repository_line(status_service.repository_status(tmp_path)) == "repo Shared   newest tag: none   handoff: no"


def test_repository_without_git_is_none(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    scaffold(tmp_path)
    monkeypatch.setenv("PATH", str(tmp_path / "empty"))
    assert _status.repository_line(status_service.repository_status(tmp_path)) == "repo none"


@pytest.mark.parametrize("tool_id", ["claude", "codex", "copilot"])
def test_installed_versions_use_descriptor_root_and_semantic_order(tmp_path: Path, tool_id: str) -> None:
    tool = next(tool for tool in _validate.load_descriptors(ToolDescriptor, "tool.json") if tool.id == tool_id)
    assert tool.plugin.installed_root is not None
    for index, (name, version) in enumerate([("legion", "0.6.0"), ("legion", "0.10.0-beta.2"), ("legion", "0.10.0-beta.10"), ("legion", "0.10.0"), ("other", "99.0.0"), ("legion", "bad")]):
        write(tmp_path / tool.plugin.installed_root / str(index) / "plugin.json", json.dumps({"name": name, "version": version}))
    write(tmp_path / tool.plugin.installed_root / "broken/plugin.json", "{")
    assert _targets.installed_version(tmp_path, tool) == "0.10.0"


@pytest.mark.parametrize("registration", ["directory", "disabled-value", "not-enabled", "remote", "broken", "missing-manifest", "wrong-root"])
def test_copilot_local_marketplace_takes_precedence(tmp_path: Path, registration: str) -> None:
    tool = next(tool for tool in _validate.load_descriptors(ToolDescriptor, "tool.json") if tool.id == "copilot")
    assert tool.plugin.installed_root is not None
    write(tmp_path / tool.plugin.installed_root / "cached/plugin.json", '{"name":"legion","version":"9.0.0"}')
    marketplace = tmp_path / "local marketplace"
    plugin_path = "other/legion" if registration == "wrong-root" else "plugins/legion"
    write(marketplace / ".claude-plugin/marketplace.json", json.dumps({"name": "ps-legion-marketplace", "plugins": [{"name": "legion", "source": plugin_path}]}))
    if registration != "missing-manifest":
        write(marketplace / plugin_path / "plugin.json", '{"name":"legion","version":"0.7.0"}')
    enabled = {} if registration == "not-enabled" else {"legion@ps-legion-marketplace": registration != "disabled-value"}
    data = {
        "enabledPlugins": enabled,
        "extraKnownMarketplaces": {
            "another-marketplace": {"source": {"source": "github", "repo": "example/other"}},
            "ps-legion-marketplace": {"source": {"source": "remote" if registration == "remote" else "directory", "path": str(marketplace)}},
        },
    }
    write(tmp_path / "settings.json", "{" if registration == "broken" else json.dumps(data))
    expected = None if registration in ("missing-manifest", "wrong-root") else "0.7.0" if registration in ("directory", "disabled-value") else "9.0.0"
    assert _targets.installed_version(tmp_path, tool) == expected


@pytest.mark.integration
@pytest.mark.parametrize("broken", ["settings", "tool", "channel"])
def test_broken_inputs_preserve_the_rest_of_status(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, broken: str) -> None:
    home = tmp_path / "home"
    settings(home)
    if broken == "settings":
        write(home / ".legion/configuration/personalisation.json", "{")
    else:
        root = tmp_path / "malformed plugin"
        source = REPO / "plugins/legion/skills"
        for path in source.glob("legion-*/*.json"):
            write(root / "skills" / path.parent.name / path.name, path.read_text(encoding="utf-8"))
            write(root / "skills" / path.parent.name / "SKILL.md", "# Test skill\n")
        write(root / "tools.json", (source.parent / "tools.json").read_text(encoding="utf-8"))
        file = "legion-claude/tool.json" if broken == "tool" else "legion-telegram/channel.json"
        write(root / "skills" / file, "{")
        monkeypatch.setattr(_validate, "PLUGIN_ROOT", root)
    lines = _status.status_lines(status(tmp_path, home))
    if broken == "settings":
        assert lines[0] == f"legion settings are not valid: {home / '.legion/configuration/personalisation.json'}; run legion setup"
    assert lines[-2:] == ["repo none", "assigned Guardian: none"]
    assert any(line.startswith("knowledge:") for line in lines)


def test_status_schema_omits_legacy_launcher_fields() -> None:
    assert "on_path" not in status_service.StatusReport.model_fields
    assert "commands" not in status_service.StatusReport.model_fields


@pytest.mark.integration
def test_status_prints_one_strategy_line(parity_home: tuple[Path, Path]) -> None:
    repo, home = parity_home
    state = seed(repo)
    lines = _status.status_lines(status(repo, home))
    assert lines[-1] == "strategy: Build docs / Publish guide / tasks 2, 2.1, 3 | waiting: CI | backlog: 2"
    assert sum(line.startswith("strategy:") for line in lines) == 1
    (state / "goals" / GOAL / "goal.json").write_text("{broken", encoding="utf-8")
    assert _status.status_lines(status(repo, home))[-1] == "strategy: no current work | backlog: 2"
