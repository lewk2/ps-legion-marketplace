# CLI tool installs against fakes: no real winget, npm, installer or download, and no real PATH or registry.
import hashlib
import json
import os
import shutil
import subprocess
import sys
import zipfile
from collections.abc import Callable
from pathlib import Path
from types import SimpleNamespace
from typing import Any, Optional

import httpx
import pytest
from cli_runner import run

from legion.core import _http, _validate
from legion.core._http import https_client
from legion.services.installation import _tool_install
from legion.services.installation import _user_path
from legion.services.repository._footprints import read as read_footprints
from legion.core._run import RunResult
from legion.core._settings_models import InstallRecipe, ToolDescriptor
from legion.services.installation._tool_install import ToolInstaller, ToolInstallError

if os.name == "nt":
    import _winapi

REPO = Path(__file__).resolve().parents[3]
SOURCES: dict[str, Any] = json.loads((REPO / "tests/fixtures/install/sources.json").read_text(encoding="utf-8"))
FOURTH: dict[str, Any] = json.loads((REPO / "tests/fixtures/tools/legion-fourth/tool.json").read_text(encoding="utf-8"))["install"]
CHOICE = "choose --method msi (official installer, may need admin) or --method zip (user folder, no admin)"
HASH = "1" * 64
VENDOR_PREFIX = "exec </dev/null; set -o pipefail; "
WINGET_FLAGS = " --source winget --accept-source-agreements --accept-package-agreements"


def recipe(tool: str) -> InstallRecipe:
    return _tool_install.find_recipe(tool)


def fourth(change: Callable[[dict[str, Any]], None] = lambda _data: None) -> InstallRecipe:
    data = json.loads(json.dumps({key: value for key, value in FOURTH.items() if key != "hint"}))
    change(data)
    return InstallRecipe.model_validate(data)


def make_zip(path: Path, files: dict[str, str]) -> str:
    with zipfile.ZipFile(path, "w") as archive:
        for name, text in files.items():
            archive.writestr(name, text)
    return hashlib.sha256(path.read_bytes()).hexdigest()


class Bench:
    def __init__(self, root: Path, monkeypatch: pytest.MonkeyPatch) -> None:
        self.monkeypatch = monkeypatch
        self.root = root
        self.home = root / "home"
        self.home.mkdir()
        self.tools = self.home / ".legion" / "tools"
        self.lines: list[str] = []
        self.commands: list[list[str]] = []
        self.requests: list[str] = []
        self.downloads: list[Path] = []
        self.path_writes: list[str] = []
        self.installed: set[str] = set()
        self.available: set[str] = set()
        self.exit_codes: list[int] = []
        self.launch_error: Optional[OSError] = None
        self.sources: dict[str, Any] = json.loads(json.dumps(SOURCES))
        self.archives: dict[str, Path] = {}
        self.on_execute: Callable[[list[str]], None] = lambda _command: None
        self.user_path_file = root / "user-path.txt"
        self.user_path_file.write_text("%SYSTEMROOT%\\existing", encoding="utf-8")
        monkeypatch.setenv("LEGION_TEST_USER_PATH_FILE", str(self.user_path_file))
        monkeypatch.setattr(_tool_install, "installed_version", self.installed_version)
        monkeypatch.setattr(_tool_install, "command_available", lambda name: name in self.available)
        real_set = _user_path.set_user_path
        monkeypatch.setattr(_user_path, "set_user_path", lambda value: (self.path_writes.append(value), real_set(value))[1])

    def installed_version(self, item: InstallRecipe) -> Optional[str]:
        return "1.2.3" if item.check[0] in self.installed else None

    def installer(self, platform: str = "windows", yes: bool = False, *, unattended: bool = False) -> ToolInstaller:
        installer = ToolInstaller(self.home, platform, yes, self.lines.append, unattended=unattended)
        installer.execute = self.execute
        installer.fetch_text = self.fetch_text
        installer.download_file = self.download_file
        return installer

    def run(self, tool: str, platform: str = "windows", yes: bool = False, method: Optional[str] = None) -> int:
        return self.installer(platform, yes).install(tool, method)

    def text(self) -> str:
        return "\n".join(self.lines)

    def execute(self, command: list[str], *, interactive: bool = True) -> int:
        self.commands.append(command)
        if self.launch_error:
            raise self.launch_error
        self.on_execute(command)
        return self.exit_codes.pop(0) if self.exit_codes else 0

    def fetch_text(self, url: str) -> str:
        self.requests.append(url)
        if url not in self.sources:
            raise OSError(f"unexpected metadata: {url}")
        source = self.sources[url]
        return source if isinstance(source, str) else json.dumps(source)

    def download_file(self, url: str, path: Path) -> None:
        self.requests.append(url)
        self.downloads.append(path)
        if url in self.archives:
            path.write_bytes(self.archives[url].read_bytes())
        elif url.endswith(("install.ps1", ".exe", ".msi")):
            path.write_text("# inert test installer", encoding="utf-8")
        else:
            raise OSError(f"unexpected test download: {url}")

    def serve_zip(self, files: dict[str, str]) -> str:
        archive = self.root / "served.zip"
        digest = make_zip(archive, files)
        self.archives["https://fixture.test/az.zip"] = archive
        return digest

    def serve(self, digest: str, kind: str, folder: str = "bin") -> None:
        download = _tool_install.Download(url="https://fixture.test/az.zip", sha256=digest, kind=kind, arguments=["/qn", "/norestart"], path_folder=folder)
        self.monkeypatch.setattr(ToolInstaller, "resolve_download", lambda _installer, _tool, _method: download)

    def user_path(self) -> str:
        return self.user_path_file.read_text(encoding="utf-8")


@pytest.fixture
def bench(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Bench:
    return Bench(tmp_path, monkeypatch)


def test_agy_is_discovered_but_not_installable(bench: Bench) -> None:
    descriptor = _validate.load_tool_descriptor("agy")
    assert descriptor is not None
    assert "agy" not in {tool.id for tool in _tool_install.load_tools()}
    hint = descriptor.install_hint
    assert hint is not None
    assert _tool_install.install_hints("agy", "macos") == [hint]
    with pytest.raises(ToolInstallError):
        recipe("agy")
    with pytest.raises(ToolInstallError) as error:
        bench.run("agy", "linux", yes=True)
    assert hint in str(error.value)
    assert bench.commands == []
    assert bench.requests == []


def test_worker_install_hint_follows_the_descriptor(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    skill = tmp_path / "skills/legion-reviewer"
    skill.mkdir(parents=True)
    worker = {"schemaVersion": 1, "id": "reviewer", "command": "reviewer", "signinArgs": [], "loginFiles": {}, "foundry": None, "installHint": "reviewer setup"}
    (skill / "tool.json").write_text(json.dumps(worker), encoding="utf-8")
    monkeypatch.setattr(_validate, "PLUGIN_ROOT", tmp_path)
    assert _tool_install.install_hints("reviewer", "linux") == ["reviewer setup"]
    with pytest.raises(ToolInstallError, match="Install reviewer manually with reviewer setup"):
        recipe("reviewer")


# --- descriptor data ---


def test_helpers_json_typed(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    assert _tool_install.find_recipe("git").check == ["git", "--version"]
    helpers = json.loads(_tool_install.HELPERS_PATH.read_text(encoding="utf-8"))
    helpers["az"]["unexpected"] = True
    path = tmp_path / "helpers.json"
    path.write_text(json.dumps(helpers), encoding="utf-8")
    monkeypatch.setattr(_tool_install, "HELPERS_PATH", path)
    with pytest.raises(ValueError, match=r"az\.unexpected"):
        _tool_install.find_recipe("git")


def test_unknown_tool_is_refused(bench: Bench) -> None:
    with pytest.raises(ToolInstallError, match="unknown tool 'nope'"):
        bench.run("nope", "linux")


@pytest.mark.parametrize("tool", ["docker", "devcontainer"])
def test_container_prerequisites_are_outside_the_generic_installer(bench: Bench, tool: str) -> None:
    with pytest.raises(ToolInstallError, match=f"unknown tool '{tool}'"):
        bench.run(tool, yes=True)


def test_every_descriptor_installs_with_a_noninteractive_winget_command() -> None:
    for tool in ("claude", "codex", "copilot"):
        windows = recipe(tool).windows
        assert windows is not None
        expected = f"winget install --id {windows.winget_id} -e{WINGET_FLAGS}"
        assert " ".join(_tool_install.install_commands(recipe(tool), "windows")[0]) == expected
    assert all(isinstance(tool, ToolDescriptor) for tool in _tool_install.load_tools())


# --- consent: preview executes nothing; yes installs once; a repeat skips ---


@pytest.mark.parametrize("tool", ["bun", "uv"])
def test_preview_then_yes_then_repeat(bench: Bench, tool: str) -> None:
    bench.available = {"curl", "bash", "sh", "brew"}
    bench.on_execute = lambda _command: bench.installed.add(tool)
    assert bench.run(tool, "linux") == 0
    assert bench.commands == []
    assert bench.run(tool, "linux", yes=True) == 0
    assert len(bench.commands) == 1
    assert bench.run(tool, "linux", yes=True) == 0
    assert len(bench.commands) == 1
    assert f"skip: {tool} already installed (1.2.3) (already done)" in bench.lines


def test_installed_tool_without_yes_only_reports_its_version(bench: Bench) -> None:
    bench.installed = {"git"}
    assert bench.run("git", "linux") == 0
    assert bench.lines == ["git: installed 1.2.3"]


def test_preview_names_prerequisite_and_exact_command(bench: Bench) -> None:
    assert bench.run("copilot", "linux") == 0
    assert bench.commands == []
    assert "node" in bench.text()
    assert "npm install -g @github/copilot" in bench.text()


def test_prerequisite_runs_before_the_tool_and_a_repeat_skips(bench: Bench) -> None:
    bench.available = {"npm", "brew"}

    def mark(command: list[str]) -> None:
        if "@github/copilot" in command:
            bench.installed.add("copilot")

    bench.on_execute = mark
    bench.installed = {"node"}
    assert bench.run("copilot", "macos", yes=True) == 0
    assert [" ".join(command) for command in bench.commands] == ["npm install -g @github/copilot"]
    assert bench.run("copilot", "windows", yes=True) == 0
    assert len(bench.commands) == 1
    assert "skip: copilot already installed" in bench.text()


def test_missing_node_installs_first_in_the_consent_order(bench: Bench) -> None:
    bench.available = {"npm", "brew"}

    def mark(command: list[str]) -> None:
        bench.installed.add("node" if command[0] == "brew" else "copilot")

    bench.on_execute = mark
    assert bench.run("copilot", "macos", yes=True) == 0
    assert "; ".join(" ".join(command) for command in bench.commands) == "brew install node; npm install -g @github/copilot"


def test_docs_only_tool_prints_its_link_and_runs_nothing(bench: Bench) -> None:
    assert bench.run("git", "linux", yes=True) == 0
    assert bench.commands == []
    assert "https://git-scm.com/download/linux" in bench.text()


def test_docs_only_prerequisite_blocks_the_tool(bench: Bench) -> None:
    with pytest.raises(ToolInstallError, match="copilot needs node"):
        bench.run("copilot", "linux", yes=True)
    assert bench.commands == []


def test_missing_package_manager_is_named(bench: Bench) -> None:
    with pytest.raises(ToolInstallError, match=r"brew is missing; install it from https://brew\.sh/"):
        bench.run("git", "macos", yes=True)
    assert bench.commands == []


def test_failing_install_command_stops(bench: Bench) -> None:
    bench.available = {"brew"}
    bench.exit_codes = [7]
    with pytest.raises(ToolInstallError, match="git installation command exited 7"):
        bench.run("git", "macos", yes=True)


def test_tool_still_missing_after_install_is_reported(bench: Bench) -> None:
    bench.available = {"brew"}
    with pytest.raises(ToolInstallError, match="git is still missing after installation"):
        bench.run("git", "macos", yes=True)


def test_method_is_windows_only(bench: Bench) -> None:
    with pytest.raises(ToolInstallError, match="--method is Windows only"):
        bench.run("az", "linux", yes=True, method="zip")


# --- the winget exit contract ---


@pytest.mark.parametrize("state", ["missing", "error", "blocked", "ok"])
def test_winget_states(bench: Bench, state: str) -> None:
    if state != "missing":
        bench.available = {"winget"}
    if state == "error":
        bench.exit_codes = [42]
    if state == "blocked":
        bench.launch_error = OSError("fixture launch denied")
    code = bench.run("git", "windows", yes=True)
    assert code == (0 if state == "ok" else 2)
    assert (CHOICE in bench.text()) == (state != "ok")
    if state == "error":
        assert "winget failed (exit 42)" in bench.text()
        assert "winget is not available" not in bench.text()
    if state == "blocked":
        assert "winget failed to start" in bench.text()
    if state == "missing":
        assert "winget is not available" in bench.text()
    if state == "ok":
        assert [" ".join(command) for command in bench.commands] == [f"winget install --id Git.Git -e{WINGET_FLAGS}"]


def test_missing_winget_preview_also_asks_for_a_method(bench: Bench) -> None:
    assert bench.run("git", "windows") == 2
    assert CHOICE in bench.text()
    assert bench.commands == []


def test_working_winget_preview_runs_nothing(bench: Bench) -> None:
    bench.available = {"winget"}
    assert bench.run("git", "windows") == 0
    assert bench.commands == []


@pytest.mark.parametrize("tool", ["claude", "codex"])
def test_explicit_winget_never_switches_to_a_remote_script(bench: Bench, tool: str) -> None:
    assert bench.run(tool, "windows", yes=True, method="winget") == 2
    assert CHOICE in bench.text()
    assert bench.commands == []
    assert bench.requests == []


# --- Windows downloads ---


@pytest.mark.parametrize("tool", ["git", "node", "az", "copilot"])
@pytest.mark.parametrize("method", ["msi", "zip"])
def test_vendor_downloads_resolve_with_a_hash(bench: Bench, tool: str, method: str) -> None:
    folders = {"git": "cmd", "node": "node-v28.1.0-win-x64", "az": "bin", "copilot": ""}
    bench.sources["https://nodejs.org/dist/v28.1.0/SHASUMS256.txt"] = f"{HASH}  node-v28.1.0-x64.msi\n{HASH}  node-v28.1.0-win-x64.zip"
    download = bench.installer().resolve_download(tool, method)
    assert download.sha256 == HASH
    assert download.url.startswith("https://")
    if method == "zip":
        assert download.kind == "zip"
        assert download.path_folder == folders[tool]
    elif tool == "git":
        assert download.kind == "exe"
        assert "/VERYSILENT" in download.arguments
        assert "/CURRENTUSER" in download.arguments
    else:
        assert download.kind == "msi"
        assert "/qn" in download.arguments
    if tool == "node":
        assert "v28.1.0" in download.url


@pytest.mark.parametrize("tool", ["claude", "codex"])
@pytest.mark.parametrize("method", ["msi", "zip"])
def test_agent_cli_downloads_delegate_to_the_vendor_script(bench: Bench, tool: str, method: str) -> None:
    download = bench.installer().resolve_download(tool, method)
    assert download.kind == "script"
    assert download.sha256 is None
    assert download.url.endswith("/install.ps1")


def test_uv_windows_download_is_the_official_script(bench: Bench) -> None:
    assert bench.installer().resolve_download("uv", "zip").url == "https://astral.sh/uv/install.ps1"


def test_missing_vendor_digest_blocks_the_download(bench: Bench) -> None:
    bench.sources["https://api.github.com/repos/Azure/azure-cli/releases/latest"]["assets"][0]["digest"] = ""
    with pytest.raises(ToolInstallError, match="no SHA-256 digest"):
        bench.installer().resolve_download("az", "zip")


def test_explicit_method_preview_has_no_network_and_runs_nothing(bench: Bench) -> None:
    assert bench.run("az", method="zip") == 0
    assert bench.requests == []
    assert bench.commands == []
    assert "az: --method zip (official download)" in bench.text()
    assert bench.run("claude", method="zip") == 0
    assert "irm https://claude.ai/install.ps1 | iex" in bench.text()


def test_verified_archive_extracts_once_and_repeat_writes_nothing(bench: Bench) -> None:
    digest = bench.serve_zip({"bin/az.cmd": "inert fixture, never execute"})
    bench.serve(digest, "zip")
    assert bench.run("az", yes=True, method="zip") == 0
    exe = bench.tools / "az" / "bin" / "az.cmd"
    assert exe.is_file()
    stamp = exe.stat().st_mtime_ns
    requests = len(bench.requests)
    assert bench.run("az", yes=True, method="zip") == 0
    assert len(bench.requests) == requests, "a repeat downloads nothing"
    assert exe.stat().st_mtime_ns == stamp
    assert "skip: az already installed (portable) (already done)" in bench.text()
    assert len(bench.path_writes) == 1
    assert str(exe.parent) in bench.user_path()
    assert bench.user_path().startswith("%SYSTEMROOT%\\existing"), "existing placeholders survive"
    records = [(entry.kind, entry.path, entry.value) for entry in read_footprints(bench.home).entries]
    assert ("path-entry", "user PATH", str(exe.parent)) in records


def _repair(bench: Bench, files: dict[str, str]) -> None:
    bench.serve(bench.serve_zip(files), "zip")
    bench.run("az", yes=True, method="zip")


def test_repair_refuses_a_folder_with_owner_files_and_publishes_nothing(bench: Bench) -> None:
    sentinel = bench.tools / "az" / "bin" / "settings.cfg"
    sentinel.parent.mkdir(parents=True)
    sentinel.write_text("owner value", encoding="utf-8")
    bench.serve(bench.serve_zip({"bin/az.cmd": "inert fixture", "bin/settings.cfg": "download value"}), "zip")
    with pytest.raises(ToolInstallError, match="already has files"):
        bench.installer(yes=True).install("az", "zip")
    assert sentinel.read_text(encoding="utf-8") == "owner value"
    assert not (bench.tools / "az" / "bin" / "az.cmd").exists(), "no expected executable is published early"
    assert [item.name for item in bench.tools.iterdir()] == ["az"], "the private staging folder is gone"
    assert bench.path_writes == []


def test_repair_replaces_an_empty_tool_folder(bench: Bench) -> None:
    (bench.tools / "az").mkdir(parents=True)
    _repair(bench, {"bin/az.cmd": "inert fixture"})
    assert (bench.tools / "az" / "bin" / "az.cmd").read_text(encoding="utf-8") == "inert fixture"


def test_repair_refuses_a_linked_tools_folder(bench: Bench) -> None:
    outside = bench.root / "outside-tools"
    outside.mkdir()
    (outside / "keep.txt").write_text("sentinel", encoding="utf-8")
    bench.tools.parent.mkdir(parents=True, exist_ok=True)
    if os.name == "nt":
        _winapi.CreateJunction(str(outside), str(bench.tools))
    else:
        bench.tools.symlink_to(outside, target_is_directory=True)
    bench.serve(bench.serve_zip({"bin/az.cmd": "inert fixture"}), "zip")
    with pytest.raises(ToolInstallError, match="link"):
        bench.installer(yes=True).install("az", "zip")
    assert [item.name for item in outside.iterdir()] == ["keep.txt"]
    assert bench.path_writes == []


def test_repair_never_touches_a_fixed_name_staging_folder(bench: Bench) -> None:
    other = bench.tools / "az.staging"
    other.mkdir(parents=True)
    (other / "sentinel.txt").write_text("another installer's files", encoding="utf-8")
    _repair(bench, {"bin/az.cmd": "inert fixture"})
    assert (other / "sentinel.txt").read_text(encoding="utf-8") == "another installer's files"
    assert (bench.tools / "az" / "bin" / "az.cmd").is_file()


def test_preview_never_repairs_the_path_and_yes_repairs_it_once(bench: Bench) -> None:
    digest = bench.serve_zip({"bin/az.cmd": "inert"})
    bench.serve(digest, "zip")
    bench.run("az", yes=True, method="zip")
    requests, stamp = len(bench.requests), (bench.tools / "az" / "bin" / "az.cmd").stat().st_mtime_ns
    bench.user_path_file.write_text("C:\\existing", encoding="utf-8")
    bench.run("az", method="zip")
    assert len(bench.path_writes) == 1
    bench.run("az", yes=True, method="zip")
    assert len(bench.path_writes) == 2
    assert len(bench.requests) == requests
    assert (bench.tools / "az" / "bin" / "az.cmd").stat().st_mtime_ns == stamp


@pytest.mark.skipif(sys.platform != "win32", reason="The saved registry PATH expands %VAR% only on Windows")
def test_expanded_equivalent_path_entry_is_not_duplicated(bench: Bench, monkeypatch: pytest.MonkeyPatch) -> None:
    folder = bench.tools / "az" / "bin"
    monkeypatch.setenv("LEGION_TEST_ROOT", str(bench.home / ".legion"))
    bench.user_path_file.write_text(f"%LEGION_TEST_ROOT%{os.sep}tools{os.sep}az{os.sep}bin{os.sep}", encoding="utf-8")
    folder.mkdir(parents=True)
    (folder / "az.cmd").write_text("inert", encoding="utf-8")
    bench.run("az", yes=True, method="zip")
    assert bench.path_writes == []


def test_hash_mismatch_deletes_the_download_and_extracts_nothing(bench: Bench) -> None:
    bench.serve_zip({"bin/az.cmd": "inert"})
    bench.serve("0" * 64, "zip")
    with pytest.raises(ToolInstallError, match=r"^hash mismatch for az download$"):
        bench.run("az", yes=True, method="zip")
    assert not bench.downloads[-1].exists()
    assert not (bench.tools / "az").exists()
    assert bench.commands == []
    assert bench.path_writes == []


def test_archive_without_the_executable_leaves_no_staging_or_path_change(bench: Bench) -> None:
    digest = bench.serve_zip({"bin/readme.txt": "no executable"})
    bench.serve(digest, "zip")
    with pytest.raises(ToolInstallError, match="az executable missing from download"):
        bench.run("az", yes=True, method="zip")
    assert bench.path_writes == []
    assert not bench.tools.exists() or list(bench.tools.iterdir()) == []


@pytest.mark.parametrize("kind", ["msi", "exe"])
def test_installer_downloads_run_their_command(bench: Bench, kind: str) -> None:
    digest = bench.serve_zip({"x": "y"})
    bench.serve(digest, kind, folder="")
    assert bench.run("az", yes=True, method="msi") == 0
    command = bench.commands[-1]
    if kind == "msi":
        assert command[:2] == ["msiexec.exe", "/i"]
    else:
        assert command[0].endswith(".exe")
    assert "/qn" in command
    assert not bench.downloads[-1].exists(), "the download is deleted after the run"
    bench.exit_codes = [3010]
    assert bench.run("az", yes=True, method="msi") == 0, "reboot-needed counts as success"
    bench.exit_codes = [5]
    with pytest.raises(ToolInstallError, match="az installation command exited 5"):
        bench.run("az", yes=True, method="msi")
    assert not bench.downloads[-1].exists()


def test_installed_tool_skips_before_any_download(bench: Bench) -> None:
    bench.installed = {"az"}
    assert bench.run("az", yes=True, method="msi") == 0
    assert "skip: az already installed (1.2.3)" in bench.text()
    assert bench.requests == []


def test_copilot_prefers_npm_when_node_is_there(bench: Bench) -> None:
    bench.available = {"node"}
    assert bench.run("copilot", yes=True, method="msi") == 0
    assert bench.run("copilot", yes=True, method="zip") == 0
    assert [" ".join(command) for command in bench.commands] == ["npm install -g @github/copilot"] * 2


def test_vendor_scripts_run_through_powershell_for_both_methods(bench: Bench) -> None:
    for tool in ("claude", "codex"):
        for method in ("msi", "zip"):
            assert bench.run(tool, yes=True, method=method) == 0
    assert len(bench.commands) == 4
    assert all("-File" in command for command in bench.commands)
    assert all("winget" not in " ".join(command) for command in bench.commands)
    assert bench.commands[0][0].lower().startswith("powershell")
    assert not any(path.exists() for path in bench.downloads)
    assert "claude: installed; open a new terminal to refresh PATH" in bench.lines
    assert bench.path_writes == []


# --- synthetic recipes: portable folders and download resolvers ---


def test_portable_glob_compares_numbers_numerically(tmp_path: Path) -> None:
    item = fourth()
    for version in ("fourth-v10", "fourth-v2", "fourth-v9"):
        (tmp_path / version).mkdir()
        (tmp_path / version / "fourth-cli.exe").write_text("", encoding="utf-8")
    assert _tool_install.portable_command(item, tmp_path) == tmp_path / "fourth-v10" / "fourth-cli.exe"
    assert _tool_install.portable_command(fourth(), tmp_path / "empty") is None


def test_portable_node_selects_the_newest_version(tmp_path: Path) -> None:
    for version in ("22.9.0", "22.10.0", "20.99.0"):
        folder = tmp_path / f"node-v{version}-win-x64"
        folder.mkdir()
        (folder / "node.exe").write_text("", encoding="utf-8")
    assert _tool_install.portable_command(recipe("node"), tmp_path) == tmp_path / "node-v22.10.0-win-x64" / "node.exe"


def test_roots_with_brackets_still_glob(tmp_path: Path) -> None:
    root = tmp_path / "home[1]" / "tools"
    (root / "fourth-v3").mkdir(parents=True)
    (root / "fourth-v3" / "fourth-cli.exe").write_text("", encoding="utf-8")
    assert _tool_install.portable_command(fourth(), root) == root / "fourth-v3" / "fourth-cli.exe"


@pytest.mark.parametrize("bad", ["../fourth-sibling/file.exe", "sub/../../fourth-sibling/file.exe", "C:\\outside.exe", "/outside.exe", "\\outside.exe"])
def test_unsafe_tool_paths_are_rejected(tmp_path: Path, bad: str) -> None:
    # The descriptor model refuses these too; the installer checks again before touching the disk.
    with pytest.raises(ToolInstallError, match="path must be relative and inside the tool folder"):
        _tool_install.inside(tmp_path, bad)


def test_unsafe_path_folder_never_extracts_or_writes_the_path(bench: Bench) -> None:
    for bad in ("../fourth-sibling", "sub/../../fourth-sibling", str(bench.root / "outside")):
        with pytest.raises(ToolInstallError):
            bench.installer(yes=True).install_zip("az", recipe("az"), Path("unused.zip"), bad)
    assert not (bench.tools / "az").exists()
    assert bench.path_writes == []


def test_installed_portable_glob_repairs_the_path_once(bench: Bench, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(_tool_install, "find_recipe", lambda _tool: fourth())
    bench.user_path_file.write_text("existing", encoding="utf-8")
    for version in ("fourth-v10", "fourth-v2"):
        folder = bench.tools / "fourth" / version
        folder.mkdir(parents=True)
        (folder / "fourth-cli.exe").write_text("", encoding="utf-8")
    bench.available = {"winget"}
    bench.run("fourth")
    assert bench.path_writes == []
    bench.run("fourth", yes=True)
    bench.run("fourth", yes=True)
    assert len(bench.path_writes) == 1
    assert str(bench.tools / "fourth" / "fourth-v10") in bench.user_path()
    assert bench.commands == []


def test_release_assets_resolver_reads_the_digest(bench: Bench, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(_tool_install, "find_recipe", lambda _tool: fourth())
    download = bench.installer().resolve_download("fourth", "zip")
    assert download.url == "https://fixture.test/fourth.zip"
    assert download.sha256 == HASH
    for digest in (None, "sha256:bad", "sha512:" + HASH):
        bench.sources["https://fixture.test/releases/latest"]["assets"][0]["digest"] = digest
        with pytest.raises(ToolInstallError):
            bench.installer().resolve_download("fourth", "zip")


def test_lts_resolver_keeps_the_leading_v_and_matches_the_file_name(bench: Bench, monkeypatch: pytest.MonkeyPatch) -> None:
    def lts(data: dict[str, Any]) -> None:
        data["windows"]["download"]["zip"] = {
            "kind": "zip",
            "resolver": "lts-index",
            "metadataUrl": "https://fixture.test/versions",
            "assetName": "fourth-{version}.zip",
            "url": "https://fixture.test/{version}/fourth-{version}.zip",
            "checksumUrl": "https://fixture.test/{version}/sums",
            "verification": "checksum-file",
            "arguments": [],
            "pathFolder": "fourth-{version}",
        }

    monkeypatch.setattr(_tool_install, "find_recipe", lambda _tool: fourth(lts))
    download = bench.installer().resolve_download("fourth", "zip")
    assert download.url == "https://fixture.test/v42.3.1/fourth-v42.3.1.zip"
    assert download.path_folder == "fourth-v42.3.1"
    assert "https://fixture.test/v42.3.1/sums" in bench.requests
    assert download.sha256 == "3" * 64
    bench.sources["https://fixture.test/v42.3.1/sums"] = ("3" * 64) + "  other.zip"
    with pytest.raises(ToolInstallError, match=r"no SHA-256 checksum for fourth-v42\.3\.1\.zip"):
        bench.installer().resolve_download("fourth", "zip")
    bench.sources["https://fixture.test/versions"] = '[{"version":"v99.0.0","lts":false}]'
    with pytest.raises(ToolInstallError, match=r"^no fourth LTS release found$"):
        bench.installer().resolve_download("fourth", "zip")


def test_vendor_script_alone_has_no_hash_and_bypasses_extraction(bench: Bench, monkeypatch: pytest.MonkeyPatch) -> None:
    def script(data: dict[str, Any]) -> None:
        data["windows"]["download"]["zip"] = {"kind": "script", "url": "https://fixture.test/install.ps1"}

    monkeypatch.setattr(_tool_install, "find_recipe", lambda _tool: fourth(script))
    assert bench.installer().resolve_download("fourth", "zip").sha256 is None
    assert bench.run("fourth", yes=True, method="zip") == 0
    assert len(bench.commands) == 1
    assert "-File" in bench.commands[0]
    assert bench.path_writes == []
    assert not bench.downloads[-1].exists()


# --- detection ---


def fake_cli(folder: Path, name: str, exit_code: int = 0) -> None:
    folder.mkdir(exist_ok=True)
    if sys.platform == "win32":
        (folder / f"{name}.cmd").write_text(f"@echo off\r\necho fixture-version %*\r\nexit /b {exit_code}\r\n", encoding="utf-8")
    else:
        path = folder / name
        path.write_text(f'#!/bin/sh\necho fixture-version "$@"\nexit {exit_code}\n', encoding="utf-8")
        path.chmod(0o755)


@pytest.mark.integration
def test_detection_runs_the_declared_check(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    fake_cli(tmp_path / "bin", "fourth-cli")
    monkeypatch.setenv("PATH", str(tmp_path / "bin"))
    item = fourth(lambda data: data.update(check=["fourth-cli", "--probe", "space value"]))
    version = _tool_install.installed_version(item)
    assert version is not None
    assert version.startswith("fixture-version")
    assert "space value" in version


@pytest.mark.integration
def test_a_failing_check_or_a_missing_command_is_not_installed(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    fake_cli(tmp_path / "bin", "fourth-cli", exit_code=7)
    monkeypatch.setenv("PATH", str(tmp_path / "bin"))
    assert _tool_install.installed_version(fourth()) is None
    monkeypatch.setenv("PATH", str(tmp_path / "empty"))
    monkeypatch.setattr(_user_path, "persistent_folders", list)
    assert _tool_install.installed_version(fourth()) is None


@pytest.mark.skipif(sys.platform != "win32", reason="the saved PATH exists only on Windows")
def test_a_command_only_on_the_saved_path_counts_as_installed(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    fake_cli(tmp_path / "saved", "fourth-cli")
    monkeypatch.setenv("PATH", str(tmp_path / "empty"))
    monkeypatch.setattr(_user_path, "persistent_folders", lambda: [str(tmp_path / "saved")])
    assert _tool_install.installed_version(fourth()) == "persisted PATH"


@pytest.mark.parametrize("platform", ["linux", "darwin"])
def test_a_vendor_command_in_local_bin_counts_as_installed(platform: str, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    home = tmp_path / "home"
    folder = home / ".local/bin"
    folder.mkdir(parents=True)
    command = folder / "fourth-cli"
    command.write_text("fixture", encoding="utf-8")
    command.chmod(0o755)
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setenv("USERPROFILE", str(home))
    monkeypatch.setenv("PATH", str(tmp_path / "empty"))
    monkeypatch.setattr(_tool_install, "sys", SimpleNamespace(platform=platform))
    monkeypatch.setattr(_tool_install.shutil, "which", lambda _name, path=None: str(command) if path == str(folder) else None)

    def fake_check(found: str, _arguments: list[str], **_kwargs: object) -> RunResult:
        assert Path(found) == command
        return RunResult(exit_code=0, output="fixture-version", error="", timed_out=False)

    monkeypatch.setattr(_tool_install, "run_command", fake_check)
    assert _tool_install.installed_version(fourth()) == "fixture-version"


# --- the saved user PATH ---


def test_adding_to_the_user_path_keeps_the_existing_value(bench: Bench, tmp_path: Path) -> None:
    folder = tmp_path / "tool" / "bin"
    assert _user_path.add(bench.home, folder) is True
    assert bench.user_path() == f"%SYSTEMROOT%\\existing;{folder}"
    assert _user_path.add(bench.home, folder) is False
    assert len(bench.path_writes) == 1
    bench.user_path_file.write_text("", encoding="utf-8")
    _user_path.add(bench.home, folder)
    assert bench.user_path() == str(folder)


# --- the verb ---


def test_the_verb_reports_an_installed_tool(bench: Bench, capsys: pytest.CaptureFixture[str]) -> None:
    bench.installed = {"git"}
    assert run(["--home", str(bench.home), "tool", "install", "--tool", "git"]) == 0
    assert capsys.readouterr().out == "git: installed 1.2.3\n"
    assert run(["--home", str(bench.home), "tool", "install", "--tool", "git", "--yes"]) == 0
    assert capsys.readouterr().out == "skip: git already installed (1.2.3) (already done)\n"


def test_the_verb_refuses_an_unknown_tool_and_a_bad_method(bench: Bench, capsys: pytest.CaptureFixture[str]) -> None:
    assert run(["--home", str(bench.home), "tool", "install", "--tool", "nope"]) == 1
    assert "unknown tool 'nope'" in capsys.readouterr().err
    assert run(["--home", str(bench.home), "tool", "install", "--tool", "git", "--method", "rpm"]) == 2
    assert run(["tool", "install"]) == 2
    capsys.readouterr()


def test_the_verb_exits_with_the_installer_code(bench: Bench, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]) -> None:
    monkeypatch.setattr(_tool_install.ToolInstaller, "install", lambda self, _tool, _method=None: (self.say("choose"), 2)[1])
    assert run(["--home", str(bench.home), "tool", "install", "--tool", "git", "--yes"]) == 2
    assert capsys.readouterr().out == "choose\n"


# --- review fixes ---


@pytest.mark.integration
def test_execute_gives_the_child_the_terminal_streams(tmp_path: Path, capfd: pytest.CaptureFixture[str]) -> None:
    answer = tmp_path / "answer.txt"
    child = f"answer = input('proceed? '); open({str(answer)!r}, 'w').write(answer); raise SystemExit(3)"
    typed = tmp_path / "typed.txt"
    typed.write_text("yes\n", encoding="utf-8")
    saved = os.dup(0)
    with typed.open("rb") as stdin:
        os.dup2(stdin.fileno(), 0)
        try:
            code = ToolInstaller(tmp_path, "windows", True, lambda _text: None).execute([sys.executable, "-c", child])
        finally:
            os.dup2(saved, 0)
            os.close(saved)
    assert code == 3
    assert answer.read_text(encoding="utf-8") == "yes"
    assert "proceed?" in capfd.readouterr().out


def test_an_interrupted_extraction_publishes_nothing_and_a_retry_succeeds(bench: Bench, monkeypatch: pytest.MonkeyPatch) -> None:
    digest = bench.serve_zip({"bin/az.cmd": "inert", "lib/dependency.dll": "inert"})
    bench.serve(digest, "zip")
    real_extract = zipfile.ZipFile.extractall

    def interrupted(_contents: zipfile.ZipFile, path: Any, *_rest: Any) -> None:
        (Path(path) / "bin").mkdir(parents=True)
        (Path(path) / "bin" / "az.cmd").write_text("inert", encoding="utf-8")
        raise OSError("disk went away")

    monkeypatch.setattr(zipfile.ZipFile, "extractall", interrupted)
    with pytest.raises(OSError, match="disk went away"):
        bench.run("az", yes=True, method="zip")
    assert not (bench.tools / "az").exists()
    assert bench.path_writes == []
    monkeypatch.setattr(zipfile.ZipFile, "extractall", real_extract)
    assert bench.run("az", yes=True, method="zip") == 0
    assert (bench.tools / "az" / "lib" / "dependency.dll").is_file()
    assert len(bench.path_writes) == 1


@pytest.mark.skipif(sys.platform != "win32", reason="the saved PATH exists only on Windows")
def test_the_saved_user_folders_honor_the_test_path_file(bench: Bench) -> None:
    bench.user_path_file.write_text(r"C:\only-in-the-test-file", encoding="utf-8")
    assert r"C:\only-in-the-test-file" in _user_path.persistent_folders()


# --- the install hints the setup plan shows ---


def test_hints_list_a_missing_prerequisite_before_the_tool(bench: Bench) -> None:
    assert _tool_install.install_hints("copilot", "macos") == ["brew install node", "npm install -g @github/copilot"]
    bench.installed.add("node")
    assert _tool_install.install_hints("copilot", "macos") == ["npm install -g @github/copilot"]


def test_hints_follow_the_platform_recipe(bench: Bench) -> None:
    quote = '"' if sys.platform == "win32" else "'"
    for platform in ("linux", "macos"):
        assert _tool_install.install_hints("claude", platform) == [f"bash -c {quote}{VENDOR_PREFIX}curl -fsSL https://claude.ai/install.sh | bash{quote}"]
        assert _tool_install.install_hints("codex", platform) == [f"bash -c {quote}{VENDOR_PREFIX}curl -fsSL https://chatgpt.com/codex/install.sh | CODEX_NON_INTERACTIVE=1 sh{quote}"]
    assert _tool_install.install_hints("copilot", "windows") == [f"winget install --id GitHub.Copilot -e{WINGET_FLAGS}"]
    bench.available.add("node")
    assert _tool_install.install_hints("copilot", "windows") == ["npm install -g @github/copilot"]


def test_hints_fall_back_to_the_docs_when_there_is_no_command(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    shutil.copytree(REPO / "tests/fixtures/tools/legion-fourth", tmp_path / "skills/legion-fourth")
    monkeypatch.setattr(_validate, "PLUGIN_ROOT", tmp_path)
    assert _tool_install.install_hints("fourth", "linux") == [FOURTH["linux"]["docs"]]


def refuse_with(monkeypatch: pytest.MonkeyPatch, handler: Callable[[httpx.Request], httpx.Response]) -> None:
    monkeypatch.setattr(_http, "https_client", lambda timeout: https_client(timeout, httpx.MockTransport(handler)))


def not_found(_request: httpx.Request) -> httpx.Response:
    return httpx.Response(404)


def offline(request: httpx.Request) -> httpx.Response:
    raise httpx.ConnectTimeout("timed out", request=request)


@pytest.mark.parametrize(("handler", "reason"), [(not_found, "HTTP 404"), (offline, "timed out")])
def test_a_failed_transfer_is_a_plain_tool_install_error(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, handler: Callable[[httpx.Request], httpx.Response], reason: str) -> None:
    refuse_with(monkeypatch, handler)
    installer = ToolInstaller(tmp_path, "windows", True, lambda _line: None)
    with pytest.raises(ToolInstallError, match=reason):
        installer.fetch_text("https://vendor.test/metadata.json")
    with pytest.raises(ToolInstallError, match=reason):
        installer.download_file("https://vendor.test/file.zip", tmp_path / "file.zip")


def test_a_download_that_is_not_https_is_a_tool_install_error(tmp_path: Path) -> None:
    installer = ToolInstaller(tmp_path, "windows", True, lambda _line: None)
    with pytest.raises(ToolInstallError, match="not https"):
        installer.fetch_text("http://vendor.test/metadata.json")


# --- the vendor recipes on macOS and Linux ---


def test_unattended_copilot_install_refuses_missing_node_before_running_package_managers(bench: Bench) -> None:
    bench.available = {"brew", "npm"}
    installer = bench.installer("macos", yes=True, unattended=True)

    with pytest.raises(ToolInstallError, match=r"copilot needs node; install it for this login, then run this again"):
        installer.install("copilot")

    assert bench.commands == []
    assert bench.requests == []


@pytest.mark.parametrize("tool", ["claude", "codex"])
def test_vendor_recipes_need_no_node_and_run_one_bash_command(tool: str) -> None:
    for platform in (recipe(tool).macos, recipe(tool).linux):
        assert platform.needs == []
        [command] = platform.commands
        assert command[:2] == ["bash", "-c"]
        assert command[2].startswith(VENDOR_PREFIX)


def fake_bin(folder: Path, curl: str) -> dict[str, str]:
    folder.mkdir()
    script = folder / "curl"
    script.write_text(f"#!/bin/sh\n{curl}\n", encoding="utf-8")
    script.chmod(0o755)
    return {**os.environ, "PATH": f"{folder}{os.pathsep}{os.environ['PATH']}"}


@pytest.mark.integration
@pytest.mark.skipif(sys.platform == "win32", reason="the vendor recipes run on macOS and Linux")
@pytest.mark.parametrize("tool", ["claude", "codex"])
def test_a_failed_download_fails_the_recipe(tool: str, tmp_path: Path) -> None:
    command = recipe(tool).linux.commands[0]
    environment = fake_bin(tmp_path / "bin", "exit 22")
    assert subprocess.run(command, env=environment, input=b"", capture_output=True, check=False).returncode != 0


@pytest.mark.integration
@pytest.mark.skipif(sys.platform == "win32", reason="the vendor recipes run on macOS and Linux")
@pytest.mark.parametrize("tool", ["claude", "codex"])
def test_the_recipe_never_reads_the_callers_stdin(tool: str, tmp_path: Path) -> None:
    command = recipe(tool).linux.commands[0]
    seen = tmp_path / "seen.txt"
    environment = fake_bin(tmp_path / "bin", f"cat > {seen}; echo true")
    assert subprocess.run(command, env=environment, input=b"typed text", capture_output=True, check=False).returncode == 0
    assert seen.read_text(encoding="utf-8") == ""


# --- reinstall and explicit methods ---


@pytest.mark.parametrize("platform", ["linux", "macos"])
def test_reinstall_reruns_the_recipe_of_an_installed_tool(bench: Bench, platform: str) -> None:
    bench.installed = {"codex"}
    installer = bench.installer(platform, yes=True)
    assert installer.install("codex") == 0
    assert bench.commands == []
    assert installer.install("codex", reinstall=True) == 0
    assert [command[:2] for command in bench.commands] == [["bash", "-c"]]


def test_reinstall_on_windows_runs_the_vendor_script_not_winget(bench: Bench) -> None:
    bench.installed = {"claude"}
    assert bench.installer("windows", yes=True).install("claude", reinstall=True) == 0
    assert [command[0] for command in bench.commands] == ["powershell"]
    assert bench.requests == ["https://claude.ai/install.ps1"]


@pytest.mark.parametrize("tool", ["claude", "codex"])
@pytest.mark.parametrize("method", ["msi", "zip"])
def test_an_explicit_windows_method_never_reaches_winget(bench: Bench, tool: str, method: str) -> None:
    bench.available = {"winget"}
    assert bench.run(tool, "windows", yes=True, method=method) == 0
    assert all(command[0] != "winget" for command in bench.commands)
    assert CHOICE not in bench.text()
