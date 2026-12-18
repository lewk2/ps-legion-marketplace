# One account launch for every caller: the program, its config folder and arguments, against fake CLIs only.
import io
import json
import os
import shutil
import subprocess
import sys
from pathlib import Path
from typing import Any
from unittest.mock import Mock

import psutil
import pytest
from app_fakes import make_link
from cli_runner import run
from foundry_fakes import Bench
from launcher_fakes import (
    WINDOWS,
    agent,
    fake_cli,
    only_on_path,
    python_cli,
    recording_cli,
    shipped_tool,
)
from legion.core import _home, _stop_event, _validate
from legion.core._context import clean_context_folders
from legion.core._launch_record import launch_path, publish_launch
from legion.core._lease_record import lease_path
from legion.core._settings_models import Agent, PersonalisationSettings
from legion.services.accounts import _launch
from legion.services.accounts._account_command import account_command
from legion.services.accounts._launch import run_account
from legion.services.channels._overseer import Launch, start_launch
from legion.services.foundry._az import AzAccessToken
from legion.services.repository import _lease
from settings_fakes import save_settings
from waiting import eventually

RUNNER = "import sys; from legion import cli as _cli; _cli.main(sys.argv[1:], prog_name='legion')"
ENDPOINT = "https://res-a.cognitiveservices.azure.com"
UPDATE_STOP = "legion: stopped for an update; continue from the handoff afterwards"


def save_agents(home: Path, *agents: Agent) -> None:
    save_settings(home, PersonalisationSettings.model_validate({"schemaVersion": 1, "agents": [item.model_dump(by_alias=True, exclude_none=True) for item in agents], "channels": []}))


def guardian_launch(repo: Path, account: str, arguments: list[str]) -> Launch:
    git = shutil.which("git")
    assert git
    subprocess.run([git, "init", "--quiet", str(repo)], check=True)
    for name in _home.REQUIRED_FILES:
        (repo / ".legion" / name).parent.mkdir(parents=True, exist_ok=True)
        (repo / ".legion" / name).write_text('{"schemaVersion":1}' if name.endswith(".json") else "", encoding="utf-8")
    (repo / ".legion/guardian").write_text("fixture-guardian\n", encoding="utf-8")
    _home.create_guardian(repo, "fixture-guardian", "# Fixture\n")
    return Launch(account=account, home=str(repo), arguments=arguments, guardian="fixture-guardian")


def test_guardian_launcher_warns_about_size_and_cleans_orphaned_context(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    save_agents(tmp_path, agent("claude-a", tmp_path / "config", tool_id="claude", command=getattr(sys, "_base_executable", sys.executable)))
    launch = guardian_launch(tmp_path, "claude-a", ["-c", "pass"])
    profile = _home.guardian_profile(tmp_path, launch.guardian)
    profile.write_text("x" * (49 * 1024), encoding="utf-8")
    run_folder = _home.run_folder(tmp_path)
    orphan = run_folder / (("a" * 32) + ".context")
    active = run_folder / (("b" * 32) + ".context")
    for folder in (orphan, active):
        folder.mkdir(parents=True)
        (folder / "pack.md").touch()
    active.with_suffix(".launch").touch()

    assert start_launch(tmp_path, launch, in_place=True) == 0
    output = capsys.readouterr().out
    assert "Legion context is " in output
    assert "Your parts: profile.md 49 KiB." in output
    assert not orphan.exists()
    assert (active / "pack.md").is_file()
    assert not (run_folder / f"{launch.launch_id}.context").exists()


@pytest.mark.parametrize("case", ["linked folder", "invalid launch ID", "unreadable receipt"])
def test_context_cleanup_keeps_folders_without_proof_of_an_orphan(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, case: str) -> None:
    root = _home.run_folder(tmp_path)
    root.mkdir(parents=True)
    folder = root / ("invalid.context" if case == "invalid launch ID" else f"{'a' * 32}.context")
    if case == "linked folder":
        target = tmp_path / "target"
        target.mkdir()
        make_link(folder, target)
    else:
        folder.mkdir()
    (folder / "pack.md").touch()
    if case == "unreadable receipt":
        lstat = Path.lstat

        def deny_receipt(path: Path) -> os.stat_result:
            if path == folder.with_suffix(".launch"):
                raise PermissionError(path)
            return lstat(path)

        monkeypatch.setattr(Path, "lstat", deny_receipt)
    clean_context_folders(tmp_path)
    assert (folder / "pack.md").is_file()


@pytest.mark.parametrize("before_receivers", [True, False], ids=["before_receivers", "between_receivers_and_popen"])
@pytest.mark.integration
def test_global_stop_before_guardian_spawn(tmp_path: Path, capfd: pytest.CaptureFixture[str], before_receivers: bool) -> None:
    record = tmp_path / "started.json"
    tool = recording_cli(tmp_path / "bin", record)
    save_agents(tmp_path, agent("claude-a", tmp_path / "config", "claude", str(tool)))
    launch_id = "a" * 32
    publish_launch(launch_path(tmp_path, launch_id), "claude", "claude-a", guardian="fixture-guardian", repo=tmp_path, channel="")
    calls: list[bool] = []

    def start_receivers(_environment: dict[str, str]) -> None:
        calls.append(True)
        _stop_event.raise_stop(tmp_path)

    if before_receivers:
        _stop_event.raise_stop(tmp_path)
    code = run_account("claude-a", [], tmp_path, guardian="fixture-guardian", launch_id=launch_id, before_start=start_receivers)
    assert code == 0
    assert calls == ([] if before_receivers else [True])
    assert not record.exists()
    captured = capfd.readouterr()
    assert captured.out == ""
    assert captured.err.splitlines() == [UPDATE_STOP]


# The fake CLI prints var=<config folder> and arg=<word> lines; cmd.exe keeps the quotes of echo.
def readout(output: str) -> list[str]:
    return [line.strip('"') for line in output.splitlines()]


@pytest.fixture
def stock(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    command = fake_cli(tmp_path / "stock bin", "codex")
    only_on_path(monkeypatch, command.parent)
    return command


@pytest.mark.usefixtures("stock")
def test_account_command_uses_custom_command(tmp_path: Path) -> None:
    custom = fake_cli(tmp_path / "custom", "my-codex")
    command = account_command(agent("codex-a", tmp_path / "config", command=str(custom)), tmp_path)
    assert command.program == custom
    assert command.words(["--version"]) == [str(custom), "--version"]
    assert command.set_env == {"CODEX_HOME": str(tmp_path / "config"), "LEGION_HOME": str(tmp_path), "TELEGRAM_STATE_DIR": str(tmp_path / ".legion/channels/telegram/.none")}


def test_account_command_stock_when_unset(tmp_path: Path, stock: Path) -> None:
    command = account_command(agent("codex-a", tmp_path / "config"), tmp_path)
    assert command.program == stock
    assert command.prefix == []
    assert command.provider_file is None


@pytest.mark.parametrize(("tool", "config_env"), [("copilot", "COPILOT_HOME"), ("claude", "CLAUDE_CONFIG_DIR"), ("codex", "CODEX_HOME")])
def test_account_environment_uses_only_the_selected_login(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, tool: str, config_env: str) -> None:
    entry, account, plugin = shipped_tool(tool, tmp_path, monkeypatch)
    command = account_command(account, tmp_path)
    assert entry.config_env == config_env
    assert (plugin / "skills" / f"legion-{tool}" / "tool.json").is_file()
    assert command.program.parent == tmp_path / "bin"
    inherited = {
        "GH_TOKEN": "fixture",
        "GITHUB_TOKEN": "fixture",
        "COPILOT_GITHUB_TOKEN": "fixture",
        "copilot_home": "inherited",
        "GITHUB_ACTIONS": "true",
        "gitHUB_debug": "fixture",
        "gh_config_dir": "inherited",
        "AnThRoPiC_API_KEY": "fixture",
        "openai_api_key": "fixture",
        "CoDeX_THREAD_ID": "fixture",
        "claudecode": "fixture",
        "KEEP": "yes",
    }
    environment = command.environment(inherited)
    assert environment[config_env] == account.config_dir
    assert environment["KEEP"] == "yes"
    assert {"copilot_home", "CoDeX_THREAD_ID", "claudecode"}.isdisjoint(environment)
    if tool == "copilot":
        assert {"GH_TOKEN", "GITHUB_TOKEN", "COPILOT_GITHUB_TOKEN", "GITHUB_ACTIONS", "gitHUB_debug", "gh_config_dir"}.isdisjoint(environment)
        gh_config = Path(environment["GH_CONFIG_DIR"])
        assert gh_config.is_dir()
        assert not list(gh_config.iterdir())
    else:
        assert environment["GITHUB_ACTIONS"] == "true"
        assert environment["GH_TOKEN"] == inherited["GH_TOKEN"]
        own_key = "AnThRoPiC_API_KEY" if tool == "claude" else "openai_api_key"
        assert own_key not in environment


@pytest.mark.parametrize("tool", ["claude", "codex"])
def test_host_launch_keeps_the_owners_github_cli_config(tmp_path: Path, tool: str) -> None:
    program = fake_cli(tmp_path / "bin", tool)
    command = account_command(agent("sample-account", tmp_path / "profile", tool, str(program)), tmp_path)
    owner_config = str(tmp_path / "owner-gh")
    assert command.environment({"GH_CONFIG_DIR": owner_config})["GH_CONFIG_DIR"] == owner_config


def test_host_launch_keeps_the_owners_telemetry_setting(tmp_path: Path) -> None:
    program = fake_cli(tmp_path / "bin", "claude")
    command = account_command(agent("sample-account", tmp_path / "profile", "claude", str(program)), tmp_path)
    assert command.environment({"DISABLE_TELEMETRY": "0"})["DISABLE_TELEMETRY"] == "0"


def test_claude_launch_keeps_the_owners_git_bash_path(tmp_path: Path) -> None:
    program = fake_cli(tmp_path / "bin", "claude")
    command = account_command(agent("sample-account", tmp_path / "profile", "claude", str(program)), tmp_path)
    bash = str(tmp_path / "shell")
    assert command.environment({"CLAUDE_CODE_GIT_BASH_PATH": bash})["CLAUDE_CODE_GIT_BASH_PATH"] == bash


def test_account_command_foundry_sets_provider_env(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    claude = fake_cli(tmp_path / "stock bin", "claude", "CLAUDE_CONFIG_DIR")
    only_on_path(monkeypatch, claude.parent)
    provider = {"kind": "foundry", "endpoint": ENDPOINT, "default": "claude-opus-x", "deployments": [{"name": "claude-opus-x", "alias": "opus"}]}
    foundry = Agent.model_validate({"id": "claude-dev", "tool": "claude", "configDir": "~/claude-dev", "provider": provider})
    token = AzAccessToken.model_validate({"accessToken": "fake-token", "expiresOn": "2026-11-18T18:30:00+00:00"})
    command = account_command(foundry, tmp_path, token_check=lambda: token)
    assert command.program == claude
    assert command.set_env["CLAUDE_CODE_USE_FOUNDRY"] == "1"
    assert command.set_env["ANTHROPIC_FOUNDRY_BASE_URL"] == f"{ENDPOINT}/anthropic"
    assert command.set_env["ANTHROPIC_DEFAULT_OPUS_MODEL"] == "claude-opus-x"
    assert Path(command.set_env["CLAUDE_CONFIG_DIR"]) == tmp_path / "claude-dev"
    assert command.set_env["LEGION_HOME"] == str(tmp_path)
    assert "CLAUDE_CODE_USE_BEDROCK" in command.clear_env


@pytest.mark.usefixtures("stock")
def test_environment_drops_legions_own_virtual_environment_and_keeps_the_callers(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("VIRTUAL_ENV", sys.prefix)
    monkeypatch.setenv("CODEX_HOME", "parent folder")
    command = account_command(agent("codex-a", tmp_path / "config"), tmp_path)
    environment = command.environment()
    assert "VIRTUAL_ENV" not in environment
    assert environment["CODEX_HOME"] == str(tmp_path / "config")
    assert command.environment({"OWN": "1"}) == {"OWN": "1", **command.set_env}


def test_fixture_descriptor_with_unrelated_variable_names_is_stripped_even_when_not_selected(stock: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    skills = tmp_path / "plugin/skills"
    shutil.copytree(_validate.PLUGIN_ROOT / "skills", skills)
    shutil.copyfile(_validate.PLUGIN_ROOT / "tools.json", skills.parent / "tools.json")
    fixture = Path(__file__).resolve().parents[2] / "fixtures/channels/legion-fixture-renamed"
    shutil.copytree(fixture, skills / fixture.name)
    descriptor = skills / fixture.name / "references/tools/claude.md"
    text = descriptor.read_text(encoding="utf-8")
    descriptor.write_text(text.replace('"remove": []', '"remove": ["OTHER_RECEIVER_SECRET"]'), encoding="utf-8")
    monkeypatch.setattr(_validate, "PLUGIN_ROOT", skills.parent)

    command = account_command(agent("codex-a", tmp_path / "config", command=str(stock)), tmp_path)
    environment = command.environment({"fixture_CLAUDE_dir": "decoy", "fixture_codex_dir": "decoy", "other_RECEIVER_secret": "decoy", "KEEP": "yes"})
    assert environment == {
        "FIXTURE_CODEX_DIR": str(tmp_path / ".legion/channels/fixture-renamed/.none"),
        "TELEGRAM_STATE_DIR": str(tmp_path / ".legion/channels/telegram/.none"),
        "CODEX_HOME": str(tmp_path / "config"),
        "LEGION_HOME": str(tmp_path),
        "KEEP": "yes",
    }


@pytest.mark.parametrize("member", [False, True])
@pytest.mark.integration
def test_every_launch_path_strips_all_descriptor_state_names_case_insensitively(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capfd: pytest.CaptureFixture[str], member: bool) -> None:
    fake = tmp_path / "record.py"
    fake.write_text(
        "import json, os, sys\nprint(json.dumps([os.environ.get('TELEGRAM_STATE_DIR'), any(key.upper() == 'TELEGRAM_BOT_TOKEN' for key in os.environ), sys.argv[1:]]))",
        encoding="utf-8",
    )
    save_agents(tmp_path, agent("codex-a", tmp_path / "config", command=sys.executable))
    monkeypatch.setenv("TELEGRAM_STATE_DIR", str(tmp_path / "decoy"))
    monkeypatch.setenv("telegram_bot_token", "123:decoy")
    if member:
        monkeypatch.setenv("LEGION_ROLE", "member")
    assert run(["--home", str(tmp_path), "run", "--account", "codex-a", "--", str(fake), "--version"]) == 0
    assert json.loads(capfd.readouterr().out) == [str(tmp_path / ".legion/channels/telegram/.none"), False, ["--version"]]


def test_contaminated_none_folder_refuses_and_keeps_its_files(stock: Path, tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    save_agents(tmp_path, agent("codex-a", tmp_path / "config", command=str(stock)))
    folder = tmp_path / ".legion/channels/telegram/.none"
    folder.mkdir(parents=True)
    decoy = folder / ".env"
    decoy.write_text("TELEGRAM_BOT_TOKEN=123:decoy", encoding="utf-8")
    outside = tmp_path / "outside"
    outside.write_text("keep", encoding="utf-8")
    assert run(["--home", str(tmp_path), "run", "--account", "codex-a", "--version"]) == 1
    captured = capsys.readouterr()
    assert f"{folder} must be empty; move its files out by hand" in captured.err
    assert captured.out == ""
    assert decoy.read_text(encoding="utf-8") == "TELEGRAM_BOT_TOKEN=123:decoy"
    assert outside.read_text(encoding="utf-8") == "keep"


@pytest.mark.parametrize("item", ["channel", "token", "none"])
def test_linked_channel_folder_none_folder_or_token_file_refuses_before_start(tmp_path: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch, item: str) -> None:
    real_which = shutil.which
    monkeypatch.setattr(shutil, "which", lambda name: None if name == "wt" else real_which(name))
    fake = fake_cli(tmp_path / "bin", "claude", "CLAUDE_CONFIG_DIR")
    launch = guardian_launch(tmp_path, "claude-a", ["--version"])
    binding = {"id": "main", "kind": "telegram", "guardian": launch.guardian, "target": "42"}
    configured = Agent.model_validate({"id": "claude-a", "tool": "claude", "configDir": "~/config", "command": str(fake)})
    save_settings(tmp_path, PersonalisationSettings.model_validate({"schemaVersion": 1, "agents": [configured], "channels": [binding]}))
    parent = tmp_path / ".legion/channels/telegram"
    parent.mkdir(parents=True)
    outside = tmp_path / "outside"
    outside.mkdir()
    token = outside / ".env"
    token.touch()
    try:
        if item == "token":
            (parent / "main").mkdir()
            (parent / "main/.env").symlink_to(token)
        else:
            make_link(parent / ("main" if item == "channel" else ".none"), outside)
    except OSError as error:
        pytest.skip(f"symlinks unavailable: {error}")
    args = ["--home", str(tmp_path), "--repo", str(tmp_path), "--account", "claude-a"]
    if item == "none":
        args += ["--no-channel"]
    assert run(args) == 1
    output = capsys.readouterr()
    assert "link" in output.err
    assert "arg=--version" not in output.out
    assert list(outside.iterdir()) == [token]


@pytest.mark.usefixtures("stock")
@pytest.mark.integration
def test_launch_target_with_spaces(tmp_path: Path, capfd: pytest.CaptureFixture[str]) -> None:
    home = tmp_path / "owner home & 100%"
    custom = fake_cli(tmp_path / "program folder", "my codex")
    save_agents(home, agent("codex-a", home / "config folder", command=str(custom)))
    assert run_account("codex-a", ["two words", "a&b"], home) == 3
    assert readout(capfd.readouterr().out) == [f"var={home / 'config folder'}", "arg=two words", "arg=a&b"]


# Every kind of program gets its arguments literally, the config variable set and its exit code passed on.
@pytest.mark.parametrize("kind", ["cli", "exe", "ps1"])
@pytest.mark.integration
def test_run_account_forwards_arguments_and_exit_code(tmp_path: Path, stock: Path, kind: str, pwsh_path: Path, monkeypatch: pytest.MonkeyPatch, capfd: pytest.CaptureFixture[str]) -> None:
    folder = tmp_path / "account folder"
    arguments = ["first", "two words"]
    if kind == "exe":
        script = python_cli(tmp_path / "py")
        command, arguments = Path(sys.executable), [str(script), *arguments]
    elif kind == "ps1":
        command = tmp_path / "prompt folder" / "worker prompt.ps1"
        command.parent.mkdir()
        command.write_text('Write-Output ("var=" + $env:CODEX_HOME)\nforeach ($word in $args) { Write-Output ("arg=" + $word) }\nexit 3\n', encoding="utf-8")
        only_on_path(monkeypatch, stock.parent, pwsh_path.parent)
        arguments = ["-Worker", "--prompt", str(tmp_path / "prompt folder" / "task prompt.txt"), "--allow-all-tools", *arguments]
    else:
        command = stock
    save_agents(tmp_path, agent("codex-a", folder, command=str(command)))
    assert run_account("codex-a", arguments, tmp_path) == 3
    lines = readout(capfd.readouterr().out)
    assert lines[0] == f"var={folder}"
    expected = arguments[1:] if kind == "exe" else arguments
    assert lines[1:] == [f"arg={word}" for word in expected]


@pytest.mark.usefixtures("stock")
@pytest.mark.integration
def test_run_account_passes_its_home_to_the_host(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capfd: pytest.CaptureFixture[str]) -> None:
    script = tmp_path / "read_home.py"
    script.write_text('import os\nprint(os.environ["LEGION_HOME"])\n', encoding="utf-8")
    monkeypatch.setenv("LEGION_HOME", str(tmp_path / "other home"))
    home = tmp_path / "home"
    save_agents(home, agent("codex-a", home / "config", command=sys.executable))
    assert run_account("codex-a", [str(script)], home) == 0
    assert Path(capfd.readouterr().out.strip()) == home


@pytest.mark.usefixtures("stock")
@pytest.mark.integration
def test_codex_launch_passes_the_launch_id_to_its_mcp_server(tmp_path: Path, capfd: pytest.CaptureFixture[str]) -> None:
    launch_id = "a" * 32
    command = fake_cli(tmp_path / "bin", "fake-codex", "LEGION_LAUNCH_ID")
    save_agents(tmp_path, agent("codex-a", tmp_path / "config", command=str(command)))
    assert run_account("codex-a", [], tmp_path, launch_id=launch_id) == 3
    output = capfd.readouterr().out.replace('"', "").splitlines()
    assert f"arg=mcp_servers.legion.env.LEGION_LAUNCH_ID={launch_id}" in output
    assert "arg=mcp_servers.legion.command=legion" in output
    assert "arg=mcp_servers.legion.args=[mcp]" in output


@pytest.mark.skipif(not WINDOWS, reason="cmd.exe syntax in a .cmd program's path")
@pytest.mark.usefixtures("stock")
@pytest.mark.integration
def test_batch_program_keeps_percent_and_bang_paths(tmp_path: Path, capfd: pytest.CaptureFixture[str]) -> None:
    home = tmp_path / "owner! root"
    command = fake_cli(tmp_path / "%TEMP% ! target", "fake")
    folder = home / "%TEMP% ! config"
    save_agents(home, agent("codex-a", folder, command=str(command)))
    assert run_account("codex-a", ["first", "two words"], home) == 3
    assert readout(capfd.readouterr().out) == [f"var={folder}", "arg=first", "arg=two words"]


# Every character cmd.exe treats as syntax reaches a .cmd or .bat program literally, in the arguments as well.
@pytest.mark.skipif(not WINDOWS, reason="batch programs run on Windows only")
@pytest.mark.parametrize("suffix", [".cmd", ".bat"])
@pytest.mark.integration
def test_batch_program_receives_cmd_syntax_arguments_literally(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, suffix: str) -> None:
    record, out = tmp_path / "record.py", tmp_path / "argv.json"
    record.write_text("import json, os, sys\nopen(os.environ['ARGV_OUT'], 'w', encoding='utf-8').write(json.dumps(sys.argv[1:]))\n", encoding="utf-8")
    program = tmp_path / f"fake{suffix}"
    program.write_text(f'@"{sys.executable}" "{record}" %*\r\n', encoding="utf-8", newline="")
    save_agents(tmp_path, agent("codex-a", tmp_path / "config", command=str(program)))
    monkeypatch.setenv("ARGV_OUT", str(out))
    words = ["100%", "%PATH%", "bang!", "!PATH!", "caret^", "a^^b", 'say "hi"', '"quoted"', "back\\", 'end\\"', "a&b|c<d>e", "two words", ""]
    assert run_account("codex-a", words, tmp_path) == 0
    assert json.loads(out.read_text(encoding="utf-8")) == words


# The command line member dispatch uses: legion run --account <id> -- <tool arguments>, exit code kept.
@pytest.mark.usefixtures("stock")
@pytest.mark.integration
def test_cli_run_reaches_the_account_program_with_its_folder(tmp_path: Path) -> None:
    home = tmp_path / "home with spaces"
    save_agents(home, agent("codex-a", home / "config"))
    arguments = [sys.executable, "-c", RUNNER, "--home", str(home), "run", "--account", "codex-a", "--", "--version", "two words"]
    result = subprocess.run(arguments, capture_output=True, text=True, check=False)
    assert result.returncode == 3, result.stderr
    assert readout(result.stdout) == [f"var={home / 'config'}", "arg=--version", "arg=two words"]


@pytest.mark.usefixtures("stock")
def test_cli_run_reports_an_unknown_account(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    save_agents(tmp_path, agent("codex-a", tmp_path / "config"))
    assert run(["--home", str(tmp_path), "run", "--account", "nobody", "--", "x"]) == 1
    assert capsys.readouterr().err.strip() == "unknown account 'nobody'"


@pytest.mark.usefixtures("stock")
def test_cli_run_refuses_a_remote_account(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    settings = {"schemaVersion": 1, "agents": [{"id": "codex-remote", "tool": "codex", "worker": "build-box"}], "channels": [], "workers": [{"id": "build-box", "identity": "5b1e" * 8}]}
    save_settings(tmp_path, PersonalisationSettings.model_validate(settings))
    assert run(["--home", str(tmp_path), "run", "--account", "codex-remote", "--", "x"]) == 1
    assert capsys.readouterr().err.strip() == "account codex-remote runs on worker build-box; only accounts on this machine lead or run directly."


@pytest.mark.integration
def test_empty_account_run_registers_fresh_launches_and_clears_members(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    save_agents(tmp_path, agent("claude-a", tmp_path / "config", tool_id="claude", command=getattr(sys, "_base_executable", sys.executable)))
    monkeypatch.setenv("LEGION_LAUNCH_ID", "inherited")
    command = [sys.executable, "-c", RUNNER, "--home", str(tmp_path), "run", "--account", "claude-a", "--"]
    script = f"""
import json, os, subprocess, sys
from pathlib import Path
launch_id = os.environ.get('LEGION_LAUNCH_ID', 'missing')
print(launch_id, flush=True)
if launch_id not in ('missing', 'inherited'):
    receipt = Path({str(tmp_path)!r}) / '.legion/run' / f'{{launch_id}}.launch'
    record = json.loads(receipt.read_text(encoding='utf-8'))
    assert record == {{'launchId': launch_id, 'tool': 'claude', 'account': 'claude-a'}}
    result = subprocess.run([{sys.executable!r}, '-c', {RUNNER!r}, 'lease', 'take', '--repo', {str(tmp_path)!r}], capture_output=True, text=True)
    assert (result.returncode, result.stdout, result.stderr) == (1, '', 'open this repository with legion\\n'), result
"""
    first, second = [subprocess.check_output(command, input=script, text=True, timeout=20).splitlines()[0] for _ in range(2)]
    assert first not in ("inherited", "missing", "")
    assert second not in ("inherited", "missing", "", first)
    assert not lease_path(tmp_path).exists()
    monkeypatch.setenv("LEGION_ROLE", "member")
    assert subprocess.check_output(command, input=script, text=True, timeout=20).strip() == "missing"


def test_interactive_codex_account_run_binds_shell_and_mcp(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    account = "fixture-launch-account"
    save_agents(tmp_path, agent(account, tmp_path / "config", command=sys.executable))
    child = Mock(pid=2**30)
    child.wait.return_value = 0
    child.stdout = child.stderr = None
    start = Mock(return_value=child)
    monkeypatch.setattr(subprocess, "Popen", start)
    launch_id = "a" * 32

    assert run_account(account, ["resume"], tmp_path, environment={}, launch_id=launch_id) == 0

    identity = json.dumps(launch_id)
    home = json.dumps(str(tmp_path), ensure_ascii=False)
    assert start.call_args.args[0][1:] == [
        "-c",
        f"shell_environment_policy.set.LEGION_LAUNCH_ID={identity}",
        "-c",
        f"shell_environment_policy.set.LEGION_HOME={home}",
        "-c",
        'mcp_servers.legion.command="legion"',
        "-c",
        'mcp_servers.legion.args=["mcp"]',
        "-c",
        f"mcp_servers.legion.env.LEGION_LAUNCH_ID={identity}",
        "-c",
        f"mcp_servers.legion.env.LEGION_HOME={home}",
        "resume",
    ]


@pytest.mark.parametrize("arguments", [["unknown-mode"], ["--config", "test=true", "app-server"], ["mcp-server"], ["exec", "task"], ["resume", "--help"]])
def test_noninteractive_codex_account_run_clears_launch_id(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, arguments: list[str]) -> None:
    python_account(tmp_path)
    monkeypatch.setenv("LEGION_LAUNCH_ID", "inherited")
    child = Mock(pid=2**30, stdout=io.BytesIO(), stderr=io.BytesIO())
    child.wait.return_value = 3
    start = Mock(return_value=child)
    monkeypatch.setattr(subprocess, "Popen", start)

    assert run_account("codex-a", arguments, tmp_path) == 3

    assert start.call_args.args[0][1:] == arguments
    assert "LEGION_LAUNCH_ID" not in start.call_args.kwargs["env"]
    assert start.call_args.kwargs["env"]["CODEX_HOME"] == str(tmp_path / "config")


def test_print_guardian_launch_has_no_receipt(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    account = "fixture-launch-account"
    save_agents(tmp_path, agent(account, tmp_path / "config", tool_id="claude", command=sys.executable))
    launch = guardian_launch(tmp_path, account, ["--print"])
    receipt = launch_path(tmp_path, launch.launch_id)
    child = Mock(pid=2**30, stdout=None, stderr=None)
    child.wait.return_value = 0

    real_popen = subprocess.Popen

    def start(words: list[str], **kwargs: Any) -> object:
        if words[1:] != ["--print"]:
            return real_popen(words, **kwargs)
        assert "LEGION_LAUNCH_ID" not in kwargs["env"]
        assert not receipt.exists()
        return child

    monkeypatch.setattr(subprocess, "Popen", start)
    assert start_launch(tmp_path, launch, in_place=True) == 0


@pytest.mark.integration
def test_lease_persists_after_the_launcher_exits(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capfd: pytest.CaptureFixture[str], pwsh_path: Path) -> None:
    script = tmp_path / "fake-client.ps1"
    runner = RUNNER.replace("'", "''")
    script.write_text(
        f"& '{sys.executable}' -c '{runner}' lease take --repo '{tmp_path}'\nif ($LASTEXITCODE) {{ exit $LASTEXITCODE }}\n$env:LEGION_LAUNCH_ID\n",
        encoding="utf-8",
    )
    git = shutil.which("git")
    assert git
    launch = guardian_launch(tmp_path, "claude-a", [])
    only_on_path(monkeypatch, pwsh_path.parent, Path(git).parent)
    save_agents(tmp_path, agent("claude-a", tmp_path / "config", tool_id="claude", command=str(script)))
    assert start_launch(tmp_path, launch, in_place=True) == 0
    assert _lease.state(tmp_path).state == "other"
    output = capfd.readouterr().out.splitlines()
    assert output[0] == "lease taken"
    assert output[1].startswith("legion: read ")
    monkeypatch.setenv("LEGION_LAUNCH_ID", output[2])
    assert _lease.release(tmp_path) == "lease released"


def test_help_lists_run_but_not_foundry(capsys: pytest.CaptureFixture[str]) -> None:
    assert run(["--help"]) == 0
    lines = [line for line in capsys.readouterr().out.split("Commands:")[1].splitlines() if line.strip()]
    verbs = [line.split()[0] for line in lines]
    assert "run" in verbs
    assert "Run an account's tool" in lines[verbs.index("run")]
    assert "foundry" not in verbs
    assert "account" in verbs


# A real program the wrapper starts: the base interpreter (a venv's python.exe on Windows starts the real one as a child).
def python_account(home: Path) -> None:
    save_agents(home, agent("codex-a", home / "config", command=getattr(sys, "_base_executable", sys.executable)))


def start_wrapper(home: Path, code: str, *, stdin: int | None = None) -> subprocess.Popen[str]:
    arguments = [sys.executable, "-c", RUNNER, "--home", str(home), "run", "--account", "codex-a", "--", "-c", code]
    return subprocess.Popen(arguments, stdin=stdin, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)


@pytest.mark.integration
def test_limits_counts_only_live_members(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]) -> None:
    python_account(tmp_path)
    monkeypatch.setenv("LEGION_ROLE", "member")
    with start_wrapper(tmp_path, "pass") as finished:
        finished.communicate(timeout=30)
    code = "import sys; print('ready', flush=True); sys.stdin.read()"
    with start_wrapper(tmp_path, code, stdin=subprocess.PIPE) as first, start_wrapper(tmp_path, code, stdin=subprocess.PIPE) as second:
        try:
            for wrapper in (first, second):
                assert wrapper.stdout is not None
                assert wrapper.stdout.readline() == "ready\n"
            folder = tmp_path / ".legion" / "run"
            (folder / f"{finished.pid}.pid").write_text(f"{finished.pid}\ncodex\ncodex-a\nmember\n", encoding="utf-8")
            assert run(["--home", str(tmp_path), "limits", "--id", "codex-a", "--json"]) == 0
            [account] = json.loads(capsys.readouterr().out)
            assert account["running"] == 2
        finally:
            for wrapper in (first, second):
                wrapper.communicate(timeout=30)


@pytest.mark.parametrize("explicit_home", [False, True])
@pytest.mark.integration
def test_lease_take_uses_the_launchers_account_and_tool(tmp_path: Path, explicit_home: bool, capfd: pytest.CaptureFixture[str]) -> None:
    save_agents(tmp_path, agent("codex-a", tmp_path / "config", tool_id="claude", command=getattr(sys, "_base_executable", sys.executable)))
    home_option = ["--home", str(tmp_path)] if explicit_home else []
    code = f"""
import json, os, shlex, subprocess, sys
from pathlib import Path
launch_id = os.environ['LEGION_LAUNCH_ID']
receipt = json.loads((Path({str(tmp_path)!r}) / '.legion/run' / f'{{launch_id}}.launch').read_text(encoding='utf-8'))
assert receipt['guardian'] == 'fixture-guardian', receipt
assert Path(receipt['repo']) == Path.cwd().resolve(), receipt
if {explicit_home!r}:
    os.environ['LEGION_HOME'] = {str(tmp_path / "other-home")!r}
command = [
    {sys.executable!r}, '-c', {RUNNER!r}, *{home_option!r}, 'lease', 'take',
]
words = subprocess.list2cmdline(command) if sys.platform == 'win32' else shlex.join(command)
raise SystemExit(subprocess.call(words, shell=True, cwd={str(tmp_path)!r}, timeout=20))
"""
    launch = guardian_launch(tmp_path, "codex-a", ["-c", code])
    assert start_launch(tmp_path, launch, in_place=True) == 0
    result, pointer = capfd.readouterr().out.splitlines()
    assert result == "lease taken"
    assert pointer.startswith("legion: read ")
    lease = json.loads(lease_path(tmp_path).read_text(encoding="utf-8"))
    assert (lease["tool"], lease["account"]) == ("claude", "codex-a")


def test_lease_take_without_launcher_requires_new_launch(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("LEGION_HOME", str(tmp_path))
    result = subprocess.run(
        [sys.executable, "-c", RUNNER, "--home", str(tmp_path), "lease", "take"],
        cwd=tmp_path,
        capture_output=True,
        text=True,
        check=False,
        timeout=30,
    )
    assert (result.returncode, result.stdout, result.stderr) == (1, "", "open this repository with legion\n")
    assert not lease_path(tmp_path).exists()


@pytest.mark.integration
def test_lease_take_from_a_direct_wrapper_requires_guardian_launch(tmp_path: Path) -> None:
    save_agents(tmp_path, agent("claude-a", tmp_path / "config", tool_id="claude", command=getattr(sys, "_base_executable", sys.executable)))
    code = f"""
import os, subprocess, sys
assert os.environ['LEGION_LAUNCH_ID']
raise SystemExit(subprocess.call([{sys.executable!r}, '-c', {RUNNER!r}, 'lease', 'take'], cwd={str(tmp_path)!r}, timeout=20))
"""
    arguments = [sys.executable, "-c", RUNNER, "--home", str(tmp_path), "run", "--account", "claude-a", "--", "-c", code]
    result = subprocess.run(arguments, cwd=tmp_path, capture_output=True, text=True, check=False, timeout=30)
    assert (result.returncode, result.stdout, result.stderr) == (1, "", "open this repository with legion\n")
    assert not lease_path(tmp_path).exists()


SESSION = "0a1b2c3d-4e5f-4a6b-8c7d-9e0f1a2b3c4d"


@pytest.mark.parametrize(
    ("output", "error", "code", "session"),
    [
        pytest.param(f"session id: {SESSION}\n", "", 0, SESSION, id="plain-session"),
        pytest.param(json.dumps({"session_id": SESSION}) + "\n", "", 0, SESSION, id="json-session"),
        pytest.param("", f"thread_id: {SESSION}\n", 0, SESSION, id="stderr-session"),
        pytest.param("", f"thread_id: {SESSION}\n", 3, SESSION, id="failed-with-session"),
        pytest.param("hello\n", "", 0, None, id="no-session"),
    ],
)
def test_run_account_result_returns_exit_code_and_session(
    tmp_path: Path, capfd: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch, output: str, error: str, code: int, session: str | None
) -> None:
    python_account(tmp_path)
    child = Mock(pid=2**30, stdout=io.BytesIO(output.encode()), stderr=io.BytesIO(error.encode()))
    child.wait.return_value = code
    monkeypatch.setattr(subprocess, "Popen", Mock(return_value=child))

    result = _launch.run_account_result("codex-a", ["exec", "task"], tmp_path)

    assert result == _launch.LaunchResult(code, session, None)
    reported = f"legion: session id {session}\n" if session else ""
    captured = capfd.readouterr()
    assert captured.out == output
    assert captured.err == error + reported


@pytest.mark.integration
def test_run_account_result_keeps_the_claude_stream_session_and_report(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capfd: pytest.CaptureFixture[str]) -> None:
    save_agents(tmp_path, agent("claude-a", tmp_path / "config", "claude", getattr(sys, "_base_executable", sys.executable)))
    monkeypatch.setenv("LEGION_ROLE", "member")
    message = json.dumps({"type": "result", "session_id": SESSION, "result": "report text"})

    result = _launch.run_account_result("claude-a", ["-c", f"print({message!r})", "--output-format", "stream-json"], tmp_path)

    assert result == _launch.LaunchResult(0, SESSION, None)
    captured = capfd.readouterr()
    assert captured.out == "report text\n"
    assert captured.err == f"legion: session id {SESSION}\n"


def test_run_account_result_caps_long_stream_lines_and_reads_the_next_result(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capfd: pytest.CaptureFixture[str]) -> None:
    save_agents(tmp_path, agent("claude-a", tmp_path / "config", "claude", getattr(sys, "_base_executable", sys.executable)))
    monkeypatch.setenv("LEGION_ROLE", "member")
    message = json.dumps({"type": "result", "session_id": SESSION, "result": "report text"})
    output = b"x" * (8 * 1024 * 1024 + 1) + b"\n" + message.encode()
    child = Mock(pid=2**30, stdout=io.BytesIO(output), stderr=io.BytesIO())
    child.wait.return_value = 0
    monkeypatch.setattr(subprocess, "Popen", Mock(return_value=child))

    result = _launch.run_account_result("claude-a", ["--output-format", "stream-json"], tmp_path)

    assert result == _launch.LaunchResult(0, SESSION, None)
    captured = capfd.readouterr()
    expected = "[line exceeds stream limit]\nreport text\n"
    assert len(captured.out) == len(expected)
    assert captured.out == expected


def test_run_account_result_ignores_a_claude_session_id_on_stderr(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capfd: pytest.CaptureFixture[str]) -> None:
    save_agents(tmp_path, agent("claude-a", tmp_path / "config", "claude", getattr(sys, "_base_executable", sys.executable)))
    monkeypatch.setenv("LEGION_ROLE", "member")
    child = Mock(pid=2**30, stdout=io.BytesIO(), stderr=io.BytesIO(f"session id: {SESSION}\n".encode()))
    child.wait.return_value = 0
    monkeypatch.setattr(subprocess, "Popen", Mock(return_value=child))

    result = _launch.run_account_result("claude-a", ["--output-format", "stream-json"], tmp_path)

    assert result == _launch.LaunchResult(0, None, None)
    assert capfd.readouterr().err.splitlines() == [f"session id: {SESSION}"]


def test_run_account_result_checks_stop_after_guardian_setup(tmp_path: Path, capfd: pytest.CaptureFixture[str]) -> None:
    python_account(tmp_path)
    launch_id = "a" * 32

    def start_receivers(environment: dict[str, str]) -> None:
        assert environment["LEGION_LAUNCH_ID"] == launch_id
        _stop_event.raise_stop(tmp_path)

    result = _launch.run_account_result("codex-a", [], tmp_path, launch_id=launch_id, guardian="fixture-guardian", before_start=start_receivers)

    assert result == _launch.LaunchResult(0, None, UPDATE_STOP)
    captured = capfd.readouterr()
    assert (captured.out, captured.err.splitlines()) == ("", [UPDATE_STOP])


def test_run_account_result_stops_member_before_spawn(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capfd: pytest.CaptureFixture[str]) -> None:
    python_account(tmp_path)
    monkeypatch.setenv("LEGION_ROLE", "member")
    _stop_event.raise_stop(tmp_path)
    result = _launch.run_account_result("codex-a", ["-c", "print('started')"], tmp_path)

    assert result.code == 0
    assert result.session_id is None
    assert result.stop_reason == UPDATE_STOP
    captured = capfd.readouterr()
    assert captured.out == ""
    assert captured.err.splitlines() == [result.stop_reason]


@pytest.mark.integration
def test_run_account_result_watches_global_stop_during_member_run(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capfd: pytest.CaptureFixture[str]) -> None:
    python_account(tmp_path)
    launch_id = "a" * 32
    monkeypatch.setenv("LEGION_ROLE", "member")
    monkeypatch.setenv("LEGION_LAUNCH_ID", launch_id)
    marker = _stop_event.stop_path(tmp_path)
    registration = marker.parent / f"{os.getpid()}.pid"
    script = f"""
import json, os, time
from pathlib import Path
print(json.dumps([os.getpid(), os.environ.get("LEGION_LAUNCH_ID"), Path({str(registration)!r}).read_text().splitlines()]), flush=True)
print("session id: {SESSION}", flush=True)
Path({str(marker)!r}).touch()
time.sleep(6)
print("finished")
"""
    result = _launch.run_account_result("codex-a", ["-c", script], tmp_path, launch_id=launch_id)

    assert result.stop_reason == UPDATE_STOP
    assert result.session_id == SESSION
    captured = capfd.readouterr()
    observed, session_line = captured.out.splitlines()
    tool_pid, child_launch, lines = json.loads(observed)
    assert session_line == f"session id: {SESSION}"
    assert child_launch is None
    assert lines == [str(os.getpid()), "codex", "codex-a", "member"]
    assert UPDATE_STOP in captured.err.splitlines()
    assert not psutil.pid_exists(tool_pid)  # wait-ok: run_account_result waits for this direct child
    assert not registration.exists()


@pytest.mark.integration
def test_run_account_result_passes_the_foundry_token_check(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    bench = Bench(tmp_path, monkeypatch)

    def refuse() -> AzAccessToken:
        raise ValueError("foundry sign-in needed: run az login, then dispatch again")

    with pytest.raises(ValueError, match="foundry sign-in needed"):
        _launch.run_account_result("claude-dev", ["-p", "task"], bench.home, token_check=refuse)

    assert bench.calls("az") == bench.calls("claude") == []


@pytest.mark.integration
def test_run_prints_the_session_id_the_tool_reports_and_passes_the_output_through(tmp_path: Path) -> None:
    python_account(tmp_path)
    wrapper = start_wrapper(tmp_path, f"print('session id: {SESSION}')")
    output, errors = wrapper.communicate(timeout=60)
    assert wrapper.returncode == 0, errors
    assert output.splitlines() == [f"session id: {SESSION}"]
    assert errors.splitlines() == [f"legion: session id {SESSION}"]


@pytest.mark.integration
def test_run_registers_while_the_tool_runs_and_the_stop_event_ends_the_tool_by_its_pid(tmp_path: Path) -> None:
    python_account(tmp_path)
    marker = tmp_path / "tool.pid"
    code = f"import os, pathlib, time; marker = pathlib.Path({str(marker)!r}); pending = marker.with_suffix('.pending'); pending.write_text(str(os.getpid())); pending.replace(marker); time.sleep(120)"
    wrapper = start_wrapper(tmp_path, code)
    try:
        eventually(marker.is_file, "tool PID file")
        tool_pid = int(marker.read_text(encoding="utf-8"))
        eventually(lambda: len(_stop_event.running(tmp_path)) == 1, "one registered tool wrapper")
        _stop_event.raise_stop(tmp_path)
        _output, errors = wrapper.communicate(timeout=60)
        assert "stopped for an update" in errors
        eventually(lambda: not psutil.pid_exists(tool_pid), f"launched tool {tool_pid} to exit", timeout=10)
        assert _stop_event.running(tmp_path) == []
    finally:
        wrapper.kill()
        wrapper.communicate()


@pytest.mark.integration
def test_stop_event_ends_the_descendant_of_a_wrapper_child(tmp_path: Path) -> None:
    python = getattr(sys, "_base_executable", sys.executable)
    if sys.platform == "win32":
        batch = tmp_path / "tool.cmd"
        batch.write_text(f'@"{python}" %*\n', encoding="utf-8")
        save_agents(tmp_path, agent("codex-a", tmp_path / "config", command=str(batch)))
    else:
        python_account(tmp_path)
    code = "import subprocess, time; " + f"child = subprocess.Popen([{python!r}, '-c', 'import time; time.sleep(120)']); " + "print(child.pid, flush=True); time.sleep(120)"
    with start_wrapper(tmp_path, code) as wrapper:
        assert wrapper.stdout is not None
        child = psutil.Process(int(wrapper.stdout.readline()))
        try:
            _stop_event.raise_stop(tmp_path)
            _, errors = wrapper.communicate(timeout=20)
            assert "stopped for an update" in errors
            eventually(lambda: not child.is_running() or child.status() == psutil.STATUS_ZOMBIE, f"wrapper descendant {child.pid} to exit", timeout=10)
        finally:
            if child.is_running():
                child.kill()
            wrapper.kill()
