# The Foundry runner against a fake az and a fake tool; nothing here reaches Azure or starts a real tool.
import contextlib
import json
import os
import signal
import subprocess
import sys
import sysconfig
from collections.abc import Iterator
from pathlib import Path
from types import SimpleNamespace

import pytest
from foundry_fakes import ACCESS_CALL, ENDPOINT, Bench
from launcher_fakes import WINDOWS, agent

from legion.core import _lifetime, _settings_io
from legion.core._home import run_folder, settings_path
from legion.services.accounts import _launch
from legion.services.accounts._account_command import account_command
from legion.services.accounts._launchers import LauncherError
from legion.services.dispatch import _local_run
from legion.services.foundry._az import AzAccessToken
from legion.services.runs._entry import supervise
from waiting import eventually

RUNNER = "import sys; from legion import cli as _cli; _cli.main(sys.argv[1:], prog_name='legion')"


@pytest.fixture
def bench(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Bench:
    return Bench(tmp_path, monkeypatch)


@pytest.mark.integration
def test_claude_child_gets_foundry_environment_and_parent_is_untouched(bench: Bench, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("CLAUDE_CODE_USE_BEDROCK", "1")
    monkeypatch.setenv("CLAUDE_CONFIG_DIR", "parent-config")
    monkeypatch.setenv("VIRTUAL_ENV", sys.prefix)
    monkeypatch.setenv("UV_PROJECT_ENVIRONMENT", sys.prefix)
    parent_path = os.pathsep.join([sysconfig.get_path("scripts"), os.environ["PATH"]])
    monkeypatch.setenv("PATH", parent_path)
    assert _launch.run_account("claude-dev", ["-p", "hi"], bench.home) == 0
    environment = bench.environment("claude")
    assert environment["CLAUDE_CODE_USE_FOUNDRY"] == "1"
    assert environment["ANTHROPIC_FOUNDRY_BASE_URL"] == f"{ENDPOINT}/anthropic"
    assert environment["ANTHROPIC_MODEL"] == "claude-opus-x"
    assert environment["ANTHROPIC_DEFAULT_OPUS_MODEL"] == "claude-opus-x"
    assert "CLAUDE_CODE_USE_BEDROCK" not in environment
    assert "VIRTUAL_ENV" not in environment
    assert "UV_PROJECT_ENVIRONMENT" not in environment
    assert environment["PATH"] == str(bench.bin)
    assert Path(environment["CLAUDE_CONFIG_DIR"]) == bench.home / ".legion" / "agents" / "claude-dev"
    assert bench.calls("claude")[0]["arguments"] == ["-p", "hi"]
    assert os.environ["CLAUDE_CODE_USE_BEDROCK"] == "1"
    assert os.environ["CLAUDE_CONFIG_DIR"] == "parent-config"
    assert os.environ["PATH"] == parent_path


@pytest.mark.integration
def test_codex_child_gets_only_its_config_home_and_arguments_keep_their_boundaries(bench: Bench) -> None:
    assert _launch.run_account("codex-dev", ["-p", "hi there", "a&b"], bench.home) == 0
    environment = bench.environment("codex")
    assert Path(environment["CODEX_HOME"]) == bench.home / ".legion" / "agents" / "codex-dev"
    assert bench.calls("codex")[0]["foundry_names"] == []
    assert bench.calls("codex")[0]["arguments"] == ["-p", "hi there", "a&b"]


@pytest.mark.integration
@pytest.mark.parametrize("code", [0, 3])
def test_copilot_exit_code_passes_and_provider_file_lives_only_while_the_tool_runs(bench: Bench, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str], code: int) -> None:
    monkeypatch.setenv("LEGION_FAKE_EXIT", str(code))
    assert _launch.run_account("copilot-dev", ["--resume"], bench.home) == code
    captured = capsys.readouterr()
    assert "fake-token" not in captured.out + captured.err
    expiry = AzAccessToken.model_validate({"accessToken": "x", "expiresOn": "2026-11-18T18:30:00+00:00"}).expiry().strftime("%H:%M")
    assert f"token valid until {expiry}; after that restart with: legion run --account copilot-dev -- --resume" in captured.out
    environment = bench.environment("copilot")
    assert Path(environment["COPILOT_HOME"]) == bench.home / ".legion" / "agents" / "copilot-dev"
    assert Path(environment["COPILOT_PROVIDERS_CONFIG"]).parent == bench.home / ".legion" / "temp"
    assert not Path(environment["COPILOT_PROVIDERS_CONFIG"]).exists()
    assert bench.temp_files() == []
    seen = bench.calls("copilot")[0]["providers"]
    assert isinstance(seen, str)
    provider = json.loads(seen)
    assert len(provider["providers"]) == 1
    assert provider["providers"][0]["name"] == "legion-foundry"
    assert provider["providers"][0]["type"] == "anthropic"
    assert provider["providers"][0]["baseUrl"] == f"{ENDPOINT}/anthropic"
    assert provider["providers"][0]["bearerToken"] == "fake-token"
    assert provider["providers"][0]["headers"]["anthropic-version"] == "2023-06-01"
    assert len(provider["models"]) == 2
    assert provider["models"][1]["modelId"] == "claude-sonnet-x"
    assert provider["models"][1]["wireModel"] == "claude-sonnet-x"
    assert provider["models"][1]["provider"] == "legion-foundry"


@pytest.mark.integration
def test_exit_code_three_survives_a_real_process_through_the_command_line(bench: Bench, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("LEGION_FAKE_EXIT", "3")
    monkeypatch.setenv("LEGION_HOME", str(bench.home.parent / "different home"))
    arguments = [sys.executable, "-c", RUNNER, "--home", str(bench.home), "run", "--account", "codex-dev", "--", "--flag", "two words"]
    assert subprocess.run(arguments, capture_output=True, text=True, check=False).returncode == 3
    assert bench.calls("codex")[0]["arguments"] == ["--flag", "two words"]
    assert Path(bench.environment("codex")["LEGION_HOME"]) == bench.home


@pytest.mark.integration
def test_token_failure_exits_one_after_one_login_and_starts_no_tool(bench: Bench) -> None:
    bench.answers({ACCESS_CALL: {"exit": 1, "stdout": "fake token denied"}, "login -o none": {"exit": 0}})
    with pytest.raises(ValueError, match="fake token denied"):
        _launch.run_account("claude-dev", [], bench.home)
    assert bench.calls("claude") == []
    assert [call["arguments"] for call in bench.calls("az")].count(["login", "-o", "none"]) == 1
    assert bench.temp_files() == []


def test_missing_tool_names_the_installer(bench: Bench) -> None:
    for path in bench.bin.glob("claude*"):
        path.unlink()
    with pytest.raises(LauncherError, match=r"claude is not installed; run legion tool install --tool claude"):
        _launch.run_account("claude-dev", [], bench.home)


def test_unknown_account_is_refused_before_az(bench: Bench) -> None:
    with pytest.raises(LauncherError, match="unknown account 'x'"):
        _launch.run_account("x", [], bench.home)
    assert bench.calls("az") == []


@pytest.mark.parametrize("failed_start", [False, True])
def test_provider_file_lifetime(bench: Bench, monkeypatch: pytest.MonkeyPatch, failed_start: bool) -> None:
    folder = bench.home / ".legion" / "temp"
    folder.mkdir(parents=True)
    expired = folder / "copilot-providers-100-00000000-0000-0000-0000-000000000001.json"
    fresh = folder / "copilot-providers-4102444800-00000000-0000-0000-0000-000000000002.json"
    for path in (expired, fresh):
        path.write_bytes(b"fixture")

    def start(_line: object, *, env: dict[str, str], **_kwargs: object) -> SimpleNamespace:
        path = Path(env["COPILOT_PROVIDERS_CONFIG"])
        expected = (
            '{"providers":[{"name":"legion-foundry","type":"anthropic",'
            f'"baseUrl":"{ENDPOINT}/anthropic","bearerToken":"fixture",'
            '"headers":{"anthropic-version":"2023-06-01"}}],"models":['
            '{"id":"claude-opus-x","provider":"legion-foundry","modelId":"claude-opus-x","wireModel":"claude-opus-x"},'
            '{"id":"claude-sonnet-x","provider":"legion-foundry","modelId":"claude-sonnet-x","wireModel":"claude-sonnet-x"}]}'
        )
        assert path.read_bytes() == expected.encode("utf-8")
        if failed_start:
            raise OSError("fixture failed to start")
        return SimpleNamespace(pid=2**30, wait=lambda: 0, stdout=None, stderr=None)

    monkeypatch.setattr(_launch.subprocess, "Popen", start)
    token = AzAccessToken.model_validate({"accessToken": "fixture", "expires_on": 4102444800})
    if failed_start:
        with pytest.raises(OSError, match="fixture failed to start"):
            _launch.run_account_result("copilot-dev", ["--version"], bench.home, token_check=lambda: token)
    else:
        assert _launch.run_account_result("copilot-dev", ["--version"], bench.home, token_check=lambda: token).code == 0
    assert bench.temp_files() == [fresh]


@pytest.mark.parametrize("tool", ["claude", "codex"])
def test_foundry_launch_environment(bench: Bench, monkeypatch: pytest.MonkeyPatch, tool: str) -> None:
    def start(_line: object, *, env: dict[str, str], **_kwargs: object) -> SimpleNamespace:
        if tool == "claude":
            assert Path(env["CLAUDE_CONFIG_DIR"]) == bench.home / ".legion/agents/claude-dev"
            assert {name: value for name, value in env.items() if name.startswith("ANTHROPIC_")} == {
                "ANTHROPIC_FOUNDRY_BASE_URL": ENDPOINT + "/anthropic",
                "ANTHROPIC_MODEL": "claude-opus-x",
                "ANTHROPIC_DEFAULT_OPUS_MODEL": "claude-opus-x",
            }
            assert env["CLAUDE_CODE_USE_FOUNDRY"] == "1"
            assert "CLAUDE_CODE_USE_VERTEX" not in env
        else:
            assert Path(env["CODEX_HOME"]) == bench.home / ".legion/agents/codex-dev"
            assert "COPILOT_PROVIDERS_CONFIG" not in env
        return SimpleNamespace(pid=2**30, wait=lambda: 0, stdout=None, stderr=None)

    monkeypatch.setattr(_launch.subprocess, "Popen", start)
    token = AzAccessToken.model_validate({"accessToken": "fixture"})
    inherited = {"ANTHROPIC_DEFAULT_SONNET_MODEL": "fixture", "CLAUDE_CODE_USE_VERTEX": "1"}
    assert _launch.run_account_result(f"{tool}-dev", ["--version"], bench.home, environment=inherited, token_check=lambda: token).code == 0


@pytest.mark.parametrize("failed_start", [False, True])
def test_local_dispatch_removes_provider_file(bench: Bench, monkeypatch: pytest.MonkeyPatch, failed_start: bool) -> None:
    run_token = "a" * 32
    root = run_folder(bench.home) / "local" / run_token
    (root / "repo").mkdir(parents=True)
    (root / "brief.md").touch()
    (root / "launch.json").write_text(json.dumps({"args": [], "stdin": False, "mode": "review", "author": ["Fixture", "fixture@example.invalid"]}), encoding="utf-8")
    provider_paths: list[Path] = []

    @contextlib.contextmanager
    def own(_command: object, *, env: dict[str, str], **_kwargs: object) -> Iterator[SimpleNamespace]:
        path = Path(env["COPILOT_PROVIDERS_CONFIG"])
        assert path.is_file()
        provider_paths.append(path)
        if failed_start:
            raise OSError("fixture failed to start")
        yield SimpleNamespace(poll=lambda: 0)

    monkeypatch.setattr(_lifetime, "own", own)
    monkeypatch.setattr(_lifetime, "end_and_confirm", lambda _owned: True)
    token = AzAccessToken.model_validate({"accessToken": "fixture", "expires_on": 4102444800})
    monkeypatch.setattr(_local_run, "check_token", lambda **_kwargs: token)
    supervise(_local_run._context(bench.home), run_token, "copilot-dev")
    [path] = provider_paths
    assert not path.exists()
    if failed_start:
        assert (root / "unknown").is_file()
    else:
        assert json.loads((root / "result/result.json").read_bytes())["exit"] == 0


def test_provider_sweep_tolerates_another_launch_removing_the_file(bench: Bench, monkeypatch: pytest.MonkeyPatch) -> None:
    folder = bench.home / ".legion" / "temp"
    folder.mkdir(parents=True)
    expired = folder / "copilot-providers-100-00000000-0000-0000-0000-000000000001.json"
    expired.touch()
    original_glob = Path.glob

    def glob(path: Path, pattern: str) -> Iterator[Path]:
        for match in original_glob(path, pattern):
            if match == expired:
                match.unlink()
            yield match

    account = next(agent for agent in _settings_io.load(bench.home).agents if agent.tool == "copilot")
    token = AzAccessToken.model_validate({"accessToken": "fixture", "expires_on": 4102444800})
    with monkeypatch.context() as patch:
        patch.setattr(Path, "glob", glob)
        assert account_command(account, bench.home, token_check=lambda: token).provider_file is not None
    assert not expired.exists()


@pytest.mark.integration
def test_a_subscription_account_runs_without_az(bench: Bench) -> None:
    assert _launch.run_account("subscription", ["-p", "hi"], bench.home) == 0
    assert Path(bench.environment("claude")["CLAUDE_CONFIG_DIR"]) == bench.home / ".legion" / "agents" / "subscription"
    assert bench.calls("az") == []


@pytest.mark.integration
def test_a_tool_that_cannot_start_removes_the_provider_file_and_never_prints_the_token(bench: Bench, capsys: pytest.CaptureFixture[str]) -> None:
    for path in bench.bin.glob("copilot*"):
        path.unlink()
    broken = bench.bin / ("copilot.exe" if WINDOWS else "copilot")
    broken.write_bytes(bytes([0, 1, 2, 3]))
    broken.chmod(0o755)
    with pytest.raises(OSError):
        _launch.run_account("copilot-dev", [], bench.home)
    assert bench.temp_files() == []
    captured = capsys.readouterr()
    assert "token valid until" in captured.out
    assert "fake-token" not in captured.out + captured.err


def test_ctrl_c_ends_the_run_with_130_and_deletes_the_provider_file(bench: Bench, monkeypatch: pytest.MonkeyPatch) -> None:
    if sys.platform == "win32":
        pytest.skip("POSIX signals")
    monkeypatch.setenv("LEGION_FAKE_SLEEP", "30")
    arguments = [sys.executable, "-c", RUNNER, "--home", str(bench.home), "run", "--account", "copilot-dev", "--"]
    runner = subprocess.Popen(arguments, stdout=subprocess.DEVNULL, start_new_session=True)
    # The fake tool publishes grandchild.pid once it runs; that is the readiness marker, no sleeping.
    eventually((bench.logs / "grandchild.pid").is_file, "fake Foundry tool to publish its grandchild PID")
    assert len(bench.temp_files()) == 1
    os.killpg(runner.pid, signal.SIGINT)
    assert runner.wait(timeout=30) == 130
    assert bench.temp_files() == []


# A supervisor that signals only legion's process, not its group, still stops the tool; the provider file goes too.
@pytest.mark.parametrize("number", [signal.SIGINT, signal.SIGTERM] if sys.platform != "win32" else [])
def test_a_signal_sent_to_the_legion_process_reaches_the_tool(bench: Bench, monkeypatch: pytest.MonkeyPatch, number: int) -> None:
    monkeypatch.setenv("LEGION_FAKE_SLEEP", "30")
    arguments = [sys.executable, "-c", RUNNER, "--home", str(bench.home), "run", "--account", "copilot-dev", "--"]
    runner = subprocess.Popen(arguments, stdout=subprocess.DEVNULL, start_new_session=True)
    eventually((bench.logs / "grandchild.pid").is_file, "fake Foundry tool to publish its grandchild PID")
    try:
        os.kill(runner.pid, number)
        assert runner.wait(timeout=30) == 128 + number
        assert bench.temp_files() == []
    finally:
        # Only the tool is signalled, so its sleeping grandchild is ended here by its own pid.
        with contextlib.suppress(ProcessLookupError):
            os.kill(int((bench.logs / "grandchild.pid").read_text(encoding="utf-8")), signal.SIGTERM)


def test_a_tool_killed_by_a_signal_is_reported_as_a_shell_would(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    account = agent("codex-a", tmp_path / "config", command=sys.executable)
    settings = settings_path(tmp_path)
    settings.parent.mkdir(parents=True)
    settings.write_text(json.dumps({"schemaVersion": 1, "agents": [account.model_dump(by_alias=True, exclude_none=True)], "channels": []}), encoding="utf-8")
    monkeypatch.setattr(_launch, "sys", SimpleNamespace(platform="linux", stdout=sys.stdout, stderr=sys.stderr))
    monkeypatch.setattr(_launch.subprocess, "Popen", lambda *_args, **_kwargs: SimpleNamespace(pid=2**30, wait=lambda: -signal.SIGINT, stdout=None, stderr=None))
    assert _launch.run_account("codex-a", [], tmp_path) == 130
