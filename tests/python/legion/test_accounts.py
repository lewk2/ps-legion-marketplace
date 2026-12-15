import json
import subprocess
import sys
from collections.abc import Iterator
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from pathlib import Path
from typing import Any

import pytest
import fake_agy
from cli_runner import run
from filelock import FileLock
from launcher_fakes import (
    fake_cli,
    only_on_path,
)

from legion.services.accounts import _accounts
from legion.services.accounts._launchers import LauncherError
from legion.core import _settings_io
from legion.core._home import settings_path
from legion.core._settings_models import Agent, resolve_worker
from legion.services.limits import _pool
from legion.services.limits._binding import account_binding


class World:
    def __init__(self, base: Path) -> None:
        self.base = base
        self.home = base / "home"
        self.home.mkdir()
        self.tools = base / "tools"
        self.custom = fake_cli(base / "custom", "my-codex")

    def agents(self) -> list[dict[str, Any]]:
        return json.loads(settings_path(self.home).read_text(encoding="utf-8"))["agents"]

    def channels(self) -> list[dict[str, Any]]:
        return json.loads(settings_path(self.home).read_text(encoding="utf-8"))["channels"]

    def folder(self, account: str) -> Path:
        return self.home / ".legion" / "agents" / account

    def settings_bytes(self) -> bytes:
        return settings_path(self.home).read_bytes()


def write_settings(home: Path, data: dict[str, Any]) -> None:
    path = settings_path(home)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data), encoding="utf-8")


@pytest.fixture
def world(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> World:
    world = World(tmp_path)
    for name, variable in (("claude", "CLAUDE_CONFIG_DIR"), ("codex", "CODEX_HOME"), ("copilot", "COPILOT_HOME"), ("taken", "TAKEN")):
        fake_cli(world.tools, name, variable)
    only_on_path(monkeypatch, world.tools)
    monkeypatch.chdir(tmp_path)
    return world


def legion(world: World, *words: str) -> int:
    return run(["--home", str(world.home), *words])


def account(world: World, *words: str) -> int:
    return legion(world, "account", *words)


def add(world: World, account_id: str = "codex-a", tool_id: str = "codex") -> int:
    try:
        _accounts.add_subscription(world.home, account_id, tool_id)
    except (_accounts.AccountError, LauncherError, _settings_io.SettingsError, OSError) as error:
        print(str(error), file=sys.stderr)
        return 1
    return 0


def says(capsys: pytest.CaptureFixture[str]) -> tuple[str, str]:
    captured = capsys.readouterr()
    return captured.out, captured.err


def test_agy_add_race_keeps_one_row(world: World) -> None:
    settings = _settings_io.load_or_empty(world.home)
    requests = [_accounts.profile_request(world.home, settings, "agy", name, None) for name in ("first", "second")]

    def record(agent: Agent) -> str:
        try:
            _accounts.record_profile(world.home, agent, None, lambda: None)
        except _settings_io.SettingsError as error:
            return str(error)
        return "added"

    with ThreadPoolExecutor(max_workers=2) as writers:
        results = list(writers.map(record, requests))
    assert results.count("added") == 1
    assert any("only one agy" in result for result in results)
    assert len(world.agents()) == 1


def test_agy_remove_keeps_login(world: World, capsys: pytest.CaptureFixture[str]) -> None:
    fake_agy.install(world.tools)
    folder = world.folder("reviewer")
    row = {"id": "reviewer", "tool": "agy", "configDir": str(folder)}
    write_settings(world.home, {"schemaVersion": 1, "agents": [row], "channels": []})
    assert account(world, "rename", "reviewer", "review") == 0
    assert world.agents() == [row | {"id": "review"}]
    assert "folder" not in says(capsys)[0].lower()
    settings = _settings_io.load(world.home)
    [agent] = settings.agents
    worker = resolve_worker(settings, agent.worker)
    storage = world.home / ".legion/temp/limits"
    binding = account_binding(world.home, agent, worker)
    reading = storage / "readings" / f"review-{binding}.json"
    reading.parent.mkdir(parents=True)
    reading.touch()
    _pool.remember(world.home, agent, worker, ["fixture"], plan=None)
    pool = storage / "pool" / binding
    assert pool.exists()
    assert account(world, "remove", "review") == 0
    output, _ = says(capsys)
    assert "login" in output
    assert "folder" not in output.lower()
    assert world.agents() == []
    assert not reading.exists()
    assert not pool.exists()
    assert not folder.exists()
    assert not (Path.home() / "fake-agy.log").exists()


def test_subscription_creation_writes_the_settings_and_the_folder(world: World) -> None:
    assert add(world) == 0
    assert world.agents() == [{"id": "codex-a", "tool": "codex", "configDir": str(world.folder("codex-a"))}]
    assert world.folder("codex-a").is_dir()
    before = world.settings_bytes()
    settings = json.loads(before)
    assert settings["schemaVersion"] == 1
    assert settings["channels"] == []
    with pytest.raises(_accounts.AccountError, match="already exists"):
        _accounts.add_subscription(world.home, "codex-a", "codex")
    assert world.settings_bytes() == before


@pytest.mark.integration
def test_local_signin_opens_the_existing_profile_and_prints_a_retry(world: World, capfd: pytest.CaptureFixture[str]) -> None:
    assert add(world) == 0
    data = json.loads(world.settings_bytes())
    data["agents"][0]["command"] = str(world.custom)
    write_settings(world.home, data)
    before = world.settings_bytes()
    capfd.readouterr()

    assert account(world, "signin", "codex-a") == 3

    output = capfd.readouterr()
    assert f"var={world.folder('codex-a')}" in output.out
    assert f"Retry: legion --home '{world.home}' account signin codex-a" in output.err
    assert world.settings_bytes() == before


@pytest.mark.integration
def test_copilot_signin_uses_the_account_environment(world: World, monkeypatch: pytest.MonkeyPatch) -> None:
    assert add(world, "copilot-a", "copilot") == 0
    for name in ("GH_TOKEN", "GITHUB_TOKEN", "COPILOT_GITHUB_TOKEN", "GH_CONFIG_DIR", "COPILOT_HOME"):
        monkeypatch.setenv(name, "inherited fixture")
    real_popen = subprocess.Popen
    seen = []

    def popen(*args: Any, **kwargs: Any) -> Any:
        env = kwargs.get("env")
        if env and env.get("COPILOT_HOME") == str(world.folder("copilot-a")):
            seen.append(True)
            assert all(name not in env for name in ("GH_TOKEN", "GITHUB_TOKEN", "COPILOT_GITHUB_TOKEN"))
            gh_config = Path(env["GH_CONFIG_DIR"])
            assert gh_config.is_dir()
            assert not list(gh_config.iterdir())
        return real_popen(*args, **kwargs)

    monkeypatch.setattr(subprocess, "Popen", popen)
    assert account(world, "signin", "copilot-a") == 3
    assert seen == [True]


@pytest.mark.integration
def test_account_signin_clears_the_pool_and_removal_clears_the_identity_pin(world: World) -> None:
    assert add(world, "copilot-a", "copilot") == 0
    settings = _settings_io.load(world.home)
    [agent] = settings.agents
    worker = resolve_worker(settings, agent.worker)
    identity = ("github.com", "sample-user")
    assert _pool.enroll_identity(world.home, agent, worker, identity)
    _pool.remember(world.home, agent, worker, list(identity), plan=None)
    storage = world.home / ".legion/temp/limits"
    [pin] = (storage / "identity").iterdir()
    [pool] = (storage / "pool").iterdir()
    record = pin.read_bytes()
    assert record == pool.read_bytes()

    assert account(world, "signin", agent.id) == 3
    assert not pool.exists()
    assert pin.read_bytes() == record
    assert account(world, "remove", agent.id) == 0
    assert not pin.exists()


def test_copilot_account_removal_keeps_the_binding_if_the_pin_cannot_be_deleted(world: World) -> None:
    assert add(world, "copilot-a", "copilot") == 0
    settings = _settings_io.load(world.home)
    [agent] = settings.agents
    worker = resolve_worker(settings, agent.worker)
    assert _pool.enroll_identity(world.home, agent, worker, ("github.com", "sample-user"))
    [pin] = (world.home / ".legion/temp/limits/identity").iterdir()
    pin.unlink()
    pin.mkdir()
    before = world.settings_bytes()

    assert account(world, "remove", agent.id) == 1
    assert world.settings_bytes() == before


def test_new_account_without_the_stock_cli_is_refused(world: World, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]) -> None:
    only_on_path(monkeypatch, world.base / "empty")
    assert add(world) == 1
    assert says(capsys) == ("", "codex is not installed; run legion tool install --tool codex\n")
    assert not settings_path(world.home).exists()


@pytest.mark.parametrize(("account_id", "tool_id", "message"), [("Bad id", "codex", "id 'Bad id' must match ^[a-z][a-z0-9-]*$"), ("codex-a", "unknown-tool", "unknown tool 'unknown-tool'")])
def test_an_invalid_first_add_creates_no_settings_folder(world: World, capsys: pytest.CaptureFixture[str], account_id: str, tool_id: str, message: str) -> None:
    assert add(world, account_id, tool_id) == 1
    assert says(capsys) == ("", message + "\n")
    assert not (world.home / ".legion").exists()


@pytest.mark.parametrize("words", [["rename", "codex-a", "codex-b"], ["remove", "codex-a"]])
def test_the_other_verbs_need_settings(world: World, capsys: pytest.CaptureFixture[str], words: list[str]) -> None:
    assert account(world, *words) == 1
    assert says(capsys) == ("", f'No legion settings yet at "{world.home / ".legion/configuration/personalisation.json"}". Run legion account add <tool> to add an account.\n')
    assert list(world.home.iterdir()) == []


@pytest.mark.parametrize(
    ("account_id", "message"),
    [("legion", "'legion' is reserved for an owner command"), ("Invalid_id", "id 'Invalid_id' must match ^[a-z][a-z0-9-]*$"), ("taken", "'taken' is already a command")],
)
def test_ids_that_cannot_name_an_account_are_refused(world: World, capsys: pytest.CaptureFixture[str], account_id: str, message: str) -> None:
    assert add(world, "claude-a", "claude") == 0
    before = world.settings_bytes()
    capsys.readouterr()
    assert add(world, account_id, "codex") == 1
    assert says(capsys) == ("", message + "\n")
    assert world.settings_bytes() == before


def test_repeat_recovers_after_config_folder_creation_failed(world: World, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]) -> None:
    mkdir = Path.mkdir

    def fail_config(path: Path, *args: Any, **kwargs: Any) -> None:
        if path == world.folder("codex-a"):
            raise OSError("fixture config creation failed")
        mkdir(path, *args, **kwargs)

    with monkeypatch.context() as patch:
        patch.setattr(Path, "mkdir", fail_config)
        assert add(world) == 1
    assert says(capsys)[1] == "fixture config creation failed\n"
    [agent] = _settings_io.load(world.home).agents
    _accounts.finish_worker_subscription(world.home, agent)
    assert world.folder("codex-a").is_dir()


@pytest.mark.parametrize("verb", ["rename", "remove"])
def test_failed_account_change_can_be_retried(world: World, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str], verb: str) -> None:
    assert add(world) == 0
    assert add(world, "codex-b") == 0
    bind(world)
    before = world.settings_bytes()
    channels = world.channels()
    words = [verb, "codex-a", *(["codex-new"] if verb == "rename" else [])]
    capsys.readouterr()

    def fail(*_args: Any, **_kwargs: Any) -> None:
        raise OSError("fixture operation failed")

    with monkeypatch.context() as patch:
        patch.setattr(_settings_io, "save_locked", fail)
        assert account(world, *words) == 1
    assert "fixture operation failed" in says(capsys)[1]
    assert world.settings_bytes() == before
    assert account(world, *words) == 0
    assert says(capsys)[1] == ""
    assert world.channels() == channels


def test_remove_validates_remaining_settings(world: World, capsys: pytest.CaptureFixture[str]) -> None:
    assert add(world) == 0
    bind(world)
    data = json.loads(world.settings_bytes())
    data["channels"][0]["kind"] = "unknown-kind"
    write_settings(world.home, data)
    before = world.settings_bytes()
    capsys.readouterr()
    assert account(world, "remove", "codex-a") == 1
    assert "unknown-kind" in says(capsys)[1]
    assert world.settings_bytes() == before


def bind(world: World) -> None:
    profile = world.home / ".legion/guardians/keeper/profile.md"
    profile.parent.mkdir(parents=True)
    profile.write_text("# Keeper", encoding="utf-8")
    assert run(["--home", str(world.home), "channel", "add", "--id", "main", "--kind", "telegram", "--target", "123", "--guardian", "keeper"]) == 0


def test_rename_and_remove_leave_channel_rows_intact(world: World, capsys: pytest.CaptureFixture[str]) -> None:
    assert add(world, "codex-a") == 0
    bind(world)
    channels = world.channels()
    capsys.readouterr()
    assert account(world, "rename", "codex-a", "codex-new") == 0
    assert says(capsys) == (f"Config folder kept at {world.folder('codex-a')}; rename it yourself only if you want to.\n", "")
    assert world.channels() == channels
    assert account(world, "remove", "codex-new") == 0
    assert world.agents() == []
    assert world.channels() == channels


def test_a_repeated_rename_skips(world: World, capsys: pytest.CaptureFixture[str]) -> None:
    assert add(world) == 0
    assert account(world, "rename", "codex-a", "codex-new") == 0
    before = world.settings_bytes()
    capsys.readouterr()
    assert account(world, "rename", "codex-a", "codex-new") == 0
    assert says(capsys) == ("skip: account rename codex-a to codex-new (already done)\n", "")
    assert world.settings_bytes() == before


def test_rename_refusals_change_nothing(world: World, capsys: pytest.CaptureFixture[str]) -> None:
    assert add(world, "codex-a") == 0
    assert add(world, "codex-b") == 0
    before = world.settings_bytes()
    capsys.readouterr()
    for old, new, message in (
        ("codex-a", "codex-b", "account 'codex-b' already exists"),
        ("codex-a", "taken", "'taken' is already a command"),
        ("codex-a", "Bad_id", "id 'Bad_id' must match ^[a-z][a-z0-9-]*$"),
        ("codex-a", "legion", "'legion' is reserved for an owner command"),
        ("nobody", "codex-d", "unknown account 'nobody'"),
    ):
        assert account(world, "rename", old, new) == 1
        assert says(capsys) == ("", message + "\n")
    assert world.settings_bytes() == before


@contextmanager
def watched_lock() -> Iterator[list[str]]:
    events: list[str] = []
    real_lock, real_read, real_save = _settings_io.FileLock, _settings_io._validate.read_text, _settings_io.save_locked
    held = False

    @contextmanager
    def lock(path: str, timeout: int) -> Iterator[None]:
        nonlocal held
        with real_lock(path, timeout=timeout):
            held = True
            try:
                yield
            finally:
                held = False

    def read(path: Path) -> str:
        events.append("read under lock" if held else "read without lock")
        return real_read(path)

    def save(home: Path, settings: Any) -> None:
        events.append("save under lock" if held else "save without lock")
        real_save(home, settings)

    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(_settings_io, "FileLock", lock)
        patch.setattr(_settings_io._validate, "read_text", read)
        patch.setattr(_settings_io, "save_locked", save)
        yield events


@pytest.mark.parametrize("verb", ["add", "rename", "remove"])
def test_every_change_reads_and_writes_the_settings_under_the_writer_lock(world: World, verb: str, capsys: pytest.CaptureFixture[str]) -> None:
    assert add(world, "codex-a") == 0
    with watched_lock() as events:
        if verb == "add":
            assert add(world, "codex-b") == 0
        elif verb == "rename":
            assert account(world, "rename", "codex-a", "codex-b") == 0
        else:
            assert account(world, "remove", "codex-a") == 0
    assert events
    assert all(event.endswith("under lock") for event in events)
    assert "save under lock" in events
    capsys.readouterr()


def test_a_busy_settings_lock_is_one_line_and_changes_nothing(world: World, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch) -> None:
    assert add(world, "codex-a") == 0
    before = world.settings_bytes()
    real_lock = _settings_io.FileLock
    capsys.readouterr()
    with FileLock(str(settings_path(world.home)) + ".lock", timeout=0):

        def immediate(path: str, timeout: int) -> FileLock:
            assert timeout == 30
            return real_lock(path, timeout=0)

        monkeypatch.setattr(_settings_io, "FileLock", immediate)
        assert add(world, "codex-b") == 1
    assert says(capsys) == ("", "legion settings are busy; another legion command is still running\n")
    assert world.settings_bytes() == before
