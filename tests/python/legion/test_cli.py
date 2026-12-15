import itertools
import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest
from cli_runner import run
from container_fakes import Containers

from legion.core import _plugin
from legion.core._home import settings_path
from legion.services import status as status_service
from legion.services.dispatch import _contained, container_environments
from legion.services.status import StatusReport, status

pytest_plugins = ["status_parity"]


@pytest.mark.integration
def test_cli_status_json_is_model_dump(parity_home: tuple[Path, Path], capsys: pytest.CaptureFixture[str]) -> None:
    repo, home = parity_home
    expected = status(repo, home).model_dump(mode="json")
    assert run(["--home", str(home), "status", "--json"]) == 0
    assert json.loads(capsys.readouterr().out) == expected


@pytest.fixture
def plugin_manifest(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    monkeypatch.setattr(_plugin, "PLUGIN_ROOT", tmp_path)
    manifest = tmp_path / "plugin.json"
    manifest.write_text(json.dumps({"name": "legion", "version": "9.8.7"}), encoding="utf-8")
    return manifest


def test_version_reads_plugin_manifest(plugin_manifest: Path, capsys: pytest.CaptureFixture[str]) -> None:
    assert run(["--version"]) == 0
    assert capsys.readouterr().out == "legion 9.8.7\n"
    plugin_manifest.write_text(json.dumps({"name": "legion", "version": "9.8.8"}), encoding="utf-8")
    assert run(["--version"]) == 0
    assert capsys.readouterr().out == "legion 9.8.8\n"


def test_unknown_command_exit_2(capsys: pytest.CaptureFixture[str]) -> None:
    assert run(["unknown"]) == 2
    assert "unknown" in capsys.readouterr().err


@pytest.mark.parametrize("tools", list(itertools.permutations(("claude", "codex", "copilot"))))
def test_remote_deploy_previews_tools_in_sorted_order(tools: tuple[str, ...], tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]) -> None:
    def ssh(command: list[str], **_kwargs: object) -> subprocess.CompletedProcess[bytes]:
        if "-G" in command:
            return subprocess.CompletedProcess(command, 0, b"", b"")
        if command[-1].startswith("printf 'legion-os"):
            return subprocess.CompletedProcess(command, 0, b"legion-os Linux\ngit version 2.43.0\n", b"")
        assert command[-3:-1] == ["_remote", "hello"]
        return subprocess.CompletedProcess(command, 127, b"", b"legion not found")

    monkeypatch.setattr(shutil, "which", lambda *_args, **_kwargs: "fake-ssh")
    monkeypatch.setattr(subprocess, "run", ssh)
    flags = [word for tool in tools for word in ("--tool", tool)]
    assert run(["--home", str(tmp_path), "remote", "deploy", "build-box", *flags]) == 0
    output = capsys.readouterr().out
    assert "Node.js 22 or later" in output
    assert "npm install -g @github/copilot" in output
    assert "remote deploy build-box --tool claude --tool codex --tool copilot --approval " in output
    assert not (tmp_path / ".legion").exists()


@pytest.mark.parametrize(
    "words",
    [
        ["container", "info"],
        ["container", "info", "default"],
        ["container", "info", "analysis"],
    ],
)
def test_container_command_contract(words: list[str], tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]) -> None:
    monkeypatch.setenv("PATH", str(tmp_path))
    checkout = tmp_path / "checkout"
    checkout.mkdir()
    monkeypatch.chdir(checkout)
    assert run(["--home", str(tmp_path / "home"), *words]) == 0
    captured = capsys.readouterr()
    name = words[2] if len(words) == 3 else "default"
    assert captured.out.endswith(f"Container {name}: not locked.\n")
    assert "Codex image: unavailable" in captured.out
    assert "Claude image: unavailable" in captured.out
    assert "Accounts: none" in captured.out
    assert captured.err == ""
    assert list(tmp_path.iterdir()) == [checkout]
    assert list(checkout.iterdir()) == []


def test_container_info_checks_approval_location_even_without_a_lock(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]) -> None:
    monkeypatch.setenv("PATH", str(tmp_path))
    monkeypatch.chdir(tmp_path)
    assert run(["--home", str(tmp_path), "container", "info", "analysis"]) == 0
    assert capsys.readouterr().out.endswith("Container analysis: changed.\n")
    assert list(tmp_path.iterdir()) == []


@pytest.mark.integration
def test_container_info_projects_current_images_without_writing(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]) -> None:
    docker = Containers(tmp_path / "docker")
    docker.on_path(monkeypatch)
    repo, home = tmp_path / "checkout", tmp_path / "owner"
    repo.mkdir()
    git = shutil.which("git")
    assert git is not None
    subprocess.run([git, "init", "-q"], cwd=repo, check=True)
    monkeypatch.chdir(repo)
    monkeypatch.setattr(sys.stdin, "isatty", lambda: True)
    settings = settings_path(home)
    settings.parent.mkdir(parents=True)
    agents = [
        {"id": name, "tool": tool, "worker": worker, "configDir": str(home / ".legion/agents" / name)}
        for name, tool, worker in [("codex-a", "codex", "container:analysis"), ("claude-a", "claude", "container:analysis"), ("codex-default", "codex", "container")]
    ]
    settings.write_text(json.dumps({"schemaVersion": 1, "agents": agents, "channels": []}), encoding="utf-8")

    def info(*selector: str) -> str:
        def snapshot() -> dict[Path, bytes]:
            return {file: file.read_bytes() for root in (home, repo, docker.state) for file in root.rglob("*") if file.is_file() and file.name != "calls.jsonl"}

        before = snapshot()
        count = len(docker.calls())
        assert run(["--home", str(home), "container", "info", *selector]) == 0
        result = capsys.readouterr()
        assert not result.err
        assert snapshot() == before
        for call in docker.calls()[count:]:
            assert call[0] == "docker"
            assert call[1:3] == ["context", "inspect"] or call[3:5] in (["image", "ls"], ["image", "inspect"], ["info", "--format"])
        return result.out

    assert info("analysis").endswith("Accounts: claude-a, codex-a\nContainer analysis: not locked.\n")
    cold_default = info()
    assert cold_default == info("default")
    assert "Codex image: not built" in cold_default
    assert "Local base ID: not built" in cold_default
    assert cold_default.endswith("Accounts: codex-default\nContainer default: not locked.\n")
    default = _contained.preflight(home=home, tool="codex")
    capsys.readouterr()
    assert f"Codex image: {default.image}" in info()
    assert run(["--home", str(home), "container", "lock", "analysis"]) == 0
    capsys.readouterr()
    lock = container_environments.load_lock(home, repo, "analysis")
    assert lock is not None
    pending = info("analysis")
    source = repo / ".legion/containers/analysis/Dockerfile"
    for item in (
        f"Source: {source}",
        f"Current source hash: {lock.source_hash}",
        f"Recorded source hash: {lock.source_hash}",
        f"Recorded base ID: {lock.base_image_id}",
        f"Local base ID: {lock.base_image_id}",
        "Codex image: not built",
        "Claude image: not built",
        "Container analysis: locked.",
    ):
        assert item in pending
    for tool, label in (("claude", "Claude"), ("codex", "Codex"), ("copilot", "Copilot")):
        assert f"{label} Dockerfile: {_contained.tool_dockerfile(tool)}" in pending
    assert f"Fixed Dockerfile: {_contained.DEFINITION / 'Dockerfile'}" in pending
    codex = _contained.preflight(home=home, tool="codex", name="analysis", repo=repo)
    capsys.readouterr()
    assert f"Codex image: {codex.image}" in info("analysis")
    base = docker.state / "images" / lock.base_image_id.replace(":", "-")
    source.write_bytes(source.read_bytes() + b"\n# reviewed change\n")
    drifted = info("analysis")
    assert f"Current source hash: {lock.source_hash}" not in drifted
    assert f"Recorded source hash: {lock.source_hash}" in drifted
    assert f"Local base ID: {lock.base_image_id}" in drifted
    assert "Container analysis: changed." in drifted
    assert codex.image not in drifted
    (docker.state / "unreadable-image").touch()
    unreadable = info("analysis")
    assert "Local base ID: unavailable" in unreadable
    assert "Codex image: unavailable" in unreadable
    assert "Claude image: unavailable" in unreadable
    assert "Codex image: unavailable" in info()
    (docker.state / "unreadable-image").unlink()
    base.unlink()
    missing = info("analysis")
    assert "Local base ID: not built" in missing
    assert "Codex image: not built" in missing
    (docker.state / "offline").touch()
    offline = info("analysis")
    assert "Local base ID: unavailable" in offline
    assert "Codex image: unavailable" in offline


@pytest.mark.parametrize(
    "words",
    [
        ["add", "codex"],
        ["remove", "--id", "codex-a"],
        ["worker", "setup", "remote-a"],
        ["worker", "remove", "remote-a"],
        ["worker", "signin", "container", "--account", "codex-a"],
        ["account", "add", "--id", "codex-a", "--tool", "codex", "--command", "custom"],
        ["account", "add", "codex", "--worker", "container"],
        ["account", "remove", "--id", "codex-a"],
        ["account", "rename", "--id", "codex-a", "--new-id", "codex-b"],
        ["remote", "update", "remote-a"],
        ["lock-toolchain", "--help"],
        ["container", "lock"],
    ],
)
def test_removed_or_incomplete_command_is_rejected(words: list[str], tmp_path: Path) -> None:
    assert run(["--home", str(tmp_path), *words]) == 2
    assert list(tmp_path.iterdir()) == []


def test_add_refuses_both_placements_before_creating_settings(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    assert run(["--home", str(tmp_path), "account", "add", "codex", "--container", "default", "--remote", "remote-a", "--yes"]) != 0
    assert "Choose either --remote or --container." in capsys.readouterr().err
    assert list(tmp_path.iterdir()) == []


@pytest.mark.parametrize(
    ("words", "message"),
    [
        (["codex", "--container", "BadName"], "Use a lowercase container name starting with a letter."),
        (["copilot", "--container", "BadName"], "Use a lowercase container name starting with a letter."),
        (["codex", "--container", ""], "Use a lowercase container name starting with a letter."),
        (["codex", "review-a", "--container", "con"], "Use a lowercase container name starting with a letter."),
        (["codex", "--remote", "ssh:build-box"], "Use a lowercase SSH alias starting with a letter."),
        (["codex", "--remote", "Bad_Name"], "Use a lowercase SSH alias starting with a letter."),
    ],
)
def test_add_rejects_invalid_placement_before_reading_settings(words: list[str], message: str, tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    path = settings_path(tmp_path)
    path.parent.mkdir(parents=True)
    path.write_text("intentionally unreadable settings", encoding="utf-8")
    before = set(tmp_path.rglob("*"))

    assert run(["--home", str(tmp_path), "account", "add", *words, "--yes"]) == 1
    output = capsys.readouterr()
    assert output.out == ""
    assert output.err == message + "\n"
    assert set(tmp_path.rglob("*")) == before


def test_container_option_requires_a_value(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    assert run(["--home", str(tmp_path), "account", "add", "codex", "--container"]) == 2
    assert "requires an argument" in capsys.readouterr().err
    assert list(tmp_path.iterdir()) == []


def test_lock_refuses_the_reserved_default_container(capsys: pytest.CaptureFixture[str]) -> None:
    assert run(["container", "lock", "default"]) == 1
    assert capsys.readouterr().err == "default is Legion's own container; choose another name.\n"


@pytest.mark.parametrize("verb", ["info", "lock"])
def test_container_commands_refuse_windows_device_names(verb: str, tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    assert run(["--home", str(tmp_path), "container", verb, "con"]) == 1
    assert capsys.readouterr().err == "Use a lowercase container name starting with a letter.\n"


def test_inbox_send_read_roundtrip_via_click(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    home = tmp_path / "alternate home"
    repo = tmp_path / "repo"
    repo.mkdir()
    assert run(["--home", str(home), "inbox", "send", "--to", str(repo), "--from", "repo-a", "--text", "hello"]) == 0
    name = capsys.readouterr().out.strip()
    assert list((home / ".legion" / "inbox").glob(f"*/new/{name}"))
    assert run(["--home", str(home), "inbox", "read", "--repo", str(repo)]) == 0
    output = capsys.readouterr().out
    assert "from: repo-a" in output
    assert "    hello" in output


@pytest.mark.integration
def test_relative_home_is_absolute_before_a_verb_receives_it(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.chdir(tmp_path)
    received: list[Path | None] = []
    report = status(tmp_path, tmp_path / "owner")

    def status_report(_repo: Path, home: Path | None) -> StatusReport:
        received.append(home)
        return report

    monkeypatch.setattr(status_service, "status", status_report)
    assert run(["--home", "owner", "status"]) == 0
    assert received == [tmp_path / "owner"]


@pytest.mark.integration
@pytest.mark.parametrize("source", ["--home", "LEGION_HOME"])
def test_cli_rejects_the_legion_data_folder(tmp_path: Path, source: str) -> None:
    home = tmp_path / "owner home"
    data = home / ".legion"
    (data / "configuration").mkdir(parents=True)
    env = {**os.environ, "HOME": str(home), "USERPROFILE": str(home), "LEGION_HOME": ""}
    args = [sys.executable, "-m", "legion.cli"]
    if source == "--home":
        args.extend(["--home", str(data)])
    else:
        env[source] = str(data)

    result = subprocess.run([*args, "run", "--account", "member-a", "--"], env=env, capture_output=True, text=True, encoding="utf-8", check=False)

    assert result.returncode == 1
    assert result.stdout == ""
    assert result.stderr == f'Error: {source} points to the .legion folder "{data}". Use its parent "{home}" instead.\n'


@pytest.mark.integration
def test_cli_reports_the_home_when_run_settings_are_missing(tmp_path: Path) -> None:
    home = tmp_path / ".legion"
    home.mkdir()
    result = subprocess.run([sys.executable, "-m", "legion.cli", "--home", str(home), "run", "--account", "member-a", "--"], capture_output=True, text=True, encoding="utf-8", check=False)

    assert result.returncode == 1
    assert result.stdout == ""
    assert result.stderr == f'No legion settings yet at "{home / ".legion/configuration/personalisation.json"}". Run legion account add <tool> to add an account.\n'


@pytest.mark.integration
def test_validate_accepts_an_omitted_worker_and_reports_an_unknown_one(tmp_path: Path) -> None:
    home = tmp_path / "owner"
    file = settings_path(home)
    file.parent.mkdir(parents=True)
    account = {"id": "member-a", "tool": "codex", "configDir": str(home / "profile")}
    data = {"schemaVersion": 1, "agents": [account], "channels": []}
    args = [sys.executable, "-m", "legion.cli", "--home", str(home), "validate"]

    file.write_text(json.dumps(data), encoding="utf-8")
    valid = subprocess.run(args, cwd=tmp_path, capture_output=True, text=True, check=False)
    assert valid.returncode == 0, valid.stdout + valid.stderr

    account.pop("configDir")
    account["worker"] = "ssh:missing"
    file.write_text(json.dumps(data), encoding="utf-8")
    invalid = subprocess.run(args, cwd=tmp_path, capture_output=True, text=True, check=False)
    assert invalid.returncode == 1
    assert invalid.stdout.splitlines() == ["agents: account 'member-a' names unknown worker 'missing'"]
    assert invalid.stderr == ""


@pytest.mark.integration
def test_help_does_not_import_command_modules() -> None:
    script = (
        "import sys\n"
        "from legion import cli as _cli\n"
        "try:\n"
        "    _cli.main(['--help'])\n"
        "except SystemExit:\n"
        "    pass\n"
        "loaded = [name for name in ('legion.services.channels._bridge', 'legion.services.channels._telegram', 'legion.services.channels._inbox', "
        "'legion.core._validate', 'legion.core._settings_models', 'pydantic', 'asyncio') if name in sys.modules]\n"
        "assert not loaded, loaded\n"
    )
    result = subprocess.run([sys.executable, "-c", script], capture_output=True, text=True, check=False)
    assert result.returncode == 0, result.stderr


def test_help_verb_lists_every_verb_and_exits_zero(capsys: pytest.CaptureFixture[str]) -> None:
    assert run(["help"]) == 0
    output = capsys.readouterr().out
    assert "--home" in output
    for verb in ("inbox", "telegram", "validate", "setup", "account", "remote", "container", "status", "limits", "update", "uninstall", "pick", "wait", "help"):
        assert f"  {verb} " in output


def test_help_offers_wait_but_no_dispatch_command(capsys: pytest.CaptureFixture[str]) -> None:
    assert run(["help"]) == 0
    output = capsys.readouterr().out
    assert "Wait for a dispatched member and print its result" in output
    assert "  dispatch " not in output
    assert "_dispatch-run" not in output
    assert run(["dispatch", "--help"]) == 2
    assert "No such command 'dispatch'" in capsys.readouterr().err


@pytest.mark.parametrize(
    ("words", "message"),
    [
        (["--force"], "--force requires --check"),
        (["--check", "--yes"], "--yes cannot be used with --check"),
        (["-Yes"], "No such option '-Y'."),
        (["extra"], "Got unexpected extra argument (extra)"),
        (["--check", "extra"], "Got unexpected extra argument (extra)"),
        (["--check", "--unknown"], "No such option '--unknown'."),
        (["--unknown"], "No such option '--unknown'."),
    ],
)
def test_update_usage_errors_are_plain(words: list[str], message: str, capsys: pytest.CaptureFixture[str]) -> None:
    assert run(["update", *words]) == 2
    assert f"Error: {message}\n" in capsys.readouterr().err


def test_update_help_lists_its_options(capsys: pytest.CaptureFixture[str]) -> None:
    assert run(["update", "--help"]) == 0
    output = capsys.readouterr().out
    assert "Usage: legion update [OPTIONS]" in output
    for option in ("--check", "--force", "--yes", "--help"):
        assert option in output


@pytest.mark.parametrize("seconds", ["nan", "inf", "-1"])
def test_wait_rejects_a_timeout_that_is_not_a_finite_count(tmp_path: Path, seconds: str) -> None:
    assert run(["--home", str(tmp_path), "wait", "task-1", "--timeout", seconds]) == 2
