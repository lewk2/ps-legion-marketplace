from __future__ import annotations

from collections.abc import Callable, Iterator
import base64
import io
import json
import os
import runpy
import shlex
import shutil
import subprocess
import sys
import sysconfig
import threading
import time
from contextlib import contextmanager
from pathlib import Path
from types import SimpleNamespace
from typing import Any, cast
from unittest.mock import Mock

import dispatch_fakes
import psutil
import pytest
from cli_runner import run
from filelock import FileLock
from launcher_fakes import recording_cli, write_executable
from pydantic import JsonValue
from settings_fakes import save_settings
from teams_fakes import patch_probe, write_teams_binding

from legion.services.channels import (
    _listener,
    _channel,
    _inbox,
    _overseer,
    _receivers,
    _teams,
    _telegram,
)
from legion.services.accounts import _launch
from legion.services.dispatch import _admit, _journal
from legion.services.repository import _repository
from legion.services.status import status
from legion.services.strategy import StrategyError, backlog_list, write as write_strategy
from legion import cli as _cli
from legion.core import (
    _home,
    _launch_record,
    _plugin,
    _settings_io,
    _stop_event,
    _validate,
)
from legion.core._settings_models import Agent, PersonalisationSettings
from legion.hook._hook import mode_text
from waiting import eventually

TELEGRAM_SETUP = "restore this bot's token privately. For a new binding, run legion --pair <id> on an eligible pairing account, save the token in the named file, then run it again"
THREAD = "12345678-1234-1234-1234-123456789abc"


@pytest.fixture
def home(tmp_path: Path) -> Path:
    home = tmp_path / "home"
    save_settings(
        home,
        PersonalisationSettings.model_validate(
            {
                "schemaVersion": 1,
                "agents": [{"id": f"{tool}-a", "tool": tool, "configDir": f"~/{tool}"} for tool in ("claude", "codex", "copilot")],
                "channels": [{"id": "main", "kind": "telegram", "target": "123", "guardian": "fixture"}],
            }
        ),
    )
    return home


@pytest.fixture(scope="session")
def initialized_repo(tmp_path_factory: pytest.TempPathFactory) -> Path:
    # Run git init once per run; each test copies the result.
    repo = tmp_path_factory.mktemp("initialized-repo") / "my project"
    repo.mkdir()
    git = shutil.which("git")
    assert git
    subprocess.run([git, "-C", str(repo), "init", "--quiet"], check=True)
    return repo


@pytest.fixture
def repo(tmp_path: Path, home: Path, initialized_repo: Path) -> Path:
    repo = tmp_path / "my project"
    shutil.copytree(initialized_repo, repo)
    for name in _home.REQUIRED_FILES:
        (repo / ".legion" / name).parent.mkdir(parents=True, exist_ok=True)
        (repo / ".legion" / name).write_text('{"schemaVersion":1}' if name.endswith(".json") else "", encoding="utf-8")
    _home.create_guardian(home, "fixture", "# Fixture\n")
    _repository.write_guardian(repo, "fixture")
    return repo


@pytest.fixture
def unassigned_repo(repo: Path) -> Path:
    (repo / ".legion/guardian").unlink()
    return repo


@pytest.fixture
def unconfigured_repo(unassigned_repo: Path) -> Path:
    (unassigned_repo / ".legion/configuration/project.json").unlink()
    git = shutil.which("git")
    assert git
    subprocess.run([git, "-C", str(unassigned_repo), "config", "user.name", "Fixture"], check=True)
    subprocess.run([git, "-C", str(unassigned_repo), "config", "user.email", "fixture@example.invalid"], check=True)
    return unassigned_repo


@pytest.fixture
def launched(monkeypatch: pytest.MonkeyPatch) -> list[tuple[Path, _overseer.Launch, bool]]:
    calls: list[tuple[Path, _overseer.Launch, bool]] = []

    def start(repo: Path, launch: _overseer.Launch, *, in_place: bool) -> int:
        calls.append((repo, launch, in_place))
        return 0

    monkeypatch.setattr(_overseer, "start_launch", start)
    monkeypatch.setattr(_overseer, "interactive", lambda: False)
    return calls


AccountCall = tuple[str, list[str], Path, Path, dict[str, str], dict[str, Path]]


# The in-place launch goes through legion's account launch; record what it was given.
def fake_account(monkeypatch: pytest.MonkeyPatch, code: int, fails: bool = False) -> list[AccountCall]:
    calls: list[AccountCall] = []

    def account(account: str | Agent, arguments: list[str], home: Path, *, cwd: Path, environment: dict[str, str], guardian: str, launch_id: str, channels: dict[str, Path], **_kwargs: object) -> int:
        assert guardian
        assert len(launch_id) == 32
        calls.append((account.id if isinstance(account, Agent) else account, arguments, home, cwd, environment, channels))
        if fails:
            raise OSError("fixture failed")
        return code

    monkeypatch.setattr(_overseer, "run_account", account)
    # The module entry of a new tab imports it again from the account launch module.
    monkeypatch.setattr(_launch, "run_account", account)
    return calls


def history(home: Path) -> Path:
    return home / ".legion/state/overseer-launches.json"


def saved_launch(repo: Path, home: Path) -> _overseer.LastLaunch:
    saved = _overseer.load_last(repo, home, "fixture")
    assert saved is not None
    return saved


def use_python_account(home: Path) -> None:
    save_settings(
        home,
        PersonalisationSettings.model_validate({"schemaVersion": 1, "channels": [], "agents": [{"id": "copilot-a", "tool": "copilot", "configDir": "~/copilot", "command": sys.executable}]}),
    )


def scripted_input(monkeypatch: pytest.MonkeyPatch, answers: str, *, terminal: bool = True) -> None:
    stream = io.StringIO(answers)
    monkeypatch.setattr(stream, "isatty", lambda: terminal)
    monkeypatch.setattr(sys, "stdin", stream)


@pytest.fixture
def recording_account(home: Path, monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> Path:
    log = tmp_path / "record.json"
    program = recording_cli(tmp_path / "bin", log)
    settings = _settings_io.load(home)
    for agent in settings.agents:
        agent.command = str(program)
    save_settings(home, settings)
    real_which = shutil.which
    monkeypatch.setattr(shutil, "which", lambda name: None if name == "wt" else real_which(name))
    return log


def capture_terminal(monkeypatch: pytest.MonkeyPatch) -> list[list[str]]:
    calls: list[list[str]] = []
    real_run, real_which = subprocess.run, shutil.which

    def terminal(words: list[str], **kwargs: Any) -> Any:
        if words[0] == "wt.exe":
            calls.append(words[4:])
            return subprocess.CompletedProcess(words, 0)
        return real_run(words, **kwargs)

    monkeypatch.setattr(_overseer, "WINDOWS", True)
    monkeypatch.setattr(shutil, "which", lambda name: "wt.exe" if name == "wt" else real_which(name))
    monkeypatch.setattr(subprocess, "run", terminal)
    return calls


def renamed_channel(home: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    plugin = tmp_path / "plugin"
    skills = plugin / "skills"
    shutil.copytree(_validate.PLUGIN_ROOT / "skills", skills)
    shutil.copyfile(_validate.PLUGIN_ROOT / "tools.json", plugin / "tools.json")
    fixture = Path(__file__).resolve().parents[2] / "fixtures/channels/legion-fixture-renamed"
    shutil.copytree(fixture, skills / fixture.name)
    settings = _settings_io.load(home)
    settings.channels[0].kind = "fixture-renamed"
    monkeypatch.setattr(_validate, "PLUGIN_ROOT", plugin)
    save_settings(home, settings)


@pytest.mark.integration
def test_channel_and_no_channel_together_refuse(repo: Path, home: Path, recording_account: Path, capsys: pytest.CaptureFixture[str]) -> None:
    assert run(["--home", str(home), "--repo", str(repo), "--account", "claude-a", "--channel", "main", "--no-channel"]) == 1
    assert capsys.readouterr().err.splitlines() == ["choose --channel or --no-channel, not both"]
    assert not recording_account.exists()
    assert not history(home).exists()


@pytest.mark.integration
@pytest.mark.parametrize("change", ["owner", "kind"])
def test_tab_admission_refuses_when_the_row_changed_after_build(
    unassigned_repo: Path, home: Path, recording_account: Path, monkeypatch: pytest.MonkeyPatch, tmp_path: Path, capsys: pytest.CaptureFixture[str], change: str
) -> None:
    repo = unassigned_repo
    _home.guardian_profile(home, "fixture").unlink()
    (_home.guardian_profile(home, "fixture").parent).rmdir()
    scripted_input(monkeypatch, "Fixture\nPlain\n")
    token = home / ".legion/channels/telegram/main/.env"
    token.parent.mkdir(parents=True)
    token.touch()
    settings = _settings_io.load(home)
    if change == "kind":
        # The captured entry will run with the descriptor from this disposable plugin copy.
        renamed_channel(home, tmp_path, monkeypatch)
        save_settings(home, settings)
    calls = capture_terminal(monkeypatch)
    assert run(["--home", str(home), "--repo", str(repo), "--account", "claude-a"]) == 0
    [tab] = calls
    capsys.readouterr()
    settings.channels[0] = settings.channels[0].model_copy(update={"guardian": "other"} if change == "owner" else {"kind": "fixture-renamed"})
    save_settings(home, settings)
    if change == "kind":
        # Run the captured module entry in-process to give it the fixture descriptor.
        monkeypatch.setattr(sys, "argv", tab[2:])
        monkeypatch.delitem(sys.modules, _overseer.__name__)
        with pytest.raises(SystemExit) as result:
            runpy.run_module(_overseer.__name__, run_name="__main__")
        code, error = result.value.code, capsys.readouterr().err
    else:
        result_tab = subprocess.run(tab, cwd=repo, capture_output=True, text=True, check=False)
        code, error = result_tab.returncode, result_tab.stderr
    assert code == 1
    assert error.splitlines() == ["channel settings changed since this launch was prepared; run legion again"]
    assert not recording_account.exists()
    assert not (repo / ".legion/guardian").exists()
    assert not _home.guardian_profile(home, "fixture").exists()
    assert not list(_home.run_folder(home).glob("*.pid"))
    assert not list(_home.run_folder(home).glob("*.launch"))
    assert not history(home).exists()
    assert not (home / ".legion/channels/fixture-renamed").exists()


@pytest.mark.integration
@pytest.mark.parametrize(("kind", "filename"), [("telegram", "bot.pid"), ("telegram", "listener.pid"), ("fixture-renamed", "one.pid"), ("fixture-renamed", "two.pid")])
@pytest.mark.parametrize("contents", ["live", "stale", "garbage", "unreadable"])
def test_live_receiver_pid_of_either_tool_refuses_with_the_declared_file_name(
    repo: Path,
    home: Path,
    recording_account: Path,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    kind: str,
    filename: str,
    contents: str,
) -> None:
    if kind != "telegram":
        renamed_channel(home, tmp_path, monkeypatch)
    token = home / f".legion/channels/{kind}/main" / (".env" if kind == "telegram" else "secret.txt")
    token.parent.mkdir(parents=True)
    token.touch()
    path = token.with_name(filename)
    if contents == "unreadable":
        path.mkdir()
    else:
        path.write_text({"live": str(os.getpid()), "stale": "4294967295", "garbage": "unknown"}[contents], encoding="utf-8")
    arguments = ["--home", str(home), "--repo", str(repo), "--account", "claude-a"]
    if kind == "telegram":
        calls = capture_terminal(monkeypatch)
        assert run(arguments) == 0
        [tab] = calls
        result = subprocess.run(tab, cwd=repo, capture_output=True, text=True, check=False)
        code, error = result.returncode, result.stderr
    else:
        code, error = run(arguments), capsys.readouterr().err
    if contents in ("live", "unreadable"):
        assert code == 1
        message = f"{path} names live process {os.getpid()}. Close that receiver, or delete the file if none runs." if contents == "live" else f"cannot read {path}"
        assert error.splitlines() == [message]
        assert not recording_account.exists()
        assert not history(home).exists()
    else:
        assert code == 0
        assert recording_account.exists()


@pytest.mark.integration
@pytest.mark.parametrize("tool", ["claude", "codex"])
@pytest.mark.parametrize("kind", ["telegram", "fixture-renamed"])
def test_missing_token_file_refuses_for_claude_and_codex_naming_the_file(
    unassigned_repo: Path, home: Path, recording_account: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str], tool: str, kind: str
) -> None:
    if kind != "telegram":
        renamed_channel(home, tmp_path, monkeypatch)
    token = home / f".legion/channels/{kind}/main" / (".env" if kind == "telegram" else "secret.txt")
<<<<<<< HEAD

    # Stock Codex previously tried to start a bridge, so trap that external launch as well.
    class Child(subprocess.Popen[bytes]):
        def __init__(self, words: list[str], **kwargs: Any) -> None:
            assert "bridge" not in words
            super().__init__(words, **kwargs)
||||||| 5bcfea52
    # Stock Codex previously tried to start a bridge, so trap that external launch as well.
    real_popen = subprocess.Popen
=======
    # Check that a missing token refuses the launch before the listener starts.
    real_popen = subprocess.Popen
>>>>>>> upstream/main

<<<<<<< HEAD
    monkeypatch.setattr(subprocess, "Popen", Child)
||||||| 5bcfea52
    def child(words: list[str], **kwargs: Any) -> Any:
        assert "bridge" not in words
        return real_popen(words, **kwargs)

    monkeypatch.setattr(subprocess, "Popen", child)
=======
    def child(words: list[str], **kwargs: Any) -> Any:
        assert words[5:7] != ["channel", "listen"]
        return real_popen(words, **kwargs)

    monkeypatch.setattr(subprocess, "Popen", child)
>>>>>>> upstream/main
    assert run(["--home", str(home), "--repo", str(unassigned_repo), "--guardian", "fixture", "--account", f"{tool}-a"]) == 1
    setup = TELEGRAM_SETUP if kind == "telegram" else "configure the fixture"
    assert capsys.readouterr().err.splitlines() == [f"{token} is missing; {setup}"]
    assert not token.parent.exists()
    assert not (unassigned_repo / ".legion/guardian").exists()
    assert not history(home).exists()
    assert not recording_account.exists()


@pytest.mark.integration
def test_admitted_folder_reaches_the_claude_child(repo: Path, home: Path, recording_account: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    folder = home / ".legion/channels/telegram/main"
    folder.mkdir(parents=True)
    (folder / ".env").touch()
    monkeypatch.setenv("TELEGRAM_STATE_DIR", str(home / "decoy"))
    assert run(["--home", str(home), "--repo", str(repo), "--account", "claude-a"]) == 0
    record = json.loads(recording_account.read_text(encoding="utf-8"))
    assert record["environment"]["TELEGRAM_STATE_DIR"] == str(folder)
    assert record["receipt"].get("channel") == "main"
    assert not _launch_record.launch_path(home, record["environment"]["LEGION_LAUNCH_ID"]).exists()


@pytest.mark.integration
def test_bare_launch_resumes_on_the_guardians_new_channel(repo: Path, home: Path, recording_account: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]) -> None:
    settings = _settings_io.load(home)
    settings.agents = settings.agents[:1]
    settings.channels = []
    save_settings(home, settings)
    monkeypatch.chdir(repo)
    args = ["--home", str(home), "--guardian", "fixture"]
    assert run([*args, "--no-channel", "--argument=--verbose"]) == 0
    first = json.loads(recording_account.read_text(encoding="utf-8"))
    session = first["argv"][1]
    project = home / "claude/projects/project"
    project.mkdir(parents=True)
    (project / f"{session}.jsonl").touch()
    assert first["receipt"]["channel"] == ""
    assert run(["--home", str(home), "channel", "add", "--id", "main", "--kind", "telegram", "--target", "123", "--guardian", "fixture"]) == 0
    folder = home / ".legion/channels/telegram/main"
    folder.mkdir(parents=True, exist_ok=True)
    (folder / ".env").touch()

    assert run(args) == 0
    record = json.loads(recording_account.read_text(encoding="utf-8"))
    assert record["argv"][:5] == ["--resume", session, "--name", "fixture · my project", "--verbose"]
    assert record["receipt"]["channel"] == "main"
    assert record["environment"]["TELEGRAM_STATE_DIR"] == str(folder)
    assert "no longer available" not in capsys.readouterr().err


@pytest.mark.integration
def test_status_warns_once_per_tool_default_token_folder(repo: Path, home: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]) -> None:
    settings = _settings_io.load(home)
    settings.agents.append(settings.agents[0].model_copy(update={"id": "claude-b", "config_dir": "~/.claude"}))
    save_settings(home, settings)
    tokens = [home / name / "channels/telegram/.env" for name in ("claude", ".claude", "codex")]
    for token in [*tokens, home / ".legion/channels/telegram/main/.env", home / "copilot/channels/telegram/.env"]:
        token.parent.mkdir(parents=True)
        token.write_bytes(b"\xff fixture")
    monkeypatch.chdir(repo)
    args = ["--home", str(home)]

    assert run([*args, "status", "--json"]) == 0
    warnings = json.loads(capsys.readouterr().out)["data"]["warnings"]
    token_warnings = [line for line in warnings if "holds a bot token outside Legion" in line]
    assert len(token_warnings) == len(tokens)
    assert all(any(line.startswith(str(token)) for line in token_warnings) for token in tokens)
    assert run([*args, "status"]) == 0
    output = capsys.readouterr().out
    assert all(output.count(line) == 1 for line in token_warnings)
    assert run([*args, "validate"]) == 0
    output = capsys.readouterr().out
    assert all(output.count(line) == 1 for line in token_warnings)


@pytest.mark.integration
@pytest.mark.parametrize("mode", ["connected", "console", "resume"])
def test_receipt_names_the_admitted_channel_before_the_listener_starts(repo: Path, home: Path, recording_account: Path, monkeypatch: pytest.MonkeyPatch, mode: str) -> None:
    folder = home / ".legion/channels/telegram/main"
    folder.mkdir(parents=True)
    (folder / ".env").write_text("TELEGRAM_BOT_TOKEN=123:fixture\n", encoding="utf-8")
    real_popen = subprocess.Popen
    listener_receipts = []
    menu_calls = []

    def bot(_token: str, method: str, _fields: dict[str, str], _files: list[tuple[str, Path]]) -> JsonValue:
        menu_calls.append(method)
        return [] if method == "getMyCommands" else True

    def child(words: list[str], **kwargs: Any) -> Any:
        if words[1:3] == ["-m", "legion.cli"] and words[5:7] == ["channel", "listen"]:
            assert menu_calls == ["getMyCommands", "setMyCommands"]
            [registration] = _home.run_folder(home).glob("*.pid")
            launch_id = registration.read_text(encoding="utf-8").splitlines()[3]
            path = _launch_record.launch_path(home, launch_id)
            assert kwargs["env"]["LEGION_LAUNCH_ID"] == launch_id
            listener_receipts.append(json.loads(path.read_text(encoding="utf-8")) if path.is_file() else None)
            return real_popen([sys.executable, "-c", "pass"], **kwargs)
        return real_popen(words, **kwargs)

    monkeypatch.setattr(_telegram, "call_bot", bot)
    monkeypatch.setattr(subprocess, "Popen", child)
    if mode == "resume":
        write_saved_launch(repo, home, account="codex-a")
        monkeypatch.chdir(repo)
        assert run(["--home", str(home)]) == 0
    else:
        assert run(["--home", str(home), "--repo", str(repo), "--account", "codex-a", *(["--no-channel"] if mode == "console" else [])]) == 0
    recorded = json.loads(recording_account.read_text(encoding="utf-8"))
    receipt = recorded["receipt"]
    assert receipt.get("channel") == ("" if mode == "console" else "main")
    if mode == "console":
        assert menu_calls == []
        assert recorded["environment"]["TELEGRAM_STATE_DIR"] == str(folder.with_name(".none"))
    assert listener_receipts == ([] if mode == "console" else [receipt])
    if mode == "resume":
        assert receipt["launchId"] != "a" * 32
        arguments = recorded["argv"]
        assert arguments[arguments.index("resume") + 1] == THREAD


@pytest.mark.integration
@pytest.mark.parametrize("create", [False, True])
def test_fast_start_assigns_or_creates_then_launches_without_questions(
    unassigned_repo: Path,
    home: Path,
    recording_account: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    create: bool,
) -> None:
    repo = unassigned_repo
    monkeypatch.chdir(repo)
    words = ["--home", str(home), "--no-channel", "--tool", "copilot"]
    if create:
        shutil.rmtree(repo / ".legion")
        git = shutil.which("git")
        assert git
        subprocess.run([git, "config", "user.name", "Fixture"], check=True)
        subprocess.run([git, "config", "user.email", "fixture@example.invalid"], check=True)
    scripted_input(monkeypatch, "2\nSentinel\nKeep it short.\ny\n" if create else "1\n")

    assert run(words) == 0
    first = capsys.readouterr().out
    assert "Type the number of a Guardian to assign, or 2 to create a new one" in first
    assert first.index("1) fixture") < first.index("2) Create a new Guardian")
    assert recording_account.is_file()
    guardian = "sentinel" if create else "fixture"
    assert (repo / ".legion/guardian").read_bytes() == f"{guardian}\n".encode()
    if create:
        assert "Guardian id: sentinel" in first
        assert "Guardian id [" not in first
        assert (repo / ".legion/configuration/project.json").is_file()
        profile = home / ".legion/guardians/sentinel/profile.md"
        assert profile.read_text(encoding="utf-8") == "# Sentinel\n\n## Persona and tone\nKeep it short.\n"

    scripted_input(monkeypatch, "")
    recording_account.unlink()
    assert run(words) == 0
    repeat = capsys.readouterr().out
    assert recording_account.is_file()
    assert "Type the number of a Guardian" not in repeat


@pytest.mark.integration
def test_guardian_menu_retries_invalid_choices(unassigned_repo: Path, home: Path, recording_account: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]) -> None:
    monkeypatch.chdir(unassigned_repo)
    scripted_input(monkeypatch, "new\n3\n1\n")

    assert run(["--home", str(home), "--no-channel", "--tool", "copilot"]) == 0
    output = capsys.readouterr().out
    assert "'new' is not a valid integer" in output
    assert "3 is not in the range 1<=x<=2" in output
    assert output.count("Type the number of a Guardian to assign, or 2 to create a new one") == 3
    assert recording_account.is_file()
    assert (unassigned_repo / ".legion/guardian").read_text(encoding="utf-8") == "fixture\n"


@pytest.mark.integration
@pytest.mark.parametrize(
    ("answers", "question", "code"),
    [
        ("Sentinel\n", "Persona and tone", 1),
        ("Sentinel\nKeep it short.\n1\n", "Which account leads?", 1),
        ("Sentinel\nKeep it short.\n1\n3\nn\n", "Set it up (private)?", 0),
    ],
)
def test_declining_fast_start_leaves_an_unprepared_repo_untouched(
    repo: Path,
    home: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    answers: str,
    question: str,
    code: int,
) -> None:
    shutil.rmtree(repo / ".legion")
    shutil.rmtree(home / ".legion/guardians")
    exclude = repo / ".git/info/exclude"
    before = exclude.read_bytes()
    monkeypatch.chdir(repo)
    scripted_input(monkeypatch, answers)

    assert run(["--home", str(home)]) == code
    output = capsys.readouterr().out
    assert output.startswith("Guardian name:")
    assert "Create a new Guardian" not in output
    assert question in output
    assert not (repo / ".legion").exists()
    assert not (home / ".legion/guardians").exists()
    assert not history(home).exists()
    assert exclude.read_bytes() == before


@pytest.mark.integration
@pytest.mark.parametrize(
    ("name_input", "name", "guardian", "taken"),
    [
        ("\n   \n North!  Star 42 ", "North!  Star 42", "north-star-42", ()),
        ("Fixture", "Fixture", "fixture-2", ()),
        ("Fixture", "Fixture", "fixture-3", ("fixture-2",)),
        ("Страж", "Страж", "guardian", ()),
        ("Страж", "Страж", "guardian-2", ("guardian",)),
    ],
)
def test_fast_start_derives_an_available_guardian_id(
    unassigned_repo: Path,
    home: Path,
    recording_account: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    name_input: str,
    name: str,
    guardian: str,
    taken: tuple[str, ...],
) -> None:
    monkeypatch.chdir(unassigned_repo)
    for identifier in taken:
        (home / ".legion/guardians" / identifier).mkdir()
    scripted_input(monkeypatch, f"2\n{name_input}\n\n1\n")

    assert run(["--home", str(home), "--no-channel"]) == 0
    output = capsys.readouterr()
    assert output.err == ""
    assert output.out.count("Guardian name cannot be blank") == name_input.count("\n")
    assert f"Guardian id: {guardian}" in output.out
    assert output.out.count("Guardian id") == 1
    assert "Persona and tone (optional, you can change it later in conversation)" in output.out
    assert (unassigned_repo / ".legion/guardian").read_text(encoding="utf-8") == f"{guardian}\n"
    assert (home / ".legion/guardians" / guardian / "profile.md").read_text(encoding="utf-8") == f"# {name}\n"
    assert recording_account.is_file()


@pytest.mark.integration
def test_unattended_launcher_refuses_an_unprepared_repo(
    repo: Path,
    home: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    shutil.rmtree(repo / ".legion")
    exclude = repo / ".git/info/exclude"
    before = exclude.read_bytes()
    monkeypatch.chdir(repo)
    scripted_input(monkeypatch, "", terminal=False)

    assert run(["--home", str(home), "--guardian", "fixture"]) == 1
    assert capsys.readouterr().err.splitlines() == ["This repository is not set up. Set it up (private)? [Y/n]"]
    assert not (repo / ".legion").exists()
    assert not history(home).exists()
    assert exclude.read_bytes() == before


@pytest.mark.integration
@pytest.mark.parametrize("terminal", [False, True])
def test_launcher_first_run_keeps_the_home_stamp_but_never_assigns_on_refusal(
    unassigned_repo: Path,
    home: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    terminal: bool,
) -> None:
    repo = unassigned_repo
    stamp = home / ".legion/version"
    stamp.write_text("0.0.1\n", encoding="utf-8")
    monkeypatch.chdir(repo)
    scripted_input(monkeypatch, "", terminal=terminal)

    assert run(["--home", str(home)]) == 1
    output = capsys.readouterr()
    assert stamp.read_text(encoding="utf-8").strip() != "0.0.1"
    assert "Apply?" not in output.out
    if terminal:
        assert "Type the number of a Guardian" in output.out
    else:
        assert "Type the number of a Guardian" not in output.out
        assert output.err.splitlines()[-1] == f"no Guardian is assigned to {repo.resolve()}; run legion in a terminal or pass --guardian <id>"
    assert not (repo / ".legion/guardian").exists()
    assert sorted(path.name for path in (home / ".legion/guardians").iterdir()) == ["fixture"]
    assert not history(home).exists()


@pytest.mark.integration
def test_explicit_peer_keeps_the_bare_launch_default(unassigned_repo: Path, home: Path, recording_account: Path) -> None:
    repo = unassigned_repo
    for guardian in ("first", "second"):
        _home.create_guardian(home, guardian, f"# {guardian}\n")
    words = ["--home", str(home), "--repo", str(repo), "--no-channel"]
    for choice, expected in ((["--tool", "copilot", "--guardian", "first"], "first"), (["--guardian", "second", "--tool", "copilot"], "second"), ([], "first")):
        assert run([*words, *choice]) == 0
        assert json.loads(recording_account.read_bytes())["receipt"]["guardian"] == expected
    assert (repo / ".legion/guardian").read_bytes() == b"first\n"


@pytest.mark.integration
@pytest.mark.parametrize("present", [False, True])
def test_launch_refuses_a_tracked_assignment(repo: Path, home: Path, present: bool) -> None:
    path = repo / ".legion/guardian"
    git = shutil.which("git")
    assert git
    subprocess.run([git, "-C", str(repo), "add", "-f", ".legion/guardian"], check=True)
    if not present:
        path.unlink()
    launch = _overseer.Launch(account="copilot-a", home=str(home), arguments=[], guardian="fixture")

    with pytest.raises(_repository.RepositoryError, match=r"^\.legion/guardian is tracked; remove it from Git first$"):
        _overseer.start_launch(repo, launch, in_place=True)

    assert path.exists() is present
    assert not history(home).exists()


@pytest.mark.integration
def test_assignment_cannot_create_a_legion_directory(repo: Path) -> None:
    shutil.rmtree(repo / ".legion")
    with pytest.raises(_repository.RepositoryError, match="Set up") as error:
        _repository.write_guardian(repo, "first")
    assert len(str(error.value).splitlines()) == 1
    assert not (repo / ".legion").exists()


def start_tab(repo: Path, launch: _overseer.Launch) -> subprocess.Popen[str]:
    payload = base64.urlsafe_b64encode(launch.model_dump_json().encode()).decode()
    return subprocess.Popen(
        [sys.executable, "-m", _overseer.__name__, str(repo), payload],
        cwd=repo,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
    )


def await_guardian_launch(home: Path, launch: _overseer.Launch, process: subprocess.Popen[str]) -> None:
    receipt = _launch_record.launch_path(home, launch.launch_id)
    eventually(lambda: receipt.is_file() or process.poll() is not None, f"{launch.guardian} to register or exit")
    assert receipt.is_file(), process.stderr.read() if process.poll() is not None and process.stderr else "no launch receipt"


@pytest.fixture
def waiting_account(recording_account: Path) -> Path:
    script = recording_account.parent / "bin/record.py"
    script.write_text(
        "import os, sys, time\nfrom pathlib import Path\n"
        "if sys.argv[1:2] == ['queue']: raise SystemExit(0)\n"
        f"release = Path({str(recording_account.parent)!r}) / os.environ['LEGION_LAUNCH_ID']\n"
        "while not release.exists(): time.sleep(0.05)\n",
        encoding="utf-8",
    )
    return recording_account.parent


@contextmanager
def running_guardian(repo: Path, home: Path, launch: _overseer.Launch, release_folder: Path) -> Iterator[None]:
    with start_tab(repo, launch) as process:
        try:
            await_guardian_launch(home, launch, process)
            yield
        finally:
            (release_folder / launch.launch_id).touch()
            _, errors = process.communicate(timeout=20)
    assert process.returncode == 0, errors


@pytest.mark.integration
def test_two_live_guardians_share_repository_operations(
    repo: Path,
    home: Path,
    waiting_account: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    _home.create_guardian(home, "second", "# Second profile\n")
    (repo / ".legion/state").mkdir()
    _repository.git(repo, "config", "user.name", "Fixture", failure="Cannot configure fixture Git identity")
    _repository.git(repo, "config", "user.email", "fixture@example.invalid", failure="Cannot configure fixture Git identity")
    _repository.git(repo, "add", ".legion", failure="Cannot stage fixture scaffold")
    _repository.git(repo, "commit", "-qm", "Fixture", failure="Cannot commit fixture scaffold")
    monkeypatch.setenv("LEGION_HOME", str(home))
    first = _overseer.Launch(account="codex-a", home=str(home), guardian="fixture", arguments=[])
    peer = _overseer.Launch(account="codex-a", home=str(home), guardian="second", arguments=[], selection="explicit")
    threads = (THREAD, "22222222-2222-2222-2222-222222222222")
    root = str(_home.resolve_directory(repo))
    with running_guardian(repo, home, peer, waiting_account):
        with running_guardian(repo, home, first, waiting_account):
            assert {row.id: row.awake_in for row in status(repo, home).guardians} == {"fixture": root, "second": root}
            for launch, thread in zip((first, peer), threads, strict=True):
                environment = {"LEGION_HOME": str(home), _launch_record.LAUNCH_ID: launch.launch_id}
                instructions = mode_text(repo, environment, {"hook_event_name": "SessionStart", "session_id": thread})
                assert f"You are Guardian {launch.guardian};" in instructions
                assert "context tool" in instructions
                assert _launch_record.read_thread(home, launch.launch_id) == thread
                monkeypatch.setenv(_launch_record.LAUNCH_ID, launch.launch_id)
                monkeypatch.chdir(repo)
                assert run(["mcp", "context"]) == 0
                context = json.loads(capsys.readouterr().out)["data"]
                assert f"You are Guardian {launch.guardian};" in context
                assert ("# Second profile" in context) == (launch == peer)

            monkeypatch.setenv(_launch_record.LAUNCH_ID, first.launch_id)
            assert run(["--home", str(home), "mcp", "inbox_write", "-p", "action", "send", "-p", "guardian", "second", "-p", "text", "for the peer"]) == 0
            assert not _inbox.has_pending("fixture", home)
            assert _inbox.has_pending("second", home)
            item = write_strategy(repo, "backlog", "add", {"title": "Idea", "origin": "owner", "reason": "Later"}, intent="Record the idea", tags={}, home=home)
            entry = cast(dict[str, object], item["item"])
            seen = backlog_list(repo).tags
            write_strategy(repo, "backlog", "set", {**entry, "reason": "First edit"}, tags=seen, home=home)
            assert dispatch_fakes.reserve(home, "prior-run", repo=repo, account="removed-account", tool="codex", launch_id=first.launch_id)
            _journal.fail_unclaimed(home, "prior-run", "fixture failed before starting")

            monkeypatch.setenv(_launch_record.LAUNCH_ID, peer.launch_id)
            capsys.readouterr()
            assert run(["mcp", "inbox"]) == 0
            [message] = json.loads(capsys.readouterr().out)["data"]["messages"]
            assert (message["from"], message["text"]) == ("Guardian fixture", "for the peer")
            with pytest.raises(StrategyError, match="changed since you read it"):
                write_strategy(repo, "backlog", "set", {**entry, "reason": "Stale edit"}, tags=seen, home=home)
            assert _admit.close_dispatch(home, "prior-run").splitlines()[0] == "closed: dispatch prior-run"
        assert {row.id: row.awake_in for row in status(repo, home).guardians} == {"fixture": None, "second": root}
        assert _repository.require_guardian(repo, home).guardian == "second"


@pytest.fixture
def live_codex(repo: Path, home: Path, recording_account: Path) -> Iterator[tuple[_overseer.Launch, Path]]:
    folder = home / ".legion/channels/telegram/main"
    folder.mkdir(parents=True)
    (folder / ".env").write_text("TELEGRAM_BOT_TOKEN=123:fixture\n", encoding="utf-8")
    (folder / "access.json").write_text('{"dmPolicy":"allowlist","allowFrom":["123"],"groups":{}}', encoding="utf-8")
    release = recording_account.with_name("release")
    started = recording_account.with_name("started")
    queued = recording_account.with_name("queued.json")
    script = recording_account.parent / "bin/record.py"
    script.write_text(
        "import json, sys, time\nfrom pathlib import Path\n"
        "if sys.argv[1:2] == ['queue']:\n"
        f"    with Path({str(queued)!r}).open('a', encoding='utf-8') as stream:\n"
        "        stream.write(json.dumps(sys.argv[1:]) + '\\n')\n"
        "    raise SystemExit(0)\n" + script.read_text(encoding="utf-8") + f"Path({str(started)!r}).touch()\nwhile not Path({str(release)!r}).exists(): time.sleep(0.05)\n",
        encoding="utf-8",
    )
    launch = _overseer.Launch(account="codex-a", tool="codex", home=str(home), arguments=[], guardian="fixture", channels={"telegram": "main"})
    # The launcher installs POSIX signal handlers on its main thread. The tests drive the listener themselves.
    launcher = (
        "import sys\n"
        "from pathlib import Path\n"
        "from legion.services.channels import _overseer, _receivers, _telegram\n"
        "_telegram.call_bot = lambda _token, method, *_args: [] if method == 'getMyCommands' else True\n"
        "_receivers.start_listener = lambda *_args: None\n"
        "launch = _overseer.Launch.model_validate_json(sys.argv[2])\n"
        "raise SystemExit(_overseer.start_launch(Path(sys.argv[1]), launch, in_place=True))\n"
    )
    with subprocess.Popen([sys.executable, "-c", launcher, str(repo), launch.model_dump_json()], cwd=repo, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True) as running:
        try:
            eventually(lambda: started.exists() or running.poll() is not None, "fixture Codex to start or exit")
            assert running.poll() is None, "fixture Codex exited before registration"
            subprocess.run(
                [sys.executable, str(_validate.PLUGIN_ROOT / "hooks/session_start.py")],
                input=json.dumps({"cwd": str(repo), "hook_event_name": "SessionStart", "session_id": THREAD}),
                text=True,
                env={**os.environ, "LEGION_HOME": str(home), _launch_record.LAUNCH_ID: launch.launch_id},
                check=True,
                capture_output=True,
            )
            yield launch, queued
        finally:
            release.touch()
            try:
                output, errors = running.communicate(timeout=20)
            except subprocess.TimeoutExpired:
                running.kill()
                raise
            assert running.returncode == 0, output + errors


@pytest.mark.integration
def test_real_registration_reaches_status_listener_and_queues(repo: Path, home: Path, live_codex: tuple[_overseer.Launch, Path]) -> None:
    launch, queued = live_codex
    alias = repo / ".." / repo.name

    def poll_once(_token: str, _method: str, fields: dict[str, str], _files: object) -> JsonValue:
        if "offset" in fields:
            raise KeyboardInterrupt
        return [{"update_id": number, "message": {"message_id": number, "chat": {"id": 123, "type": "private"}, "from": {"id": 123}, "text": "hello"}} for number in (1, 2)]

    [guardian] = status(repo, home).guardians
    listener = _listener.run("main", alias, launch.launch_id, home=home, post=poll_once)
    [owner_pointer] = queued.read_text(encoding="utf-8").splitlines()
    assert json.loads(owner_pointer) == ["queue", "--thread", THREAD, "--message", "New owner message on channel main; read it with the channel tool."]
    assert len(list((_home.message_folder(home, "fixture", "main") / "new").glob("*.json"))) == 2
    assert not _inbox.has_pending("fixture", home)
    _inbox.send("fixture", "repo-a", "hello", home)
    [_, guardian_pointer] = queued.read_text(encoding="utf-8").splitlines()
    nudge = json.loads(guardian_pointer)

    assert (guardian.awake_in, guardian.channel, listener, nudge) == (
        str(_home.resolve_directory(repo)),
        "main",
        _receivers.STOPPED,
        ["queue", "--thread", THREAD, "--message", "New Guardian message from repo-a; read it with the inbox tool."],
    )


@pytest.mark.integration
def test_registration_rejects_wrong_repo_and_stale_receipt(repo: Path, home: Path, live_codex: tuple[_overseer.Launch, Path], tmp_path: Path) -> None:
    launch, queued = live_codex
    other = tmp_path / "other"
    other.mkdir()

    def unexpected_poll(*_args: object) -> JsonValue:
        pytest.fail("listener polled without a matching repository and receipt")

    receipt = _launch_record.launch_path(home, launch.launch_id)
    published = json.loads(receipt.read_text(encoding="utf-8"))
    receipt.write_text(json.dumps(published | {"repo": str(other)}), encoding="utf-8")
    assert _listener.run("main", other, launch.launch_id, home=home, post=unexpected_poll) == _receivers.REFUSED
    receipt.write_text(json.dumps(published | {"launchId": "a" * 32}), encoding="utf-8")
    [guardian] = status(repo, home).guardians
    assert (guardian.awake_in, guardian.channel) == (None, None)
    assert _listener.run("main", repo, launch.launch_id, home=home, post=unexpected_poll) == _receivers.REFUSED
    _inbox.send("fixture", "repo-a", "hello", home)
    assert not queued.exists()
    with pytest.raises(_overseer.OverseerError, match=r"^fixture is already awake; close that session first$"):
        _overseer.run(repo, home, account="codex-a", no_channel=True, guardian="fixture")


@pytest.mark.integration
def test_live_guardian_refuses_across_repositories_early_and_in_a_delayed_tab(unassigned_repo: Path, tmp_path: Path) -> None:
    repo = unassigned_repo
    home = tmp_path / "home"
    release = tmp_path / "release"
    started = tmp_path / "started"
    script = tmp_path / "tool.py"
    script.write_text(
        f"from pathlib import Path\nimport time\nPath({str(started)!r}).touch()\nwhile not Path({str(release)!r}).exists(): time.sleep(0.05)\n",
        encoding="utf-8",
    )
    _home.create_guardian(home, "first", "# First\n")
    use_python_account(home)
    other = tmp_path / "other"
    shutil.copytree(repo, other)
    message = f"first is awake in {_home.resolve_directory(repo)}; close that session first"
    first = _overseer.Launch(account="copilot-a", home=str(home), arguments=[str(script)], guardian="first", selection="explicit")
    delayed = _overseer.Launch(account="copilot-a", home=str(home), arguments=["-c", "print('loser ran')"], guardian="first", selection="explicit")
    delayed.saved = _overseer.LastLaunch(account=delayed.account, launch_id=delayed.launch_id)
    with start_tab(repo, first) as winner:
        try:
            eventually(lambda: started.exists() or winner.poll() is not None, "winning tool to start or exit")
            assert started.exists(), winner.stderr.read() if winner.poll() is not None and winner.stderr else "tool did not start"
            [registration] = _home.run_folder(home).glob("*.pid")
            assert registration.read_text(encoding="utf-8").splitlines() == [registration.stem, "copilot", "copilot-a", first.launch_id, "first", _home.repo_key(repo)]
            assert _stop_event.guardian_registration(home, first.launch_id) is not None
            with pytest.raises(_overseer.OverseerError) as refusal:
                _overseer.run(other, home, account="copilot-a", no_channel=True, guardian="first")
            assert str(refusal.value) == message
            with start_tab(other, delayed) as loser:
                output, errors = loser.communicate(timeout=20)
            assert (loser.returncode, output, errors.splitlines()) == (1, "", [message])
            assert list(_home.run_folder(home).glob("*.pid")) == [registration]
            assert not history(home).exists()
            assert not (other / ".legion/guardian").exists()
        finally:
            release.touch()
            winner.communicate(timeout=20)
    assert winner.returncode == 0
    assert not registration.exists()


@pytest.mark.integration
@pytest.mark.parametrize("selection", ["explicit", "first"])
def test_concurrent_first_assignments_keep_the_first_default(unassigned_repo: Path, home: Path, waiting_account: Path, launched: list, selection: str) -> None:
    repo = unassigned_repo
    _home.create_guardian(home, "first", "# First\n")
    assert _overseer.run(repo, home, account="copilot-a", guardian="first") == 0
    [(_, first_launch, _)] = launched
    if selection == "explicit":
        _home.create_guardian(home, "second", "# Second\n")
        assert _overseer.run(repo, home, account="copilot-a", guardian="second") == 0
        _, second_launch, _ = launched[1]
    else:
        second_launch = _overseer.Launch(account="copilot-a", home=str(home), arguments=[], guardian="second", selection="first", profile="# Second\n")
    assert _repository.read_guardian(repo, home) is None
    with running_guardian(repo, home, first_launch, waiting_account):
        assert _repository.read_guardian(repo, home) == "first"
        if selection == "explicit":
            with running_guardian(repo, home, second_launch, waiting_account):
                assert _repository.read_guardian(repo, home) == "first"
        else:
            # Let a wrongly admitted fake exit so this check can report its unexpected success.
            (waiting_account / second_launch.launch_id).touch()
            with start_tab(repo, second_launch) as delayed:
                output, errors = delayed.communicate(timeout=20)
            assert (delayed.returncode, output, errors.splitlines()) == (1, "", ["the assigned Guardian changed during launch; run legion again"])
            assert _repository.read_guardian(repo, home) == "first"
            assert not _home.guardian_profile(home, "second").parent.exists()


@pytest.mark.integration
def test_prepared_bare_launch_refuses_a_changed_default(repo: Path, home: Path, launched: list) -> None:
    use_python_account(home)
    _home.create_guardian(home, "second", "# Second\n")
    assert _overseer.run(repo, home, arguments=("-c", "raise SystemExit('stale tool started')")) == 0
    _repository.write_guardian(repo, "second")
    [(_, launch, _)] = launched
    with start_tab(repo, launch) as delayed:
        output, errors = delayed.communicate(timeout=20)
    assert (delayed.returncode, output, errors.splitlines()) == (1, "", ["the assigned Guardian changed during launch; run legion again"])


@pytest.mark.integration
def test_simultaneous_creations_of_one_guardian_leave_one_folder(unassigned_repo: Path, tmp_path: Path) -> None:
    other_repo = tmp_path / "other"
    shutil.copytree(unassigned_repo, other_repo)
    home = tmp_path / "launch-home"
    use_python_account(home)
    release = tmp_path / "release"
    arguments = ["-c", "import time; from pathlib import Path\n" + f"while not Path({str(release)!r}).exists(): time.sleep(0.05)"]
    first_launch = _overseer.Launch(account="copilot-a", home=str(home), arguments=arguments, guardian="shared", selection="first", profile="# First\n")
    second_launch = _overseer.Launch(account="copilot-a", home=str(home), arguments=arguments, guardian="shared", selection="first", profile="# Second\n")
    with start_tab(unassigned_repo, first_launch) as first, start_tab(other_repo, second_launch) as second:
        try:
            eventually(lambda: first.poll() is not None or second.poll() is not None, "losing tool to exit")
            loser, winner = (first, second) if first.poll() is not None else (second, first)
            winning_repo, losing_repo = (unassigned_repo, other_repo) if winner is first else (other_repo, unassigned_repo)
            output, errors = loser.communicate(timeout=1)
            assert (loser.returncode, output) == (1, "")
            assert errors.splitlines() in (
                [f"shared is awake in {_home.resolve_directory(winning_repo)}; close that session first"],
                ["shared is already awake; close that session first"],
            )
        finally:
            release.touch()
            first.communicate(timeout=20)
            second.communicate(timeout=20)
    assert winner.returncode == 0
    assert _repository.read_guardian(winning_repo, home) == "shared"
    assert not (losing_repo / ".legion/guardian").exists()
    guardians = _home.guardians_folder(home)
    folder = guardians / "shared"
    profile = folder / "profile.md"
    assert list(guardians.iterdir()) == [folder]
    assert list(folder.iterdir()) == [profile]
    assert profile.read_text(encoding="utf-8") == ("# First\n" if winner is first else "# Second\n")


def test_prepared_launch_refuses_a_dismissed_repository(tmp_path: Path, initialized_repo: Path) -> None:
    repo = tmp_path / "repo"
    shutil.copytree(initialized_repo, repo)
    home = tmp_path / "home"
    launch = _overseer.Launch(account="codex-a", home=str(home), arguments=[], guardian="fixture", setup_project=True, had_scaffold=True)
    with pytest.raises(_overseer.OverseerError, match="dismissed during launch"):
        _overseer.start_launch(repo, launch, in_place=True)
    assert not (repo / ".legion").exists()


@pytest.mark.integration
def test_dead_guardian_registration_does_not_block_admission(unassigned_repo: Path, home: Path) -> None:
    repo = unassigned_repo
    use_python_account(home)
    with subprocess.Popen([sys.executable, "-c", "pass"]) as ended:
        assert ended.wait(timeout=20) == 0
    folder = _home.run_folder(home)
    folder.mkdir(parents=True)
    (folder / f"{ended.pid}.pid").write_text(f"{ended.pid}\ncopilot\ncopilot-a\n{'a' * 32}\nfixture\n{_home.repo_key(repo)}", encoding="utf-8")
    launch = _overseer.Launch(account="copilot-a", home=str(home), arguments=["-c", "pass"], guardian="fixture", selection="explicit")
    assert _overseer.start_launch(repo, launch, in_place=True) == 0
    assert _repository.read_guardian(repo, home) == "fixture"


@pytest.mark.integration
@pytest.mark.parametrize("words", [[], ["--no-channel"], ["pick"], ["pick", "--no-channel"]])
def test_public_routes_use_python(home: Path, repo: Path, launched: list, monkeypatch: pytest.MonkeyPatch, words: list[str]) -> None:
    monkeypatch.chdir(repo)
    monkeypatch.setattr(_overseer, "interactive", lambda: True)
    monkeypatch.setattr(_cli.click, "prompt", lambda *_args, **_kwargs: 2)
    assert run(["--home", str(home), *words]) == 0
    assert len(launched) == 1
    assert launched[0][1].account == "codex-a"
    assert launched[0][2]


@pytest.mark.parametrize("words", [["--unknown"], ["--dry-run"], ["pick", "extra"], ["pick", "--unknown"], ["pick", "--dry-run"]])
def test_public_usage_errors_never_launch(home: Path, launched: list, words: list[str]) -> None:
    assert run(["--home", str(home), *words]) == 2
    assert not launched


@pytest.mark.integration
def test_public_explicit_options_and_literal_arguments(home: Path, repo: Path, launched: list) -> None:
    literals = ["--model", "two words", "", "semi;literal", "quote'value", "< > | & ^ %"]
    words = ["--account", "copilot-a", "--tool", "copilot", "--repo", str(repo), "--no-channel", *[f"--argument={value}" for value in literals]]
    assert run(["--home", str(home), *words]) == 0
    assert launched[0][1].arguments == ["--name=fixture · my project", *literals, "-i", "continue as the overseer"]
    assert not launched[0][2]


@pytest.mark.integration
def test_fresh_home_stops_before_setup(repo: Path, tmp_path: Path, launched: list) -> None:
    home = tmp_path / "fresh"
    with pytest.raises(_overseer.OverseerError, match="No accounts yet"):
        _overseer.run(repo, home)
    assert not home.exists()
    assert not launched


@pytest.mark.integration
def test_not_git_writes_nothing(home: Path, tmp_path: Path, launched: list, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("GIT_CEILING_DIRECTORIES", str(tmp_path.parent))
    with pytest.raises(_overseer.OverseerError, match="not a git repository"):
        _overseer.run(tmp_path, home)
    assert not history(home).exists()
    assert not launched


@pytest.mark.integration
@pytest.mark.parametrize("answer", ["", "y", " YES ", "Yes", "n", "no", "yep", "maybe", "ok"])
@pytest.mark.parametrize("terminal", [False, True])
def test_repository_setup_consent(
    home: Path, unconfigured_repo: Path, recording_account: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str], answer: str, terminal: bool
) -> None:
    monkeypatch.setattr(sys, "stdin", io.StringIO(f"{answer}\n"))
    monkeypatch.setattr(sys.stdin, "isatty", lambda: True)
    tabs = capture_terminal(monkeypatch) if terminal else []

    assert run(["--home", str(home), "--repo", str(unconfigured_repo), "--guardian", "fixture", "--account", "copilot-a", "--no-channel"]) == 0
    output = capsys.readouterr().out
    accepted = answer.strip().lower() in ("", "y", "yes")
    if terminal and accepted:
        [tab] = tabs
        assert not (unconfigured_repo / ".legion/configuration/project.json").exists()
        result = subprocess.run(tab, cwd=unconfigured_repo, capture_output=True, text=True, check=False)
        assert result.returncode == 0, result.stderr
        output = result.stdout
    else:
        assert not tabs
    assert (unconfigured_repo / ".legion/configuration/project.json").exists() == accepted
    assert (unconfigured_repo / ".legion/guardian").exists() == accepted
    assert recording_account.exists() == accepted
    assert ("prepared:" if accepted else "Nothing changed.") in output


@pytest.mark.integration
def test_existing_project_does_not_request_private_setup_for_missing_workflow(home: Path, repo: Path, launched: list) -> None:
    workflow = repo / ".legion/configuration/workflow.md"
    workflow.unlink()
    assert _overseer.run(repo, home, account="copilot-a", no_channel=True) == 0
    assert not launched[0][1].setup_project


@pytest.mark.integration
def test_unconfigured_repo_never_prompts_without_console(home: Path, repo: Path, launched: list) -> None:
    project = repo / ".legion/configuration/project.json"
    project.unlink()
    with pytest.raises(_overseer.OverseerError, match="Set it up"):
        _overseer.run(repo, home)
    assert not project.exists()
    assert not launched


@pytest.mark.integration
@pytest.mark.parametrize("terminal", [False, True])
def test_channel_refusal_leaves_repository_unconfigured(
    unconfigured_repo: Path, home: Path, recording_account: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str], terminal: bool
) -> None:
    monkeypatch.setattr(sys, "stdin", io.StringIO("yes\n"))
    monkeypatch.setattr(sys.stdin, "isatty", lambda: True)
    tabs = capture_terminal(monkeypatch) if terminal else []

    code = run(["--home", str(home), "--repo", str(unconfigured_repo), "--guardian", "fixture", "--account", "claude-a", "--channel", "main"])
    error = capsys.readouterr().err
    if terminal:
        assert code == 0
        [tab] = tabs
        result = subprocess.run(tab, cwd=unconfigured_repo, capture_output=True, text=True, check=False)
        code, error = result.returncode, result.stderr

    assert code == 1
    assert ".env is missing" in error
    assert not (unconfigured_repo / ".legion/configuration/project.json").exists()
    assert not (unconfigured_repo / ".legion/state").exists()
    assert not (unconfigured_repo / ".legion/guardian").exists()
    assert not recording_account.exists()


@pytest.mark.integration
def test_setup_failure_propagates(home: Path, unconfigured_repo: Path, recording_account: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]) -> None:
    (unconfigured_repo / ".legion/tracked.txt").touch()
    git = shutil.which("git")
    assert git
    subprocess.run([git, "-C", str(unconfigured_repo), "add", ".legion/tracked.txt"], check=True)
    monkeypatch.setattr(sys, "stdin", io.StringIO("yes\n"))
    monkeypatch.setattr(sys.stdin, "isatty", lambda: True)

    assert run(["--home", str(home), "--repo", str(unconfigured_repo), "--guardian", "fixture", "--account", "copilot-a", "--no-channel"]) == 1
    assert "The code repo already shares .legion (Shared)" in capsys.readouterr().err
    assert not (unconfigured_repo / ".legion/guardian").exists()
    assert not recording_account.exists()


@pytest.mark.integration
@pytest.mark.parametrize("kind", ["personalisation", "project"])
def test_validation_refuses_before_history_or_launch(home: Path, repo: Path, launched: list, kind: str) -> None:
    path = _home.settings_path(home) if kind == "personalisation" else repo / ".legion/configuration/project.json"
    path.write_text('{"schemaVersion":99}', encoding="utf-8")
    with pytest.raises((_overseer.OverseerError, _settings_io.SettingsError), match="schemaVersion"):
        _overseer.run(repo, home)
    assert not history(home).exists()
    assert not launched


@pytest.mark.integration
@pytest.mark.parametrize(("tool", "channel", "expected"), [(None, (), None), ("copilot", (), "copilot-a"), (None, ("main",), None), ("claude", ("main",), "claude-a"), ("copilot", ("main",), None)])
def test_account_eligibility(home: Path, repo: Path, launched: list, tool: str | None, channel: tuple[str, ...], expected: str | None) -> None:
    if expected:
        assert _overseer.run(repo, home, tool=tool, channels=channel) == 0
        assert launched[0][1].account == expected
    else:
        with pytest.raises(_overseer.OverseerError, match=r"Choose an account|no account fits|does not support tool"):
            _overseer.run(repo, home, tool=tool, channels=channel)
        assert not history(home).exists()


@pytest.mark.integration
def test_interactive_choices_show_bindings_last_and_retry(home: Path, repo: Path, launched: list, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]) -> None:
    _overseer.save_last(repo, home, _overseer.LastLaunch(account="codex-a", guardian="fixture"))
    answers = iter([0, 99, 1])
    monkeypatch.setattr(_overseer, "interactive", lambda: True)
    monkeypatch.setattr(_cli.click, "prompt", lambda *_args, **_kwargs: next(answers))
    assert _overseer.run(repo, home, pick=True) == 0
    output = capsys.readouterr().out
    assert "1) claude-a (claude)" in output
    assert "2) codex-a (codex) (last)" in output
    assert launched[0][1].account == "claude-a"


@pytest.mark.integration
@pytest.mark.parametrize(
    ("account", "tool", "channels", "message"),
    [("absent", None, (), "unknown account"), ("claude-a", "codex", (), "not codex"), ("copilot-a", None, ("main",), "does not support"), ("claude-a", None, ("absent",), "unknown.*channel")],
)
def test_explicit_selection_errors(home: Path, repo: Path, launched: list, account: str, tool: str | None, channels: tuple[str, ...], message: str) -> None:
    with pytest.raises((_overseer.OverseerError, _channel.ChannelError), match=message):
        _overseer.run(repo, home, account=account, tool=tool, channels=channels)
    assert not launched


def test_remote_accounts_never_lead(home: Path, repo: Path, launched: list) -> None:
    saved = json.loads(_home.settings_path(home).read_text(encoding="utf-8"))
    saved["workers"] = [{"id": "build-box", "identity": "5b1e" * 8}]
    saved["agents"] = [agent for agent in saved["agents"] if agent["tool"] == "claude"] + [{"id": "claude-remote", "tool": "claude", "worker": "build-box"}]
    save_settings(home, PersonalisationSettings.model_validate(saved))
    with pytest.raises(_channel.ChannelError) as refusal:
        _overseer.run(repo, home, account="claude-remote")
    assert str(refusal.value) == "account claude-remote runs on worker build-box; only accounts on this machine lead or run directly."
    assert not launched
    _overseer.run(repo, home, tool="claude")
    assert launched[0][1].account == "claude-a"


@pytest.mark.integration
@pytest.mark.parametrize(
    ("account", "channel", "foreign", "error"),
    [
        ("claude-a", "absent", False, "unknown channel 'absent'"),
        ("claude-a", "main", True, "channel 'main' belongs to Guardian other"),
        ("copilot-a", "main", False, "channel 'main' does not support tool 'copilot'"),
    ],
)
def test_explicit_missing_foreign_or_incompatible_channel_refuses_before_launch(
    home: Path, repo: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str], account: str, channel: str, foreign: bool, error: str
) -> None:
    if foreign:
        path = _home.settings_path(home)
        data = json.loads(path.read_text(encoding="utf-8"))
        data["channels"][0]["guardian"] = "other"
        path.write_text(json.dumps(data), encoding="utf-8")
    monkeypatch.chdir(repo)
    assert run(["--home", str(home), "--account", account, "--channel", channel]) == 1
    assert capsys.readouterr().err.splitlines()[-1] == error
    assert not history(home).exists()


def write_saved_launch(repo: Path, home: Path, *, account: str = "claude-a") -> None:
    _overseer.save_last(repo, home, _overseer.LastLaunch(account=account, guardian="fixture", launch_id="a" * 32, session=THREAD))
    if account == "claude-a":
        project = home / "claude/projects/fixture"
        project.mkdir(parents=True)
        (project / f"{THREAD}.jsonl").touch()


@pytest.mark.integration
def test_saved_launch_replays_its_channel(home: Path, repo: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    write_saved_launch(repo, home)
    folder = home / ".legion/channels/telegram/main"
    folder.mkdir(parents=True)
    (folder / ".env").touch()
    calls = fake_account(monkeypatch, 0)
    monkeypatch.chdir(repo)
    assert run(["--home", str(home)]) == 0
    assert calls[0][1] == ["--resume", THREAD, "--name", "fixture · my project", "--channels", "plugin:telegram@claude-plugins-official", "--", "continue as the overseer"]
    assert calls[0][5] == {"telegram": folder}


@pytest.mark.parametrize("scenario", ["connected", "failed-menu", "console", "pairing"])
def test_guardian_launch_checks_the_connected_telegram_menu(home: Path, repo: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str], scenario: str) -> None:
    folder = home / ".legion/channels/telegram/main"
    folder.mkdir(parents=True)
    (folder / ".env").write_text("TELEGRAM_BOT_TOKEN=123:fixture\n", encoding="utf-8")
    (folder / "access.json").write_text('{"allowFrom":["123"]}', encoding="utf-8")
    if scenario == "pairing":
        settings = _settings_io.load(home)
        save_settings(home, settings.model_copy(update={"channels": []}))
    connected = scenario in ("connected", "failed-menu")
    launch = _overseer.Launch(
        account="claude-a",
        tool="claude",
        home=str(home),
        guardian="fixture",
        arguments=[],
        channels={"telegram": "main"} if connected else {},
        pairing=("telegram", "main") if scenario == "pairing" else None,
    )
    menus: dict[str, JsonValue] = {}
    events: list[str] = []

    def bot(key: str, method: str, fields: dict[str, str], files: list[tuple[str, Path]]) -> JsonValue:
        assert connected
        assert key == "123:fixture"
        assert files == []
        events.append(method)
        if scenario == "failed-menu":
            raise _telegram.TelegramError("fixture offline")
        scope = fields["scope"]
        if method == "getMyCommands":
            return menus.get(scope, [])
        assert method == "setMyCommands"
        menus[scope] = json.loads(fields["commands"])
        return True

    def account(*_args: object, before_start: Callable[[dict[str, str]], None], launch_id: str, **_kwargs: object) -> int:
        environment = {"LEGION_HOME": str(home), "LEGION_LAUNCH_ID": launch_id}
        before_start(environment)
        if scenario == "pairing":
            instructions = mode_text(repo, environment)
            assert "context tool" in instructions
            assert "Pairing channel main. Use legion-telegram to finish pairing." in instructions.splitlines()
        events.append("started account")
        return 0

    monkeypatch.setattr(_telegram, "call_bot", bot)
    monkeypatch.setattr(_overseer, "run_account", account)
    if scenario == "pairing":
        scripted_input(monkeypatch, "")
        write_saved_launch(repo, home, account="codex-a")
        previous = saved_launch(repo, home)
        assert _overseer.run(repo, home, pair="main") == 0
        assert saved_launch(repo, home) == previous
    else:
        assert _overseer.start_launch(repo, launch, in_place=True) == 0
    output = capsys.readouterr()
    if scenario == "connected":
        assert events == ["getMyCommands", "setMyCommands", "getMyCommands", "setMyCommands", "started account"]
        assert list(menus) == ['{"type": "default"}', '{"type": "chat", "chat_id": 123}']
        assert output.out.splitlines() == ["checking: telegram menu", "set: telegram menu"]
        assert output.err == ""
        events.clear()

        assert _overseer.start_launch(repo, launch, in_place=True) == 0
        output = capsys.readouterr()
        assert events == ["getMyCommands", "getMyCommands", "started account"]
        assert output.out.splitlines() == ["checking: telegram menu", "skip: telegram menu (already done)"]
        assert output.err == ""
    elif scenario == "failed-menu":
        assert events == ["getMyCommands", "started account"]
        assert output.out.splitlines() == ["checking: telegram menu"]
        assert output.err.splitlines() == ["warning: Telegram menu for channel main: getMyCommands failed (network error)"]
    else:
        assert events == ["started account"]
        assert "telegram menu" not in output.out
        assert output.err == ""


@pytest.mark.integration
@pytest.mark.parametrize("mode", ["in-place", "tab", "resume"])
def test_selected_launch_ignores_inherited_and_default_bot_folders(home: Path, repo: Path, recording_account: Path, monkeypatch: pytest.MonkeyPatch, mode: str) -> None:
    folder = home / ".legion/channels/telegram/main"
    folder.mkdir(parents=True)
    (folder / ".env").touch()
    for default in (home / "claude/channels/telegram", home / ".claude/channels/telegram"):
        default.mkdir(parents=True)
        (default / ".env").write_text("TELEGRAM_BOT_TOKEN=123:decoy", encoding="utf-8")
    monkeypatch.setenv("TELEGRAM_STATE_DIR", str(home / ".claude/channels/telegram"))
    monkeypatch.setenv("telegram_bot_token", "123:decoy")
    monkeypatch.chdir(repo)
    if mode == "resume":
        write_saved_launch(repo, home)
        assert run(["--home", str(home)]) == 0
    else:
        tabs = capture_terminal(monkeypatch) if mode == "tab" else []
        assert run(["--home", str(home), "--account", "claude-a"]) == 0
        if mode == "tab":
            [tab] = tabs
            subprocess.run(tab, cwd=repo, check=True)
    record = json.loads(recording_account.read_text(encoding="utf-8"))
    assert record["environment"]["TELEGRAM_STATE_DIR"] == str(folder)
    assert record["environment"]["TELEGRAM_BOT_TOKEN"] is False
    assert record["receipt"]["channel"] == "main"


@pytest.mark.integration
def test_contaminated_unselected_kind_refuses_before_starting_the_selected_listener(
    home: Path, repo: Path, recording_account: Path, monkeypatch: pytest.MonkeyPatch, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    settings = _settings_io.load(home)
    renamed_channel(home, tmp_path, monkeypatch)
    save_settings(home, settings)
    folder = home / ".legion/channels/telegram/main"
    folder.mkdir(parents=True)
    (folder / ".env").touch()
    empty = home / ".legion/channels/fixture-renamed/.none"
    empty.mkdir(parents=True)
    (empty / "decoy").touch()
    bridges = []
    real_popen = subprocess.Popen

    def child(words: list[str], **kwargs: Any) -> Any:
        if words[1:3] == ["-m", "legion.cli"]:
            bridges.append(words)
            return SimpleNamespace(pid=4294967295, kill=lambda: None, wait=lambda **_kwargs: None)
        return real_popen(words, **kwargs)

    monkeypatch.setattr(subprocess, "Popen", child)
    assert run(["--home", str(home), "--repo", str(repo), "--account", "codex-a"]) == 1
    assert f"{empty} must be empty" in capsys.readouterr().err
    assert not bridges
    assert not recording_account.exists()
    assert (empty / "decoy").is_file()


@pytest.mark.integration
def test_claude_receiver_stops_without_warning_on_normal_close(home: Path, repo: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]) -> None:
    folder = home / ".legion/channels/telegram/main"
    folder.mkdir(parents=True)
    (folder / ".env").touch()
    launch = _overseer.Launch(account="claude-a", home=str(home), arguments=[], guardian="fixture", tool="claude", channels={"telegram": "main"})
    seen = threading.Event()
    exit_observed = threading.Event()
    watch_receiver = _receivers.watch_receiver
    receiver_checks = 0

    def observe_receiver(pid_file: Path, stop: Callable[[], bool], *, wait: Callable[[float], bool], clock: Callable[[], float], home: Path) -> str | None:
        def observe_wait(seconds: float) -> bool:
            # The grace period starts only after the watcher has observed the exit.
            if seconds == _receivers.RECEIVER_EXIT_GRACE:
                exit_observed.set()
            return wait(seconds)

        return watch_receiver(pid_file, stop, wait=observe_wait, clock=clock, home=home)

    monkeypatch.setattr(_receivers, "watch_receiver", observe_receiver)

    with subprocess.Popen([sys.executable, "-c", "import time; time.sleep(60)"]) as receiver:

        class ObservedProcess(psutil.Process):
            def status(self):
                nonlocal receiver_checks
                status = super().status()
                if self.pid == receiver.pid:
                    receiver_checks += 1
                    if receiver_checks == 2:
                        seen.set()
                return status

        def child(*_args: object, before_start: Any, launch_id: str, **_kwargs: object) -> int:
            (folder / "bot.pid").write_text(str(receiver.pid), encoding="utf-8")
            before_start({"LEGION_LAUNCH_ID": launch_id})
            eventually(seen.is_set, "receiver watcher to find the running receiver")
            receiver.kill()
            receiver.wait(timeout=5)
            eventually(exit_observed.is_set, "receiver watcher to observe receiver exit", timeout=5)
            return 0

        monkeypatch.setattr(psutil, "Process", ObservedProcess)
        monkeypatch.setattr(_overseer, "run_account", child)
        try:
            assert _overseer.start_launch(repo, launch, in_place=True) == 0
            assert "telegram: receiver for channel" not in capsys.readouterr().err
        finally:
            if receiver.poll() is None:
                receiver.kill()
            receiver.wait(timeout=5)


@pytest.mark.integration
@pytest.mark.parametrize(
    ("exit_code", "send_fails", "expected_starts", "reason"),
    [
        (1, False, 6, "the listener stopped 6 times in 10 minutes"),
        (1, True, 6, "the listener stopped 6 times in 10 minutes"),
        (_receivers.CONFLICT, False, 1, "another receiver is polling this bot"),
        (_receivers.UNAUTHORIZED, True, 1, "the bot token was rejected"),
        (_receivers.STOPPED, False, 1, ""),
    ],
)
def test_codex_listener_warns_once_on_the_bound_chat_unless_stopped_intentionally(
    repo: Path, home: Path, recording_account: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str], exit_code: int, send_fails: bool, expected_starts: int, reason: str
) -> None:
    folder = home / ".legion/channels/telegram/main"
    folder.mkdir(parents=True)
    (folder / ".env").write_text("TELEGRAM_BOT_TOKEN=123:fixture\n", encoding="utf-8")
    script = recording_account.parent / "bin/record.py"
    with script.open("a", encoding="utf-8") as stream:
        stream.write("import time\ntime.sleep(2)\n")
    monkeypatch.setattr(_receivers, "RESTART_DELAY", 0)
    starts = []
    sends = []
    timeouts = []

    def crashed(*_args: object) -> SimpleNamespace:
        starts.append(1)
        return SimpleNamespace(pid=os.getpid() + 1_000_000, poll=lambda: exit_code, kill=lambda: None, wait=lambda **_: exit_code)

    def post(_token, method, fields, files, **options):
        if method in ("getMyCommands", "setMyCommands"):
            return [] if method == "getMyCommands" else True
        sends.append((method, fields, files))
        timeouts.append(options.get("timeout"))
        if send_fails:
            raise _telegram.TelegramError("fixture send failed")
        return {"message_id": 7}

    monkeypatch.setattr(_receivers, "start_listener", crashed)
    monkeypatch.setattr(_telegram, "call_bot", post)
    monkeypatch.chdir(repo)
    assert run(["--home", str(home), "--account", "codex-a"]) == 0
    assert len(starts) == expected_starts
    lines = capsys.readouterr().err.splitlines()
    if not reason:
        assert not sends
        assert not lines
        return
    assert sends == [("sendMessage", {"chat_id": "123", "text": f"Telegram stopped listening for this session: {reason}. Close and reopen it to hear you again."}, [])]
    assert lines.count(f"telegram: {reason}; close and reopen this session") == 1
    assert len(timeouts) == 1
    assert timeouts[0] is not None
    assert 0 < timeouts[0] <= _receivers.WARNING_SECONDS
    assert lines.count("Telegram: fixture send failed") == (1 if send_fails else 0)


@pytest.mark.integration
@pytest.mark.parametrize("scenario", ["send-fails", "stopped"])
def test_claude_receiver_warning_while_the_fake_tool_runs(repo: Path, home: Path, recording_account: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str], scenario: str) -> None:
    folder = home / ".legion/channels/telegram/main"
    folder.mkdir(parents=True)
    (folder / ".env").write_text("TELEGRAM_BOT_TOKEN=123:fixture\n", encoding="utf-8")
    script = recording_account.parent / "bin/record.py"
    with script.open("a", encoding="utf-8") as stream:
        stream.write("import time\ntime.sleep(2)\n" if scenario == "send-fails" else "")
    monkeypatch.setattr(_receivers, "RECEIVER_START_TIMEOUT", 1 if scenario == "send-fails" else 60)
    sends = []

    def post(_token, method, fields, files, **_options):
        if method == "getMyCommands":
            return []
        if method == "setMyCommands":
            return True
        sends.append((method, fields, files))
        raise _telegram.TelegramError("fixture send failed")

    monkeypatch.setattr(_telegram, "call_bot", post)
    monkeypatch.chdir(repo)
    assert run(["--home", str(home), "--account", "claude-a"]) == 0
    output = capsys.readouterr()
    if scenario == "stopped":
        assert sends == []
        assert output.err == ""
    else:
        assert sends == [("sendMessage", {"chat_id": "123", "text": "Telegram stopped listening for this session: receiver for channel main stopped. Close and reopen it to hear you again."}, [])]
        assert output.err.splitlines() == [
            "telegram: receiver for channel main stopped; close and reopen this session",
            "Telegram: fixture send failed",
        ]


@pytest.mark.integration
@pytest.mark.parametrize("pairing", [False, True])
def test_intentional_stop_sends_no_receiver_failure_warning(
    repo: Path, home: Path, recording_account: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str], pairing: bool
) -> None:
    folder = home / ".legion/channels/telegram/main"
    folder.mkdir(parents=True)
    (folder / ".env").write_text("TELEGRAM_BOT_TOKEN=123:fixture\n", encoding="utf-8")
    if pairing:
        settings = _settings_io.load(home)
        save_settings(home, settings.model_copy(update={"channels": []}))
        scripted_input(monkeypatch, "")
    script = recording_account.parent / "bin/record.py"
    with script.open("a", encoding="utf-8") as stream:
        stream.write("import time\nfrom legion.core._stop_event import raise_stop\nraise_stop(Path(environment['LEGION_HOME']))\ntime.sleep(30)\n")
    monkeypatch.setattr(_receivers, "RECEIVER_START_TIMEOUT", 15)
    monkeypatch.setattr(_stop_event, "CHECK_SECONDS", 2)

    def post(_token: str, method: str, _fields: dict[str, str], _files: list[tuple[str, Path]]) -> JsonValue:
        assert not pairing, "pairing contacted Telegram"
        if method == "getMyCommands":
            return []
        assert method == "setMyCommands", "an intentional stop tried to send a receiver warning"
        return True

    monkeypatch.setattr(_telegram, "call_bot", post)
    monkeypatch.chdir(repo)
    args = ["--home", str(home), "--account", "claude-a"]
    if pairing:
        args.extend(["--pair", "main"])
    assert run(args) == 0
    out = capsys.readouterr()
    assert out.err.splitlines() == [_launch.UPDATE_STOP]
    assert "launched " not in out.out
    assert "failed with exit code" not in out.err


@pytest.mark.integration
def test_empty_accounts(home: Path, repo: Path, launched: list) -> None:
    save_settings(home, PersonalisationSettings.model_validate_json(_settings_io.EMPTY))
    with pytest.raises(_overseer.OverseerError, match="No accounts yet"):
        _overseer.run(repo, home)
    assert not launched


@pytest.mark.integration
def test_saved_launch_roundtrip_and_resolved_keys(home: Path, repo: Path, tmp_path: Path) -> None:
    last = _overseer.LastLaunch(account="claude-a", guardian="fixture", arguments=["--model", "two words", ""], session="session-a")
    _overseer.save_last(repo, home, last)
    other = tmp_path / "other"
    _overseer.save_last(other, home, _overseer.LastLaunch(account="copilot-a", guardian="fixture"))
    assert _overseer.load_last(repo / "src/..", home, "fixture") == last
    assert saved_launch(other, home).account == "copilot-a"
    assert _overseer.load_last(tmp_path / "unseen", home, "fixture") is None


@pytest.mark.integration
def test_unusable_history_falls_back_to_choice(home: Path, repo: Path, launched: list) -> None:
    _overseer.save_last(repo, home, _overseer.LastLaunch(account="removed", guardian="fixture", arguments=["--old"]))
    with pytest.raises(_overseer.OverseerError, match="Choose an account"):
        _overseer.run(repo, home)
    assert not launched


@pytest.mark.integration
@pytest.mark.parametrize("no_channel", [False, True])
def test_bare_restores_arguments_channels_and_resume(home: Path, repo: Path, launched: list, no_channel: bool) -> None:
    _overseer.save_last(repo, home, _overseer.LastLaunch(account="codex-a", guardian="fixture", arguments=["--model", "keep", ""], session=THREAD))
    assert _overseer.run(repo, home, no_channel=no_channel) == 0
    launch = launched[0][1]
    assert launch.arguments == ["resume", THREAD, "--model", "keep", "", "continue as the overseer"]
    assert launch.environment["LEGION_HOME"] == str(home)
    assert launch.channels == ({} if no_channel else {"telegram": "main"})
    assert launched[0][2]


@pytest.mark.integration
def test_explicit_filters_bypass_history_and_subfolder_uses_root(home: Path, repo: Path, launched: list) -> None:
    _overseer.save_last(repo, home, _overseer.LastLaunch(account="codex-a", guardian="fixture", arguments=["--old"]))
    sub = repo / "src"
    sub.mkdir()
    assert _overseer.run(sub, home, tool="claude", no_channel=True) == 0
    assert launched[0][0] == repo.resolve()
    assert "--old" not in launched[0][1].arguments
    assert launched[0][1].saved is not None
    assert launched[0][1].saved.account == "claude-a"


@pytest.mark.integration
@pytest.mark.parametrize(
    ("tool", "session", "exists", "prefix"),
    [
        ("claude", "session-a", True, ["--resume", "session-a"]),
        ("claude", "session-a", False, ["--session-id"]),
        ("codex", "last", False, ["continue as the overseer"]),
        ("codex", "", False, ["continue as the overseer"]),
        ("copilot", "last", False, ["--name=fixture · my project", "-i"]),
    ],
)
def test_resume_rules(home: Path, repo: Path, launched: list, tool: str, session: str, exists: bool, prefix: list[str]) -> None:
    if exists:
        path = home / f"{tool}/projects/my-project/{session}.jsonl"
        path.parent.mkdir(parents=True)
        path.touch()
    _overseer.save_last(repo, home, _overseer.LastLaunch(account=f"{tool}-a", guardian="fixture", session=session))
    assert _overseer.run(repo, home) == 0
    assert launched[0][1].arguments[: len(prefix)] == prefix
    saved = launched[0][1].saved
    assert saved is not None
    if tool == "claude":
        assert bool(saved.session)
    if tool in ("codex", "copilot"):
        assert saved.session == ""


@pytest.mark.parametrize(
    ("session", "evidence", "option"),
    [
        ("", None, "--name=fixture · my project"),
        (THREAD, THREAD, f"--resume={THREAD}"),
        (THREAD, None, "--name=fixture · my project"),
        (THREAD, "rival", "--name=fixture · my project"),
    ],
)
def test_copilot_overseer_session_arguments(home: Path, repo: Path, launched: list, session: str, evidence: str | None, option: str) -> None:
    if evidence:
        folder = home / "copilot/session-state" / evidence
        folder.mkdir(parents=True)
        if evidence == "rival":
            (folder / "workspace.yaml").write_text(f"name: {session}\n", encoding="utf-8")
    _overseer.save_last(repo, home, _overseer.LastLaunch(account="copilot-a", guardian="fixture", session=session))

    assert _overseer.run(repo, home, no_channel=True) == 0
    assert launched[0][1].arguments == [option, "-i", "continue as the overseer"]


@pytest.mark.integration
@pytest.mark.parametrize(
    ("tool", "prefix", "suffix"),
    [
        ("claude", ["--resume", THREAD], []),
        ("codex", ["resume", THREAD], []),
        ("copilot", [f"--resume={THREAD}"], ["-i"]),
    ],
)
def test_overseer_name_arguments_follow_the_tool_descriptor(
    home: Path, repo: Path, launched: list, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, tool: str, prefix: list[str], suffix: list[str]
) -> None:
    plugin = tmp_path / "plugin"
    shutil.copytree(_validate.PLUGIN_ROOT / "skills", plugin / "skills")
    shutil.copyfile(_validate.PLUGIN_ROOT / "tools.json", plugin / "tools.json")
    path = plugin / "skills" / f"legion-{tool}" / "tool.json"
    descriptor = json.loads(path.read_bytes())
    descriptor["overseerNameArgs"] = {"arguments": ["--fixture-title={name}"], "onResume": True}
    path.write_text(json.dumps(descriptor), encoding="utf-8")
    monkeypatch.setattr(_validate, "PLUGIN_ROOT", plugin)
    if tool == "claude":
        transcript = home / "claude" / "projects" / "project" / f"{THREAD}.jsonl"
        transcript.parent.mkdir(parents=True)
        transcript.touch()
    if tool == "copilot":
        (home / "copilot/session-state" / THREAD).mkdir(parents=True)
    _overseer.save_last(repo, home, _overseer.LastLaunch(account=f"{tool}-a", guardian="fixture", session=THREAD))

    assert _overseer.run(repo, home, no_channel=True) == 0
    assert launched[0][1].arguments == [*prefix, "--fixture-title=fixture · my project", *suffix, "continue as the overseer"]


@pytest.mark.integration
@pytest.mark.parametrize(("saved_guardian", "saved_account"), [("fixture", "claude-a"), ("fixture", "codex-a"), ("another", "claude-a"), ("", "claude-a")])
def test_explicit_account_discards_saved_sessions(home: Path, repo: Path, monkeypatch: pytest.MonkeyPatch, saved_guardian: str, saved_account: str) -> None:
    calls = fake_account(monkeypatch, 0)
    monkeypatch.setattr(_overseer, "WINDOWS", False)

    def start(account: str) -> None:
        assert run(["--home", str(home), "--repo", str(repo), "--account", account, "--no-channel"]) == 0

    session = "old-session"
    path = history(home)
    path.parent.mkdir(parents=True)
    key = f"{_home.repo_key(repo)}:fixture"
    entry = {
        "account": saved_account,
        "guardian": saved_guardian,
        "session": THREAD,
        "previous_sessions": {"claude-a": session, "codex-a": THREAD},
        "arguments": ["--old"],
    }
    path.write_text(json.dumps({key: entry}), encoding="utf-8")
    transcript = home / "claude" / "projects" / "project" / f"{session}.jsonl"
    transcript.parent.mkdir(parents=True)
    transcript.touch()
    start("claude-a")
    saved = saved_launch(repo, home)
    assert saved.arguments == []
    assert "previous_sessions" not in json.loads(path.read_text(encoding="utf-8"))[key]
    assert calls[-1][1][0] == "--session-id"
    assert calls[-1][1][1] != session
    assert saved.guardian == "fixture"
    start("codex-a")
    assert calls[-1][1] == ["continue as the overseer"]


@pytest.mark.integration
@pytest.mark.parametrize("old_key", [False, True])
def test_bare_launch_ignores_other_guardians_and_old_history_keys(home: Path, repo: Path, monkeypatch: pytest.MonkeyPatch, old_key: bool) -> None:
    calls = fake_account(monkeypatch, 0)
    settings = _settings_io.load(home)
    settings.agents = [agent for agent in settings.agents if agent.tool == "codex"]
    save_settings(home, settings)
    last = _overseer.LastLaunch(account="codex-a", guardian="fixture" if old_key else "another", session=THREAD, arguments=["--old"])
    if old_key:
        path = history(home)
        path.parent.mkdir(parents=True)
        path.write_text(json.dumps({os.path.normcase(str(repo.resolve())): last.model_dump()}), encoding="utf-8")
    else:
        _overseer.save_last(repo, home, last)

    assert _overseer.run(repo, home, no_channel=True) == 0
    assert calls[0][1] == ["continue as the overseer"]
    assert saved_launch(repo, home).guardian == "fixture"


def test_two_guardians_resume_their_own_first_thread_in_one_repo(home: Path, repo: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    settings = _settings_io.load(home)
    settings.channels = []
    settings.agents = [agent for agent in settings.agents if agent.tool == "codex"]
    save_settings(home, settings)
    _home.create_guardian(home, "second", "# Second\n")
    second_thread = "22222222-2222-2222-2222-222222222222"
    calls: list[list[str]] = []

    def account(_account_id: str, words: list[str], *_args: object, guardian: str, launch_id: str, before_start: Callable[[dict[str, str]], None], **_options: object) -> int:
        calls.append(words)
        environment = {"LEGION_HOME": str(home), _launch_record.LAUNCH_ID: launch_id}
        before_start(environment)
        thread = THREAD if guardian == "fixture" else second_thread
        mode_text(repo, environment, {"hook_event_name": "Stop", "session_id": "wrong-event"})
        mode_text(repo, environment, {"hook_event_name": "SessionStart", "session_id": thread})
        mode_text(repo, environment, {"hook_event_name": "SessionStart", "session_id": "later-thread"})
        return 0

    monkeypatch.setattr(_overseer, "run_account", account)
    for guardian in (None, "second", None, "second"):
        assert _overseer.run(repo, home, no_channel=True, guardian=guardian) == 0
    prompt = "continue as the overseer"
    assert calls == [[prompt], [prompt], ["resume", THREAD, prompt], ["resume", second_thread, prompt]]


@pytest.mark.parametrize("exit_with", ["current", "newer-launch"])
def test_exit_saves_thread_only_for_its_current_history(home: Path, repo: Path, monkeypatch: pytest.MonkeyPatch, exit_with: str) -> None:
    launch_id = "a" * 32
    saved = _overseer.LastLaunch(account="codex-a", guardian="fixture", launch_id=launch_id)
    launch = _overseer.Launch(account="codex-a", tool="codex", home=str(home), guardian="fixture", arguments=[], saved=saved, launch_id=launch_id)

    def account(*_args: object, before_start: Callable[[dict[str, str]], None], **_options: object) -> int:
        environment = {"LEGION_HOME": str(home), _launch_record.LAUNCH_ID: launch_id}
        before_start(environment)
        mode_text(repo, environment, {"hook_event_name": "SessionStart", "session_id": THREAD})
        if exit_with == "newer-launch":
            _overseer.save_last(repo, home, saved.model_copy(update={"launch_id": "b" * 32, "session": "new-thread"}))
        return 0

    monkeypatch.setattr(_overseer, "run_account", account)
    assert _overseer.start_launch(repo, launch, in_place=True) == 0
    result = saved_launch(repo, home)
    assert result.launch_id == ("b" * 32 if exit_with == "newer-launch" else launch_id)
    assert result.session == (THREAD if exit_with == "current" else "new-thread")


@pytest.mark.integration
@pytest.mark.parametrize("code", [0, 3, 5])
def test_child_exit_is_preserved(home: Path, repo: Path, launched: list, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str], code: int) -> None:
    monkeypatch.chdir(repo)
    _overseer.save_last(repo, home, _overseer.LastLaunch(account="codex-a", guardian="fixture", session=THREAD))
    calls = []

    def start(*_args: object, **_kwargs: object) -> int:
        calls.append(1)
        return code

    monkeypatch.setattr(_overseer, "start_launch", start)
    assert run(["--home", str(home)]) == code
    assert calls == [1]
    assert not launched
    captured = capsys.readouterr()
    assert ("launched " in captured.out) == (code == 0)
    if code:
        assert f"the launch failed with exit code {code}" in captured.err


@pytest.mark.integration
def test_failed_launch_starts_fresh_next_time(home: Path, repo: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    settings = _settings_io.load(home)
    settings.channels = []
    save_settings(home, settings)
    codes = iter([5, 0])
    arguments: list[list[str]] = []

    def account(_account: str, words: list[str], *_args: object, **_options: object) -> int:
        arguments.append(words)
        return next(codes)

    monkeypatch.chdir(repo)
    monkeypatch.setattr(_overseer, "WINDOWS", False)
    monkeypatch.setattr(_overseer, "run_account", account)
    assert run(["--home", str(home), "--account", "codex-a", "--no-channel"]) == 5
    assert saved_launch(repo, home).session == ""
    assert run(["--home", str(home)]) == 0
    assert arguments == [["continue as the overseer"], ["continue as the overseer"]]


@pytest.mark.integration
@pytest.mark.parametrize("tool", ["claude", "codex"])
def test_bot_readiness_never_reads_token(home: Path, repo: Path, recording_account: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str], tool: str) -> None:
    renamed_channel(home, tmp_path, monkeypatch)
    folder = home / ".legion/channels/fixture-renamed/main"
    folder.mkdir(parents=True)
    token = folder / "secret.txt"
    token.touch()
    original = Path.open

    def guarded(path: Path, *args: Any, **kwargs: Any) -> Any:
        assert path != token, "readiness opened the token"
        return original(path, *args, **kwargs)

    monkeypatch.setattr(Path, "open", guarded)
    assert run(["--home", str(home), "--repo", str(repo), "--account", f"{tool}-a"]) == 0
    assert capsys.readouterr().err == ""
    assert token.stat().st_size == 0
    assert recording_account.exists()


def test_claude_name_without_guardian_uses_repository_folder(home: Path) -> None:
    settings = _settings_io.load(home)
    launch, session, _ = _overseer._launch(settings, settings.agents[0], (), (), "", home, repo=home.parent / "my project", guardian="")
    assert launch.arguments == ["--session-id", session, "--name", "my project", "continue as the overseer"]


@pytest.mark.integration
@pytest.mark.usefixtures("recording_account")
def test_bare_launch_uses_the_guardians_channel_descriptor(home: Path, repo: Path, monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    calls = fake_account(monkeypatch, code=0)
    plugin = tmp_path / "plugin"
    skills = plugin / "skills"
    shutil.copytree(_validate.PLUGIN_ROOT / "skills", skills)
    fourth = skills / "legion-fourth"
    fixture = Path(__file__).resolve().parents[2] / "fixtures/tools/legion-fourth"
    shutil.copytree(fixture, fourth)
    (fourth / "plan.py").write_text("INTERACTIVE_MODES = ()\nNONINTERACTIVE_MODES = set()\n", encoding="utf-8")
    index = json.loads((_validate.PLUGIN_ROOT / "tools.json").read_bytes())
    index["tools"].append({"id": "fourth"})
    (plugin / "tools.json").write_text(json.dumps(index), encoding="utf-8")
    extra = skills / "legion-fixture"
    extra.mkdir()
    literals = ["--channels", "second value", "", "2026-11-19", "semi;literal", "quote'value"]
    (extra / "channel.json").write_text(json.dumps({"schemaVersion": 1, "id": "fixture"}), encoding="utf-8")
    (extra / "references/tools").mkdir(parents=True)
    (extra / "references/tools/claude.md").write_text("~~~json\n" + json.dumps({"attach": literals}) + "\n~~~", encoding="utf-8")
    monkeypatch.setattr(_validate, "PLUGIN_ROOT", plugin)
    monkeypatch.setattr(_plugin, "PLUGIN_ROOT", plugin)
    settings = _settings_io.load(home)
    settings.agents.append(settings.agents[0].model_copy(update={"id": "fourth-a", "tool": "fourth"}))
    settings.channels.append(settings.channels[0].model_copy(update={"id": "extra", "kind": "fixture"}))
    folder = home / ".legion/channels/telegram/main"
    folder.mkdir(parents=True)
    (folder / ".env").touch()
    save_settings(home, settings)
    with pytest.raises(_overseer.OverseerError, match="does not support tool 'fourth'"):
        _overseer.run(repo, home, account="fourth-a", channels=("main",))
    assert not calls
    reference = skills / "legion-telegram/references/tools/fourth.md"
    reference.parent.mkdir(exist_ok=True)
    reference.write_text('~~~json\n{"attach":["--listen"]}\n~~~\n\nReceive messages directly.', encoding="utf-8")
    assert _overseer.run(repo, home, account="fourth-a", channels=("main",)) == 0
    assert "--listen" in calls[-1][1]
    reference.unlink()
    assert _overseer.run(repo, home, account="fourth-a", arguments=("--account", "account value", "", "2026-11-19")) == 0
    assert calls[-1][1] == ["--account", "account value", "", "2026-11-19", "--interactive", "space value", "continue as the overseer"]
    assert _overseer.run(repo, home, account="claude-a", channels=("main", "extra", "extra")) == 0
    args = calls[-1][1]
    assert args[2:] == ["--name", "fixture · my project", "--channels", "plugin:telegram@claude-plugins-official", *literals, "--", "continue as the overseer"]
    _overseer.save_last(repo, home, _overseer.LastLaunch(account="claude-a", guardian="fixture"))
    monkeypatch.chdir(repo)
    assert run(["--home", str(home)]) == 0
    assert calls[-1][1][2:] == args[2:]


@pytest.mark.integration
@pytest.mark.parametrize("foundry", [False, True])
def test_unsupported_tool_and_foundry_never_connect(home: Path, repo: Path, launched: list, monkeypatch: pytest.MonkeyPatch, foundry: bool) -> None:
    account = "copilot-a"
    if foundry:
        account = "claude-a"
        path = _home.settings_path(home)
        data = json.loads(path.read_text(encoding="utf-8"))
        data["agents"][0]["provider"] = {"kind": "foundry", "endpoint": "https://example.invalid", "default": "a", "deployments": [{"name": "a"}]}
        path.write_text(json.dumps(data), encoding="utf-8")
    monkeypatch.chdir(repo)
    assert run(["--home", str(home), "--account", account]) == 0
    launch = launched[-1][1]
    assert "--channels" not in launch.arguments
    assert "TELEGRAM_STATE_DIR" not in launch.environment
    assert launch.channels == {}


@pytest.mark.integration
def test_deleted_guardian_profile_leaves_other_guardians_launching_and_status_listing_the_row(
    home: Path, repo: Path, launched: list, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    _home.guardian_profile(home, "fixture").unlink()
    _home.create_guardian(home, "other", "# Other")
    path = _home.settings_path(home)
    data = json.loads(path.read_text(encoding="utf-8"))
    data["channels"].append(data["channels"][0] | {"id": "other-main", "guardian": "other"})
    path.write_text(json.dumps(data), encoding="utf-8")
    monkeypatch.chdir(repo)
    assert run(["--home", str(home), "--guardian", "other", "--account", "claude-a"]) == 0
    launch = launched[-1][1]
    assert launch.channels == {"telegram": "other-main"}
    assert run(["--home", str(home), "status"]) == 0
    assert "channels main (telegram) -> fixture  supports: claude, codex" in capsys.readouterr().out.splitlines()


@pytest.mark.integration
@pytest.mark.parametrize(("in_place", "semicolon", "terminal", "use_tab"), [(True, False, True, False), (False, True, True, False), (False, False, False, False), (False, False, True, True)])
def test_terminal_selection_and_literal_transport(repo: Path, home: Path, monkeypatch: pytest.MonkeyPatch, in_place: bool, semicolon: bool, terminal: bool, use_tab: bool) -> None:
    launch = _overseer.Launch(
        account="copilot-a",
        home=str(home),
        guardian="fixture",
        arguments=["two words", "quote'value", ""],
        environment={"BOT_FOLDER": str(home / ("bot;folder" if semicolon else "bot folder"))},
    )
    calls = []
    real_run = subprocess.run
    real_which = shutil.which

    def child(command: list[str], **kwargs: Any) -> SimpleNamespace | subprocess.CompletedProcess:
        if command[0] != "wt.exe":
            return real_run(command, **kwargs)
        calls.append((command, kwargs))
        return SimpleNamespace(returncode=5)

    monkeypatch.setattr(_overseer, "WINDOWS", True)
    monkeypatch.setattr(_overseer.shutil, "which", lambda name: ("wt.exe" if terminal else None) if name == "wt" else real_which(name))
    monkeypatch.setattr(_overseer.subprocess, "run", child)
    accounts = fake_account(monkeypatch, 5)
    assert _overseer.start_launch(repo, launch, in_place=in_place) == 5
    if use_tab:
        [(command, options)] = calls
        assert command[0] == "wt.exe"
        assert not (options.get("creationflags", 0) & 0x08000000)  # CREATE_NO_WINDOW
        assert "pwsh" not in str(command)
        payload = _overseer.Launch.model_validate_json(base64.urlsafe_b64decode(command[-1]))
        assert payload == launch
        assert command[1:4] == ["new-tab", "-d", str(repo)]
        assert accounts == []
    else:
        assert calls == []
        [(account, arguments, _home_folder, cwd, _environment, _channels)] = accounts
        assert (account, arguments, cwd) == ("copilot-a", launch.arguments, repo)


@pytest.mark.integration
def test_in_place_inherits_console_and_cleans_environment(repo: Path, home: Path, recording_account: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    markers = {
        "NO_COLOR": "1",
        "TERM": "dumb",
        "CLAUDECODE": "1",
        "CODEX_THREAD_ID": "x",
        "LEGION_ROLE": "member",
        "LEGION_TASK": "task.md",
        "VIRTUAL_ENV": sys.prefix,
        "UV_PROJECT_ENVIRONMENT": sys.prefix,
    }
    for name, value in markers.items():
        monkeypatch.setenv(name, value)
    monkeypatch.setenv("CLAUDE_CODE_FIXTURE", "x")
    scripts = sysconfig.get_path("scripts")
    git = shutil.which("git")
    assert git is not None
    owner_bin = str(Path(git).parent)
    monkeypatch.setenv("PATH", os.pathsep.join([scripts, owner_bin, scripts + os.sep]))
    launch = _overseer.Launch(account="copilot-a", home=str(home), guardian="fixture", arguments=["x"])
    before = dict(os.environ)
    cwd = Path.cwd()
    script = recording_account.parent / "bin/record.py"
    with script.open("a", encoding="utf-8") as stream:
        stream.write(f"assert not set({list(markers)!r}).intersection(os.environ)\n")
        stream.write("assert os.environ['CLAUDE_CODE_FIXTURE'] == 'x'\n")
        stream.write(f"assert os.environ['PATH'] == {owner_bin!r}\n")
        stream.write(f"assert Path.cwd() == Path({str(repo)!r})\n")
        stream.write("sys.exit(7)\n")
    assert _overseer.start_launch(repo, launch, in_place=True) == 7
    record = json.loads(recording_account.read_bytes())
    assert record["receipt"]["channel"] == ""
    assert record["environment"]["LEGION_HOME"] == str(home)
    assert dict(os.environ) == before
    assert Path.cwd() == cwd


@pytest.mark.integration
@pytest.mark.parametrize("tool", ["claude", "codex", "copilot"])
@pytest.mark.parametrize("mode", ["in-place", "current-terminal", "new-tab"])
def test_launched_overseer_adds_no_role_and_preserves_owner_shell(home: Path, repo: Path, monkeypatch: pytest.MonkeyPatch, tool: str, mode: str) -> None:
    # Start from the owner's ordinary shell; no test-injected automation marker.
    assert "LEGION_ROLE" not in os.environ
    assert "LEGION_TASK" not in os.environ
    before = dict(os.environ)
    settings = _settings_io.load(home)
    agent = next(agent for agent in settings.agents if agent.tool == tool)
    launch, _, _ = _overseer._launch(settings, agent, (), ("--model", "two words"), "", home, repo=repo, guardian="fixture")
    bin_folder = home.parent / "limit-bin"
    bin_folder.mkdir()
    log_folder = home.parent / "limit-logs"
    log_folder.mkdir()
    for configured in settings.agents:
        write_executable(bin_folder, configured.tool, {"LEGION_FAKE_LOG": str(log_folder)})
    calls: list[Any] = []
    real_run = subprocess.run
    real_which = shutil.which

    def child(command: Any, **kwargs: Any) -> SimpleNamespace | subprocess.CompletedProcess:
        if command[0] == "wt.exe":
            calls.append((command, kwargs))
            # Exercise the actual module entry used by a new terminal tab.
            assert command[1:7] == ["new-tab", "-d", str(repo), sys.executable, "-m", "legion.services.channels._overseer"]
            assert command[7] == str(repo)
            assert _overseer.Launch.model_validate_json(base64.urlsafe_b64decode(command[8])) == launch
            with monkeypatch.context() as entry:
                entry.setattr(sys, "argv", command[6:])
                entry.delitem(sys.modules, _overseer.__name__)
                with pytest.raises(SystemExit) as result:
                    runpy.run_module(_overseer.__name__, run_name="__main__")
            assert result.value.code == 0
            return SimpleNamespace(returncode=0)
        return real_run(command, **kwargs)

    def account(account: Any, arguments: list[str], home_folder: Path, *, cwd: Path, environment: dict[str, str], guardian: str, launch_id: str, channels: dict[str, Path], **_kwargs: object) -> int:
        assert guardian
        assert len(launch_id) == 32
        assert channels == {}
        calls.append(account.id if isinstance(account, Agent) else account)
        assert (calls[-1], arguments, home_folder, cwd) == (agent.id, launch.arguments, _home.full_path(home), repo)
        with monkeypatch.context() as session:
            # Run the CLI under precisely the environment supplied to the agent.
            session.setattr(os, "environ", environment.copy())
            assert "LEGION_ROLE" not in os.environ
            session.setenv("PATH", str(bin_folder))
            assert run(["--home", str(home), "limits", "--id", agent.id]) == 0
            assert [log.name for log in log_folder.iterdir()] == ([] if tool == "claude" else [f"{tool}.jsonl"])
        return 0

    monkeypatch.setattr(_overseer, "run_account", account)
    # The module entry of a new tab imports it again from the account launch module.
    monkeypatch.setattr(_launch, "run_account", account)
    with monkeypatch.context() as transport:
        transport.setattr(_overseer, "WINDOWS", mode == "new-tab" or sys.platform == "win32")
        transport.setattr(_overseer.shutil, "which", lambda name: ("wt.exe" if mode == "new-tab" else None) if name == "wt" else real_which(name))
        transport.setattr(_overseer.subprocess, "run", child)
        assert _overseer.start_launch(repo, launch, in_place=mode == "in-place") == 0
    assert len(calls) == (2 if mode == "new-tab" else 1)
    assert dict(os.environ) == before
    with monkeypatch.context() as shell:
        shell.setenv("PATH", str(bin_folder))
        assert run(["--home", str(home), "limits"]) == 0
    assert {log.name for log in log_folder.iterdir()} == {"codex.jsonl", "copilot.jsonl"}
    assert dict(os.environ) == before


@pytest.mark.integration
def test_terminal_payload_survives_rejoin_and_module_entry(repo: Path, home: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    bot = str(home / "bot folder")
    launch = _overseer.Launch(
        account="copilot-a",
        home=str(home),
        guardian="fixture",
        arguments=["continue as the overseer", 'double"quote', "quote'value", "", "< > | & ^ %", "Привіт"],
        environment={"BOT_FOLDER": bot},
    )
    calls = []
    monkeypatch.setattr(_overseer, "WINDOWS", True)
    real_which = shutil.which
    real_run = subprocess.run
    monkeypatch.setattr(_overseer.shutil, "which", lambda name: "wt.exe" if name == "wt" else real_which(name))
    monkeypatch.setattr(
        _overseer.subprocess, "run", lambda command, **kwargs: (calls.append((command, kwargs)) or SimpleNamespace(returncode=5)) if command[0] == "wt.exe" else real_run(command, **kwargs)
    )
    accounts = fake_account(monkeypatch, 5)
    assert _overseer.start_launch(repo, launch) == 5
    words = calls.pop()[0][4:]
    assert not any(character in words[-1] for character in (" ", '"', ";"))
    # Hand-built, reason: Terminal rejoins words with spaces and wraps words containing spaces,
    # without escaping embedded quotes. Disable shlex escapes to retain Windows path separators.
    command_line = " ".join(f'"{word}"' if " " in word else word for word in words)
    parser = shlex.shlex(command_line, posix=True)
    parser.whitespace_split = True
    parser.escape = ""
    arguments = list(parser)
    assert arguments == words
    monkeypatch.setattr(sys, "argv", arguments[2:])
    monkeypatch.delitem(sys.modules, _overseer.__name__)
    with pytest.raises(SystemExit) as result:
        runpy.run_module(_overseer.__name__, run_name="__main__")
    assert result.value.code == 5
    assert calls == []
    [(account, arguments, child_home, cwd, environment, _channels)] = accounts
    assert (account, arguments, child_home, cwd) == ("copilot-a", launch.arguments, home, repo)
    assert environment["BOT_FOLDER"] == bot


@pytest.mark.integration
@pytest.mark.parametrize("fails", [False, True])
def test_listener_surrounds_child_even_on_failure(repo: Path, home: Path, monkeypatch: pytest.MonkeyPatch, fails: bool) -> None:
    events = []
    folder = home / ".legion/channels/telegram/main"
    folder.mkdir(parents=True)
    (folder / ".env").touch()
    launch = _overseer.Launch(account="codex-a", tool="codex", home=str(home), guardian="fixture", arguments=[], channels={"telegram": "main"})
    real_popen = subprocess.Popen

    def wait(**_kwargs: object) -> None:
        assert list(_stop_event.awake_guardians(home)) == [("fixture", _home.repo_key(repo))]
        events.append("stop")

    def start(words: list[str], **kwargs: Any) -> Any:
        if words[1:3] != ["-m", "legion.cli"]:
            return real_popen(words, **kwargs)
        events.append("start")
        return SimpleNamespace(pid=123, poll=lambda: None, kill=lambda: None, wait=wait)

    monkeypatch.setattr(subprocess, "Popen", start)

    def child(*_args: object, before_start: Any, launch_id: str, **_kwargs: object) -> int:
        before_start({"LEGION_LAUNCH_ID": launch_id})
        events.append("session")
        if fails:
            raise OSError("fixture failed")
        return 5

    monkeypatch.setattr(_overseer, "run_account", child)
    if fails:
        with pytest.raises(OSError, match="fixture failed"):
            _overseer.start_launch(repo, launch, in_place=True)
    else:
        assert _overseer.start_launch(repo, launch, in_place=True) == 5
    assert events == ["start", "session", "stop"]
    assert list(_stop_event.awake_guardians(home)) == []


@pytest.mark.integration
@pytest.mark.usefixtures("recording_account")
@pytest.mark.parametrize("stop_at", ["", "delay", "log_open"], ids=["normal_close", "update_during_restart_delay", "update_while_opening_restart_logs"])
def test_supervision_stops_before_the_registration_is_released(home: Path, repo: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str], stop_at: str) -> None:
    folder = home / ".legion/channels/telegram/main"
    folder.mkdir(parents=True)
    (folder / ".env").write_text("TELEGRAM_BOT_TOKEN=123:fixture\n", encoding="utf-8")
    monkeypatch.setattr(_telegram, "call_bot", lambda _token, method, _fields, _files: [] if method == "getMyCommands" else True)
    listener_pid = folder / "listener.pid"
    crashed = folder / "crashed"
    listener_script = folder / "fake_listener.py"
    listener_script.write_text(
        "import os, time\nfrom pathlib import Path\n"
        f"marker = Path({str(crashed)!r})\n"
        "if not marker.exists():\n"
        "    marker.touch()\n"
        "    raise SystemExit(1)\n"
        f"pid_file = Path({str(listener_pid)!r})\n"
        "pending_pid = pid_file.with_suffix('.tmp')\n"
        "pending_pid.write_text(str(os.getpid()), encoding='ascii')\n"
        "pending_pid.replace(pid_file)\n"
        "time.sleep(60)\n",
        encoding="utf-8",
    )
    actual_popen = subprocess.Popen
    stopped = []
    listener_children = []
    client_ready = threading.Event()

    def request_global_stop() -> None:
        assert client_ready.wait(10), "fake client never started"
        _stop_event.raise_stop(home)

    if stop_at == "delay":
        restart_delay = 99.0
        actual_wait_for_event = threading.Event.wait

        def wait_for_event(event: threading.Event, timeout: float | None = None) -> bool:
            if timeout == restart_delay:
                request_global_stop()
                # Finish the delay so the supervisor has to observe the marker itself.
                return False
            return actual_wait_for_event(event, timeout)

        monkeypatch.setattr(_receivers, "RESTART_DELAY", restart_delay)
        monkeypatch.setattr(threading.Event, "wait", wait_for_event)
    elif stop_at == "log_open":
        actual_open = Path.open

        def open_path(path: Path, *args: Any, **kwargs: Any) -> Any:
            if listener_children and path == folder / "listener.err":
                request_global_stop()
            return actual_open(path, *args, **kwargs)

        monkeypatch.setattr(_receivers, "RESTART_DELAY", 0)
        monkeypatch.setattr(Path, "open", open_path)

    def start(words: list[str], **kwargs: Any) -> Any:
        if words[1:3] == ["-m", "legion.cli"] and words[5:7] == ["channel", "listen"]:
            child = actual_popen([words[0], str(listener_script)], **kwargs)
            listener_children.append(child)
            actual_wait = child.wait

            def wait(**wait_kwargs: Any) -> int:
                code = actual_wait(**wait_kwargs)
                stopped.append((threading.get_ident(), list(_stop_event.awake_guardians(home))))
                return code

            monkeypatch.setattr(child, "wait", wait)
            return child
        if kwargs.get("cwd") == repo and (kwargs.get("env") or {}).get("LEGION_LAUNCH_ID"):
            if stop_at:
                launch_id = kwargs["env"]["LEGION_LAUNCH_ID"]
                mode_text(repo, {"LEGION_HOME": str(home), _launch_record.LAUNCH_ID: launch_id}, {"hook_event_name": "SessionStart", "session_id": THREAD})
                child = actual_popen([sys.executable, "-c", "from threading import Event; Event().wait(15)"], **kwargs)
                client_ready.set()
                return child
            code = (
                f"import time\nfrom pathlib import Path\npid_file = Path({str(listener_pid)!r})\n"
                "for _ in range(200):\n"
                "    if pid_file.exists():\n"
                "        break\n"
                "    time.sleep(0.05)\n"
                "else:\n"
                "    raise SystemExit('listener never restarted')\n"
            )
            return actual_popen([sys.executable, "-c", code], **kwargs)
        return actual_popen(words, **kwargs)

    monkeypatch.setattr(subprocess, "Popen", start)
    monkeypatch.chdir(repo)
    try:
        assert run(["--home", str(home), "--account", "codex-a"]) == 0
        assert len(listener_children) == (1 if stop_at else 2)
        assert stopped
        assert all(registered == [("fixture", _home.repo_key(repo))] for _, registered in stopped)
        assert all(worker != threading.get_ident() for worker, _ in stopped)
        assert all(child.poll() is not None for child in listener_children)  # wait-ok: listener shutdown waits for its child before the launch returns
        assert not listener_pid.exists()
        assert list(_stop_event.awake_guardians(home)) == []
        if stop_at:
            assert saved_launch(repo, home).session == THREAD
            output = capsys.readouterr()
            assert output.err.splitlines() == [_launch.UPDATE_STOP]
            assert "launched " not in output.out
    finally:
        for child in listener_children:
            child.kill()
            child.wait(timeout=5)


@pytest.mark.parametrize("pid", [123, 456])
@pytest.mark.parametrize("stop_error", [None, PermissionError("access denied"), subprocess.TimeoutExpired("listener", 5)])
def test_listener_stops_only_owned_process_and_clears_only_its_pid(home: Path, pid: int, stop_error: Exception | None) -> None:
    home.mkdir(exist_ok=True)
    pid_file = home / "listener.pid"
    pid_file.write_text(str(pid), encoding="utf-8")
    events = []

    def kill() -> None:
        events.append("kill")
        if isinstance(stop_error, PermissionError):
            raise stop_error

    def wait(*, timeout: int) -> None:
        assert timeout == 5
        events.append("wait")
        if isinstance(stop_error, subprocess.TimeoutExpired):
            raise stop_error

    process = SimpleNamespace(pid=123, kill=kill, wait=wait)
<<<<<<< HEAD
    _overseer.stop_bridge(cast(subprocess.Popen[bytes], process), pid_file, home, kind="telegram", launch_id="a" * 32)
||||||| 5bcfea52
    _overseer.stop_bridge(cast(subprocess.Popen[bytes], process), pid_file, home)
=======
    _receivers.stop_listener(cast(subprocess.Popen[bytes], process), pid_file, home)
>>>>>>> upstream/main
    assert events == (["kill"] if isinstance(stop_error, PermissionError) else ["kill", "wait"])
    assert pid_file.exists() == (pid != process.pid)


@pytest.mark.integration
def test_listener_start_uses_direct_python_logs_and_repo(home: Path, repo: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    launch = _overseer.Launch(account="codex-a", tool="codex", home=str(home), guardian="fixture", arguments=[], channels={"telegram": "main"})
    folder = home / ".legion/channels/telegram/main"
    folder.mkdir(parents=True)
    calls = []

    def start(command: object, **kwargs: object) -> SimpleNamespace:
        calls.append((command, kwargs))
        return SimpleNamespace(pid=123)

    monkeypatch.setattr(_overseer.subprocess, "Popen", start)
    assert _receivers.start_listener(launch, repo, home, {"telegram": folder}, {}) is not None
    python = sys.executable
    if sys.platform == "win32" and sys.prefix != sys.base_prefix:
        python = getattr(sys, "_base_executable", sys.executable)
        assert calls[0][1]["env"]["__PYVENV_LAUNCHER__"] == sys.executable
    assert calls[0][0] == [python, "-m", "legion.cli", "--home", str(home), "channel", "listen", "--channel", "main", "--repo", str(repo), "--launch", launch.launch_id]
    assert calls[0][1]["cwd"] == repo
    assert "creationflags" not in calls[0][1]
    assert calls[0][1]["stdin"] == subprocess.DEVNULL
    assert calls[0][1]["env"]["LEGION_LAUNCH_ID"] == launch.launch_id
    assert calls[0][1]["stdout"].name == str(folder / "listener.log")
    assert calls[0][1]["stderr"].name == str(folder / "listener.err")
    assert (folder / "listener.log").exists()
    assert (folder / "listener.err").exists()


# The overseer names the account and its home; no per-account launcher path is part of the launch.
@pytest.mark.integration
def test_overseer_launch_has_no_wrapper_path(home: Path, repo: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    settings = _settings_io.load(home)
    launch, _, _ = _overseer._launch(settings, settings.agents[1], (), (), "", home, repo=repo, guardian="fixture")
    calls = fake_account(monkeypatch, code=0)
    assert _overseer.start_launch(repo, launch, in_place=True) == 0
    assert calls[0][:4] == ("codex-a", ["continue as the overseer"], home, repo)


@pytest.mark.integration
def test_python_module_listener_needs_no_uv(home: Path, repo: Path) -> None:
    result = subprocess.run(
        [sys.executable, "-m", "legion.cli", "--home", str(home), "channel", "listen", "--channel", "main", "--repo", str(repo), "--launch", "a" * 32],
        env={**os.environ, "PATH": ""},
        capture_output=True,
        text=True,
        check=False,
    )
    assert result.returncode == 5
    assert "does not own channel 'main'" in result.stderr
    assert not (home / ".legion/channels").exists()


@pytest.fixture
def teams_folder(home: Path) -> Path:
    settings = _settings_io.load(home)
    row = settings.channels[0].model_copy(update={"kind": "teams", "target": "fixture-key"})
    settings.channels = [row]
    save_settings(home, settings)
    return write_teams_binding(home, row)


@pytest.mark.integration
@pytest.mark.usefixtures("teams_folder")
def test_two_bound_kinds_attach_all_and_supervise_the_first(home: Path, repo: Path, recording_account: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    settings = _settings_io.load(home)
    settings.channels.append(settings.channels[0].model_copy(update={"kind": "telegram", "id": "bot", "target": "123"}))
    save_settings(home, settings)
    folder = home / ".legion/channels/telegram/bot"
    folder.mkdir(parents=True)
    (folder / ".env").touch()
    patch_probe(monkeypatch, lambda command, **_options: subprocess.CompletedProcess(command, _teams.CheckCode.READY))
    teams = "plugin:legion@ps-legion-marketplace"
    telegram = "plugin:telegram@claude-plugins-official"
    for account, channels, expected, plugins in (
        ("claude-a", (), "main", [teams, telegram]),
        ("claude-a", ("bot",), "bot", [telegram]),
        (None, (), "main", [teams, telegram]),
        ("claude-a", ("bot", "main"), "bot", [telegram, teams]),
    ):
        assert _overseer.run(repo, home, account=account, channels=channels) == 0
        record = json.loads(recording_account.read_bytes())
        assert record["receipt"]["channel"] == expected
        assert [arg for arg in record["argv"] if arg.startswith("plugin:")] == plugins
        assert record["argv"].count("--") == 1
    patch_probe(monkeypatch, lambda command, **_options: subprocess.CompletedProcess(command, _teams.CheckCode.UNAVAILABLE_VAULT))
    assert _overseer.run(repo, home, account="claude-a") == 0
    record = json.loads(recording_account.read_bytes())
    assert record["receipt"]["channel"] == "bot"
    assert telegram in record["argv"]
    assert teams not in record["argv"]


@pytest.mark.integration
@pytest.mark.usefixtures("teams_folder")
def test_claude_vault_fallback_builds_argv_from_final_admission(home: Path, repo: Path, recording_account: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]) -> None:
    plugin_id = "plugin:legion@ps-legion-marketplace"
    literals = ("--channels", plugin_id, "--", "literal prompt")

    def probe(command: list[str], **options: Any) -> subprocess.CompletedProcess:
        assert options["timeout"] == 10
        with FileLock(_home.guardians_lock(home), timeout=0):
            return subprocess.CompletedProcess(command, _teams.CheckCode.UNAVAILABLE_VAULT)

    patch_probe(monkeypatch, probe)
    assert _overseer.run(repo, home, account="claude-a", channels=("main",), arguments=literals) == 0

    record = json.loads(recording_account.read_bytes())
    assert record["receipt"]["channel"] == ""
    assert record["argv"][2:] == ["--name", "fixture · my project", *literals, "continue as the overseer"]
    assert "unlock or restore access to the OS vault; starting console only" in capsys.readouterr().err
    assert saved_launch(repo, home).arguments == list(literals)


@pytest.mark.integration
@pytest.mark.parametrize("exit_code", [None, _bridge.REFUSED, 1], ids=["session-close", "refusal", "crash"])
def test_codex_launch_starts_and_stops_the_teams_receiver(
    home: Path, repo: Path, teams_folder: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str], exit_code: int | None
) -> None:
    patch_probe(monkeypatch, lambda *_args, **_kwargs: SimpleNamespace(returncode=0))
    script = teams_folder / "fake_bridge.py"
    script.write_text(
        "import json, os, sys, time\nfrom pathlib import Path\n"
        "from legion.core._atomic_write import atomic_write_bytes\n"
        "from legion.services.channels._teams import claim_receiver, release_receiver\n"
        "home, launch, exit_code = sys.argv[1:]\n"
        "home = Path(home)\n"
        "def wait_for(marker):\n"
        "    while not Path(__file__).with_name(marker).exists():\n"
        "        time.sleep(0.02)\n"
        "wait_for('claim')\n"
        "pid_file = claim_receiver(home, 'main', 'codex')\n"
        "assert pid_file is not None\n"
        "for marker, state in [('connect', 'ready'), ('disconnect', 'disconnected'), ('reconnect', 'ready')]:\n"
        "    wait_for(marker)\n"
        "    record = dict(launch=launch, pid=os.getpid(), state=state, since='2026-01-01T00:00:00+00:00')\n"
        "    atomic_write_bytes(pid_file.with_name('health.json'), json.dumps(record).encode())\n"
        "if int(exit_code):\n"
        "    wait_for('exit')\n"
        "    release_receiver(pid_file, os.getpid(), home, launch)\n"
        "    print('fixture bridge failure', file=sys.stderr)\n"
        "    sys.exit(int(exit_code))\n"
        "time.sleep(60)\n",
        encoding="utf-8",
    )
    start_process = subprocess.Popen
    children = []
    prefix = "Teams receiver for channel main: process "
    diagnostic = prefix + "stopped. See bridge.err in the channel folder."
    if exit_code == _bridge.REFUSED:
        diagnostic = (
            prefix + "stopped after refusing this launch. See bridge.err in the channel folder. "
            "If Teams rejected the bot credentials, close the Guardian session and repair the channel with legion --pair main --kind teams"
        )
    reported = threading.Event()
    polling = threading.Condition()
    launcher = threading.get_ident()
    polls = 0
    clock_offset = 0
    echo = _overseer.click.echo

    def spawn(words: list[str], **options: Any) -> Any:
        if words[1:3] != ["-m", "legion.cli"] or "bridge" not in words:
            return start_process(words, **options)
        launch_id = options["env"]["LEGION_LAUNCH_ID"]
        assert words[5:] == ["teams", "bridge", "--channel", "main", "--repo", str(repo), "--launch", launch_id]
        assert options["cwd"] == repo
        receipt = _launch_record.read_guardian_launch(home, launch_id)
        assert receipt is not None
        assert receipt.channel == "main"
        child = start_process([words[0], str(script), str(home), launch_id, str(exit_code or 0)], **options)
        children.append(child)
        actual_poll = child.poll

        def poll() -> int | None:
            nonlocal polls
            code = actual_poll()
            if threading.get_ident() != launcher:
                with polling:
                    polls += 1
                    polling.notify_all()
            return code

        monkeypatch.setattr(child, "poll", poll)
        return child

    def console(message: object = None, **options: Any) -> None:
        echo(message, **options)
        if message == diagnostic:
            reported.set()

    def wait_for_watcher() -> None:
        with polling:
            # The second poll confirms a full watcher iteration with the published state.
            next_poll = polls + 2
            assert polling.wait_for(lambda: polls >= next_poll, timeout=5)

    def socket_state(marker: str, state: str, launch_id: str) -> None:
        (teams_folder / marker).touch()
        eventually(lambda: _teams.receiver_status(home, "main", launch_id) == (True, state), f"Teams socket to reach {state}")
        wait_for_watcher()

    def account(*_args: object, before_start: Any, launch_id: str, **_kwargs: Any) -> int:
        nonlocal clock_offset
        before_start({**os.environ, "LEGION_LAUNCH_ID": launch_id})
        [child] = children
        pid_path = teams_folder / "bridge.pid"
        assert child.poll() is None
        assert not pid_path.exists()
        socket_state("claim", "starting", launch_id)
        assert _bridge.live_pid_file(pid_path, home) == child.pid
        socket_state("connect", "ready", launch_id)
        socket_state("disconnect", "disconnected", launch_id)
        clock_offset = 61
        wait_for_watcher()
        socket_state("reconnect", "ready", launch_id)
        if exit_code is not None:
            (teams_folder / "exit").touch()
            assert reported.wait(5)
        return 0

    monkeypatch.setattr(subprocess, "Popen", spawn)
    monkeypatch.setattr(_overseer, "time", SimpleNamespace(monotonic=lambda: time.monotonic() + clock_offset))
    monkeypatch.setattr(_overseer, "run_account", account)
    monkeypatch.setattr(_overseer.click, "echo", console)
    try:
        assert _overseer.run(repo, home, tool="codex") == 0
        launch = saved_launch(repo, home)
        assert len(children) == 1
        assert children[0].poll() is not None  # wait-ok: launch cleanup waits for its bridge before returning
        assert _teams.receiver_status(home, "main", launch.launch_id) == (False, "stopped")
        assert not (teams_folder / "bridge.pid").exists()
        assert not (teams_folder / "health.json").exists()
        assert list(_stop_event.awake_launches(home)) == []
        assert exit_code is None or children[0].returncode == exit_code
        bridge_errors = (teams_folder / "bridge.err").read_text(encoding="utf-8").splitlines()
        assert bridge_errors == (["fixture bridge failure"] if exit_code is not None else [])
        assert capsys.readouterr().err.splitlines() == ([diagnostic] if exit_code is not None else [])
    finally:
        for child in children:
            if child.poll() is None:
                child.kill()
            child.wait(timeout=5)


@pytest.mark.integration
def test_claude_launch_uses_the_managed_teams_channel_and_resumes(
    home: Path, repo: Path, teams_folder: Path, recording_account: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    results = iter([_teams.CheckCode.UNAVAILABLE_VAULT, *([_teams.CheckCode.READY] * 5)])
    patch_probe(monkeypatch, lambda command, **_kwargs: subprocess.CompletedProcess(command, next(results)))
    monkeypatch.setenv("LeGiOn_TeAmS_StAtE_DiR", str(home / "decoy"))
    monkeypatch.setenv("tElEgRaM_sTaTe_DiR", str(home / "decoy"))
    script = recording_account.parent / "bin/record.py"
    with script.open("a", encoding="utf-8") as stream:
        stream.write("assert all(name.casefold() != 'legion_teams_state_dir' for name in os.environ)\n")
    suffix = ["--channels", "plugin:legion@ps-legion-marketplace", "--", "continue as the overseer"]
    arguments = ("--model", "fixture model")

    assert _overseer.run(repo, home, account="claude-a", channels=("main",), arguments=arguments) == 0
    assert json.loads(recording_account.read_bytes())["receipt"]["channel"] == ""
    assert saved_launch(repo, home).arguments == list(arguments)
    assert "unlock or restore access to the OS vault; starting console only" in capsys.readouterr().err

    with monkeypatch.context() as terminal:
        terminal_calls = capture_terminal(terminal)
        assert _overseer.run(repo, home, account="claude-a", channels=("main",), arguments=arguments) == 0
        [command] = terminal_calls
        payload = _overseer.Launch.model_validate_json(base64.urlsafe_b64decode(command[-1]))
        assert "--channels" not in payload.arguments
        terminal.setattr(sys, "argv", [_overseer.__name__, *command[-2:]])
        terminal.delitem(sys.modules, _overseer.__name__)
        with pytest.raises(SystemExit) as result:
            runpy.run_module(_overseer.__name__, run_name="__main__")
        assert result.value.code == 0
    fresh = json.loads(recording_account.read_bytes())
    session = saved_launch(repo, home).session
    options = ["--name", "fixture · my project", *arguments]
    assert fresh["argv"] == ["--session-id", session, *options, *suffix]
    assert fresh["receipt"]["channel"] == "main"
    assert fresh["receipt"]["channelKind"] == "teams"
    environment = fresh["environment"]
    assert environment["TELEGRAM_STATE_DIR"] == str(home / ".legion/channels/telegram/.none")
    assert not (home / ".legion/channels/teams/.none").exists()
    notice = "Teams on Claude: look for 'Channel notifications registered' in Claude's MCP log for the Legion Teams server before sending a DM"
    assert capsys.readouterr().err.splitlines() == [notice]
    project = home / "claude/projects/fixture"
    project.mkdir(parents=True)
    (project / f"{session}.jsonl").touch()

    assert _overseer.run(repo, home) == 0
    resumed = json.loads(recording_account.read_bytes())
    assert resumed["argv"] == ["--resume", session, *options, *suffix]
    assert resumed["receipt"]["channel"] == "main"
    assert capsys.readouterr().err.splitlines() == [notice]
    assert _overseer.run(repo, home, no_channel=True) == 0
    console = json.loads(recording_account.read_bytes())
    assert console["argv"] == ["--resume", session, *options, "continue as the overseer"]
    assert console["receipt"]["channel"] == ""
    assert capsys.readouterr().err == ""
    for name in ("bot.pid", "bridge.pid"):
        claim = teams_folder / name
        claim.write_text(str(os.getpid()), encoding="ascii")
        with pytest.raises(_overseer.OverseerError) as refusal:
            _overseer.run(repo, home, account="claude-a", channels=("main",))
        assert str(refusal.value) == f"{claim} names live process {os.getpid()}. Close that receiver, or delete the file if none runs."
        assert json.loads(recording_account.read_bytes()) == console
        claim.unlink()


@pytest.mark.usefixtures("teams_folder")
@pytest.mark.parametrize("tool", ["claude", "copilot"])
def test_automatic_teams_selection_falls_back_on_foundry_and_copilot(home: Path, repo: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str], tool: str) -> None:
    if tool == "claude":
        path = _home.settings_path(home)
        data = json.loads(path.read_bytes())
        data["agents"][0]["provider"] = {"kind": "foundry", "endpoint": "https://example.invalid", "default": "a", "deployments": [{"name": "a"}]}
        path.write_text(json.dumps(data), encoding="utf-8")
    terminal_calls = capture_terminal(monkeypatch)
    calls = fake_account(monkeypatch, code=0)
    patch_probe(monkeypatch, lambda *_args, **_kwargs: pytest.fail("Unsupported launch probed the Teams vault"))
    assert _overseer.run(repo, home, tool=tool) == 0
    assert not terminal_calls
    [(account, _arguments, _home_folder, _cwd, _environment, channels)] = calls
    assert account == f"{tool}-a"
    assert channels == {}
    assert capsys.readouterr().err.splitlines() == ["Teams channel main needs a local Claude or Codex subscription account; starting console only"]
    with pytest.raises(_overseer.OverseerError, match="does not support" if tool == "copilot" else "third-party providers"):
        _overseer.run(repo, home, account=account, channels=("main",))


@pytest.mark.parametrize("ending", ["claim-lost", "pid-reused", "exited", "stop", "missing"])
def test_claude_teams_watcher_announces_only_failures(home: Path, repo: Path, teams_folder: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str], ending: str) -> None:
    bot_pid, bridge_pid = 10101, 10102
    alive = {bot_pid, bridge_pid}
    birth = 100.0
    process, pid_exists = psutil.Process, psutil.pid_exists
    monkeypatch.setattr(psutil, "pid_exists", lambda pid: pid in alive if pid in (bot_pid, bridge_pid) else pid_exists(pid))

    def identity(pid: int) -> Any:
        if pid not in (bot_pid, bridge_pid):
            return process(pid)
        return SimpleNamespace(is_running=lambda: pid in alive, status=lambda: psutil.STATUS_RUNNING, create_time=lambda: birth)

    monkeypatch.setattr(psutil, "Process", identity)
    probes = iter([_teams.CheckCode.READY])
    patch_probe(monkeypatch, lambda command, **_kwargs: subprocess.CompletedProcess(command, next(probes)))

    def forbidden(*_args: object, **_kwargs: object) -> None:
        pytest.fail("the watcher touched the vault or sent a channel message")

    monkeypatch.setattr(_teams, "import_module", forbidden)
    monkeypatch.setattr(_teams, "write", forbidden)
    monkeypatch.setattr(_telegram, "send", forbidden)
    now = 0.0
    step = 0
    launch_id = ""
    claim = teams_folder / "bot.pid"
    other_claim = teams_folder / "bridge.pid"
    health = teams_folder / "health.json"
    stopped = threading.Event()

    def record(state: str, *, pid: int = bot_pid, launch: str | None = None) -> None:
        health.write_text(json.dumps({"pid": pid, "launch": launch or launch_id, "state": state, "since": "2026-01-01T00:00:00+00:00"}), encoding="utf-8")

    def start() -> None:
        other_claim.unlink()
        health.unlink()
        claim.write_text(str(bot_pid), encoding="ascii")

    def conflict() -> None:
        record("ready")
        other_claim.write_text(str(bridge_pid), encoding="ascii")

    def reuse_pid() -> None:
        nonlocal birth
        birth += 1

    lose_receiver = {"claim-lost": claim.unlink, "stop": claim.unlink, "pid-reused": reuse_pid, "exited": lambda: alive.remove(bot_pid)}

    timeline = {
        1: start,
        3: lambda: record("ready"),
        5: lambda: record("disconnected"),
        7: lambda: record("ready"),
        8: lambda: record("disconnected"),
        10: lambda: record("ready"),
        11: lambda: record("ready", launch="b" * 32),
        12: lambda: record("ready", pid=bridge_pid),
        13: lambda: health.write_text("{", encoding="utf-8"),
        14: conflict,
        15: other_claim.unlink,
        16: lose_receiver.get(ending),
    }

    def wait(seconds: float) -> bool:
        nonlocal now, step
        now += seconds
        step += 1
        if ending == "missing":
            return False
        if step == 9:
            now += 61
        if action := timeline.get(step):
            action()
        if step == 17 and ending == "stop":
            stopped.set()
        assert step <= 17, "watcher missed exit or loss of the observed claim"
        return stopped.is_set()

    monkeypatch.setattr(_overseer, "time", SimpleNamespace(monotonic=lambda: now))
    monkeypatch.setattr(
        _overseer,
        "threading",
        SimpleNamespace(Event=lambda: SimpleNamespace(is_set=stopped.is_set, set=stopped.set, wait=wait), Thread=lambda target: SimpleNamespace(start=target, join=lambda: None)),
    )

    def child(*_args: object, before_start: Any, **kwargs: Any) -> int:
        nonlocal launch_id
        launch_id = kwargs["launch_id"]
        other_claim.write_text(str(bridge_pid), encoding="ascii")
        record("ready", pid=bridge_pid, launch=launch_id)
        before_start({"LEGION_LAUNCH_ID": launch_id})
        receipt = _launch_record.read_guardian_launch(home, launch_id)
        assert receipt is not None
        assert receipt.channel == "main"
        return 0

    monkeypatch.setattr(_overseer, "run_account", child)
    assert _overseer.run(repo, home, tool="claude") == 0
    notice, *messages = capsys.readouterr().err.splitlines()
    assert notice == "Teams on Claude: look for 'Channel notifications registered' in Claude's MCP log for the Legion Teams server before sending a DM"
    if ending == "missing":
        assert now == 60
        assert messages == ["Teams channel main did not start. Check Claude's MCP log for the Legion Teams server and run legion channel check --kind teams --account claude-a"]
    else:
        assert now == pytest.approx(61 + 16 * _receivers.POLL_INTERVAL + _receivers.RECEIVER_EXIT_GRACE)
        expected = [] if ending == "stop" else ["Teams receiver for channel main stopped; close and reopen this session"]
        assert messages == expected


@pytest.fixture
def inactive_teams_bridge(monkeypatch: pytest.MonkeyPatch) -> list[list[str]]:
    start_process = subprocess.Popen
    commands = []

    def spawn(words: list[str], **options: Any) -> Any:
        if words[1:3] == ["-m", "legion.cli"] and words[5:7] == ["teams", "bridge"]:
            commands.append(words)
            return start_process([words[0], "-c", "pass"], **options)
        return start_process(words, **options)

    monkeypatch.setattr(subprocess, "Popen", spawn)
    return commands


@pytest.mark.integration
@pytest.mark.usefixtures("teams_folder")
def test_teams_launch_falls_back_and_retries_while_preserving_generic_environment_variables(
    home: Path, repo: Path, recording_account: Path, inactive_teams_bridge: list[list[str]], monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    scripted_input(monkeypatch, "")
    monkeypatch.setenv("LEGION_TEAMS_STATE_DIR", str(home / "decoy"))
    inherited = ("CLIENT_ID", "CLIENT_SECRET", "TENANT_ID", "TEAMS_CLIENT_SECRET")
    for name in inherited:
        monkeypatch.setenv(name, "fixture-value")
    results = iter([_teams.CheckCode.UNAVAILABLE_VAULT, _teams.CheckCode.READY])

    def probe(command: list[str], **_options: Any) -> subprocess.CompletedProcess:
        with FileLock(_home.guardians_lock(home), timeout=0):
            return subprocess.CompletedProcess(command, next(results))

    patch_probe(monkeypatch, probe)
    assert _overseer.run(repo, home, account="codex-a", channels=("main",)) == 0
    assert "unlock or restore access to the OS vault; starting console only" in capsys.readouterr().err
    fallback = json.loads(recording_account.read_bytes())
    assert fallback["receipt"]["channel"] == ""
    assert "LEGION_TEAMS_STATE_DIR" not in fallback["environment"]
    assert all(fallback["environment"][name] for name in inherited)
    assert saved_launch(repo, home).account == "codex-a"
    assert not inactive_teams_bridge
    assert _overseer.run(repo, home) == 0
    assert len(inactive_teams_bridge) == 1
    connected = json.loads(recording_account.read_bytes())
    assert connected["receipt"]["channel"] == "main"
    assert "LEGION_TEAMS_STATE_DIR" not in connected["environment"]
    assert all(connected["environment"][name] for name in inherited)

    def normalized_args(record: dict[str, Any]) -> list[str]:
        return [word.replace(record["environment"]["LEGION_LAUNCH_ID"], "<launch>") for word in record["argv"]]

    assert normalized_args(fallback) == normalized_args(connected)
    assert _overseer.run(repo, home, no_channel=True) == 0
    assert len(inactive_teams_bridge) == 1
    assert json.loads(recording_account.read_bytes())["receipt"]["channel"] == ""


@pytest.mark.integration
@pytest.mark.parametrize("change", ["target", "receiver"])
def test_terminal_tab_teams_admission_rechecks_state_after_probe(
    home: Path, repo: Path, recording_account: Path, teams_folder: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str], change: str
) -> None:
    capture = Mock(return_value=0)
    with monkeypatch.context() as parent:
        parent.setattr(_overseer, "start_launch", capture)
        patch_probe(parent, lambda *_args, **_kwargs: SimpleNamespace(returncode=0))
        assert _overseer.run(repo, home, account="codex-a") == 0
    launch = capture.call_args.args[1]
    # Child receives ordinary JSON, so no in-process readiness from its parent is reused.
    child = _overseer.Launch.model_validate_json(launch.model_dump_json())

    def probe(command: list[str], **_options: Any) -> subprocess.CompletedProcess:
        with FileLock(_home.guardians_lock(home), timeout=0):
            if change == "target":
                settings = _settings_io.load(home)
                settings.channels[0].target = "different-key"
                save_settings(home, settings)
            else:
                (teams_folder / "bridge.pid").write_text(str(os.getpid()), encoding="utf-8")
        return subprocess.CompletedProcess(command, 0)

    patch_probe(monkeypatch, probe)
    payload = base64.urlsafe_b64encode(child.model_dump_json().encode()).decode()
    with monkeypatch.context() as entry:
        entry.setattr(sys, "argv", [_overseer.__name__, str(repo), payload])
        entry.delitem(sys.modules, _overseer.__name__)
        with pytest.raises(SystemExit) as result:
            runpy.run_module(_overseer.__name__, run_name="__main__")
    assert result.value.code == 1
    reason = "does not match settings" if change == "target" else "names live process"
    assert reason in capsys.readouterr().err
    assert not recording_account.exists()
    assert not _launch_record.launch_path(home, child.launch_id).exists()


def member_only(monkeypatch: pytest.MonkeyPatch, *tools: str) -> None:
    real = _overseer.get_tool
    monkeypatch.setattr(_overseer, "get_tool", lambda tool: real(tool).model_copy(update={"roles": ["member"]}) if tool in tools else real(tool))


REFUSAL = "Tool codex cannot oversee this repository. Choose an overseer account."


@pytest.mark.integration
def test_choices_offer_only_overseer_accounts(home: Path, repo: Path, launched: list, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]) -> None:
    member_only(monkeypatch, "codex")
    monkeypatch.setattr(_overseer, "interactive", lambda: True)
    monkeypatch.setattr(_cli.click, "prompt", lambda *_args, **_kwargs: 2)
    assert _overseer.run(repo, home, pick=True) == 0
    assert "codex" not in capsys.readouterr().out
    assert launched[0][1].account == "copilot-a"
    member_only(monkeypatch, "claude", "codex", "copilot")
    with pytest.raises(_overseer.OverseerError, match="no account fits"):
        _overseer.run(repo, home)


@pytest.mark.integration
@pytest.mark.parametrize("source", ["history", "remote"])
def test_automatic_selection_skips_an_ineligible_saved_account(home: Path, repo: Path, launched: list, monkeypatch: pytest.MonkeyPatch, source: str) -> None:
    if source == "remote":
        saved = json.loads(_home.settings_path(home).read_text(encoding="utf-8"))
        saved["workers"] = [{"id": "build-box", "identity": "5b1e" * 8}]
        saved["agents"] = [agent for agent in saved["agents"] if agent["tool"] != "codex"] + [{"id": "codex-a", "tool": "codex", "worker": "build-box"}]
        save_settings(home, PersonalisationSettings.model_validate(saved))
    else:
        member_only(monkeypatch, "codex")
    member_only(monkeypatch, "copilot")
    _overseer.save_last(repo, home, _overseer.LastLaunch(account="codex-a", guardian="fixture", arguments=["--old"], session="thread"))
    assert _overseer.run(repo, home) == 0
    assert launched[0][1].account == "claude-a"
    assert "--old" not in launched[0][1].arguments


@pytest.mark.integration
@pytest.mark.parametrize(("account", "tool"), [("codex-a", None), (None, "codex")])
def test_explicit_ineligible_tool_or_account_is_refused(home: Path, repo: Path, launched: list, monkeypatch: pytest.MonkeyPatch, account: str | None, tool: str | None) -> None:
    member_only(monkeypatch, "codex")
    with pytest.raises(_overseer.OverseerError) as refusal:
        _overseer.run(repo, home, account=account, tool=tool)
    assert str(refusal.value) == REFUSAL
    assert not launched
    assert not history(home).exists()


@pytest.mark.integration
@pytest.mark.usefixtures("launched")
@pytest.mark.parametrize("oversees", [True, False])
def test_fast_start_offers_pairing_only_when_its_tool_can_oversee(home: Path, unassigned_repo: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str], oversees: bool) -> None:
    save_settings(home, _settings_io.load(home).model_copy(update={"channels": []}))
    monkeypatch.setattr(_teams, "installed", lambda: False)
    if not oversees:
        member_only(monkeypatch, "claude")
    monkeypatch.setattr(_overseer, "interactive", lambda: True)
    monkeypatch.setattr(_cli.click, "prompt", lambda *_args, **_kwargs: 1)
    assert _overseer.run(unassigned_repo, home) == 0
    assert ("Console only" in capsys.readouterr().out) is oversees


@pytest.mark.integration
def test_explicit_pairing_tool_without_the_role_is_refused(home: Path, repo: Path, launched: list, monkeypatch: pytest.MonkeyPatch) -> None:
    member_only(monkeypatch, "claude")
    monkeypatch.setattr(_overseer, "interactive", lambda: True)
    with pytest.raises(_overseer.OverseerError, match="Tool claude cannot oversee this repository"):
        _overseer.run(repo, home, pair="phone", tool="claude")
    assert not launched


@pytest.mark.integration
def test_prepared_launch_checks_the_role_and_starts_the_admitted_account(home: Path, repo: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    started: list[object] = []
    monkeypatch.setattr(_overseer, "run_account", lambda account, *_args, **_kwargs: started.append(account) or 0)
    assert _overseer.start_launch(repo, _overseer.Launch(account="claude-a", tool="claude", home=str(home), guardian="fixture", arguments=[]), in_place=True) == 0
    assert isinstance(started[0], Agent)
    calls = fake_account(monkeypatch, 0)
    member_only(monkeypatch, "codex")
    with pytest.raises(_overseer.OverseerError, match="Tool codex cannot oversee this repository"):
        _overseer.start_launch(repo, _overseer.Launch(account="codex-a", tool="codex", home=str(home), guardian="fixture", arguments=[]), in_place=True)
    assert calls == []
