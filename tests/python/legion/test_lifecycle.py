# Exercise the lifecycle through Click, executable CLIs, and the files they leave.

import hashlib
import io
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
import zipfile
from collections.abc import (
    Callable,
    Iterator,
    Mapping,
    Sequence,
)
from contextlib import redirect_stderr, redirect_stdout, suppress
from dataclasses import dataclass, replace
from functools import partialmethod
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock
from typing import Any, Literal

import psutil
import pytest
from click.testing import CliRunner, Result

from app_fakes import make_link
from dispatch_fakes import reserve
import fake_cli
import fake_uv
from fake_cli import (
    CONFIG,
    PLUGIN,
    plugin_root,
    write_shim,
)
from launcher_fakes import agent, only_on_path, recording_cli
from legion.cli import main
from legion.core import _process, _stop_event, _validate
from legion.core import _lifetime
from legion.core._exchange_archive import EXCHANGE_PROTOCOL
from legion.core._apply import (
    Plan,
    Step,
    StepResult,
    apply,
)
from legion.core._home import create_guardian
<<<<<<< HEAD
from legion.core._run import RunResult
from settings_fakes import save_settings, settings_for
||||||| 48c6879d
from legion.core._run import RunResult
from settings_fakes import settings_for
=======
from legion.core._run import CommandTimeoutError, RunResult
from settings_fakes import save_settings, settings_for
>>>>>>> upstream/main
from ssh_fake import seed_worker_identity

from legion.core._settings_models import Agent, Worker
from legion.services.dispatch import _contained, _journal, _tool_version
from legion.services.installation import (
    _constraints,
    _knowledge_hub,
    _tool_install,
    _user_path,
    _uv_tool,
)
from legion.services.lifecycle import (
    _catalog,
    _lifecycle,
    _plugins,
    _targets,
)
from legion.services.repository._repository import write_guardian
from legion.services.workers import _container
from waiting import WaitTimeoutError, eventually

REPO = Path(__file__).resolve().parents[3]
TEST_GIT = shutil.which("git")
WAITING = "Waiting for running Legion sessions to exit..."
REMOVAL = "legion command removal scheduled." if sys.platform == "win32" else "legion command removed."
PURGE = "legion command removal scheduled, followed by Legion data removal." if sys.platform == "win32" else "legion command removed and Legion data purged."
NO_CLI = "No coding CLI that can host a Legion Guardian was found."
NEXT_CLI = NO_CLI + "\nNext: open a new terminal and run `legion tool install --tool claude` to preview.\nAdd `--yes` to install the CLI.\nThen run `legion install` again to install the plugin.\n"
QUESTION = "Apply? [y/N]"
UPDATED = "987.6.5"
OLD_CHANNEL_ROWS = "Replace accounts in each channel row with its guardian in personalisation.json, then run legion validate."


def read_json(file: Path) -> dict[str, Any]:
    return json.loads(file.read_text(encoding="utf-8"))


def calls(path: Path) -> list[list[str]]:
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines()]


def ordered(output: str, *parts: str) -> None:
    remaining = output
    for part in parts:
        assert part in remaining, f"Missing {part!r} in order in:\n{output}"
        remaining = remaining.split(part, 1)[1]


@dataclass
class Lifecycle:
    home: Path
    bin_dir: Path
    source: Path
    uv: Path
    version: str

    @property
    def settings(self) -> Path:
        return self.home / ".legion/configuration/personalisation.json"

    def enable(self, *tools: str) -> None:
        for tool in tools:
            write_shim(self.bin_dir, tool, Path(__file__).with_name("fake_cli.py"))

    def invoke(self, *args: str, answer: str | None = None, code: int = 0) -> Result:
        result = CliRunner().invoke(main, ["--home", str(self.home), *args], input=answer)
        assert result.exit_code == code, (result.output, result.exception)
        return result

    def install(self, answer: str = "y\n", code: int = 0) -> Result:
        return self.invoke("install", "--source", str(self.source), answer=answer, code=code)

    def add(self, tool: str) -> Result:
        return self.invoke("account", "add", tool, "--source", str(self.source), "--yes")

    def outlander(self, tool: str) -> Path:
        return self.home / f".{tool}"

    def account(self, tool: str) -> Path:
        return self.home / ".legion/agents" / f"{tool}1"

    def assert_plugin(self, tool: str, folder: Path, version: str) -> None:
        assert read_json(plugin_root(tool, folder) / "plugin.json")["version"] == version
        assert read_json(folder / "fake-cli.json")["plugins"] == [PLUGIN]

    def publish_update(self) -> None:
        manifest_path = self.source / "plugins/legion/plugin.json"
        manifest = read_json(manifest_path)
        manifest["version"] = UPDATED
        manifest_path.write_text(json.dumps(manifest), encoding="utf-8")

    def invoke_in_child(self, *args: str, answer: str, code: int = 0) -> str:
        # The handover waits for its parent to exit, so give CliRunner a short-lived process.
        command = ["--home", str(self.home), *args]
        child = subprocess.run(
            [sys.executable, str(Path(__file__)), json.dumps(command), answer],
            capture_output=True,
            text=True,
            encoding="utf-8",
            check=True,
            timeout=30,
        )
        exit_code, output = json.loads(child.stdout)
        assert exit_code == code, (output, child.stderr)
        return output

    def await_removal(self, *paths: Path) -> None:
        pending = (self.uv, self.home / ".legion/run/stop", *paths)
        try:
            eventually(lambda: not any(path.exists() for path in pending), "handover to remove its pending files")
        except WaitTimeoutError as error:
            log = self.home / ".legion/temp/uv-tool.log"
            detail = log.read_text(encoding="utf-8") if log.exists() else ""
            pytest.fail(f"{error}: {[path for path in pending if path.exists()]}\n{detail}")


@pytest.fixture
def lifecycle(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Lifecycle:
    home = tmp_path.resolve() / "home with spaces"
    home.mkdir()
    for name in ("HOME", "USERPROFILE"):
        monkeypatch.setenv(name, str(home))
<<<<<<< HEAD
    for name in (*CONFIG.values(), "FAKE_CLI_FAIL", "FAKE_CLI_FAIL_FOLDER", "FAKE_UV_FAIL", "FAKE_UV_EXTRAS_LISTING", "LEGION_BOOTSTRAP_POWERSHELL"):
||||||| 48c6879d
    for name in (*CONFIG.values(), "FAKE_CLI_FAIL", "FAKE_CLI_FAIL_FOLDER", "FAKE_UV_FAIL", "LEGION_BOOTSTRAP_POWERSHELL"):
=======
    for name in (*CONFIG.values(), "FAKE_CLI_FAIL", "FAKE_CLI_FAIL_FOLDER", "FAKE_UV_FAIL", "LEGION_BOOTSTRAP_POWERSHELL", "LEGION_BOOTSTRAP_PATH"):
>>>>>>> upstream/main
        monkeypatch.delenv(name, raising=False)
    bin_dir = tmp_path.resolve() / "bin with spaces"
    write_shim(bin_dir, "uv", Path(__file__).with_name("fake_uv.py"))
    only_on_path(monkeypatch, bin_dir)
    uv = tmp_path / "fake-uv.json"
    monkeypatch.setenv("FAKE_UV_STATE", str(uv))
    monkeypatch.setenv("UV_TOOL_BIN_DIR", str(bin_dir))
    monkeypatch.setenv("PYTHONIOENCODING", "utf-8")
    source = tmp_path.resolve() / "checkout with spaces"
    for relative in (".claude-plugin/marketplace.json", "plugins/legion/tools.json", "plugins/legion/plugin.json", "plugins/legion/pyproject.toml"):
        target = source / relative
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(REPO / relative, target)
    version = read_json(source / "plugins/legion/plugin.json")["version"]
    return Lifecycle(home, bin_dir, source, uv, version)


@pytest.fixture
def recorded_tool_commands(monkeypatch: pytest.MonkeyPatch) -> None:
    # Feed the CLI and uv responses through the process adapter. Use the same fake
    # programs as the integration cases so the listing formats and fixture files agree.
    def invoke(
        command: str,
        arguments: Sequence[str],
        timeout: float | None = None,
        env: Mapping[str, str] | None = None,
        cwd: Path | None = None,
        *,
        progress: Callable[[str], None] | None = None,
        stdout_limit: int | None = None,
    ) -> RunResult:
        assert timeout is None or timeout > 0
        assert stdout_limit is None or stdout_limit > 0
        tool = Path(command).stem
        out, err = io.StringIO(), io.StringIO()
        with monkeypatch.context() as invocation, redirect_stdout(out), redirect_stderr(err):
            if cwd is not None:
                invocation.chdir(cwd)
            if env is not None:
<<<<<<< HEAD
                for name in (*CONFIG.values(), "NO_COLOR"):
                    if name in env:
                        invocation.setenv(name, env[name])
||||||| 48c6879d
                for name in CONFIG.values():
                    if name in env:
                        invocation.setenv(name, env[name])
=======
                if tool == "uv":
                    assert env["HOME"] == os.environ["HOME"]
                    assert env["UV_TOOL_BIN_DIR"] == os.environ["UV_TOOL_BIN_DIR"]
                    assert "LEGION_BOOTSTRAP_PATH" not in env
                    assert "UV_PROJECT_ENVIRONMENT" not in env
                invocation.setattr(os, "environ", dict(env))
>>>>>>> upstream/main
            if tool == "uv":
                code = fake_uv.main(list(arguments))
            else:
                assert tool in CONFIG, command
                code = fake_cli.main(tool, list(arguments))
        output = out.getvalue()
        if progress is not None:
            for line in output.splitlines():
                progress(line)
        return RunResult(exit_code=code, output=output, error=err.getvalue(), timed_out=False)

    monkeypatch.setattr(_tool_version, "run_command", invoke)
    monkeypatch.setattr(_plugins, "run_command", invoke)
    monkeypatch.setattr(_uv_tool, "run_command", invoke)
    monkeypatch.setattr(_constraints, "run_command", invoke)


def test_copilot_plugin_commands_use_an_isolated_account_environment(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    entry = _catalog.catalog_tool(_catalog.load_catalog(REPO, "main"), "copilot")
    folder = tmp_path / "account"
    folder.mkdir()
    tokens = ("GH_TOKEN", "GITHUB_TOKEN", "COPILOT_GITHUB_TOKEN")
    for name in (*tokens, "GH_CONFIG_DIR", "COPILOT_HOME"):
        monkeypatch.setenv(name, "fixture-ambient")

    def run(_command: str, arguments: list[str], *, env: dict[str, str], **_kwargs: object) -> RunResult:
        assert arguments[-3:] == ["plugin", "list", "--json"]
        assert not {key.upper() for key in env}.intersection(tokens)
        assert env["COPILOT_HOME"] == str(folder)
        config = Path(env["GH_CONFIG_DIR"])
        assert config.is_dir()
        assert list(config.iterdir()) == []
        return RunResult(exit_code=0, output="[]", error="", timed_out=False)

    monkeypatch.setattr(_plugins, "run_command", run)
    assert _plugins.registered_copy(entry, folder, source=_plugins.Source("BlackGad/ps-legion-marketplace", "release")) is None


@pytest.mark.usefixtures("recorded_tool_commands")
def test_account_add_repeats_with_an_explicit_fork(lifecycle: Lifecycle, monkeypatch: pytest.MonkeyPatch) -> None:
    lifecycle.enable("codex")
    catalog = _catalog.load_catalog(lifecycle.source, "release")
    monkeypatch.setattr(_lifecycle, "load_catalog", lambda *_args: catalog)
    args = ("account", "add", "codex", "codex1", "--source", "sample/fork", "--yes")
    folder = lifecycle.account("codex")
    monkeypatch.setenv("FAKE_CLI_MARKETPLACE_CHECKOUT", str(lifecycle.source))
    monkeypatch.setenv("FAKE_CLI_MARKETPLACE_REPO", "sample/fork")

    lifecycle.invoke(*args)
    previous = calls(folder / "fake-cli.log")
    result = lifecycle.invoke(*args)
    assert "skip: account codex1 (already done)" in result.output
    assert all("list" in call for call in calls(folder / "fake-cli.log")[len(previous) :])


@pytest.mark.parametrize("selection", ["checkout", "fork", "main", "default", "default-wrong-root"])
@pytest.mark.usefixtures("recorded_tool_commands")
def test_unverified_marketplace_repair(lifecycle: Lifecycle, monkeypatch: pytest.MonkeyPatch, selection: str) -> None:
    lifecycle.enable("claude")
    lifecycle.install()
    folder = lifecycle.outlander("claude")
    state_file = folder / "fake-cli.json"
    state = read_json(state_file)
    unverified = {"root": str(lifecycle.home)} if selection == "default-wrong-root" else {"source": "unknown"}
    state["marketplaces"] = {"ps-legion-marketplace": unverified}
    state_file.write_text(json.dumps(state), encoding="utf-8")
    entry = _catalog.catalog_tool(_catalog.load_catalog(lifecycle.source, "release"), "claude")

    locations = {"checkout": lifecycle.source, "fork": "sample/fork"}
    source = _plugins.Source.resolve(locations.get(selection, "BlackGad/ps-legion-marketplace"), "main" if selection == "main" else "release", selection in locations)
    if selection.startswith("default"):
        with pytest.raises(_plugins.PluginError, match="origin could not be verified"):
            _plugins.install(entry, folder, source, False, lambda _line: None)
    else:
        lines: list[str] = []
        monkeypatch.setenv("FAKE_CLI_MARKETPLACE_CHECKOUT", str(lifecycle.source))
        if selection == "fork":
            monkeypatch.setenv("FAKE_CLI_MARKETPLACE_REPO", "sample/fork")
        _plugins.install(entry, folder, source, False, lines.append)
        ordered("\n".join(lines), f"claude plugin uninstall {PLUGIN}", "claude plugin marketplace remove", "claude plugin marketplace add")
        lifecycle.assert_plugin("claude", folder, lifecycle.version)


@pytest.mark.usefixtures("recorded_tool_commands")
def test_codex_refuses_ambiguous_plugin_listing(lifecycle: Lifecycle) -> None:
    lifecycle.enable("codex")
    lifecycle.install()
    folder = lifecycle.outlander("codex")
    state_file = folder / "fake-cli.json"
    state = read_json(state_file)
    state["plugins"].append(PLUGIN)
    state_file.write_text(json.dumps(state), encoding="utf-8")

    result = lifecycle.install(code=1)
    assert "codex plugin listing is ambiguous" in result.output
    assert read_json(state_file) == state


@pytest.mark.usefixtures("recorded_tool_commands")
def test_worker_apply_installs_then_skips_without_asking(lifecycle: Lifecycle, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(_lifetime, "administrator", lambda: False)
    monkeypatch.chdir(lifecycle.home)
    (lifecycle.home / "BlackGad/ps-legion-marketplace").mkdir(parents=True)
    git = lifecycle.bin_dir / ("git.exe" if sys.platform == "win32" else "git")
    git.touch(mode=0o700)
    monkeypatch.setenv("UV_TOOL_BIN_DIR", str(lifecycle.home / ".local/bin"))
    monkeypatch.setattr(_tool_install, "run_command", lambda *_args, **_kwargs: RunResult(exit_code=0, output="git version 2.43.0\n", error="", timed_out=False))

    initial = lifecycle.invoke("_worker-apply").stdout.splitlines()
    assert f"legion-step legion installed {lifecycle.version}" in initial
    assert not any(line.startswith("legion-step plugin ") for line in initial)
    assert "legion-step git skip 2.43.0" in initial
    assert QUESTION not in initial

    repeated = lifecycle.invoke("_worker-apply").stdout.splitlines()
    assert f"legion-step legion skip {lifecycle.version}" in repeated
    assert not any(line.startswith("legion-step plugin ") for line in repeated)
    assert QUESTION not in repeated

    lifecycle.invoke("_worker-apply", "--ref", "main")
    assert (lifecycle.home / _uv_tool.SOURCE_RECEIPT).read_text(encoding="utf-8") == "worker main\n"
    launcher = shutil.which("legion", path=str(lifecycle.home / ".local/bin"))
    assert launcher is not None
    Path(launcher).unlink()
    lifecycle.invoke("_worker-apply", "--ref", "main")
    assert Path(launcher).is_file()
    monkeypatch.setenv("FAKE_CLI_MARKETPLACE_CHECKOUT", str(lifecycle.source))
    lifecycle.enable("codex")
    protocol = str(EXCHANGE_PROTOCOL)
    identity = seed_worker_identity(lifecycle.home)
    lifecycle.invoke("_remote", "account-add", protocol, identity, "codex1", "codex")
    with monkeypatch.context() as query:
        listing = Mock(side_effect=AssertionError("account should read plugin files without listing tools"))
        query.setattr(_plugins, "registered_copy", listing)
        result = lifecycle.invoke("_remote", "account", protocol, identity, "codex1")
        assert json.loads(result.stdout) == {"state": "ok", "tool": "codex"}
        listing.assert_not_called()
    registration = read_json(lifecycle.account("codex") / "fake-cli.json")["marketplaces"]["ps-legion-marketplace"]
    assert registration["source"]["ref"] == "main"
    lifecycle.publish_update()
    updated = lifecycle.invoke("_worker-apply", "--ref", "main").stdout.splitlines()
    assert f"legion-step plugin updated {UPDATED}" in updated
    assert f"legion-step legion skip {lifecycle.version}" in updated
    assert not lifecycle.outlander("codex").exists()
    assert "legion-step plugin skip" in lifecycle.invoke("_worker-apply", "--ref", "main").stdout.splitlines()
    # Same version, new files: the installer's change result decides, not the version string.
    (lifecycle.source / "plugins/legion/skills").mkdir()
    (lifecycle.source / "plugins/legion/skills/changed.md").write_text("changed", encoding="utf-8")
    same_version = lifecycle.invoke("_worker-apply", "--ref", "main").stdout.splitlines()
    assert f"legion-step plugin updated {UPDATED}" in same_version
    assert "legion-step plugin skip" in lifecycle.invoke("_worker-apply", "--ref", "main").stdout.splitlines()


@pytest.mark.usefixtures("recorded_tool_commands")
@pytest.mark.parametrize("missing", [False, True], ids=["present", "missing"])
def test_worker_apply_keeps_a_newer_legion_only_with_its_launcher(lifecycle: Lifecycle, monkeypatch: pytest.MonkeyPatch, missing: bool) -> None:
    monkeypatch.setattr(_lifetime, "administrator", lambda: False)
    git = lifecycle.bin_dir / ("git.exe" if sys.platform == "win32" else "git")
    git.touch(mode=0o700)
    monkeypatch.setenv("UV_TOOL_BIN_DIR", str(lifecycle.home / ".local/bin"))
    monkeypatch.setattr(_tool_install, "run_command", lambda *_args, **_kwargs: RunResult(exit_code=0, output="git version 2.43.0\n", error="", timed_out=False))
    lifecycle.invoke("_worker-apply")
    state = read_json(lifecycle.uv)
    state["version"] = UPDATED
    lifecycle.uv.write_text(json.dumps(state), encoding="utf-8")
    receipt = lifecycle.home / _uv_tool.SOURCE_RECEIPT
    launcher = shutil.which("legion", path=str(lifecycle.home / ".local/bin"))
    assert launcher is not None
    if missing:
        Path(launcher).unlink()
    output = lifecycle.invoke("_worker-apply", "--ref", "main").stdout.splitlines()
    assert Path(launcher).is_file()
    if missing:
        assert f"legion-step legion updated {lifecycle.version}" in output
        assert read_json(lifecycle.uv)["version"] == lifecycle.version
        assert receipt.read_text(encoding="utf-8") == "worker main\n"
        return
    assert f"legion-step legion skip {UPDATED}" in output
    assert read_json(lifecycle.uv) == state
    assert receipt.read_text(encoding="utf-8") == "worker release\n"


@pytest.mark.usefixtures("recorded_tool_commands")
def test_worker_apply_installs_missing_git_only_on_windows(lifecycle: Lifecycle, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(_lifetime, "administrator", lambda: False)
    monkeypatch.chdir(lifecycle.home)
    monkeypatch.setenv("UV_TOOL_BIN_DIR", str(lifecycle.home / ".local/bin"))
    monkeypatch.setattr(_user_path, "persistent_folders", lambda: [folder for folder in _user_path.user_path().split(";") if folder])

    requests: list[str] = []
    archive = lifecycle.home / "MinGit.zip"
    with zipfile.ZipFile(archive, "w") as contents:
        contents.writestr("cmd/git.exe", b"fixture git")
    url = "https://fixture.invalid/MinGit.zip"
    metadata = {"assets": [{"name": "MinGit-2.43.0-64-bit.zip", "digest": "sha256:" + hashlib.sha256(archive.read_bytes()).hexdigest(), "browser_download_url": url}]}

    def download(address: str, target: Path, _timeout: int) -> None:
        requests.append(address)
        assert address == url
        shutil.copyfile(archive, target)

    def version(command: str, arguments: Sequence[str], **_kwargs: object) -> RunResult:
        assert Path(command).read_bytes() == b"fixture git"
        assert arguments == ["--version"]
        return RunResult(exit_code=0, output="git version 2.43.0.windows.1", error="", timed_out=False)

    monkeypatch.setattr(_tool_install, "download", download)
    monkeypatch.setattr(_tool_install, "get_bytes", lambda *_args: json.dumps(metadata).encode())
    monkeypatch.setattr(_tool_install, "run_command", version)
    if sys.platform == "win32":
        assert "legion-step git installed 2.43.0.windows.1" in lifecycle.invoke("_worker-apply").stdout
        assert "legion-step git skip 2.43.0.windows.1" in lifecycle.invoke("_worker-apply").stdout
        assert requests == [url]
    else:
        assert lifecycle.invoke("_worker-apply", code=1).stdout.strip() == "legion-step git failed"
        assert not requests


@pytest.mark.usefixtures("recorded_tool_commands")
@pytest.mark.parametrize("platform", ["windows", "linux", "macos"])
def test_worker_apply_reruns_official_vendor_recipes_and_compares_versions(lifecycle: Lifecycle, monkeypatch: pytest.MonkeyPatch, platform: str) -> None:
    monkeypatch.setattr(_lifetime, "administrator", lambda: False)
    monkeypatch.setattr(_tool_install, "current_platform", lambda: platform)
    monkeypatch.chdir(lifecycle.home)
    monkeypatch.setenv("UV_TOOL_BIN_DIR", str(lifecycle.home / ".local/bin"))
    lifecycle.enable("claude", "codex")
    git = lifecycle.bin_dir / ("git.exe" if sys.platform == "win32" else "git")
    git.touch(mode=0o700)
    versions = {"git": "2.43.0", "claude": "1.2.3", "codex": "4.5.6"}
    vendor_runs: list[str] = []
    fail = False

    def download(url: str, target: Path, _timeout: int) -> None:
        tool = "claude" if url == "https://claude.ai/install.ps1" else "codex"
        assert url in ("https://claude.ai/install.ps1", "https://chatgpt.com/codex/install.ps1")
        target.write_text(tool, encoding="ascii")

    def run_vendor(command: str, arguments: Sequence[str], **_kwargs: object) -> RunResult:
        tool = Path(command).stem
        if arguments == ["--version"]:
            return RunResult(exit_code=0, output=f"{tool} {versions[tool]}", error="", timed_out=False)
        if platform == "windows":
            assert tool == "powershell"
            assert "-NonInteractive" in arguments
            tool = Path(arguments[-1]).read_text(encoding="ascii")
        else:
            assert tool == "bash"
            assert arguments[0] == "-c"
            assert arguments[1].startswith("exec </dev/null; set -o pipefail; curl ")
            tool = "claude" if "https://claude.ai/install.sh" in arguments[1] else "codex"
            assert tool == "claude" or "https://chatgpt.com/codex/install.sh" in arguments[1]
        vendor_runs.append(tool)
        if fail:
            return RunResult(exit_code=1, output="", error="", timed_out=False)
        if tool == "claude":
            versions[tool] = "1.2.4"
        return RunResult(exit_code=0, output="", error="", timed_out=False)

    monkeypatch.setattr(_tool_install, "download", download)
    monkeypatch.setattr(_tool_install, "run_command", run_vendor)
    outputs = lifecycle.invoke("_worker-apply", "claude", "codex").stdout.splitlines()
    assert "legion-step claude updated 1.2.4" in outputs
    assert "legion-step codex refreshed 4.5.6" in outputs
    outputs = lifecycle.invoke("_worker-apply", "claude", "codex").stdout.splitlines()
    assert "legion-step claude refreshed 1.2.4" in outputs
    assert "legion-step codex refreshed 4.5.6" in outputs
    assert vendor_runs == ["claude", "codex", "claude", "codex"]
    fail = True
    outputs = lifecycle.invoke("_worker-apply", "claude", "codex", code=1).stdout.splitlines()
    assert outputs[-1] == "legion-step claude failed"
    assert vendor_runs[-1] == "claude"


@pytest.mark.usefixtures("recorded_tool_commands")
@pytest.mark.parametrize("platform", ["windows", "linux"])
def test_worker_apply_uses_the_copilot_recipe_for_its_platform(lifecycle: Lifecycle, monkeypatch: pytest.MonkeyPatch, platform: str) -> None:
    monkeypatch.setattr(_lifetime, "administrator", lambda: False)
    monkeypatch.setattr(_tool_install, "current_platform", lambda: platform)
    monkeypatch.chdir(lifecycle.home)
    monkeypatch.setenv("UV_TOOL_BIN_DIR", str(lifecycle.home / ".local/bin"))
    suffix = ".exe" if sys.platform == "win32" else ""
    for tool in ("git", "node", "npm"):
        (lifecycle.bin_dir / f"{tool}{suffix}").touch(mode=0o700)
    asset = b"fixture MSI"
    url = "https://fixture.invalid/copilot-x64.msi"
    metadata = {"assets": [{"name": "copilot-x64.msi", "digest": "sha256:" + hashlib.sha256(asset).hexdigest(), "browser_download_url": url}]}
    installs: list[str] = []

    def download(address: str, target: Path, _timeout: int) -> None:
        assert address == url
        target.write_bytes(asset)

    def command(executable: str, arguments: Sequence[str], **_kwargs: object) -> RunResult:
        tool = Path(executable).stem
        if list(arguments) == ["--version"]:
            version = {"git": "2.43.0", "node": "v22.0.0", "copilot": "1.0.125"}[tool]
            return RunResult(exit_code=0, output=version, error="", timed_out=False)
        if tool == "msiexec":
            assert Path(arguments[1]).read_bytes() == asset
            assert list(arguments[2:]) == ["/qn", "/norestart", 'ALLUSERS=""']
        else:
            assert tool == "npm"
            assert list(arguments) == ["install", "-g", "@github/copilot"]
        installs.append(tool)
        (lifecycle.bin_dir / f"copilot{suffix}").touch(mode=0o700)
        return RunResult(exit_code=0, output="", error="", timed_out=False)

    monkeypatch.setattr(_tool_install, "get_bytes", lambda *_args: json.dumps(metadata).encode())
    monkeypatch.setattr(_tool_install, "download", download)
    monkeypatch.setattr(_tool_install, "run_command", command)
    output = lifecycle.invoke("_worker-apply", "copilot").stdout
    assert "legion-step copilot installed 1.0.125" in output
    assert installs == ["msiexec" if platform == "windows" else "npm"]
    assert not lifecycle.settings.exists()


@pytest.mark.usefixtures("recorded_tool_commands")
@pytest.mark.parametrize("tool", ["claude", "codex"])
def test_worker_account_add_retries_plugin_install(lifecycle: Lifecycle, monkeypatch: pytest.MonkeyPatch, tool: str) -> None:
    monkeypatch.setattr(_lifetime, "administrator", lambda: False)
    monkeypatch.setenv("FAKE_CLI_MARKETPLACE_CHECKOUT", str(lifecycle.source))
    lifecycle.enable(tool)
    protocol = str(EXCHANGE_PROTOCOL)
    identity = seed_worker_identity(lifecycle.home)
    query = ["_remote", "account", protocol, identity, f"{tool}1"]
    add = ["_remote", "account-add", protocol, identity, f"{tool}1", tool]
    with monkeypatch.context() as failing:
        failing.setenv("FAKE_CLI_FAIL", "add" if tool == "codex" else "install")
        assert lifecycle.invoke(*add, code=2).stdout.strip() == "could not complete the worker request"
    assert json.loads(lifecycle.invoke(*query).stdout) == {"state": "absent", "tool": tool}
    assert lifecycle.invoke(*add).stdout.strip() == "added"
    lifecycle.assert_plugin(tool, lifecycle.account(tool), lifecycle.version)
    assert lifecycle.invoke(*add).stdout.strip() == f"skip: account {tool}1 (already done)"


@pytest.mark.usefixtures("recorded_tool_commands")
@pytest.mark.parametrize("contents", [b"", b'cli_auth_credentials_store = "file"\nother = true\n', b"other = true\n"])
def test_worker_codex_add_preserves_filled_config(lifecycle: Lifecycle, monkeypatch: pytest.MonkeyPatch, contents: bytes) -> None:
    monkeypatch.setattr(_lifetime, "administrator", lambda: False)
    monkeypatch.setenv("FAKE_CLI_MARKETPLACE_CHECKOUT", str(lifecycle.source))
    lifecycle.enable("codex")
    protocol = str(EXCHANGE_PROTOCOL)
    identity = seed_worker_identity(lifecycle.home)
    add = ["_remote", "account-add", protocol, identity, "codex1", "codex"]
    # Leave a profile that the worker has saved but whose plugin install did not finish.
    with monkeypatch.context() as failing:
        failing.setenv("FAKE_CLI_FAIL", "add")
        lifecycle.invoke(*add, code=2)
    config = lifecycle.account("codex") / "config.toml"
    config.write_bytes(contents)
    if contents == b"other = true\n":
        assert "Set cli_auth_credentials_store" in lifecycle.invoke(*add, code=2).stdout
        assert not (plugin_root("codex", config.parent) / "plugin.json").exists()
    else:
        assert lifecycle.invoke(*add).stdout.strip() == "added"
    assert config.read_bytes() == (contents or b'cli_auth_credentials_store = "file"\n')


@pytest.mark.usefixtures("recorded_tool_commands")
def test_update_announces_marketplace_before_the_listing_returns(lifecycle: Lifecycle, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]) -> None:
    lifecycle.enable("codex")
    lifecycle.outlander("codex").mkdir()
    run = _plugins.run_command
    seen: list[str] = []

    def listing(command: str, arguments: Sequence[str], **options: Any) -> RunResult:
        if "marketplace" in arguments and "list" in arguments:
            seen.append(capsys.readouterr().out)
        return run(command, arguments, **options)

    monkeypatch.setattr(_plugins, "run_command", listing)
    assert main.main(["--home", str(lifecycle.home), "update", "--source", str(lifecycle.source), "--dry-run"], standalone_mode=False) == 0
    assert len(seen) == 1
    ordered(seen[0], "Checking the update source...", "Checking Codex marketplaces")
    assert str(lifecycle.outlander("codex")) in seen[0]
    assert capsys.readouterr().out.splitlines()[-1] == "Preview complete. Nothing changed."


@pytest.mark.usefixtures("recorded_tool_commands")
def test_update_scans_the_plugin_cache_once_after_the_announced_probes(lifecycle: Lifecycle, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]) -> None:
    lifecycle.enable("codex")
    lifecycle.install()
    cache = plugin_root("codex", lifecycle.outlander("codex"))
    scan = Path.rglob
    progress: list[str] = []

    def record_scan(folder: Path, pattern: str) -> Iterator[Path]:
        if folder == cache and pattern == "plugin.json":
            progress.append(capsys.readouterr().out)
        return scan(folder, pattern)

    monkeypatch.setattr(Path, "rglob", record_scan)
    assert main.main(["--home", str(lifecycle.home), "update", "--source", str(lifecycle.source), "--dry-run"], standalone_mode=False) == 0

    assert len(progress) == 1, progress
    ordered(progress[0], "Checking Codex marketplaces", "Checking Codex plugins")
    assert capsys.readouterr().out.splitlines()[-1] == "Preview complete. Nothing changed."


@pytest.mark.usefixtures("recorded_tool_commands")
def test_update_and_install_use_a_custom_catalog_tool(lifecycle: Lifecycle) -> None:
    lifecycle.enable("codex")
    lifecycle.outlander("codex").mkdir()
    path = lifecycle.source / "plugins/legion/tools.json"
    catalog = read_json(path)
    entry = next(tool for tool in catalog["tools"] if tool["id"] == "codex")
    catalog["tools"] = [{**entry, "id": "custom"}]
    path.write_text(json.dumps(catalog), encoding="utf-8")

    output = lifecycle.invoke("update", "--source", str(lifecycle.source), "--dry-run").output

    ordered(output, "Checking custom marketplaces", "Checking custom plugins", "Preview complete. Nothing changed.")

    output = lifecycle.install().output
    ordered(output, "Install legion for custom", f"installed legion {lifecycle.version}", NEXT_CLI)
    lifecycle.assert_plugin("codex", lifecycle.outlander("codex"), lifecycle.version)


@pytest.mark.usefixtures("recorded_tool_commands")
def test_update_reports_an_account_missing_from_the_selected_catalog(lifecycle: Lifecycle, monkeypatch: pytest.MonkeyPatch) -> None:
    path = lifecycle.source / "plugins/legion/tools.json"
    catalog = read_json(path)
    assert catalog["wiki"]
    catalog["tools"] = [tool for tool in catalog["tools"] if tool["id"] != "codex"]
    path.write_text(json.dumps(catalog), encoding="utf-8")
    lifecycle.settings.parent.mkdir(parents=True)
    settings = {
        "schemaVersion": 1,
        "agents": [{"id": "codex1", "tool": "codex", "configDir": str(lifecycle.account("codex"))}],
        "channels": [],
        "knowledgeEnabled": True,
    }
    lifecycle.settings.write_text(json.dumps(settings), encoding="utf-8")
    monkeypatch.setattr(_knowledge_hub, "needs_initialization", lambda _home: False)

    output = lifecycle.invoke("update", "--source", str(lifecycle.source), "--dry-run", code=1).output

    ordered(output, "Checking the knowledge hub...", "codex1 knowledge check failed. The selected catalog does not list codex.", "Checking the installed Legion command...")
    assert [line for line in output.splitlines() if line.startswith("Update failed")] == ["Update failed. Nothing changed."]
    assert output.splitlines()[-1] == "Update failed. Nothing changed."


def test_update_reports_one_result_when_planning_raises_unexpectedly(lifecycle: Lifecycle, monkeypatch: pytest.MonkeyPatch) -> None:
    def broken_catalog(*_args: object) -> None:
        raise RuntimeError("test error in catalog loading")

    monkeypatch.setattr(_lifecycle, "load_catalog", broken_catalog)

    output = lifecycle.invoke("update", "--source", str(lifecycle.source), "--dry-run", code=1).output

    assert output.splitlines() == ["Checking the update source...", "Update failed. Unexpected error (RuntimeError)."]


@pytest.mark.parametrize("interrupted", ["pointer", "initial-commit", None])
@pytest.mark.usefixtures("recorded_tool_commands")
def test_update_repairs_interrupted_hub_initialization(lifecycle: Lifecycle, monkeypatch: pytest.MonkeyPatch, interrupted: str | None) -> None:
    monkeypatch.setattr(_user_path, "persistent_folders", list)
    lifecycle.install()
    lifecycle.settings.parent.mkdir(parents=True, exist_ok=True)
    lifecycle.settings.write_text('{"schemaVersion":1,"agents":[],"channels":[],"knowledgeEnabled":true}', encoding="utf-8")
    _knowledge_hub.initialize(lifecycle.home, [])
    hub = lifecycle.home / ".legion/knowledge"
    head = hub / ".git/HEAD"
    pointer = lifecycle.home / ".config/llm-wiki/config.json"
    if interrupted == "pointer":
        pointer.unlink()
    else:
        pointer.write_text('{"hub_path":"~/other-hub"}', encoding="utf-8")
    if interrupted == "initial-commit":
        (hub / ".git").mkdir()
        write_shim(lifecycle.bin_dir, "git", Path(__file__).with_name("fake_cli.py"))

        def run_git(_command: str, args: Sequence[str], *, cwd: Path) -> RunResult:
            assert cwd == hub
            match list(args):
                case ["rev-parse", "--show-toplevel"]:
                    output = str(hub)
                case ["rev-parse", "--verify", "HEAD"]:
                    return RunResult(exit_code=0 if head.exists() else 1, output="", error="", timed_out=False)
                case ["config", _]:
                    output = "fixture identity"
                case ["add", "-A"]:
                    output = ""
                case ["commit", "-m", _]:
                    head.touch()
                    output = ""
                case _:
                    pytest.fail(f"Unexpected git arguments: {args}")
            return RunResult(exit_code=0, output=output, error="", timed_out=False)

        monkeypatch.setattr(_knowledge_hub, "run_command", run_git)

    arguments = ("update", "--source", str(lifecycle.source))
    preview = lifecycle.invoke(*arguments, "--dry-run").output
    assert ("Prepare the knowledge hub" in preview) == (interrupted is not None)
    if interrupted == "pointer":
        assert not pointer.exists()
    if interrupted == "initial-commit":
        assert not head.exists()

    result = lifecycle.invoke(*arguments, "--yes")

    assert "Relaunch" not in result.output
    assert read_json(pointer)["hub_path"] == ("~/.legion/knowledge" if interrupted == "pointer" else "~/other-hub")
    if interrupted == "initial-commit":
        assert head.exists()
    assert "Prepare the knowledge hub" not in lifecycle.invoke(*arguments, "--dry-run").output


@pytest.mark.parametrize("verb", ["update", "setup"])
@pytest.mark.usefixtures("recorded_tool_commands")
def test_update_only_summarizes_a_failed_knowledge_git_command(lifecycle: Lifecycle, monkeypatch: pytest.MonkeyPatch, verb: str) -> None:
    monkeypatch.setattr(_user_path, "persistent_folders", list)
    lifecycle.settings.parent.mkdir(parents=True)
    lifecycle.settings.write_text('{"schemaVersion":1,"agents":[],"channels":[],"knowledgeEnabled":true}', encoding="utf-8")
    write_shim(lifecycle.bin_dir, "git", Path(__file__).with_name("fake_cli.py"))

    def run_git(_command: str, args: Sequence[str], *, cwd: Path) -> RunResult:
        assert cwd == lifecycle.home / ".legion/knowledge"
        if args[0] == "commit":
            return RunResult(exit_code=23, output="", error="raw commit hook diagnostic", timed_out=False)
        return RunResult(exit_code=0, output="fixture identity", error="", timed_out=False)

    monkeypatch.setattr(_knowledge_hub, "run_command", run_git)
    arguments = ("update", "--source", str(lifecycle.source)) if verb == "update" else ("setup", "--knowledge")
    output = lifecycle.invoke(*arguments, "--yes", code=1).output

    if verb == "update":
        ordered(output, "knowledge hub failed: git commit exited with code 23", "then run legion update again", "Update incomplete.")
        assert "raw commit hook diagnostic" not in output
    else:
        assert "git failed: raw commit hook diagnostic" in output


@pytest.mark.parametrize("tool", list(CONFIG))
def test_lifecycle_targets_keep_stock_and_host_accounts_and_skip_guests(lifecycle: Lifecycle, tool: str) -> None:
    lifecycle.enable(tool)
    catalog = _catalog.load_catalog(lifecycle.source, "release")
    entry = _catalog.catalog_tool(catalog, tool)
    outlander = lifecycle.outlander(tool)
    managed = lifecycle.account(tool)
    agents = [
        agent("default", outlander, tool),
        agent("managed", managed, tool),
        agent("container", lifecycle.home / "container", "codex" if tool == "codex" else "claude").model_copy(update={"worker": "container"}),
        agent("other", lifecycle.home / "other", "codex" if tool == "claude" else "claude"),
        Agent.model_validate({"id": "remote", "tool": tool, "worker": "build-box"}),
    ]

    settings = settings_for(*agents)
    settings.workers = [Worker(id="build-box", identity="a" * 32, os="linux")]
    assert _targets.folders(lifecycle.home, entry, settings) == [(outlander, tool), (managed, tool)]


@pytest.mark.integration
@pytest.mark.parametrize("with_codex", [False, True])
def test_install_skips_copilot_stand_in_and_installs_legion(lifecycle: Lifecycle, with_codex: bool) -> None:
    stand_in = lifecycle.bin_dir / "stand-in.py"
    stand_in.write_text("import sys\nprint('GitHub Copilot CLI was not found.' * 100, file=sys.stderr)\nsys.exit(127)\n", encoding="utf-8")
    write_shim(lifecycle.bin_dir, "copilot", stand_in)
    if with_codex:
        lifecycle.enable("codex")

    output = lifecycle.install().output

    ordered(output, "skip: copilot (could not verify the Copilot CLI version on PATH)\nnpm install -g @github/copilot", "Refresh the legion command", f"legion command {lifecycle.version} installed")
    assert "GitHub Copilot CLI was not found" not in output
    assert "Install legion for copilot" not in output
    assert "Install failed." not in output
    assert read_json(lifecycle.uv)["version"] == lifecycle.version
    if with_codex:
        lifecycle.assert_plugin("codex", lifecycle.outlander("codex"), lifecycle.version)
        assert NO_CLI not in output
    else:
        assert output.endswith(NEXT_CLI)


@pytest.mark.usefixtures("recorded_tool_commands")
@pytest.mark.parametrize("rejected", [("claude",), tuple(CONFIG)])
def test_install_avoids_rejected_guardian_tools(lifecycle: Lifecycle, monkeypatch: pytest.MonkeyPatch, rejected: tuple[str, ...]) -> None:
    lifecycle.enable(*rejected)
    for tool in rejected:
        monkeypatch.setitem(fake_cli.BANNERS, tool, "Other CLI 2.1.0")

    output = lifecycle.install().output

    assert "skip: claude (could not verify the Claude Code version on PATH)" in output
    if len(rejected) == 1:
        assert output.endswith(NEXT_CLI.replace("--tool claude", "--tool codex"))
    else:
        ordered(output, NO_CLI, "command on PATH is not the real CLI")
        assert "legion tool install" not in output


@pytest.mark.usefixtures("recorded_tool_commands")
@pytest.mark.parametrize("scenario", ["recipe", "hints", "partial-failure", "linux", "macos"])
def test_install_with_a_member_cli(lifecycle: Lifecycle, monkeypatch: pytest.MonkeyPatch, scenario: str) -> None:
    plugin = lifecycle.source / "plugins/legion"
    if scenario == "hints":
        monkeypatch.setattr(_tool_install, "sys", SimpleNamespace(platform="linux"))
    elif scenario in ("linux", "macos"):
        monkeypatch.setattr(_tool_install, "current_platform", lambda: scenario)
    for tool in CONFIG:
        skill = Path("skills") / f"legion-{tool}"
        (plugin / skill).mkdir(parents=True)
        (plugin / skill / "SKILL.md").touch()
        descriptor = read_json(REPO / "plugins/legion" / skill / "tool.json")
        if tool == "claude":
            descriptor["roles"] = ["member"]
        elif scenario == "hints":
            descriptor["install"]["linux"]["commands"] = []
            descriptor["install"]["linux"]["docs"] = f"Linux instructions for {tool}"
        elif scenario in ("linux", "macos"):
            descriptor["install"][scenario]["commands"] = [] if tool == "codex" else [["prepare", "copilot"], ["install", "copilot"]]
            descriptor["install"][scenario]["docs"] = ""
        (plugin / skill / "tool.json").write_text(json.dumps(descriptor), encoding="utf-8")
    monkeypatch.setattr(_validate, "PLUGIN_ROOT", plugin)
    lifecycle.enable("claude")

    if scenario == "partial-failure":
        lifecycle.enable("codex")
        monkeypatch.setenv("FAKE_CLI_FAIL", "plugin add")
        output = lifecycle.install(code=1).output
        ordered(output, "failed: codex exited 1", f"installed ({lifecycle.version})", "Install failed.")
        assert NO_CLI not in output
    else:
        output = lifecycle.install().output

    lifecycle.assert_plugin("claude", lifecycle.outlander("claude"), lifecycle.version)
    if scenario == "recipe":
        assert output.endswith(NEXT_CLI.replace("--tool claude", "--tool codex"))
    elif scenario == "hints":
        assert output.endswith(f"{NO_CLI}\nNext: follow the CLI install hints.\nLinux instructions for codex\nLinux instructions for copilot\nThen run `legion install` again to install the plugin.\n")
        assert "install.ps1" not in output
        assert "legion tool install" not in output
    elif scenario in ("linux", "macos"):
        assert "skip: copilot (not installed)\nprepare copilot\ninstall copilot\n" in output
        assert "install.ps1" not in output


@pytest.mark.parametrize("member_only", [True, False])
def test_guardian_without_an_install_hint(lifecycle: Lifecycle, monkeypatch: pytest.MonkeyPatch, member_only: bool) -> None:
    lifecycle.enable("legion")
    monkeypatch.setattr(_tool_install, "current_platform", lambda: "windows")
    tool = _tool_install.load_tools()[0]
    if member_only:
        tool.roles = ["member"]
    else:
        tool.install.windows = None
        tool.install.hint = ""
    assert _lifecycle.guardian_hint([tool], {"legion command"}, set()) == [NO_CLI]


@pytest.mark.usefixtures("recorded_tool_commands")
@pytest.mark.parametrize("verb", ["install", "update"])
def test_version_probe_reports_timeout(lifecycle: Lifecycle, monkeypatch: pytest.MonkeyPatch, verb: str) -> None:
    lifecycle.enable("codex")
    probe = Mock(return_value=RunResult(exit_code=-1, output="", error="", timed_out=True))
    if verb == "update":
        probe.side_effect = CommandTimeoutError("Child command timed out")
    monkeypatch.setattr(_tool_version, "run_command", probe)
    output = lifecycle.invoke(verb, "--source", str(lifecycle.source), "--dry-run").output
    assert "skip: codex (timed out verifying the Codex version on PATH)" in output


@pytest.mark.usefixtures("recorded_tool_commands")
def test_declined_install_without_a_cli_omits_guardian_hint(lifecycle: Lifecycle, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(_tool_install, "current_platform", lambda: "macos")
    output = lifecycle.install(answer="n\n").output
    assert "skip: codex (not installed)\nbash -c " in output
    assert "https://chatgpt.com/codex/install.sh" in output
    assert "install.ps1" not in output
    ordered(output, QUESTION, "Nothing changed.")
    assert NO_CLI not in output


@pytest.mark.usefixtures("recorded_tool_commands")
def test_scheduled_replacement_omits_guardian_hint(lifecycle: Lifecycle, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(_uv_tool, "install", Mock(return_value=_uv_tool.Result("scheduled", ("Replacement pending.",))))
    output = lifecycle.install().output
    ordered(output, "replacement scheduled", "Replacement pending.")
    assert NO_CLI not in output


@pytest.mark.parametrize("dry_run", [False, True])
def test_empty_install_plan_ready_targets(dry_run: bool) -> None:
    changes = Plan("install", dry_run=dry_run, current_targets={"legion command"})
    results = apply(changes)
    assert results.ready_targets == (set() if dry_run else {"legion command"})
    results.ready_targets.clear()
    assert changes.current_targets == {"legion command"}


@pytest.mark.usefixtures("recorded_tool_commands")
def test_stock_command_without_a_version_banner_skips_the_probe(lifecycle: Lifecycle, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    lifecycle.enable("codex")
    entry = _catalog.catalog_tool(_catalog.load_catalog(lifecycle.source, "release"), "codex")
    skill = Path("skills/legion-codex")
    (tmp_path / skill).mkdir(parents=True)
    (tmp_path / skill / "SKILL.md").touch()
    (tmp_path / "tools.json").write_text('{"schemaVersion":1,"tools":[{"id":"codex"}]}', encoding="utf-8")
    descriptor = read_json(REPO / "plugins/legion" / skill / "tool.json")
    del descriptor["versionBanner"]
    (tmp_path / skill / "tool.json").write_text(json.dumps(descriptor), encoding="utf-8")
    monkeypatch.setattr(_validate, "PLUGIN_ROOT", tmp_path)
    progress: list[str] = []
    assert _targets.stock_problem(entry, progress.append) is None
    assert not progress


@pytest.mark.usefixtures("recorded_tool_commands")
def test_install_omits_guardian_hint_when_plugin_failure_skips_command(lifecycle: Lifecycle, monkeypatch: pytest.MonkeyPatch) -> None:
    lifecycle.enable("codex")
    monkeypatch.setenv("FAKE_CLI_FAIL", "plugin add")
    output = lifecycle.install(code=1).output
    ordered(output, "failed: codex exited 1", "skipped (no successful plugin copy)", "Install failed.")
    assert NO_CLI not in output
    assert "legion tool install" not in output


@pytest.mark.usefixtures("recorded_tool_commands")
@pytest.mark.parametrize(
    ("banner", "reason"),
    [
        ("Other CLI 1.0.125.", "could not verify the Copilot CLI version on PATH"),
        ("GitHub Copilot CLI 1.0.124.", "version 1.0.124 is older than 1.0.125. Update it"),
    ],
)
def test_install_skips_unusable_copilot_on_every_run(lifecycle: Lifecycle, monkeypatch: pytest.MonkeyPatch, banner: str, reason: str) -> None:
    lifecycle.enable("copilot")
    monkeypatch.setitem(fake_cli.BANNERS, "copilot", banner)
    for attempt in range(2):
        output = lifecycle.install().output
        if attempt:
            assert "Nothing to do." in output
        ordered(output, "Checking the Copilot CLI version on PATH...", f"skip: copilot ({reason})\nnpm install -g @github/copilot")
        assert output.endswith(NEXT_CLI)
        assert not lifecycle.outlander("copilot").exists()
        assert read_json(lifecycle.uv)["version"] == lifecycle.version


@pytest.mark.usefixtures("recorded_tool_commands")
def test_install_fails_accounts_using_rejected_path_command(lifecycle: Lifecycle, monkeypatch: pytest.MonkeyPatch) -> None:
    lifecycle.enable("copilot")
    monkeypatch.setitem(fake_cli.BANNERS, "copilot", "GitHub Copilot CLI 1.0.124.")
    folders = [lifecycle.account("copilot"), lifecycle.account("copilot").with_name("copilot2")]
    save_settings(lifecycle.home, settings_for(*(agent(folder.name, folder, "copilot") for folder in folders)))

    output = lifecycle.install(code=1).output

    for folder in folders:
        assert f"{folder}  failed: version 1.0.124 is older than 1.0.125" in output
        assert not folder.exists()
    assert "skipped (no successful plugin copy)" in output
    assert not lifecycle.outlander("copilot").exists()
    assert not lifecycle.uv.exists()


@pytest.mark.usefixtures("recorded_tool_commands")
@pytest.mark.parametrize("platform", ["linux", "windows"])
def test_update_fails_account_without_using_rejected_command_for_plugins_or_knowledge(lifecycle: Lifecycle, monkeypatch: pytest.MonkeyPatch, platform: str) -> None:
    monkeypatch.setattr(_tool_install, "current_platform", lambda: platform)
    lifecycle.enable("copilot", "codex")
    monkeypatch.setitem(fake_cli.BANNERS, "codex", "Other CLI 0.172.0")
    folder = lifecycle.account("codex")
    folder.mkdir(parents=True)
    private_bin = lifecycle.home / "registered bin"
    write_shim(private_bin, "codex", Path(fake_cli.__file__))
    [command] = private_bin.iterdir()
    explicit = folder.with_name("codex2")
    settings = settings_for(agent("codex1", folder), agent("codex2", explicit, command=str(command)))
    settings.knowledge_enabled = True
    save_settings(lifecycle.home, settings)

    output = lifecycle.invoke("update", "--source", str(lifecycle.source), "--dry-run", code=1).output

    notice = "skip: codex (could not verify the Codex version on PATH)"
    if platform == "windows":
        assert f"{notice}\nirm https://chatgpt.com/codex/install.ps1 | iex" in output
    else:
        assert "install.ps1" not in output
        assert f"{notice}\nbash -c " in output
        assert "https://chatgpt.com/codex/install.sh | CODEX_NON_INTERACTIVE=1 sh" in output
    assert "Checking the Codex version on PATH..." in output
    assert "Checking Codex marketplaces for codex1" not in output
    assert f"Ensure llm-wiki for codex2 in {explicit}" in output
    assert f"Codex for codex1 ({folder}) check failed. could not verify the Codex version on PATH." in output
    assert not (folder / "fake-cli.log").exists()
    assert "Install the Copilot plugin" in output


@pytest.mark.usefixtures("recorded_tool_commands")
def test_install_keeps_an_explicit_command_when_stock_fails(lifecycle: Lifecycle, monkeypatch: pytest.MonkeyPatch) -> None:
    lifecycle.enable("claude")
    monkeypatch.setitem(fake_cli.BANNERS, "claude", "Other CLI 2.1.0")
    private_bin = lifecycle.home / "registered bin"
    write_shim(private_bin, "claude", Path(fake_cli.__file__))
    [command] = private_bin.iterdir()
    folder = lifecycle.account("claude")
    save_settings(lifecycle.home, settings_for(agent("claude1", folder, "claude", str(command))))

    output = lifecycle.install().output

    assert "skip: claude (could not verify the Claude Code version on PATH)" in output
    assert NO_CLI not in output
    assert not lifecycle.outlander("claude").exists()
    lifecycle.assert_plugin("claude", folder, lifecycle.version)


@pytest.mark.integration
def test_fresh_install_without_a_cli(lifecycle: Lifecycle) -> None:
    result = lifecycle.install()
    ordered(
        result.output,
        *(f"skip: {tool} (not installed)" for tool in CONFIG),
        "Install plan:",
        QUESTION + "\n",
        WAITING,
        f"Preparing locked dependencies for legion {lifecycle.version}...",
        f"Installing legion {lifecycle.version} with uv...",
        f"legion command {lifecycle.version} installed",
        NEXT_CLI,
    )
    state = read_json(lifecycle.uv)
    assert state["version"] == lifecycle.version
    assert Path(state["source"]) == lifecycle.source / "plugins/legion"
    commands = calls(lifecycle.uv.with_suffix(".log"))
    assert ["export", "--frozen", "--no-default-groups", "--extra", "mcp", "--no-emit-project", "--no-hashes"] in commands
    (install,) = [command for command in commands if command[:2] == ["tool", "install"]]
    assert not Path(install[4]).exists()
    assert commands.count(["tool", "update-shell"]) == int(sys.platform == "win32")
    assert not lifecycle.settings.exists()
    assert not any(lifecycle.outlander(tool).exists() for tool in CONFIG)


@pytest.mark.integration
def test_uv_install_failure_keeps_the_plugin_copy(lifecycle: Lifecycle, monkeypatch: pytest.MonkeyPatch) -> None:
    lifecycle.enable("claude")
    monkeypatch.setenv("FAKE_UV_FAIL", "install")
    result = lifecycle.install(code=1)
    ordered(result.output, f"claude plugin install {PLUGIN}", WAITING, "Results:", "failed: uv tool install exited 1")
    lifecycle.assert_plugin("claude", lifecycle.outlander("claude"), lifecycle.version)
    assert not lifecycle.uv.exists()
    (install,) = [command for command in calls(lifecycle.uv.with_suffix(".log")) if command[:2] == ["tool", "install"]]
    assert not Path(install[4]).exists()
    assert not (lifecycle.home / ".legion/run/stop").exists()


@pytest.mark.integration
def test_uv_export_failure_stops_before_installing(lifecycle: Lifecycle, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("FAKE_UV_FAIL", "export")
    result = lifecycle.install(code=1)
    assert "failed: uv export failed" in result.output
    assert not any(command[:2] == ["tool", "install"] for command in calls(lifecycle.uv.with_suffix(".log")))
    assert not (lifecycle.home / ".legion/run/stop").exists()


@pytest.mark.usefixtures("recorded_tool_commands")
def test_update_warns_about_each_active_dispatch_before_asking(lifecycle: Lifecycle) -> None:
    assert reserve(lifecycle.home, "waiting")
    assert reserve(lifecycle.home, "working")
    me = psutil.Process()
    assert _journal.claim(lifecycle.home, "working", me.pid, me.create_time())
    assert reserve(lifecycle.home, "finished")
    assert _journal.claim(lifecycle.home, "finished", 235, time.time())
    assert _journal.finish(lifecycle.home, "finished", 235, "done", exit_code=0)
    result = lifecycle.invoke("update", "--source", str(lifecycle.source), answer="n\n")
    warnings = [line for line in result.output.split(QUESTION)[0].splitlines() if "force-ended" in line]
    assert len(warnings) == 2
    for warning, id in zip(warnings, ("waiting", "working"), strict=True):
        assert all(value in warning for value in (id, "claude-a", "started", "stopped", "30 seconds"))
    assert not _stop_event.stop_path(lifecycle.home).exists()
    assert result.output.splitlines()[-1] == "Update declined. Nothing changed."
    assert result.output.count(QUESTION) == 1


@pytest.mark.parametrize("purge", [False, True])
@pytest.mark.usefixtures("recorded_tool_commands")
def test_uninstall_and_dry_run_refuse_active_dispatches(lifecycle: Lifecycle, purge: bool) -> None:
    home = lifecycle.home
    # A slow host must not let the waiting run's claim window lapse mid-test.
    assert reserve(home, "waiting", claim_seconds=3600)
    assert reserve(home, "running", claim_seconds=3600)
    pid = os.getpid()
    assert _journal.claim(home, "running", pid, psutil.Process(pid).create_time())
    assert reserve(home, "expired", claim_seconds=-1)
    args = ["uninstall", *(["--purge"] if purge else [])]
    reason = "active dispatches: "
    for option in ("--dry-run", "--yes"):
        result = lifecycle.invoke(*args, option, code=1)
        match = re.search(rf"{reason}([^;\n]+);", result.output)
        assert match is not None, result.output
        assert set(match[1].split(", ")) == {"waiting", "running"}
        assert "expired" not in result.output
        assert not _stop_event.stop_path(home).exists()
    expired = _journal.get(home, "expired")
    assert expired is not None
    assert expired["state"] == "failed"
    _journal.fail_unclaimed(home, "waiting", "fixture finished")
    assert _journal.finish(home, "running", pid, "done", exit_code=0)
    result = lifecycle.invoke(*args, "--dry-run")
    assert reason not in result.output


def assert_update_refuses_surviving_runner(lifecycle: Lifecycle, monkeypatch: pytest.MonkeyPatch, runner: psutil.Process) -> None:
    home = lifecycle.home
    attempts = 0
    original_signals = {"terminate": psutil.Process.terminate, "kill": psutil.Process.kill}

    def deny_runner(process: psutil.Process, *, action: str) -> None:
        nonlocal attempts
        if process == runner:
            attempts += 1
            raise psutil.AccessDenied(process.pid)
        original_signals[action](process)

    args = ("update", "--source", str(lifecycle.source), "--yes")
    with monkeypatch.context() as denial:
        denial.setattr(_process, "STOP_SECONDS", 0.2)
        for action in original_signals:
            denial.setattr(psutil.Process, action, partialmethod(deny_runner, action=action))
        first = lifecycle.invoke(*args, code=1)
        assert not lifecycle.uv.exists()
        assert _journal.worktree_conflict(home, "wt") is None
        assert _journal.close_dispatch(home, "working") == "closed: dispatch working"
        retry = lifecycle.invoke(*args, code=1)
    for result in (first, retry):
        ordered(result.output, "Warning: dispatch working", f"process {runner.pid} (dispatch working)")
    assert attempts == 4
    assert not lifecycle.uv.exists()
    assert _journal.worktree_conflict(home, "wt") is None


@pytest.mark.parametrize("scenario", ["plain", "reused-pid", "denied-child", "denied-runner"])
@pytest.mark.integration
def test_update_force_stops_only_the_recorded_dispatch_process_tree(lifecycle: Lifecycle, monkeypatch: pytest.MonkeyPatch, scenario: str) -> None:
    home = lifecycle.home
    worktree = home / "wt"
    worktree.mkdir()
    ready = worktree / "ready"
    observed = worktree / "stop-observed"
    script = """
import os, subprocess, sys, time
from contextlib import nullcontext
from pathlib import Path
from legion.core import _stop_event

home, ready, observed = map(Path, sys.argv[1:4])
registration = nullcontext() if sys.argv[4] == 'denied-runner' else _stop_event.registered(home, account=('claude-a', 'claude', 'member'))
with registration:
    child_script = '''
import os, sys, time
from pathlib import Path
from legion.core import _stop_event
with _stop_event.registered(Path(sys.argv[1])):
    flag = Path(sys.argv[2])
    flag.write_text(str(os.getpid()), encoding='utf-8')
    time.sleep(90)
'''
    child_ready = ready.with_suffix('.child')
    child = subprocess.Popen([sys.executable, '-c', child_script, str(home), str(child_ready)])
    while not child_ready.is_file() or not child_ready.stat().st_size:
        time.sleep(0.01)
    marker = ready.with_suffix('.tmp')
    marker.write_text(f'{os.getpid()} {child_ready.read_text(encoding="utf-8")}', encoding='utf-8')
    marker.replace(ready)
    while not ready.with_name('release').exists():
        if _stop_event.stop_raised(home) and not observed.exists():
            observed.touch()
        time.sleep(0.01)
    child.terminate()
    child.wait()
"""
    runner = subprocess.Popen([sys.executable, "-c", script, str(home), str(ready), str(observed), scenario])
    dispatch_process = child = None
    try:

        def read_ready() -> str:
            with suppress(FileNotFoundError, PermissionError):
                if content := ready.read_text(encoding="utf-8"):
                    return content
            assert runner.poll() is None, "runner exited before publishing PIDs"
            return ""

        content = eventually(read_ready, "runner and child PIDs")
        pid, child_pid = map(int, content.split())
        dispatch_process = psutil.Process(pid)
        child = psutil.Process(child_pid)
        assert reserve(home, "working")
        started = dispatch_process.create_time()
        assert _journal.claim(home, "working", pid, started - 10 if scenario == "reused-pid" else started)
        monkeypatch.setattr(_stop_event, "WAIT_SECONDS", 0.5)
        if scenario == "denied-child":
            terminate = psutil.Process.terminate

            def deny_child(process: psutil.Process) -> None:
                if process == child:
                    raise psutil.AccessDenied(process.pid)
                terminate(process)

            monkeypatch.setattr(psutil.Process, "terminate", deny_child)
            monkeypatch.setattr(_process, "STOP_SECONDS", 0.2)

        if scenario == "denied-runner":
            assert_update_refuses_surviving_runner(lifecycle, monkeypatch, dispatch_process)
        else:
            result = lifecycle.invoke("update", "--source", str(lifecycle.source), "--yes", code=int(scenario == "reused-pid"))
            if scenario == "reused-pid":
                assert "legion is still running" in result.output
        assert observed.exists()
        row = _journal.get(home, "working")
        if scenario == "reused-pid":
            assert row is not None
            assert row["state"] == "lost"
            assert _stop_event.still_running(dispatch_process)
            assert _stop_event.still_running(child)
        elif scenario == "denied-runner":
            assert _stop_event.still_running(dispatch_process)
            assert not _stop_event.still_running(child)
        else:
            runner.wait(timeout=5)
            assert not _stop_event.still_running(dispatch_process)
            assert not _stop_event.still_running(child)
            result = lifecycle.invoke("wait", "working", "--timeout", "0", code=3)
            assert "stopped: working: force-stopped by legion update" in result.output
            assert read_json(lifecycle.uv)["version"] == lifecycle.version
        assert worktree.is_dir()
        assert not _stop_event.stop_path(home).exists()
    finally:
        if dispatch_process is not None:
            with suppress(psutil.NoSuchProcess):
                _process.end_tree(dispatch_process)
        elif runner.poll() is None:
            with suppress(psutil.NoSuchProcess):
                _process.end_tree(psutil.Process(runner.pid))
        runner.wait(timeout=5)


@pytest.mark.integration
def test_install_previews_uv_and_changes_nothing(lifecycle: Lifecycle) -> None:
    result = lifecycle.invoke("install", "--source", str(lifecycle.source), "--dry-run")
    ordered(result.output, "running legion sessions", "tool install", "--constraints", "--reinstall", "tool update-shell", "Nothing changed (dry run).")
    assert NO_CLI not in result.output
    assert not lifecycle.uv.exists()


@pytest.mark.usefixtures("recorded_tool_commands")
def test_base_install_and_setup_without_teams_imports(lifecycle: Lifecycle, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setitem(sys.modules, "keyring", None)
    monkeypatch.setitem(sys.modules, "microsoft_teams", None)
    lifecycle.install()
    lifecycle.invoke("setup", "--yes")
    (install,) = [command for command in calls(lifecycle.uv.with_suffix(".log")) if command[:2] == ["tool", "install"]]
    assert install[2].endswith("[mcp]")


@pytest.mark.parametrize("extras_listing", ["current", "unsupported"])
@pytest.mark.usefixtures("recorded_tool_commands")
def test_base_update_does_not_read_uv_receipt(lifecycle: Lifecycle, monkeypatch: pytest.MonkeyPatch, extras_listing: str) -> None:
    monkeypatch.setenv("FAKE_UV_EXTRAS_LISTING", extras_listing)
    monkeypatch.setenv("CLICOLOR_FORCE", "1")
    monkeypatch.delenv("NO_COLOR", raising=False)
    lifecycle.install()
    receipt = Path(os.environ["UV_TOOL_DIR"]) / "legion/uv-receipt.toml"
    receipt.write_text("synthetic receipt format\n", encoding="utf-8")
    lifecycle.publish_update()

    lifecycle.invoke("update", "--source", str(lifecycle.source), "--yes")

    commands = calls(lifecycle.uv.with_suffix(".log"))
    assert ["tool", "list", "--show-extras", "--color", "never"] in commands
    assert [command for command in commands if command[:2] == ["tool", "install"]][-1][2].endswith("[mcp]")
    assert read_json(lifecycle.uv)["version"] == UPDATED


@pytest.mark.usefixtures("recorded_tool_commands")
def test_update_refuses_other_extras_listing_failures(lifecycle: Lifecycle, monkeypatch: pytest.MonkeyPatch) -> None:
    lifecycle.install()
    lifecycle.publish_update()
    before = lifecycle.uv.read_bytes()
    monkeypatch.setenv("FAKE_UV_EXTRAS_LISTING", "failed")

    result = lifecycle.invoke("update", "--source", str(lifecycle.source), "--yes", code=1)

    assert "Could not check installed Legion extras." in result.output
    assert lifecycle.uv.read_bytes() == before


@pytest.mark.parametrize("mode", ["fresh", "same-version"])
@pytest.mark.usefixtures("recorded_tool_commands")
def test_setup_teams_refuses_older_uv_without_changes(lifecycle: Lifecycle, monkeypatch: pytest.MonkeyPatch, mode: str) -> None:
    if mode == "same-version":
        lifecycle.install()
    log = lifecycle.uv.with_suffix(".log")
    prior_calls = len(calls(log)) if log.exists() else 0
    before_tool = lifecycle.uv.read_bytes() if lifecycle.uv.exists() else None
    before_home = {path: None if path.is_dir() else path.read_bytes() for path in lifecycle.home.rglob("*")}
    monkeypatch.setenv("FAKE_UV_EXTRAS_LISTING", "unsupported")
    monkeypatch.setenv("CLICOLOR_FORCE", "1")
    monkeypatch.delenv("NO_COLOR", raising=False)

    for approval in ((), ("--yes",)):
        result = lifecycle.invoke("setup", "--teams", *approval, code=1)
        assert "uv self update" in result.stderr
        assert "package manager" in result.stderr
        assert {path: None if path.is_dir() else path.read_bytes() for path in lifecycle.home.rglob("*")} == before_home
        assert (lifecycle.uv.read_bytes() if lifecycle.uv.exists() else None) == before_tool
    commands = calls(log)[prior_calls:]
    assert ["tool", "list", "--show-extras", "--color", "never"] in commands
    assert all(command[:2] == ["tool", "list"] for command in commands)


@pytest.mark.parametrize("mode", ["fresh", "same-version"])
@pytest.mark.usefixtures("recorded_tool_commands")
def test_setup_teams_previews_applies_and_skips_on_repeat(lifecycle: Lifecycle, mode: str) -> None:
    already_installed = mode != "fresh"
    if already_installed:
        lifecycle.install()
    log = lifecycle.uv.with_suffix(".log")
    before = lifecycle.uv.read_bytes() if already_installed else None

    def installs() -> list[list[str]]:
        return [command for command in calls(log) if command[:2] == ["tool", "install"]]

    preview = lifecycle.invoke("setup", "--teams").output
    assert "Teams" in preview
    assert "Nothing changed. Run again with --yes to apply." in preview.splitlines()
    assert not lifecycle.settings.exists()
    assert (lifecycle.uv.read_bytes() if lifecycle.uv.exists() else None) == before
    assert len(installs()) == int(already_installed)

    lifecycle.invoke("setup", "--teams", "--yes")
    assert len(installs()) == int(already_installed) + 1
    assert installs()[-1][2].endswith("[mcp,teams]")
    assert ["export", "--frozen", "--no-default-groups", "--extra", "mcp", "--extra", "teams", "--no-emit-project", "--no-hashes"] in calls(log)

    result = lifecycle.invoke("setup", "--teams", "--yes")
    assert "already done" in result.output
    assert len(installs()) == int(already_installed) + 1


@pytest.mark.usefixtures("recorded_tool_commands")
def test_packaged_setup_teams_uses_the_default_folders_marketplace_copy(lifecycle: Lifecycle, monkeypatch: pytest.MonkeyPatch) -> None:
    lifecycle.enable("claude")
    monkeypatch.setenv("FAKE_CLI_MARKETPLACE_CHECKOUT", str(lifecycle.source))
    lifecycle.invoke("install", "--yes")
    bundle = lifecycle.home.parent / "wheel-data"
    bundle.mkdir()
    shutil.copyfile(lifecycle.source / "plugins/legion/plugin.json", bundle / "plugin.json")
    monkeypatch.setattr(_lifecycle, "PLUGIN_ROOT", bundle)
    shutil.rmtree(lifecycle.source)
    assert not lifecycle.settings.exists()

    lifecycle.invoke("setup", "--teams", "--yes")

    state = read_json(lifecycle.uv)
    assert state["extras"] == ["mcp", "teams"]
    assert Path(state["source"]) == plugin_root("claude", lifecycle.outlander("claude"))


@pytest.mark.parametrize("approval", ["interactive", "flag"])
@pytest.mark.usefixtures("recorded_tool_commands")
def test_setup_teams_runs_the_home_version_check_on_approval(lifecycle: Lifecycle, approval: str) -> None:
    lifecycle.install()
    stamp = lifecycle.home / ".legion/version"
    stamp.write_text("0.0.1\n", encoding="utf-8")

    lifecycle.invoke("setup", "--teams", answer="n\n")
    assert stamp.read_text(encoding="utf-8") == "0.0.1\n"

    if approval == "interactive":
        lifecycle.invoke("setup", "--teams", answer="y\n")
    else:
        lifecycle.invoke("setup", "--teams", "--yes")
    assert stamp.read_text(encoding="utf-8").strip() == lifecycle.version


@pytest.mark.usefixtures("recorded_tool_commands")
def test_update_retains_teams_without_fetching_the_remote_project(lifecycle: Lifecycle, monkeypatch: pytest.MonkeyPatch) -> None:
    lifecycle.enable("claude")
    lifecycle.add("claude")
    lifecycle.install()
    lifecycle.invoke("setup", "--teams", "--yes")
    lifecycle.publish_update()
    source = "example/fork"
    monkeypatch.setenv("FAKE_CLI_MARKETPLACE_CHECKOUT", str(lifecycle.source))
    monkeypatch.setenv("FAKE_CLI_MARKETPLACE_REPO", source)
    monkeypatch.setenv("FORCE_COLOR", "1")
    monkeypatch.setitem(sys.modules, "keyring", None)
    monkeypatch.setitem(sys.modules, "microsoft_teams", None)

    def get_bytes(url: str, _timeout: float) -> bytes:
        assert url == f"https://raw.githubusercontent.com/{source}/stable/plugins/legion/tools.json"
        return (lifecycle.source / "plugins/legion/tools.json").read_bytes()

    monkeypatch.setattr(_catalog, "get_bytes", get_bytes)

    lifecycle.invoke("update", "--source", source, "--yes")

    for folder in (lifecycle.account("claude"), lifecycle.outlander("claude")):
        lifecycle.assert_plugin("claude", folder, UPDATED)
    state = read_json(lifecycle.uv)
    assert state["version"] == UPDATED
    assert state["extras"] == ["mcp", "teams"]


@pytest.mark.usefixtures("recorded_tool_commands")
def test_detached_replacement_passes_installed_teams_to_uv(lifecycle: Lifecycle, monkeypatch: pytest.MonkeyPatch) -> None:
    lifecycle.install()
    lifecycle.invoke("setup", "--teams", "--yes")
    lifecycle.publish_update()
    tool = Path(os.environ["UV_TOOL_DIR"]) / "legion"
    monkeypatch.setattr(_uv_tool, "sys", SimpleNamespace(platform="win32", prefix=str(tool)))
    start = Mock()
    monkeypatch.setattr(_uv_tool._handover, "start", start)

    output = lifecycle.invoke("update", "--source", str(lifecycle.source), "--yes").output

    assert "replacement scheduled" in output
    command, cleanup = start.call_args.args
    assert command[1:4] == ["tool", "install", f"{lifecycle.source / 'plugins/legion'}[mcp,teams]"]
    pins = Path(command[5])
    assert "keyring==25.7.0" in pins.read_text(encoding="utf-8")
    assert pins.parent in cleanup
    assert read_json(lifecycle.uv)["version"] == lifecycle.version


def test_invalid_marketplace_source_is_redacted(lifecycle: Lifecycle) -> None:
    source = "https://example.invalid/repo?access_token=synthetic-unique-marker"
    result = lifecycle.invoke("install", "--dry-run", "--source", source, code=1)
    for output in (result.stdout, result.stderr):
        assert "synthetic-unique-marker" not in output
        assert "example.invalid" not in output
    assert "local checkout or a GitHub owner/repository" in result.stderr
    assert not list(lifecycle.home.iterdir())


def test_install_requires_uv_to_apply(lifecycle: Lifecycle, monkeypatch: pytest.MonkeyPatch) -> None:
    only_on_path(monkeypatch, lifecycle.bin_dir / "empty")
    assert "uv is missing" in lifecycle.invoke("install", "--dry-run").output
    output = lifecycle.install(code=1).output
    assert "failed: uv is missing" in output
    assert NO_CLI not in output
    assert not lifecycle.uv.exists()


def test_install_refuses_a_linked_legion_folder(lifecycle: Lifecycle) -> None:
    elsewhere = lifecycle.home.with_name("linked")
    elsewhere.mkdir()
    make_link(lifecycle.home / ".legion", elsewhere)
    assert "contains a link" in lifecycle.install(code=1).output
    assert not list(elsewhere.iterdir())
    assert not lifecycle.uv.exists()


@pytest.mark.skipif(sys.platform != "win32", reason="Windows schedules replacement from the installed uv environment")
@pytest.mark.integration
def test_update_from_the_installed_tool_waits_until_it_exits(lifecycle: Lifecycle) -> None:
    lifecycle.install()
    lifecycle.invoke("setup", "--teams", "--yes")
    lifecycle.publish_update()
    installed = Path(os.environ["UV_TOOL_DIR"]) / "legion"
    shutil.copytree(sys.prefix, installed, dirs_exist_ok=True)
    python = installed / Path(sys.executable).relative_to(sys.prefix)
    args = ["--home", str(lifecycle.home), "update", "--source", str(lifecycle.source), "--yes"]
    child = subprocess.run([str(python), __file__, json.dumps(args), ""], capture_output=True, text=True, encoding="utf-8", check=True, timeout=30)
    code, output = json.loads(child.stdout)
    assert code == 0, output
    assert output.splitlines()[-1] == f"Legion command replacement scheduled. Check {lifecycle.home / _uv_tool.HANDOVER_LOG} before restarting."
    receipt = lifecycle.home / ".legion/uv-source"
    stop = lifecycle.home / ".legion/run/stop"
    try:
        eventually(lambda: receipt.is_file() and not stop.exists(), "handover receipt and cleared stop marker")
    except WaitTimeoutError as error:
        log = lifecycle.home / ".legion/temp/uv-tool.log"
        detail = log.read_text(encoding="utf-8") if log.exists() else ""
        pytest.fail(f"{error}\n{detail}")
    assert read_json(lifecycle.uv)["version"] == UPDATED
    commands = calls(lifecycle.uv.with_suffix(".log"))
    assert [command for command in commands if command[:2] == ["tool", "install"]][-1][2].endswith("[mcp,teams]")


@pytest.mark.integration
def test_fresh_install_with_clis(lifecycle: Lifecycle) -> None:
    lifecycle.enable(*CONFIG)
    result = lifecycle.install()
    ordered(
        result.output,
        "Checking the Codex version on PATH...",
        "Install plan:",
        *(f"Install legion for {tool} in {lifecycle.outlander(tool)}" for tool in CONFIG),
        QUESTION + "\n",
        "claude plugin marketplace add",
        f"claude plugin install {PLUGIN}",
        f"codex plugin add {PLUGIN}",
        f"copilot plugin install {PLUGIN}",
        WAITING,
        "Results:",
        *(f"installed legion {lifecycle.version}" for _ in CONFIG),
        f"legion command {lifecycle.version} installed",
    )
    for tool in CONFIG:
        lifecycle.assert_plugin(tool, lifecycle.outlander(tool), lifecycle.version)
    assert read_json(lifecycle.uv) == {"version": lifecycle.version, "source": str(lifecycle.source / "plugins/legion"), "extras": ["mcp"]}
    assert not lifecycle.settings.exists()


@pytest.mark.integration
def test_repeat_install_skips_existing_plugins_and_uv(lifecycle: Lifecycle) -> None:
    lifecycle.enable("codex")
    lifecycle.install()
    folder = lifecycle.outlander("codex")
    files = [folder / "fake-cli.json", plugin_root("codex", folder) / "plugin.json", lifecycle.uv]
    before = [path.read_bytes() for path in files]
    cli_log, uv_log = folder / "fake-cli.log", lifecycle.uv.with_suffix(".log")
    cli_count, uv_count = len(calls(cli_log)), len(calls(uv_log))
    result = lifecycle.install()
    assert result.output.splitlines() == ["Nothing to do. Legion is already installed for the available targets."]
    assert [path.read_bytes() for path in files] == before
    assert all("list" in args for args in calls(cli_log)[cli_count:])
    assert all(args[1] in ("list", "dir") for args in calls(uv_log)[uv_count:])
    assert not lifecycle.settings.exists()


@pytest.mark.integration
def test_unchanged_checkout_update_reports_it_is_current(lifecycle: Lifecycle) -> None:
    lifecycle.enable("codex")
    lifecycle.install()
    result = lifecycle.invoke("update", "--source", str(lifecycle.source))
    assert result.output.splitlines()[-1] == "Legion is already up to date."
    assert "Planned changes" not in result.output


@pytest.mark.integration
def test_status_and_install_use_stock_default_folders(lifecycle: Lifecycle, monkeypatch: pytest.MonkeyPatch) -> None:
    lifecycle.enable("claude", "codex")
    overrides = {tool: lifecycle.home / f"override-{tool}" for tool in CONFIG}
    for tool, variable in CONFIG.items():
        monkeypatch.setenv(variable, str(overrides[tool]))
    lifecycle.add("claude")
    lifecycle.install()
    account = lifecycle.account("claude")
    claude, codex = (lifecycle.outlander(tool) for tool in ("claude", "codex"))
    logs = [folder / "fake-cli.log" for folder in (account, claude, codex)]
    before = [calls(log) for log in logs]
    result = lifecycle.invoke("status")
    ordered(
        result.output,
        "accounts\n",
        f"claude1  claude  local  {account}  legion {lifecycle.version}",
        "outlanders\n",
        f"claude  {claude}  legion {lifecycle.version}",
        f"codex  {codex}  legion {lifecycle.version}",
    )
    after = [calls(log) for log in logs]
    assert after[0][len(before[0]) :] == [["plugin", "list", "--json"], ["plugin", "marketplace", "list", "--json"]]
    assert after[1:] == before[1:]
    report = json.loads(lifecycle.invoke("status", "--json").output)["data"]
    assert [row["tool"] for row in report["outlanders"]] == ["claude", "codex"]
    assert [calls(log) for log in logs] == after
    assert not any(folder.exists() for folder in overrides.values())
    assert not lifecycle.outlander("copilot").exists()


@pytest.mark.integration
def test_install_repairs_unregistered_marketplace_with_cached_plugin(lifecycle: Lifecycle) -> None:
    lifecycle.enable("claude")
    lifecycle.install()
    folder = lifecycle.outlander("claude")
    state_file = folder / "fake-cli.json"
    state = read_json(state_file)
    state["marketplaces"] = {}
    state_file.write_text(json.dumps(state), encoding="utf-8")
    assert f"claude  {folder}  legion {lifecycle.version}" in lifecycle.invoke("status").output
    result = lifecycle.install()
    ordered(result.output, "claude plugin marketplace add", f"claude plugin install {PLUGIN}")
    lifecycle.assert_plugin("claude", folder, lifecycle.version)


@pytest.mark.parametrize("tool", CONFIG)
@pytest.mark.usefixtures("recorded_tool_commands")
def test_install_enables_a_disabled_plugin_with_a_cached_version(lifecycle: Lifecycle, tool: str) -> None:
    lifecycle.enable(tool)
    lifecycle.install()
    folder = lifecycle.outlander(tool)
    state_file = folder / "fake-cli.json"
    state = read_json(state_file)
    state["disabled"] = [PLUGIN]
    if tool == "copilot":
        state["plugins"].insert(0, "legion@other")
    state_file.write_text(json.dumps(state), encoding="utf-8")
    assert f"{tool}  {folder}  legion {lifecycle.version}" in lifecycle.invoke("status").output
    result = lifecycle.install()
    assert f"{tool} plugin {'add' if tool == 'codex' else 'install'} {PLUGIN}" in result.output
    assert "plugin marketplace add" not in result.output
    assert read_json(state_file)["disabled"] == []
    args = ["plugin", "list", "--json"]
    if tool == "codex":
        args += ["--marketplace", "ps-legion-marketplace"]
    assert args in calls(folder / "fake-cli.log")


@pytest.mark.parametrize("fault", ["disabled", "orphaned"])
@pytest.mark.usefixtures("recorded_tool_commands")
def test_setup_repairs_a_managed_cache_without_an_enabled_registration(lifecycle: Lifecycle, monkeypatch: pytest.MonkeyPatch, fault: str) -> None:
    lifecycle.enable("claude")
    lifecycle.add("claude")
    folder = lifecycle.account("claude")
    state_file = folder / "fake-cli.json"
    state = read_json(state_file)
    if fault == "disabled":
        state["disabled"] = [PLUGIN]
    else:
        state["marketplaces"] = {}
    state_file.write_text(json.dumps(state), encoding="utf-8")
    monkeypatch.setenv("FAKE_CLI_MARKETPLACE_CHECKOUT", str(lifecycle.source))
    stamp = lifecycle.home / ".legion/version"
    stamp.write_text("0.0.1\n", encoding="utf-8")
    first_run = lifecycle.invoke("status")
    assert read_json(state_file) == state
    lifecycle.invoke("setup", "--yes")
    repaired = read_json(state_file)
    assert repaired["marketplaces"]
    assert not repaired.get("disabled")
    assert "Some steps need approval. Run legion setup." in first_run.output


@pytest.mark.integration
def test_account_command_off_path_does_not_create_an_outlander(lifecycle: Lifecycle) -> None:
    folder = lifecycle.account("claude")
    private_bin = lifecycle.home / "registered bin"
    write_shim(private_bin, "claude", Path(__file__).with_name("fake_cli.py"))
    [command] = private_bin.iterdir()
    lifecycle.settings.parent.mkdir(parents=True)
    settings = {"schemaVersion": 1, "agents": [{"id": "claude1", "tool": "claude", "configDir": str(folder), "command": str(command)}], "channels": []}
    lifecycle.settings.write_text(json.dumps(settings), encoding="utf-8")
    lifecycle.install()
    lifecycle.assert_plugin("claude", folder, lifecycle.version)
    report = json.loads(lifecycle.invoke("status", "--json").output)["data"]
    assert report["outlanders"] == []
    assert not lifecycle.outlander("claude").exists()


@pytest.mark.integration
def test_uv_uses_registered_claude_copy_when_a_newer_cache_remains(lifecycle: Lifecycle) -> None:
    lifecycle.enable("claude")
    lifecycle.install()
    folder = lifecycle.outlander("claude")
    active = plugin_root("claude", folder)
    stale = active / "stale/plugin.json"
    stale.parent.mkdir()
    stale.write_text('{"name":"legion","version":"999.0.0"}', encoding="utf-8")
    registration = {"plugins": {PLUGIN: [{"scope": "user", "installPath": str(active)}]}}
    (folder / "plugins/installed_plugins.json").write_text(json.dumps(registration), encoding="utf-8")
    assert f"claude  {folder}  legion {lifecycle.version}" in lifecycle.invoke("status").output
    lifecycle.uv.unlink()
    lifecycle.invoke("install", "--yes")
    assert read_json(lifecycle.uv) == {"version": lifecycle.version, "source": str(active), "extras": ["mcp"]}


@pytest.mark.integration
def test_outlander_keeps_a_manually_installed_wiki(lifecycle: Lifecycle) -> None:
    lifecycle.enable("codex")
    lifecycle.install()
    folder = lifecycle.outlander("codex")
    wiki = "wiki@llm-wiki"
    state_file = folder / "fake-cli.json"
    state = read_json(state_file)
    state["marketplaces"]["llm-wiki"] = str(lifecycle.source)
    state["plugins"].append(wiki)
    state_file.write_text(json.dumps(state), encoding="utf-8")
    root = plugin_root("codex", folder, wiki)
    root.mkdir(parents=True)
    (root / "plugin.json").write_text('{"name":"wiki","version":"1.0.0"}', encoding="utf-8")
    lifecycle.settings.parent.mkdir(parents=True, exist_ok=True)
    lifecycle.settings.write_text('{"schemaVersion":1,"agents":[],"channels":[],"knowledgeEnabled":true}', encoding="utf-8")
    lifecycle.invoke("update", "--yes")
    lifecycle.invoke_in_child("uninstall", answer="y\n")
    lifecycle.await_removal()
    assert read_json(state_file) == {"marketplaces": {"llm-wiki": str(lifecycle.source)}, "plugins": [wiki]}
    upgrades = [args for args in calls(folder / "fake-cli.log") if args[:3] == ["plugin", "marketplace", "upgrade"]]
    assert not upgrades  # A current local marketplace needs no upgrade.


@pytest.fixture
def knowledge_ready(lifecycle: Lifecycle) -> Lifecycle:
    lifecycle.enable("claude")
    lifecycle.add("claude")
    folder = lifecycle.account("claude")
    state_file = folder / "fake-cli.json"
    state = read_json(state_file)
    wiki = "wiki@llm-wiki"
    state["marketplaces"]["llm-wiki"] = {"repo": "nvk/llm-wiki", "ref": "v1.0.0"}
    state["plugins"].append(wiki)
    state_file.write_text(json.dumps(state), encoding="utf-8")
    root = plugin_root("claude", folder, wiki)
    root.mkdir(parents=True)
    (root / "plugin.json").write_text('{"name":"wiki","version":"1.0.0"}', encoding="utf-8")

    lifecycle.invoke("setup", "--knowledge", "--yes")
    return lifecycle


@pytest.mark.usefixtures("recorded_tool_commands")
def test_knowledge_setup_after_add_keeps_the_home_unchanged_on_repeat(knowledge_ready: Lifecycle) -> None:
    lifecycle = knowledge_ready

    def home_snapshot() -> dict[Path, bytes | None]:
        return {path.relative_to(lifecycle.home): None if path.is_dir() else path.read_bytes() for path in lifecycle.home.rglob("*") if path.name != "fake-cli.log"}

    before = home_snapshot()
    lifecycle.invoke("setup", "--knowledge", "--yes")

    assert home_snapshot() == before
    assert before[Path(".legion/version")] == f"{lifecycle.version}\n".encode()


@pytest.mark.integration
def test_repeat_knowledge_setup_reports_the_hub_and_pinned_wiki_already_done(knowledge_ready: Lifecycle) -> None:
    lifecycle = knowledge_ready
    folder = lifecycle.account("claude")
    log = folder / "fake-cli.log"
    before = len(calls(log))
    output = lifecycle.invoke("setup", "--knowledge", "--yes").output
    assert f"skip: wiki@llm-wiki in {folder} (already done)" in output
    rows = output.split("Results:\n", 1)[1].splitlines()
    assert any(row.startswith("knowledge hub ") and row.endswith("  already done") for row in rows)
    assert any(row.startswith("claude1 knowledge ") and row.endswith("  already done") for row in rows)
    assert all("list" in args for args in calls(log)[before:])


@pytest.mark.usefixtures("recorded_tool_commands")
def test_knowledge_update_skips_guest_accounts(knowledge_ready: Lifecycle) -> None:
    env = knowledge_ready
    env.install()
    folder = env.home / ".legion/agents/claude-g"
    folder.mkdir()
    settings = read_json(env.settings)
    settings["agents"].append({"id": "claude-g", "tool": "claude", "configDir": str(folder), "worker": "container"})
    env.settings.write_text(json.dumps(settings), encoding="utf-8")
    env.publish_update()
    result = env.invoke("update", answer="y\n")
    assert "claude-g knowledge" not in result.output
    assert not (folder / "fake-cli.log").exists()


@pytest.mark.parametrize("missing", [None, "legion", "wiki"], ids=["ready", "legion-missing", "wiki-missing"])
@pytest.mark.usefixtures("recorded_tool_commands")
def test_status_after_version_change_reports_pending_work(knowledge_ready: Lifecycle, missing: str | None) -> None:
    lifecycle = knowledge_ready
    folder = lifecycle.account("claude")
    if missing == "legion":
        (plugin_root("claude", folder) / "plugin.json").unlink()
    elif missing == "wiki":
        state_file = folder / "fake-cli.json"
        state = read_json(state_file)
        state["plugins"].remove("wiki@llm-wiki")
        state_file.write_text(json.dumps(state), encoding="utf-8")
    stamp = lifecycle.home / ".legion/version"
    stamp.write_text("0.0.1\n", encoding="utf-8")

    result = lifecycle.invoke("status")

    assert result.stderr == ""
    assert "Prepare the knowledge hub" not in result.output
    approval = "Some steps need approval. Run legion setup."
    if missing == "legion":
        ordered(result.output, "Finish plan:", "Install legion for claude", approval)
    elif missing == "wiki":
        ordered(result.output, "Ensure llm-wiki", approval)
    else:
        assert "Finish plan:" not in result.output
        assert approval not in result.output
    assert stamp.read_text(encoding="utf-8").strip() == lifecycle.version


@pytest.mark.parametrize("answer", ["n\n", ""], ids=["no", "eof"])
@pytest.mark.usefixtures("recorded_tool_commands")
def test_declined_install_leaves_home_untouched(lifecycle: Lifecycle, answer: str, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]) -> None:
    lifecycle.enable("claude")
    before = list(lifecycle.home.iterdir())
    changes = _lifecycle.plan(lifecycle.home, "install", source=lifecycle.source, source_explicit=True)
    monkeypatch.setattr(sys, "stdin", io.StringIO(answer))

    assert apply(changes).exit_code == 0

    ordered(capsys.readouterr().out, "Install plan:", "Install legion for claude in", QUESTION, "\nNothing changed. Run again with --yes to apply.\n")
    assert list(lifecycle.home.iterdir()) == before
    assert not lifecycle.uv.exists()
    assert all(args in (["tool", "list", "--color", "never"], ["tool", "dir", "--bin"]) for args in calls(lifecycle.uv.with_suffix(".log")))


@pytest.mark.integration
def test_add_new_account(lifecycle: Lifecycle) -> None:
    lifecycle.enable("claude")
    folder = lifecycle.account("claude")
    run = lifecycle.home / ".legion/run"
    run.mkdir(parents=True)
    code = """
import sys, time
from pathlib import Path
from legion.core import _stop_event

home = Path(sys.argv[1])
with _stop_event.registered(home):
    (home / "registered").touch()
    while not _stop_event.stop_raised(home):
        time.sleep(0.02)
    (home / "stopped").touch()
"""
    with subprocess.Popen([sys.executable, "-c", code, str(lifecycle.home)]) as session:
        try:

            def registered() -> bool:
                if (lifecycle.home / "registered").exists():
                    return True
                assert session.poll() is None, "session exited before registering"
                return False

            eventually(registered, "session to register")
            result = lifecycle.invoke("account", "add", "claude", "--source", str(lifecycle.source), answer="y\n")
            assert session.poll() is None
            assert not (lifecycle.home / "stopped").exists()
            assert not _stop_event.stop_path(lifecycle.home).exists()
        finally:
            if session.poll() is None:
                session.kill()
    ordered(
        result.output,
        "Add Claude account claude1 on this machine.",
        str(folder),
        QUESTION,
        "claude plugin marketplace add",
        f"claude plugin install {PLUGIN}",
        "Results:",
        f"installed legion {lifecycle.version}",
        "Sign in:",
    )
    assert WAITING not in result.output
    assert result.output.count(QUESTION) == 1
    assert ["plugin", "marketplace", "add", lifecycle.source.as_posix()] in calls(folder / "fake-cli.log")
    [agent] = read_json(lifecycle.settings)["agents"]
    assert (agent["id"], agent["tool"], Path(agent["configDir"]).expanduser()) == ("claude1", "claude", folder)
    lifecycle.assert_plugin("claude", folder, lifecycle.version)
    assert not lifecycle.uv.exists()
    assert not lifecycle.outlander("claude").exists()


@pytest.mark.integration
def test_add_chooses_a_fresh_folder(lifecycle: Lifecycle) -> None:
    lifecycle.enable("codex")
    old = lifecycle.account("codex")
    old.mkdir(parents=True)
    login = old / "auth.json"
    login.write_text("old login", encoding="utf-8")
    args = ("account", "add", "codex")
    options = ("--source", str(lifecycle.source), "--yes")
    refused = lifecycle.invoke(*args, old.name, *options, code=1)
    assert "already has data" in refused.output
    assert not lifecycle.settings.exists()
    output = lifecycle.invoke(*args, *options).output
    fresh = old.with_name("codex2")
    assert "Add Codex account codex2 on this machine." in output
    assert str(fresh) in output
    assert "Sign in:" in output
    assert login.read_text(encoding="utf-8") == "old login"
    assert not (fresh / login.name).exists()


@pytest.mark.usefixtures("recorded_tool_commands")
@pytest.mark.parametrize("answer", [None, "n\n", "y\n"])
def test_local_add_is_account_scoped(lifecycle: Lifecycle, answer: str | None) -> None:
    lifecycle.enable("claude")
    result = lifecycle.invoke("account", "add", "claude", "--source", str(lifecycle.source), answer=answer)
    ordered(result.output, "Add Claude account claude1 on this machine.", QUESTION)
    assert not lifecycle.uv.exists()
    assert not lifecycle.outlander("claude").exists()
    assert "Docker" not in result.output
    if answer == "y\n":
        assert result.output.splitlines()[-1].startswith("Sign in: ")
        assert read_json(lifecycle.settings)["agents"][0]["id"] == "claude1"
        assert "worker" not in read_json(lifecycle.settings)["agents"][0]
    else:
        assert not lifecycle.settings.exists()


@pytest.mark.usefixtures("recorded_tool_commands")
def test_add_refuses_a_changed_preview_before_installing(lifecycle: Lifecycle) -> None:
    lifecycle.enable("claude")
    args = ["account", "add", "claude", "claude-a", "--source", str(lifecycle.source)]
    preview = lifecycle.invoke(*args)
    approval = re.search(r"--approval ([0-9a-f]{64})", preview.output)
    assert approval is not None
    default = lifecycle.home / ".legion/agents/claude-a"
    lifecycle.settings.parent.mkdir(parents=True)
    lifecycle.settings.write_text(json.dumps({"schemaVersion": 1, "channels": [], "agents": [{"id": "claude-a", "tool": "claude", "configDir": str(default)}]}), encoding="utf-8")
    output = lifecycle.invoke(*args, "--approval", approval[1], "--yes", code=1).output
    assert "The add plan changed." in output
    assert not default.exists()
    assert not lifecycle.uv.exists()


@pytest.mark.usefixtures("recorded_tool_commands")
def test_add_finishes_partial_account_with_knowledge_work_scoped_to_its_folder(lifecycle: Lifecycle, monkeypatch: pytest.MonkeyPatch) -> None:
    lifecycle.enable("claude")
    other = lifecycle.home / ".legion/agents/claude-other"
    other.mkdir(parents=True)
    lifecycle.settings.parent.mkdir(parents=True)
    lifecycle.settings.write_text(
        json.dumps({"schemaVersion": 1, "knowledgeEnabled": True, "channels": [], "agents": [{"id": "claude-other", "tool": "claude", "configDir": str(other)}]}),
        encoding="utf-8",
    )
    args = ["account", "add", "claude", "claude1", "--source", str(lifecycle.source), "--yes"]
    monkeypatch.setenv("FAKE_CLI_FAIL", "plugin install")
    result = lifecycle.invoke(*args, code=1)
    assert "Add failed." in result.output
    assert [row["id"] for row in read_json(lifecycle.settings)["agents"]] == ["claude-other", "claude1"]
    assert not (other / "fake-cli.log").exists()
    monkeypatch.delenv("FAKE_CLI_FAIL")
    preview = lifecycle.invoke(*args[:-1])
    ordered(preview.output, "Ensure llm-wiki for claude1", QUESTION, "Nothing changed.")
    assert "claude-other" not in preview.output
    # The bundled fake only installs local marketplace copies. Seed the stock
    # tool's remote wiki registration to exercise the ready-plugin retry.
    folder = lifecycle.account("claude")
    state_file = folder / "fake-cli.json"
    state = read_json(state_file)
    state["marketplaces"]["llm-wiki"] = {"repo": "nvk/llm-wiki", "ref": "v1.0.0"}
    state["plugins"].append("wiki@llm-wiki")
    state_file.write_text(json.dumps(state), encoding="utf-8")
    root = plugin_root("claude", folder, "wiki@llm-wiki")
    root.mkdir(parents=True)
    (root / "plugin.json").write_text('{"name":"wiki","version":"1.0.0"}', encoding="utf-8")
    result = lifecycle.invoke(*args)
    assert "Sign in:" in result.output
    assert "Ensure llm-wiki" not in result.output
    assert read_json(plugin_root("claude", folder) / "plugin.json")["version"] == lifecycle.version
    assert read_json(state_file)["plugins"] == ["wiki@llm-wiki", PLUGIN]
    assert not (other / "fake-cli.log").exists()
    assert not (lifecycle.home / ".legion/knowledge").exists()
    assert not lifecycle.uv.exists()


@pytest.mark.parametrize("answer", [None, "n\n", "y\n"])
@pytest.mark.parametrize("name", ["default", "analysis"])
def test_container_add_uses_only_approved_prerequisites_and_profile(lifecycle: Lifecycle, monkeypatch: pytest.MonkeyPatch, answer: str | None, name: str) -> None:
    folder = lifecycle.account("codex")
    actions: list[str] = []
    steps = [_container.Prerequisite(tool="devcontainer", hint="Install the Dev Container CLI: npm install -g @devcontainers/cli", command=["npm", "install", "-g", "@devcontainers/cli"])]

    def install(approved: list[_container.Prerequisite]) -> None:
        assert approved == steps
        actions.append("install")
        assert not lifecycle.settings.exists()
        assert not folder.exists()

    monkeypatch.chdir(lifecycle.home.anchor)
    monkeypatch.setattr(_container, "container_prerequisites", lambda: steps)
    monkeypatch.setattr(_container, "apply_prerequisites", install)
    flags = ["--container", name]
    result = lifecycle.invoke("account", "add", "codex", *flags, answer=answer)
    where = f"in container environment {name}" if name != "default" else "in a local container"
    ordered(result.output, f"Add Codex account codex1 {where}.", steps[0].hint, str(folder), QUESTION)
    assert not lifecycle.uv.exists()
    if answer == "y\n":
        assert actions == ["install"]
        assert (folder / "config.toml").read_text(encoding="utf-8") == 'cli_auth_credentials_store = "file"\n'
        assert read_json(lifecycle.settings)["agents"][0]["worker"] == (f"container:{name}" if name != "default" else "container")
        assert result.output.splitlines()[-1].endswith("account signin codex1")
    else:
        assert not actions
        assert not lifecycle.settings.exists()
        assert not folder.exists()


@pytest.mark.parametrize("system", ["linux", "windows", "macos"])
def test_copilot_add_refuses_an_unproven_worker(lifecycle: Lifecycle, system: str) -> None:
    lifecycle.settings.parent.mkdir(parents=True)
    lifecycle.settings.write_text(
        json.dumps({"schemaVersion": 1, "channels": [], "agents": [], "workers": [{"id": "build-box", "os": system, "identity": "a" * 32}]}),
        encoding="utf-8",
    )
    outcome = lifecycle.invoke("account", "add", "copilot", "copilot-a", "--remote", "build-box", "--yes", code=1)
    assert f"Copilot CLI does not support SSH workers running {system}; its skill lists: none." in outcome.stderr
    assert read_json(lifecycle.settings)["agents"] == []


def test_copilot_add_prepares_a_dedicated_container_profile(lifecycle: Lifecycle, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.chdir(lifecycle.home.anchor)
    monkeypatch.setattr(_container, "container_prerequisites", list)
    monkeypatch.setattr(_container, "apply_prerequisites", lambda _steps: None)
    monkeypatch.setattr(_container, "check_profile_access", lambda _folder: None)
    account = "fixture-copilot-profile"
    args = ("account", "add", "copilot", account, "--container", "default", "--yes")
    outcome = lifecycle.invoke(*args)
    [agent] = read_json(lifecycle.settings)["agents"]
    assert (agent["tool"], agent["worker"]) == ("copilot", "container")
    folder = Path(agent["configDir"])
    assert list(folder.iterdir()) == []
    assert outcome.output.splitlines()[-1].endswith(f"account signin {account}")
    assert f"skip: account {account} (already done)" in lifecycle.invoke(*args).output
    assert list(folder.iterdir()) == []


def test_container_add_works_from_a_home_that_holds_legion_state(monkeypatch: pytest.MonkeyPatch) -> None:
    # Outside the checkout: the test folders live inside a Git repository.
    with tempfile.TemporaryDirectory() as name:
        home = Path(name).resolve()
        (home / ".legion/state").mkdir(parents=True)
        monkeypatch.chdir(home)
        monkeypatch.setattr(_container, "container_prerequisites", list)
        monkeypatch.setattr(_container, "apply_prerequisites", lambda _steps: None)
        monkeypatch.setattr(_container, "check_profile_access", lambda _folder: None)

        result = CliRunner().invoke(main, ["--home", str(home), "account", "add", "codex", "codex-box", "--container", "default", "--yes"])
        monkeypatch.chdir(home.anchor)

        assert result.exit_code == 0, result.output
        assert "overlaps" not in result.output
        assert (home / ".legion/agents/codex-box/config.toml").is_file()
        assert result.output.splitlines()[-1].endswith("account signin codex-box")


@pytest.mark.parametrize("name", ["default", "analysis", "analysis-2"])
@pytest.mark.parametrize("position", [0, 1, 2])
def test_container_option_keeps_the_tool_and_id_at_each_position(lifecycle: Lifecycle, monkeypatch: pytest.MonkeyPatch, name: str, position: int) -> None:
    monkeypatch.chdir(lifecycle.home.anchor)
    monkeypatch.setattr(_container, "container_prerequisites", list)
    monkeypatch.setattr(_container, "apply_prerequisites", lambda _steps: None)
    words = ["codex", "codex-a"]
    words[position:position] = ["--container", name]

    lifecycle.invoke("account", "add", *words, "--yes")

    [agent] = read_json(lifecycle.settings)["agents"]
    assert (agent["tool"], agent["id"], agent["worker"]) == ("codex", "codex-a", "container" if name == "default" else f"container:{name}")


@pytest.mark.parametrize("explicit_home", [False, True])
@pytest.mark.parametrize("name", ["default", "analysis"])
def test_container_add_retries_an_occupied_folder_without_picking_an_id(lifecycle: Lifecycle, tmp_path: Path, explicit_home: bool, name: str) -> None:
    home = tmp_path / "alternate home" if explicit_home else lifecycle.home
    occupied = home / ".legion/agents/codex1"
    occupied.mkdir(parents=True)
    keep = occupied / "keep.txt"
    keep.write_text("preserve this profile", encoding="utf-8")
    home_args = ["--home", str(home)] if explicit_home else []

    placement = ["--container", name]
    result = CliRunner().invoke(main, [*home_args, "account", "add", "codex", "codex1", *placement, "--yes"])

    assert result.exit_code == 1, result.output
    assert "is occupied" in result.output
    prefix = f"legion --home '{home}'" if explicit_home else "legion"
    assert result.output.splitlines()[-1] == f"Retry: {prefix} account add codex {' '.join(placement)}"
    assert result.output.count(" add codex ") == 1
    assert list(occupied.iterdir()) == [keep]
    assert keep.read_text(encoding="utf-8") == "preserve this profile"
    assert not (home / ".legion/agents/codex2").exists()


def test_container_add_leaves_owner_prerequisites_as_instructions(lifecycle: Lifecycle, monkeypatch: pytest.MonkeyPatch) -> None:
    docker = _container.Prerequisite(tool="docker", hint="Run sudo apt-get install docker.io yourself, then start Docker.", command=["sudo", "apt-get", "install", "docker.io"], owner_only=True)
    cli = _container.Prerequisite(tool="devcontainer", hint="Install the Dev Container CLI: npm install -g @devcontainers/cli", command=["npm", "install", "-g", "@devcontainers/cli"])
    install = Mock()
    monkeypatch.setattr(_container, "container_prerequisites", lambda: [docker, cli])
    monkeypatch.setattr(_container, "apply_prerequisites", install)

    result = lifecycle.invoke("account", "add", "codex", "--container", "default", answer="y\n", code=1)

    ordered(result.output, docker.hint, cli.hint, QUESTION)
    install.assert_not_called()
    assert not lifecycle.account("codex").exists()
    assert not lifecycle.settings.exists()
    assert result.output.splitlines()[-1].endswith("account add codex --container default")


def test_container_add_rechecks_prerequisites_when_none_were_listed(lifecycle: Lifecycle, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(_container, "container_prerequisites", list)

    def refuse(approved: list[_container.Prerequisite]) -> None:
        assert not approved
        raise ValueError("Start the local Docker engine.")

    monkeypatch.setattr(_container, "apply_prerequisites", refuse)
    result = lifecycle.invoke("account", "add", "codex", "--container", "default", "--yes", code=1)
    assert "Start the local Docker engine." in result.output
    assert result.output.splitlines()[-1].endswith("account add codex --container default")
    assert not lifecycle.settings.exists()


def test_container_add_refuses_a_native_linux_login_with_the_wrong_uid(lifecycle: Lifecycle, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.chdir(lifecycle.home.anchor)
    monkeypatch.setenv("DOCKER_HOST", "unix:///fixture.sock")
    monkeypatch.delenv("DOCKER_CONTEXT", raising=False)
    monkeypatch.setattr(_container, "current_platform", lambda: "linux")
    monkeypatch.setattr(os, "geteuid", lambda: 1001, raising=False)
    monkeypatch.setattr(_container, "find_command", lambda name: lifecycle.home / name)
    monkeypatch.setattr(_contained, "run_command", lambda *_args: RunResult(exit_code=0, output="native", error="", timed_out=False))
    monkeypatch.setattr(_container, "container_prerequisites", list)
    monkeypatch.setattr(_container, "apply_prerequisites", lambda _steps: None)

    result = lifecycle.invoke("account", "add", "codex", "--container", "default", "--yes", code=1)

    assert "Use a Linux login with UID 1000" in result.output
    assert not lifecycle.settings.exists()
    assert not lifecycle.account("codex").exists()


@pytest.mark.parametrize("failed_file", ["settings", "config"])
def test_container_add_retries_the_same_id_after_a_write_failure(lifecycle: Lifecycle, monkeypatch: pytest.MonkeyPatch, failed_file: str) -> None:
    monkeypatch.chdir(lifecycle.home.anchor)
    monkeypatch.setattr(_container, "container_prerequisites", list)
    monkeypatch.setattr(_container, "apply_prerequisites", lambda _steps: None)
    args = ["account", "add", "codex", "codex1", "--container", "default", "--yes"]
    folder = lifecycle.account("codex")
    target_file = lifecycle.settings if failed_file == "settings" else folder / "config.toml"
    replace = Path.replace

    def fail_replace(file: Path, target: Path) -> Path:
        if target == target_file:
            raise OSError("fixture replacement failed")
        return replace(file, target)

    with monkeypatch.context() as patch:
        patch.setattr(Path, "replace", fail_replace)
        failure = lifecycle.invoke(*args, code=1)
    assert failure.output.splitlines()[-1].endswith("account add codex codex1 --container default")
    assert not target_file.exists()
    assert lifecycle.settings.exists() == (failed_file == "config")
    assert folder.exists() == (failed_file == "config")

    retry = lifecycle.invoke(*args)
    assert retry.output.splitlines()[-1].endswith("account signin codex1")
    assert (folder / "config.toml").is_file()
    assert [row["id"] for row in read_json(lifecycle.settings)["agents"]] == ["codex1"]


@pytest.mark.parametrize("worker", ["container", "container:analysis"])
def test_container_signin_routes_to_container_service(lifecycle: Lifecycle, monkeypatch: pytest.MonkeyPatch, worker: str) -> None:
    lifecycle.settings.parent.mkdir(parents=True, exist_ok=True)
    lifecycle.settings.write_text(
        json.dumps(
            {
                "schemaVersion": 1,
                "agents": [{"id": "codex-box", "tool": "codex", "configDir": str(lifecycle.account("codex")), "worker": worker}],
                "channels": [],
            }
        ),
        encoding="utf-8",
    )

    def signin(home: Path, account_id: str) -> int:
        assert home == lifecycle.home
        assert account_id == "codex-box"
        return 4

    monkeypatch.setattr(_container, "container_signin", signin)
    lifecycle.invoke("account", "signin", "codex-box", code=4)


@pytest.mark.integration
def test_add_reports_plugin_failure_and_exits_one(lifecycle: Lifecycle, monkeypatch: pytest.MonkeyPatch) -> None:
    lifecycle.enable("claude")
    monkeypatch.setenv("FAKE_CLI_FAIL", "plugin install")
    result = lifecycle.invoke("account", "add", "claude", "--source", str(lifecycle.source), "--yes", code=1)
    folder = lifecycle.account("claude")
    ordered(result.output, "fake claude: plugin install failed", "Results:", "claude1", str(folder), "failed: claude exited 1", "Add failed.")
    assert read_json(lifecycle.settings)["agents"][0]["id"] == "claude1"
    assert not (plugin_root("claude", folder) / "plugin.json").exists()
    assert not lifecycle.uv.exists()


@pytest.mark.integration
def test_setup_with_nothing_to_do(lifecycle: Lifecycle) -> None:
    lifecycle.enable("claude")
    lifecycle.add("claude")
    lifecycle.invoke("setup", "--yes")
    folder = lifecycle.account("claude")
    files = [lifecycle.settings, folder / "fake-cli.json", lifecycle.uv]
    before = [path.read_bytes() for path in files]
    result = lifecycle.invoke("setup")
    assert result.output.splitlines() == [f"skip: attribution in {folder} (already done)", "Nothing to do."]
    assert [path.read_bytes() for path in files] == before
    lifecycle.assert_plugin("claude", folder, lifecycle.version)


@pytest.mark.parametrize("existing", [None, {"commit": "Custom attribution"}], ids=["new", "owner-value"])
@pytest.mark.usefixtures("recorded_tool_commands")
def test_setup_fills_missing_claude_attribution(lifecycle: Lifecycle, existing: dict[str, str] | None) -> None:
    lifecycle.enable("claude")
    account = "fixture-claude-merge"
    lifecycle.invoke("account", "add", "claude", account, "--source", str(lifecycle.source), "--yes")
    folder = lifecycle.home / ".legion/agents" / account
    settings_file = folder / "settings.json"
    expected = {"commit": "", "pr": ""}
    if existing is not None:
        permissions = {"allow": "Read", "deny": ["Write"], "ask": ["Edit"]}
        original = json.dumps({"permissions": permissions, "attribution": existing, "other": True}).encode("utf-16")
        settings_file.write_bytes(original)
        expected.update(existing)
        preview = lifecycle.invoke("setup", answer="n\n")
        assert "Allow Bash(LEGION_ROLE=member *)" in preview.output
        assert "Set defaults for attribution" in preview.output
        assert settings_file.read_bytes() == original
        lifecycle.invoke("setup", "--yes")
        permissions["allow"] = ["Read", "Bash(LEGION_ROLE=member *)"]
        merged = {"permissions": permissions, "attribution": expected, "other": True}
        assert settings_file.read_bytes() == (json.dumps(merged, indent=2) + "\n").encode()
    assert read_json(settings_file)["attribution"] == expected
    before = settings_file.read_bytes()
    written = settings_file.stat().st_mtime_ns
    result = lifecycle.invoke("setup", "--yes")
    assert f"skip: attribution in {folder} (already done)" in result.output
    assert settings_file.read_bytes() == before
    assert settings_file.stat().st_mtime_ns == written


@pytest.mark.usefixtures("recorded_tool_commands")
def test_setup_refuses_shared_account_settings(lifecycle: Lifecycle) -> None:
    lifecycle.enable("claude")
    account = "fixture-claude-hardlink"
    lifecycle.invoke("account", "add", "claude", account, "--source", str(lifecycle.source), "--yes")
    shared = lifecycle.home / "shared.json"
    original = b'{"permissions":{"allow":["Read"]}}'
    shared.write_bytes(original)
    settings_file = lifecycle.home / ".legion/agents" / account / "settings.json"
    settings_file.unlink()
    settings_file.hardlink_to(shared)

    result = lifecycle.invoke("setup", "--yes", code=1)
    assert f"{settings_file} is linked. Replace the link with a regular file." in result.output
    assert settings_file.samefile(shared)
    assert shared.read_bytes() == original


@pytest.mark.usefixtures("recorded_tool_commands")
@pytest.mark.parametrize("inside_home", [True, False], ids=["inside-home", "outside-home"])
def test_setup_checks_linked_ancestors_within_home(lifecycle: Lifecycle, inside_home: bool, monkeypatch: pytest.MonkeyPatch) -> None:
    lifecycle.enable("claude")
    monkeypatch.setenv("FAKE_CLI_MARKETPLACE_CHECKOUT", str(lifecycle.source))
    account = "fixture-claude-ancestor"
    if not inside_home:
        alias = lifecycle.home.parent / "alias"
        physical = lifecycle.home.parent / "physical"
        physical.mkdir()
        home = lifecycle.home.rename(physical / lifecycle.home.name)
        make_link(alias, physical)
        lifecycle = replace(lifecycle, home=alias / home.name)
    folder = lifecycle.home / ".legion/agents" / account
    # Put the lexical path in the saved account so it reaches the profile check.
    folder.mkdir(parents=True)
    lifecycle.settings.parent.mkdir(parents=True)
    settings = {"schemaVersion": 1, "channels": [], "agents": [{"id": account, "tool": "claude", "configDir": str(folder)}]}
    lifecycle.settings.write_text(json.dumps(settings), encoding="utf-8")
    if inside_home:
        moved = folder.parent.rename(lifecycle.home / "profiles")
        make_link(folder.parent, moved)
    result = CliRunner().invoke(main, ["--home", str(lifecycle.home), "setup", "--yes"])
    if result.exit_code != int(inside_home):
        pytest.fail(result.output)
    if inside_home:
        assert f"{folder / 'settings.json'} has a linked parent folder" in result.output
        assert not (folder / "settings.json").exists()
    else:
        assert read_json(folder / "settings.json")["attribution"] == {"commit": "", "pr": ""}


@pytest.mark.integration
def test_plain_install_uses_the_newest_copy_once(lifecycle: Lifecycle) -> None:
    lifecycle.enable("claude")
    claude = lifecycle.outlander("claude")
    lifecycle.install()
    lifecycle.enable("codex")
    codex = lifecycle.outlander("codex")
    codex.mkdir()
    (codex / "fake-cli.json").write_text(json.dumps({"marketplaces": {"ps-legion-marketplace": str(lifecycle.source)}, "plugins": []}), encoding="utf-8")
    lifecycle.publish_update()
    lifecycle.uv.unlink()
    log = lifecycle.uv.with_suffix(".log")
    count = len(calls(log))
    lifecycle.invoke("install", "--yes")
    lifecycle.assert_plugin("claude", claude, lifecycle.version)
    lifecycle.assert_plugin("codex", lifecycle.outlander("codex"), UPDATED)
    assert read_json(lifecycle.uv)["version"] == UPDATED
    assert [args[:2] for args in calls(log)[count:]].count(["tool", "install"]) == 1


@pytest.mark.usefixtures("recorded_tool_commands")
def test_first_run_finishes_safe_steps_once(lifecycle: Lifecycle) -> None:
    lifecycle.enable("claude")
    lifecycle.add("claude")
    notes = lifecycle.settings.with_name("notes.md")
    notes.unlink()
    stamp = lifecycle.home / ".legion/version"
    stamp.write_text("0.0.1\n", encoding="utf-8")
    folder = lifecycle.account("claude")
    (plugin_root("claude", folder) / "plugin.json").unlink()
    result = lifecycle.invoke("status")
    ordered(result.output, "Finish plan", "Create notes", "Results:", "need approval. Run legion setup.", "accounts")
    assert QUESTION not in result.output
    assert notes.is_file()
    assert stamp.read_text(encoding="utf-8").strip() == lifecycle.version
    assert not (plugin_root("claude", folder) / "plugin.json").exists()
    assert "Finish plan" not in lifecycle.invoke("status").output


@pytest.mark.parametrize("args", [("validate",), ("status", "--json")])
def test_first_run_preserves_machine_output(lifecycle: Lifecycle, args: tuple[str, ...]) -> None:
    lifecycle.settings.parent.mkdir(parents=True)
    lifecycle.settings.write_text('{"schemaVersion":1,"agents":[],"channels":[]}', encoding="utf-8")
    stamp = lifecycle.home / ".legion/version"
    stamp.write_text("0.0.1\n", encoding="utf-8")
    result = lifecycle.invoke(*args)
    if args[0] == "validate":
        assert result.output == ""
    else:
        assert json.loads(result.output)["data"]["accounts"] == []
    assert stamp.read_text(encoding="utf-8").strip() == "0.0.1"
    assert not lifecycle.settings.with_name("notes.md").exists()


@pytest.fixture
def account_missing_from_catalog(lifecycle: Lifecycle) -> Path:
    path = lifecycle.source / "plugins/legion/tools.json"
    catalog = read_json(path)
    catalog["tools"] = [tool for tool in catalog["tools"] if tool["id"] != "claude"]
    path.write_text(json.dumps(catalog), encoding="utf-8")
    log = lifecycle.home / "launch.json"
    command = recording_cli(lifecycle.bin_dir, log)
    save_settings(lifecycle.home, settings_for(agent("claude-a", lifecycle.account("claude"), "claude", command=str(command))))
    return log


@pytest.mark.usefixtures("account_missing_from_catalog")
def test_setup_plan_reports_an_account_missing_from_the_selected_catalog(lifecycle: Lifecycle) -> None:
    with pytest.raises(_catalog.CatalogError, match=r"^unknown tool 'claude'$"):
        _lifecycle.plan(lifecycle.home, "setup", source=lifecycle.source)


@pytest.mark.integration
def test_first_run_reports_unknown_catalog_tool_and_continues_launch(lifecycle: Lifecycle, launch_repo: Path, account_missing_from_catalog: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(_catalog, "PLUGIN_ROOT", lifecycle.source / "plugins/legion")
    monkeypatch.chdir(launch_repo)
    (lifecycle.home / ".legion/version").write_text("0.0.1\n", encoding="utf-8")

    result = lifecycle.invoke("--account", "claude-a", "--no-channel")

    assert result.stderr == "First-run check: unknown tool 'claude'\n"
    assert read_json(account_missing_from_catalog)["receipt"]["account"] == "claude-a"


@pytest.mark.usefixtures("recorded_tool_commands")
def test_setup_decline_leaves_knowledge_and_settings_untouched(lifecycle: Lifecycle) -> None:
    result = lifecycle.invoke("setup", "--knowledge", answer="")
    ordered(result.output, "Setup plan:", "Turn knowledge on", QUESTION, "\nNothing changed. Run again with --yes to apply.\n")
    assert list(lifecycle.home.iterdir()) == []


@pytest.mark.integration
def test_explicit_setup_runs_the_home_version_check(lifecycle: Lifecycle) -> None:
    lifecycle.install()
    stamp = lifecycle.home / ".legion/version"
    stamp.write_bytes(b"0.0.1\n")

    result = lifecycle.invoke("setup", answer="n\n")
    assert stamp.read_text(encoding="utf-8").strip() == lifecycle.version
    assert "Create Guardian" not in result.output


@pytest.mark.integration
def test_setup_leaves_an_existing_guardian_alone(lifecycle: Lifecycle) -> None:
    profile = create_guardian(lifecycle.home, "from-launch", "# From launch\n")
    lifecycle.invoke("setup", "--yes")
    assert list(profile.parents[1].iterdir()) == [profile.parent]
    assert profile.read_bytes() == b"# From launch\n"


@pytest.mark.integration
def test_setup_add_and_first_run_leave_guardian_creation_to_launch(lifecycle: Lifecycle) -> None:
    lifecycle.enable("claude")
    notes = lifecycle.settings.with_name("notes.md")
    notes.parent.mkdir(parents=True)
    original = b"## Communication\nSpeak plainly.\n"
    notes.write_bytes(original)

    for result in (lifecycle.add("claude"), lifecycle.invoke("setup", "--yes")):
        assert "Create Guardian" not in result.output
    (lifecycle.home / ".legion/version").write_text("0.0.1\n", encoding="utf-8")
    result = lifecycle.invoke("status")
    assert "Create Guardian" not in result.output
    assert QUESTION not in result.output
    assert not (lifecycle.home / ".legion/guardians").exists()
    assert notes.read_bytes() == original


@pytest.mark.integration
def test_setup_preserves_unrelated_settings_validation(lifecycle: Lifecycle) -> None:
    lifecycle.settings.parent.mkdir(parents=True)
    original = b'{"schemaVersion":1,"agents":[],"channels":[],"unexpected":true}'
    lifecycle.settings.write_bytes(original)
    result = lifecycle.invoke("setup", "--yes", code=1)
    assert "Fix invalid settings" in result.stderr
    assert not (lifecycle.home / ".legion/guardians").exists()
    assert lifecycle.settings.read_bytes() == original


@pytest.mark.integration
def test_first_run_failure_retries_and_runs_the_verb(lifecycle: Lifecycle) -> None:
    lifecycle.enable("claude")
    lifecycle.add("claude")
    notes = lifecycle.settings.with_name("notes.md")
    notes.unlink()
    notes.mkdir()
    stamp = lifecycle.home / ".legion/version"
    stamp.write_text("0.0.1\n", encoding="utf-8")
    result = lifecycle.invoke("status")
    assert "First-run check:" in result.stderr
    assert "accounts" in result.stdout
    assert stamp.read_text(encoding="utf-8").strip() == "0.0.1"
    notes.rmdir()
    assert "Finish plan" in lifecycle.invoke("status").output
    assert stamp.read_text(encoding="utf-8").strip() == lifecycle.version


@pytest.fixture
def old_channel_rows(lifecycle: Lifecycle) -> dict[Path, bytes]:
    path = lifecycle.settings
    path.parent.mkdir(parents=True, exist_ok=True)
    data = read_json(path) if path.exists() else {"schemaVersion": 1, "agents": []}
    data["channels"] = [{"id": "main", "kind": "telegram", "target": "1", "accounts": ["claude1"]}]
    path.write_text(json.dumps(data), encoding="utf-8")
    return {path: path.read_bytes()}


def assert_owner_data_unchanged(files: dict[Path, bytes]) -> None:
    assert {file: file.read_bytes() for file in files} == files


def assert_only_old_rows_error(result: Result) -> None:
    assert result.stdout == ""
    assert result.stderr == OLD_CHANNEL_ROWS + "\n"


@pytest.mark.integration
def test_first_launch_on_old_rows_prints_only_the_line_and_writes_no_stamp(lifecycle: Lifecycle, launch_repo: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    lifecycle.enable("claude")
    lifecycle.add("claude")
    data = read_json(lifecycle.settings)
    data["channels"] = [
        {"id": "main", "kind": "telegram", "target": "1", "accounts": ["claude1"]},
        {"id": "other", "kind": "telegram", "target": "2", "guardian": "elsewhere"},
    ]
    lifecycle.settings.write_text(json.dumps(data), encoding="utf-8")
    stamp = lifecycle.home / ".legion/version"
    stamp.write_bytes(b"0.0.1\n")
    (lifecycle.home / ".legion/run").mkdir(exist_ok=True)
    history = lifecycle.home / ".legion/state/overseer-launches.json"
    history.parent.mkdir(exist_ok=True)
    history.write_bytes(b"{}\n")
    assignment = launch_repo / ".legion/guardian"
    profile = lifecycle.home / ".legion/guardians/fixture/profile.md"
    files = {path: path.read_bytes() for path in (lifecycle.settings, stamp, history, assignment, profile)}
    monkeypatch.chdir(launch_repo)

    assert_only_old_rows_error(lifecycle.invoke(code=1))
    assert_owner_data_unchanged(files)

    row = data["channels"][0]
    del row["accounts"]
    row["guardian"] = "fixture"
    lifecycle.settings.write_text(json.dumps(data), encoding="utf-8")
    folder = lifecycle.home / ".legion/channels/telegram/main"
    folder.mkdir(parents=True)
    (folder / ".env").touch()
    fake = lifecycle.bin_dir / "launch.py"
    fake.write_text(
        f"import runpy, sys\nif sys.argv[2] == 'plugin':\n    runpy.run_path({fake_cli.__file__!r}, run_name='__main__')\n",
        encoding="utf-8",
    )
    write_shim(lifecycle.bin_dir, "claude", fake)
    assert "launched claude1 (claude)" in lifecycle.invoke().stdout
    assert stamp.read_text(encoding="utf-8").strip() == lifecycle.version


def test_setup_on_old_rows_prints_only_the_line_and_exits_nonzero(lifecycle: Lifecycle, old_channel_rows: dict[Path, bytes]) -> None:
    stamp = lifecycle.home / ".legion/version"
    stamp.write_bytes(b"0.0.1\n")
    old_channel_rows[stamp] = stamp.read_bytes()
    assert_only_old_rows_error(lifecycle.invoke("setup", "--yes", code=1))
    assert_owner_data_unchanged(old_channel_rows)
    assert not lifecycle.settings.with_name("notes.md").exists()


def test_update_by_the_new_binary_on_old_rows_prints_the_line_and_changes_nothing(lifecycle: Lifecycle, old_channel_rows: dict[Path, bytes]) -> None:
    stamp = lifecycle.home / ".legion/version"
    stamp.write_bytes(b"0.0.1\n")
    old_channel_rows[stamp] = stamp.read_bytes()
    result = lifecycle.invoke("update", "--yes", code=1)
    assert result.stdout == "Checking the update source...\n"
    assert result.stderr == f"Update failed. {OLD_CHANNEL_ROWS}\n"
    assert_owner_data_unchanged(old_channel_rows)
    assert not lifecycle.uv.exists()


@pytest.mark.parametrize("old_rows", [False, True])
@pytest.mark.integration
def test_update_on_malformed_settings_keeps_the_framed_error_and_uninstall_keeps_the_skip_notice(lifecycle: Lifecycle, old_channel_rows: dict[Path, bytes], old_rows: bool) -> None:
    if old_rows:
        reason = OLD_CHANNEL_ROWS
    else:
        old_channel_rows[lifecycle.settings] = b"{broken"
        lifecycle.settings.write_bytes(b"{broken")
        result = lifecycle.invoke("update", "--yes", code=1)
        assert result.stderr.startswith(f"Update failed. Fix invalid settings in {lifecycle.settings}: $: ")
        reason = "$: "
    result = lifecycle.invoke("uninstall", "--dry-run")
    assert f"skip: account folders (settings invalid: {reason}" in result.stdout
    assert_owner_data_unchanged(old_channel_rows)


@pytest.mark.parametrize("guardians", [0, 1, 2])
@pytest.mark.integration
def test_old_rows_from_legion_and_pick_print_one_line_for_zero_one_and_several_guardians(
    lifecycle: Lifecycle, old_channel_rows: dict[Path, bytes], configured_repo: Path, monkeypatch: pytest.MonkeyPatch, guardians: int
) -> None:
    stamp = lifecycle.home / ".legion/version"
    stamp.write_bytes(b"0.0.1\n")
    old_channel_rows[stamp] = stamp.read_bytes()
    for index in range(guardians):
        profile = create_guardian(lifecycle.home, f"fixture-{index}", "# Fixture\n")
        old_channel_rows[profile] = profile.read_bytes()
    monkeypatch.chdir(configured_repo)
    for args in ((), ("pick",)):
        assert_only_old_rows_error(lifecycle.invoke(*args, code=1))
    status = lifecycle.invoke("status")
    assert status.stderr == ""
    assert status.stdout.splitlines().count(OLD_CHANNEL_ROWS) == 1
    assert json.loads(lifecycle.invoke("status", "--json").stdout)["data"]["settings"]["state"] == "outdated"
    assert_owner_data_unchanged(old_channel_rows)
    assert not (configured_repo / ".legion/guardian").exists()
    assert not (lifecycle.home / ".legion/state/overseer-launches.json").exists()


@pytest.fixture
def installed_accounts(lifecycle: Lifecycle) -> Lifecycle:
    lifecycle.enable("claude", "codex")
    lifecycle.install()
    lifecycle.add("claude")
    lifecycle.add("codex")
    return lifecycle


@pytest.mark.integration
def test_update_across_accounts_and_outlanders(installed_accounts: Lifecycle) -> None:
    env = installed_accounts
    env.publish_update()
    assert reserve(env.home, "working")
    count = len(calls(env.uv.with_suffix(".log")))
    result = env.invoke("update", answer="y\n")
    targets = [(tool, folder) for tool in ("claude", "codex") for folder in (env.outlander(tool), env.account(tool))]
    ordered(
        result.output,
        "Warning: dispatch working (claude-a, started pending)",
        "In the Guardian session for the dispatch's repository, run legion mcp dispatch -p action collect -p id working before reusing its worktree.",
        "Planned changes",
        *(f"Update the {tool.capitalize()} plugin for " for tool, _ in targets),
        QUESTION + "\n",
        WAITING,
        f"Installing Legion {UPDATED}...",
        RELAUNCH,
        "Legion updated.",
    )
    assert "Results:" not in result.output
    assert result.output.count(QUESTION) == 1
    for tool, folder in targets:
        env.assert_plugin(tool, folder, UPDATED)
    assert read_json(env.uv)["version"] == UPDATED
    assert [args[:2] for args in calls(env.uv.with_suffix(".log"))[count:]].count(["tool", "install"]) == 1
    assert {agent["id"] for agent in read_json(env.settings)["agents"]} == {"claude1", "codex1"}


RELAUNCH = "Relaunch open Legion sessions to load the new skills."
RELAUNCH_SCHEDULED = "After the command replacement succeeds, relaunch open Legion sessions to load the new skills."
RELAUNCH_UPDATED = "Relaunch open Legion sessions for the updated targets to load the new skills."


def update_step(target: str, outcome: str | StepResult | Exception) -> Step:
    def run(_say: Callable[[str], None]) -> str | StepResult:
        if isinstance(outcome, Exception):
            raise outcome
        return outcome

    return Step(f"Update {target}", target, Path(target), run)


@pytest.mark.parametrize(
    ("outcomes", "last", "reminder"),
    [
        (["updated"], "Legion updated.", RELAUNCH),
        (["updated", OSError("boom")], "Update incomplete. Earlier steps may have succeeded. Run legion update again.", RELAUNCH_UPDATED),
        ([OSError("boom")], "Update incomplete. Earlier steps may have succeeded. Run legion update again.", None),
        (["already done", "off", "skipped (no successful plugin copy)"], "Legion is already up to date.", None),
        ([StepResult("scheduled", "Legion command replacement scheduled.")], "Legion command replacement scheduled.", RELAUNCH_SCHEDULED),
    ],
    ids=["changed", "partial", "failed", "no-change", "scheduled"],
)
def test_update_reminds_to_relaunch_sessions(outcomes: list[str | StepResult | Exception], last: str, reminder: str | None) -> None:
    lines: list[str] = []
    steps = [update_step(f"target{number}", outcome) for number, outcome in enumerate(outcomes)]
    apply(Plan("update", steps), yes=True, say=lines.append)
    assert lines[-1] == last
    assert (reminder in lines) is bool(reminder)
    if reminder:
        assert lines.index(reminder) == len(lines) - 2
    assert not any(line.startswith("Relaunch") for line in lines if line != reminder)


@pytest.mark.parametrize(("dry_run", "answer", "last"), [(True, "", "Preview complete. Nothing changed."), (False, "n\n", "Update declined. Nothing changed.")], ids=["preview", "declined"])
def test_update_that_changes_nothing_does_not_remind(dry_run: bool, answer: str, last: str, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(sys, "stdin", io.StringIO(answer))
    lines: list[str] = []
    apply(Plan("update", [update_step("target", "updated")], dry_run=dry_run), say=lines.append)
    assert lines[-1] == last
    assert not any(line.startswith("Relaunch") for line in lines)


MEMBERS_WARNING = "Running members keep their current plugin until they exit. Let them finish before updating."


@pytest.mark.parametrize(
    ("account", "flags", "answer", "warned"),
    [
        (("claude-a", "claude", "member"), (), "n\n", True),
        (("claude-a", "claude", "member"), ("--yes",), None, True),
        (("claude-a", "claude", "member"), ("--dry-run",), None, True),
        (None, (), "n\n", False),
    ],
    ids=["declined", "yes", "preview", "nonmember"],
)
@pytest.mark.usefixtures("recorded_tool_commands")
def test_update_warns_once_about_running_members(lifecycle: Lifecycle, account: tuple[str, str, Literal["member"]] | None, flags: tuple[str, ...], answer: str | None, warned: bool) -> None:
    lifecycle.install()
    lifecycle.publish_update()
    with _stop_event.registered(lifecycle.home, account=account):
        result = lifecycle.invoke("update", "--source", str(lifecycle.source), *flags, answer=answer)
    assert NO_CLI not in result.output
    assert result.output.count(MEMBERS_WARNING) == int(warned)
    if warned and not flags:
        assert result.output.index(MEMBERS_WARNING) < result.output.index(QUESTION)


@pytest.mark.usefixtures("recorded_tool_commands")
def test_update_ignores_stale_member_registrations(lifecycle: Lifecycle) -> None:
    lifecycle.install()
    lifecycle.publish_update()
    run = lifecycle.home / ".legion/run"
    run.mkdir(parents=True, exist_ok=True)
    (run / "999999999.pid").write_text("999999999\nclaude-a\nclaude\nmember", encoding="utf-8")
    assert MEMBERS_WARNING not in lifecycle.invoke("update", "--source", str(lifecycle.source), answer="n\n").output


@pytest.mark.usefixtures("recorded_tool_commands")
def test_update_warns_about_members_without_a_new_version(lifecycle: Lifecycle, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(_user_path, "persistent_folders", list)
    lifecycle.install()
    lifecycle.settings.write_text('{"schemaVersion":1,"agents":[],"channels":[],"knowledgeEnabled":true}', encoding="utf-8")
    _knowledge_hub.initialize(lifecycle.home, [])
    (lifecycle.home / ".config/llm-wiki/config.json").unlink()
    with _stop_event.registered(lifecycle.home, account=("claude-a", "claude", "member")):
        output = lifecycle.invoke("update", "--source", str(lifecycle.source), "--dry-run").output
    ordered(output, MEMBERS_WARNING, "Prepare the knowledge hub")


@pytest.mark.usefixtures("recorded_tool_commands")
def test_update_with_no_changes_does_not_warn_about_members(lifecycle: Lifecycle) -> None:
    lifecycle.install()
    with _stop_event.registered(lifecycle.home, account=("claude-a", "claude", "member")):
        result = lifecycle.invoke("update", "--source", str(lifecycle.source))
    assert MEMBERS_WARNING not in result.output


@pytest.mark.parametrize("dry_run", [False, True])
@pytest.mark.integration
def test_update_reports_tool_progress(lifecycle: Lifecycle, dry_run: bool) -> None:
    lifecycle.enable("codex")
    lifecycle.install()
    lifecycle.publish_update()
    result = lifecycle.invoke("update", "--source", str(lifecycle.source), "--dry-run" if dry_run else "--yes")
    ordered(result.output, "Checking the update source...", "Checking Codex marketplaces", "Checking Codex plugins", "Planned changes")
    if not dry_run:
        ordered(result.output, "Planned changes", "Updating the Codex plugin", f"Installing Legion {UPDATED}...")
    for noise in ("Results:", "checked:", "CODEX_HOME=", "uv tool install"):
        assert noise not in result.output
    assert result.output.splitlines()[-1] == ("Preview complete. Nothing changed." if dry_run else "Legion updated.")


@pytest.mark.parametrize(
    ("flag", "stall", "command"),
    [("--dry-run", "marketplace list", "plugin marketplace list"), ("--yes", "marketplace remove", "plugin marketplace remove")],
)
@pytest.mark.integration
def test_update_stops_on_a_tool_timeout(lifecycle: Lifecycle, monkeypatch: pytest.MonkeyPatch, flag: str, stall: str, command: str) -> None:
    lifecycle.enable("codex")
    lifecycle.install()
    lifecycle.publish_update()
    monkeypatch.setattr(_lifecycle, "COMMAND_SECONDS", 3)
    monkeypatch.delenv("LEGION_HOME", raising=False)
    monkeypatch.setenv("FAKE_CLI_STALL", stall)
    folder = lifecycle.outlander("codex")
    log = folder / "fake-cli.log"
    count = len(calls(log))
    output = lifecycle.invoke("update", "--source", str(lifecycle.source), flag, code=1).output
    ordered(output, "Checking the update source...", "Checking Codex marketplaces", "timed out")
    assert command in [" ".join(args[: len(command.split())]) for args in calls(log)[count:]]
    assert read_json(lifecycle.uv)["version"] == lifecycle.version
    if flag == "--dry-run":
        assert output.splitlines()[-1] == f"Update failed while checking Codex marketplaces for {folder} (timed out)."
        lifecycle.assert_plugin("codex", folder, lifecycle.version)
    else:
        ordered(output, f"Updating the Codex plugin for {folder}...", f"Codex for {folder} failed: the tool timed out.")
        assert output.splitlines()[-1] == "Update incomplete. Earlier steps may have succeeded. Run legion update again."
        assert not plugin_root("codex", folder).exists()
        monkeypatch.delenv("FAKE_CLI_STALL")
        lifecycle.invoke("update", "--source", str(lifecycle.source), "--yes")
        lifecycle.assert_plugin("codex", folder, UPDATED)


@pytest.mark.usefixtures("recorded_tool_commands")
@pytest.mark.parametrize("scheduled", [False, pytest.param(True, marks=pytest.mark.skipif(sys.platform != "win32", reason="Windows handover"))])
def test_update_with_a_failed_target(installed_accounts: Lifecycle, monkeypatch: pytest.MonkeyPatch, scheduled: bool) -> None:
    env = installed_accounts
    env.publish_update()
    monkeypatch.setenv("FAKE_CLI_FAIL", "plugin update")
    monkeypatch.setenv("FAKE_CLI_FAIL_FOLDER", str(env.account("claude")))
    handovers: list[str] = []
    if scheduled:
        monkeypatch.setattr(_uv_tool, "running_from_tool", lambda _uv: True)

        def start(_command: list[str], _cleanup: list[Path], *, update_version: str, **_options: object) -> None:
            handovers.append(update_version)

        monkeypatch.setattr(_uv_tool._handover, "start", start)
    result = env.invoke("update", answer="y\n", code=1)
    ordered(
        result.output,
        QUESTION + "\n",
        "Updating the Claude plugin for claude1",
        "failed: the tool exited with code 1",
        "Updating the Codex plugin",
        WAITING,
    )
    assert "FAKE_CLI_FAIL" not in result.output
    assert "fake claude: plugin update failed" not in result.output
    if scheduled:
        assert handovers == [UPDATED]
        assert result.output.splitlines()[-1] == f"Legion command replacement scheduled. Check {env.home / _uv_tool.HANDOVER_LOG} before restarting."
    else:
        assert result.output.splitlines()[-1] == "Update incomplete. Earlier steps may have succeeded. Run legion update again."
    env.assert_plugin("claude", env.outlander("claude"), UPDATED)
    env.assert_plugin("claude", env.account("claude"), env.version)
    for folder in (env.outlander("codex"), env.account("codex")):
        env.assert_plugin("codex", folder, UPDATED)
    assert read_json(env.uv)["version"] == (env.version if scheduled else UPDATED)


@pytest.mark.skipif(sys.platform != "win32", reason="Only Windows refuses updates from a registered session")
@pytest.mark.integration
def test_windows_update_refuses_a_registered_ancestor(lifecycle: Lifecycle) -> None:
    lifecycle.install()
    run = lifecycle.home / ".legion/run"
    registration = run / f"{os.getpid()}.pid"
    registration.write_text(str(os.getpid()), encoding="ascii")
    before = lifecycle.uv.read_bytes()
    output = lifecycle.invoke_in_child("update", answer="y\n", code=1)
    assert output.splitlines() == [
        "Checking the update source...",
        "Update failed. Close this Legion session, run `legion update` from a terminal, then reopen Legion.",
    ]
    assert registration.is_file()
    assert lifecycle.uv.read_bytes() == before
    assert not (run / "stop").exists()


@pytest.mark.integration
def test_uninstall_and_repeat_keep_accounts_and_settings(lifecycle: Lifecycle) -> None:
    lifecycle.enable("codex")
    lifecycle.install()
    lifecycle.add("codex")
    account, outlander = lifecycle.account("codex"), lifecycle.outlander("codex")
    login = account / "login.json"
    login.write_text('{"fixture":true}', encoding="utf-8")
    settings = lifecycle.settings.read_bytes()
    result = lifecycle.invoke_in_child("uninstall", answer="y\n")
    ordered(result, "Uninstall plan:", QUESTION, WAITING, f"codex plugin remove {PLUGIN}", "Results:", REMOVAL)
    assert result.count(QUESTION) == 1
    lifecycle.await_removal()
    for folder in (account, outlander):
        assert not (plugin_root("codex", folder) / "plugin.json").exists()
        assert read_json(folder / "fake-cli.json") == {"marketplaces": {}, "plugins": []}
        ordered("\n".join(" ".join(args) for args in calls(folder / "fake-cli.log")), f"plugin remove {PLUGIN}", "plugin marketplace remove ps-legion-marketplace")
    assert lifecycle.settings.read_bytes() == settings
    assert login.read_text(encoding="utf-8") == '{"fixture":true}'
    repeat = lifecycle.invoke_in_child("uninstall", answer="")
    assert "skip: uninstall (already done)" in repeat
    assert QUESTION not in repeat
    assert calls(lifecycle.uv.with_suffix(".log")).count(["tool", "uninstall", "legion"]) == 1
    assert lifecycle.settings.read_bytes() == settings
    assert login.is_file()


@pytest.mark.integration
def test_purge_with_separate_hub_approval_removes_the_hub(lifecycle: Lifecycle) -> None:
    lifecycle.enable("claude")
    lifecycle.install()
    lifecycle.add("claude")
    legion = lifecycle.home / ".legion"
    hub = legion / "knowledge"
    hub.mkdir()
    (hub / "keep.md").write_text("hub fixture", encoding="utf-8")
    pointer = lifecycle.home / ".config/llm-wiki/config.json"
    pointer.parent.mkdir(parents=True)
    pointer.write_text('{"hub_path":"~/.legion/knowledge"}', encoding="utf-8")
    result = lifecycle.invoke_in_child("uninstall", "--purge", answer="y\ny\n")
    ordered(
        result,
        f"Remove folder: {legion}",
        "Asked separately: the knowledge hub",
        QUESTION,
        WAITING,
        f"claude plugin uninstall {PLUGIN}",
        "Also delete the knowledge hub in ~/.legion/knowledge? [y/N] ",
        "Results:",
        PURGE,
    )
    lifecycle.await_removal(legion)
    assert not pointer.exists()
    outlander = lifecycle.outlander("claude")
    assert outlander.is_dir()
    assert read_json(outlander / "fake-cli.json") == {"marketplaces": {}, "plugins": []}


@pytest.mark.parametrize("answer", ["n\n", ""], ids=["no", "eof"])
@pytest.mark.usefixtures("recorded_tool_commands")
def test_purge_keeps_the_hub_without_separate_approval(lifecycle: Lifecycle, answer: str, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]) -> None:
    home = lifecycle.home
    hub = home / ".legion/knowledge"
    hub.mkdir(parents=True)
    note = hub / "keep.md"
    note.write_text("keep this", encoding="utf-8")
    pointer = home / ".config/llm-wiki/config.json"
    pointer.parent.mkdir(parents=True)
    pointer.write_text('{"hub_path":"~/.legion/knowledge"}', encoding="utf-8")
    other = home / ".legion/configuration"
    other.mkdir()
    monkeypatch.setattr(sys, "stdin", io.StringIO(answer))
    start = Mock()
    monkeypatch.setattr(subprocess, "Popen", start)

    assert _lifecycle.uninstall(home, purge=True, dry_run=False, yes=True) == 0

    assert "Also delete the knowledge hub" in capsys.readouterr().out
    assert note.read_text(encoding="utf-8") == "keep this"
    assert read_json(pointer) == {"hub_path": "~/.legion/knowledge"}
    if sys.platform == "win32":
        purge = json.loads(start.call_args.args[0][-1])[3]
        assert str(other) in purge
        assert str(hub) not in purge
        assert str(hub.parent) not in purge
    else:
        assert list(hub.parent.iterdir()) == [hub]


@pytest.mark.parametrize("answer", ["n\n", ""], ids=["no", "eof"])
@pytest.mark.usefixtures("recorded_tool_commands")
def test_uninstall_decline_keeps_installations(installed_accounts: Lifecycle, answer: str, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]) -> None:
    env = installed_accounts
    monkeypatch.setattr(sys, "stdin", io.StringIO(answer))
    assert _lifecycle.uninstall(env.home, purge=False, dry_run=False, yes=False) == 0
    output = capsys.readouterr().out
    ordered(output, "Uninstall plan:", QUESTION, "Nothing changed. Run again with --yes to apply.")
    assert f"\n{WAITING}\n" not in output
    assert env.uv.exists()
    env.assert_plugin("codex", env.account("codex"), env.version)


@pytest.mark.integration
def test_uninstall_continues_after_a_failed_target(installed_accounts: Lifecycle, monkeypatch: pytest.MonkeyPatch) -> None:
    env = installed_accounts
    monkeypatch.setenv("FAKE_CLI_FAIL", "plugin uninstall")
    monkeypatch.setenv("FAKE_CLI_FAIL_FOLDER", str(env.account("claude")))
    output = env.invoke_in_child("uninstall", answer="y\n", code=1)
    ordered(output, WAITING, "fake claude: plugin uninstall failed", f"codex plugin remove {PLUGIN}", "Results:", "failed: claude exited 1", "Uninstall failed.")
    env.await_removal()
    env.assert_plugin("claude", env.account("claude"), env.version)
    for folder in (env.outlander("codex"), env.account("codex")):
        assert read_json(folder / "fake-cli.json") == {"marketplaces": {}, "plugins": []}


@pytest.mark.integration
def test_uninstall_dry_run_previews_without_removal(lifecycle: Lifecycle) -> None:
    lifecycle.enable("copilot")
    lifecycle.install()
    output = lifecycle.invoke("uninstall", "--purge", "--dry-run", answer="y\ny\n").output
    ordered(output, "Purge plan:", "Remove folder:", f"copilot plugin uninstall {PLUGIN}", "plugin marketplace remove")
    assert QUESTION not in output
    assert lifecycle.uv.is_file()
    assert not (lifecycle.home / ".legion/run/stop").exists()
    lifecycle.assert_plugin("copilot", lifecycle.outlander("copilot"), lifecycle.version)


@pytest.mark.integration
def test_uninstall_stops_a_registered_session_before_removing_plugins(lifecycle: Lifecycle) -> None:
    lifecycle.enable("codex")
    lifecycle.install()
    folder = lifecycle.outlander("codex")
    cli_log = folder / "fake-cli.log"
    run = lifecycle.home / ".legion/run"
    observed = run / "session-stopped"
    code = """
import os, sys, time
from pathlib import Path
run, cli_log, observed = map(Path, sys.argv[1:])
registration = run / f"{os.getpid()}.pid"
registration.write_text(str(os.getpid()), encoding="ascii")
while not (run / "stop").exists():
    time.sleep(0.02)
removed = any('["plugin", "remove"' in line for line in cli_log.read_text(encoding="utf-8").splitlines())
observed.write_text(str(removed), encoding="ascii")
registration.unlink()
"""
    with subprocess.Popen([sys.executable, "-c", code, str(run), str(cli_log), str(observed)]) as child:
        try:

            def registered() -> bool:
                if any(registration.stat().st_size for registration in run.glob("*.pid")):
                    return True
                assert child.poll() is None, "session exited before registering"
                return False

            eventually(registered, "session to write its registration")
            output = lifecycle.invoke_in_child("uninstall", "--yes", answer="")
            ordered(output, f"\n{WAITING}\n", f"codex plugin remove {PLUGIN}", "Results:", REMOVAL)
            assert child.wait(timeout=5) == 0
            assert observed.read_text(encoding="ascii") == "False"
            lifecycle.await_removal()
        finally:
            if child.poll() is None:
                child.kill()


@pytest.mark.integration
def test_uninstall_stops_when_it_cannot_raise_the_stop_event(lifecycle: Lifecycle) -> None:
    lifecycle.enable("codex")
    lifecycle.install()
    stop = lifecycle.home / ".legion/run/stop"
    stop.mkdir()
    result = lifecycle.invoke("uninstall", "--yes", code=1)
    ordered(result.output, f"\n{WAITING}\n", "Results:", "sessions", "failed:", "Uninstall failed.")
    assert "plugin remove" not in result.output
    lifecycle.assert_plugin("codex", lifecycle.outlander("codex"), lifecycle.version)
    assert lifecycle.uv.is_file()


@pytest.mark.integration
def test_uninstall_removes_managed_wiki_and_keeps_the_hub(lifecycle: Lifecycle) -> None:
    lifecycle.enable("codex")
    lifecycle.add("codex")
    folder = lifecycle.account("codex")
    state_file = folder / "fake-cli.json"
    state = read_json(state_file)
    wiki = "wiki@llm-wiki"
    state["marketplaces"]["llm-wiki"] = str(lifecycle.source)
    state["plugins"].append(wiki)
    state_file.write_text(json.dumps(state), encoding="utf-8")
    root = plugin_root("codex", folder, wiki)
    root.mkdir(parents=True)
    (root / "plugin.json").write_text('{"name":"wiki","version":"1.0.0"}', encoding="utf-8")
    settings = read_json(lifecycle.settings)
    settings["knowledgeEnabled"] = True
    lifecycle.settings.write_text(json.dumps(settings), encoding="utf-8")
    hub = lifecycle.home / ".legion/knowledge"
    hub.mkdir()
    output = lifecycle.invoke_in_child("uninstall", "--yes", answer="")
    ordered(output, f"plugin remove {PLUGIN}", "marketplace remove ps-legion-marketplace", f"plugin remove {wiki}", "marketplace remove llm-wiki", "Results:")
    lifecycle.await_removal()
    assert read_json(state_file) == {"marketplaces": {}, "plugins": []}
    assert hub.is_dir()
    assert ["plugin", "list", "--json", "--marketplace", "llm-wiki"] in calls(folder / "fake-cli.log")


@pytest.mark.integration
def test_uninstall_with_invalid_settings_uses_outlanders(lifecycle: Lifecycle) -> None:
    lifecycle.enable("codex")
    lifecycle.install()
    lifecycle.settings.parent.mkdir(parents=True, exist_ok=True)
    lifecycle.settings.write_text("{broken", encoding="utf-8")
    output = lifecycle.invoke_in_child("uninstall", "--yes", answer="")
    ordered(output, "skip: account folders (settings invalid:", "Uninstall plan:", f"plugin remove {PLUGIN}", "Results:")
    lifecycle.await_removal()
    assert lifecycle.settings.read_text(encoding="utf-8") == "{broken"


@pytest.mark.integration
def test_purge_keeps_legion_files_after_uv_failure(lifecycle: Lifecycle, monkeypatch: pytest.MonkeyPatch) -> None:
    lifecycle.enable("claude")
    lifecycle.install()
    lifecycle.add("claude")
    monkeypatch.setenv("FAKE_UV_FAIL", "uninstall")
    windows = sys.platform == "win32"
    output = lifecycle.invoke_in_child("uninstall", "--purge", answer="y\n", code=0 if windows else 1)
    ordered(output, "Purge plan:", QUESTION, WAITING, f"claude plugin uninstall {PLUGIN}", "Results:", PURGE if windows else "Purge failed.")
    if windows:
        log = lifecycle.home / ".legion/temp/uv-tool.log"
        stop = lifecycle.home / ".legion/run/stop"
        eventually(
            lambda: log.is_file() and "uv tool command exited 1" in log.read_text(encoding="utf-8") and not stop.exists(),
            "failed handover to report its error and clear the stop marker",
        )
    assert lifecycle.uv.is_file()
    assert lifecycle.settings.is_file()
    monkeypatch.delenv("FAKE_UV_FAIL")
    lifecycle.invoke_in_child("uninstall", "--purge", "--yes", answer="")
    lifecycle.await_removal(lifecycle.home / ".legion")


@pytest.mark.parametrize("verb", ["install", "update"])
@pytest.mark.usefixtures("recorded_tool_commands")
def test_same_version_checkout_is_applied(lifecycle: Lifecycle, verb: str) -> None:
    lifecycle.enable("claude")
    lifecycle.install()
    checkout = lifecycle.source.with_name("second checkout")
    shutil.copytree(lifecycle.source, checkout)
    (checkout / "plugins/legion/helpers.json").write_text("new code", encoding="utf-8")
    output = lifecycle.invoke(verb, "--source", str(checkout), answer="y\n").output
    if verb == "update":
        ordered(output, str(checkout), QUESTION + "\n", "Installing Legion", "Legion updated.")
    else:
        ordered(output, str(checkout), QUESTION + "\n", "Results:", "installed")
    folder = lifecycle.outlander("claude")
    assert read_json(folder / "fake-cli.json")["marketplaces"]["ps-legion-marketplace"] == str(checkout)
    assert Path(read_json(lifecycle.uv)["source"]) == checkout / "plugins/legion"


@pytest.mark.integration
def test_mixed_install_reports_already_done(lifecycle: Lifecycle) -> None:
    lifecycle.enable("claude")
    lifecycle.install()
    lifecycle.enable("codex")
    output = lifecycle.install().output.split("Results:", 1)[1]
    assert next(line for line in output.splitlines() if line.startswith("claude ")).endswith("already done")
    assert "installed legion" in next(line for line in output.splitlines() if line.startswith("codex "))


@pytest.mark.parametrize("verb", ["install", "update"])
@pytest.mark.usefixtures("recorded_tool_commands")
def test_repeat_needs_no_approval(lifecycle: Lifecycle, verb: str) -> None:
    lifecycle.enable("claude")
    lifecycle.install()
    result = lifecycle.invoke(verb, "--source", str(lifecycle.source), answer="")
    assert QUESTION not in result.output
    expected = "Legion is already up to date." if verb == "update" else "Nothing to do. Legion is already installed for the available targets."
    assert result.output.splitlines()[-1] == expected
    assert "Results:" not in result.output


@pytest.mark.skipif(sys.platform == "win32", reason="install.sh runs on macOS and Linux")
@pytest.mark.integration
def test_first_install_repairs_the_original_shell_path(lifecycle: Lifecycle, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("LEGION_BOOTSTRAP_PATH", str(lifecycle.home))
    result = lifecycle.install()
    ordered(result.output, QUESTION, "not on PATH in this terminal.", "Open a new terminal.")
    assert calls(lifecycle.uv.with_suffix(".log")).count(["tool", "update-shell"]) == 1
    assert lifecycle.uv.with_suffix(".path").read_text(encoding="utf-8") == str(lifecycle.home)


@pytest.mark.usefixtures("recorded_tool_commands")
def test_windows_ignores_bootstrap_path(lifecycle: Lifecycle, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(_uv_tool, "sys", SimpleNamespace(platform="win32"))
    monkeypatch.setenv("LEGION_BOOTSTRAP_PATH", "")
    write_shim(lifecycle.bin_dir, "legion", Path(__file__))
    monkeypatch.setattr(_user_path, "persistent_folders", list)
    assert not _uv_tool.path_repair_needed("uv")
    monkeypatch.setattr(_user_path, "persistent_folders", lambda: [str(lifecycle.bin_dir)])
    assert not _uv_tool.path_missing("uv")


@pytest.mark.skipif(sys.platform == "win32", reason="install.sh runs on macOS and Linux")
@pytest.mark.parametrize("empty_path", [False, True])
@pytest.mark.usefixtures("recorded_tool_commands")
def test_repeat_install_repairs_only_the_original_shell_path(lifecycle: Lifecycle, monkeypatch: pytest.MonkeyPatch, empty_path: bool) -> None:
    lifecycle.install()
    log = lifecycle.uv.with_suffix(".log")
    log.unlink()
    original_path = "" if empty_path else str(lifecycle.home)
    monkeypatch.setenv("LEGION_BOOTSTRAP_PATH", original_path)
    preview = lifecycle.invoke("install", "--source", str(lifecycle.source), "--dry-run")
    ordered(preview.output, "tool update-shell", "Nothing changed (dry run).")
    declined = lifecycle.install(answer="n\n")
    ordered(declined.output, "Install plan:", "put uv's tool folder on your PATH", QUESTION, "Nothing changed.")
    assert ["tool", "update-shell"] not in calls(log)

    approved = lifecycle.install()
    ordered(approved.output, QUESTION, "not on PATH in this terminal.", "Open a new terminal.")
    assert calls(log).count(["tool", "update-shell"]) == 1
    assert lifecycle.uv.with_suffix(".path").read_text(encoding="utf-8") == original_path

    monkeypatch.setenv("LEGION_BOOTSTRAP_PATH", str(lifecycle.bin_dir))
    assert lifecycle.install().output == "Nothing to do. Legion is already installed for the available targets.\n" + NEXT_CLI
    assert calls(log).count(["tool", "update-shell"]) == 1
    assert all(command[:2] != ["tool", "install"] for command in calls(log))


@pytest.mark.parametrize("location", ["current", "saved", "missing"])
@pytest.mark.usefixtures("recorded_tool_commands")
def test_install_reports_whether_legion_is_on_path(lifecycle: Lifecycle, monkeypatch: pytest.MonkeyPatch, location: str) -> None:
    monkeypatch.setenv("FAKE_UV_FAIL", "update-shell")
    folder = lifecycle.home / "tool bin"
    if location != "current":
        monkeypatch.setenv("UV_TOOL_BIN_DIR", str(folder))
    if location == "saved":
        monkeypatch.setattr(_uv_tool, "sys", SimpleNamespace(platform="win32", prefix=sys.prefix))
        monkeypatch.setattr(_user_path, "persistent_folders", lambda: [str(folder)] if folder.exists() else [])
    result = lifecycle.install()
    assert "update-shell exited" not in result.output
    if location == "missing":
        ordered(result.output.splitlines()[-1], "not on PATH in this terminal.", "Open a new terminal.", f"If legion is still unavailable, add {folder} to your PATH.")
        assert NO_CLI not in result.output
        assert "legion tool install" not in result.output
    else:
        assert result.output.endswith(f"legion command {lifecycle.version} installed\n" + NEXT_CLI)


@pytest.mark.usefixtures("recorded_tool_commands")
def test_repeat_install_omits_guardian_hint_if_legion_disappeared(lifecycle: Lifecycle) -> None:
    lifecycle.install()
    (lifecycle.bin_dir / ("legion.cmd" if sys.platform == "win32" else "legion")).unlink()
    output = lifecycle.install().output
    assert NO_CLI not in output
    assert "legion tool install" not in output


@pytest.mark.integration
def test_purge_reports_the_platform_result(lifecycle: Lifecycle) -> None:
    lifecycle.install()
    output = lifecycle.invoke_in_child("uninstall", "--purge", answer="y\n")
    if sys.platform == "win32":
        assert "scheduled" in output
    else:
        assert "scheduled" not in output
        assert "legion command removed" in output
    assert "uv-tool.log" not in output
    lifecycle.await_removal(lifecycle.home / ".legion")


@pytest.mark.integration
def test_uninstall_previews_steps_and_asks_before_stopping(lifecycle: Lifecycle) -> None:
    lifecycle.enable("claude")
    lifecycle.install()
    output = lifecycle.invoke("uninstall", "--dry-run").output
    ordered(output, "Uninstall plan:", "plugin uninstall", "Nothing changed (dry run).\n")
    applied = lifecycle.invoke_in_child("uninstall", answer="y\n")
    ordered(applied, QUESTION + "\n", WAITING + "\n")
    lifecycle.await_removal()


@pytest.mark.parametrize("answer", ["", "n\n"])
@pytest.mark.usefixtures("recorded_tool_commands")
def test_add_declines_without_editing(lifecycle: Lifecycle, answer: str) -> None:
    lifecycle.enable("claude")
    output = lifecycle.invoke("account", "add", "claude", "--source", str(lifecycle.source), answer=answer).output
    ordered(output, str(lifecycle.source), "Add plan:", QUESTION + "\n", "Nothing changed.")
    assert output.count(QUESTION) == 1
    assert not lifecycle.settings.exists()


@pytest.mark.integration
def test_status_after_install_names_add(lifecycle: Lifecycle) -> None:
    lifecycle.install()
    ordered(lifecycle.invoke("status").output, "No legion settings yet", "legion account add <tool>")


@pytest.mark.usefixtures("recorded_tool_commands")
def test_catalog_accepts_legacy_installer(lifecycle: Lifecycle) -> None:
    # The 0.23.1 installer rejects unknown plugin fields in a checkout catalog.
    catalog = read_json(lifecycle.source / "plugins/legion/tools.json")
    for tool in catalog["tools"]:
        assert "adoptRewrite" not in tool["plugin"]
    lifecycle.install()


@pytest.fixture
def configured_repo(lifecycle: Lifecycle, monkeypatch: pytest.MonkeyPatch) -> Path:
    git = TEST_GIT
    assert git
    monkeypatch.setenv("PATH", os.pathsep.join((str(lifecycle.bin_dir), str(Path(git).parent))))
    repo = lifecycle.source.parent / "work repo"
    repo.mkdir()
    subprocess.run([git, "init", "-q", str(repo)], check=True)
    project = repo / ".legion/configuration/project.json"
    project.parent.mkdir(parents=True)
    project.write_text('{"schemaVersion":1}', encoding="utf-8")
    return repo


@pytest.fixture
def launch_repo(lifecycle: Lifecycle, configured_repo: Path) -> Path:
    repo = configured_repo
    handoff = repo / ".legion/state/handoff/fixture.md"
    handoff.parent.mkdir(parents=True)
    handoff.write_text("Continue the fake task.\n", encoding="utf-8")
    for name in ("configuration/workflow.md", "scripts/index.md"):
        (repo / ".legion" / name).parent.mkdir(parents=True, exist_ok=True)
        (repo / ".legion" / name).write_text("fixture", encoding="utf-8")
    create_guardian(lifecycle.home, "fixture", "# Fixture\n")
    write_guardian(repo, "fixture")
    return repo


if __name__ == "__main__":
    result = CliRunner().invoke(main, json.loads(sys.argv[1]), input=sys.argv[2])
    print(json.dumps([result.exit_code, result.output]))
