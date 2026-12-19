import re
import shutil
import stat
from collections.abc import Sequence
from functools import cmp_to_key
from pathlib import Path

import click

from legion.core import _home, _lifetime, _settings_io
from legion.core._plugin import DEFAULT_SOURCE, PLUGIN_ROOT
from legion.core._run import bound_commands
from legion.services.dispatch import DispatchError
from legion.services.installation import _tool_install, _uv_tool
from legion.services.installation._update import compare_versions
from legion.services.lifecycle import _lifecycle, _plugins as plugins, _targets
from legion.services.lifecycle._catalog import catalog_tool, load_catalog

_VERSION = re.compile(r"(?<!\S)v?(\d+\.\d+\.\d+(?:[.+-][\w.+-]+)?)(?=\s|$)", re.ASCII)


def _receipt_file(home: Path) -> Path:
    path = home / _uv_tool.SOURCE_RECEIPT
    if not _home.owner_path_safe(path, home):
        raise ValueError("worker source receipt path contains a link")
    return path


def installed_track(home: Path) -> str:
    path = _receipt_file(home)
    try:
        if not stat.S_ISREG(path.lstat().st_mode):
            raise ValueError("worker source receipt is not a regular file")
        with path.open("rb") as stream:
            return "main" if stream.read(13).replace(b"\r\n", b"\n") == b"worker main\n" else "release"
    except FileNotFoundError:
        return "release"


def _step(name: str, result: str, version: str | None = None) -> None:
    safe_version = _VERSION.search(version or "")
    suffix = f" {safe_version[1]}" if safe_version else ""
    click.echo(f"legion-step {name} {result}{suffix}")


def _version_step(name: str, before: str | None, after: str) -> None:
    _step(name, "skip" if before == after else "installed" if before is None else "updated", after)


def _vendor(installer: _tool_install.ToolInstaller, name: str, before: str | None) -> None:
    method = "zip" if name == "git" else None
    if name == "copilot" and installer.platform == "windows":
        method = "msi"
    code = installer.install(name, method, reinstall=name != "git")
    # Windows installers register new folders on the saved PATH.
    with _lifecycle.saved_path():
        after = _tool_install.installed_version(_tool_install.find_recipe(name))
    if code or not after or after == "persisted PATH":
        raise _tool_install.ToolInstallError(f"{name} not available after installation")
    if before == after:
        # The vendor installer ran and returned the same version; it gives no change result.
        _step(name, "refreshed", after)
    else:
        _version_step(name, before, after)


def _plugins(home: Path, ref: str, updating: bool) -> None:
    settings = _settings_io.load_or_empty(home)
    catalog = load_catalog(DEFAULT_SOURCE, "release")
    source = plugins.Source(DEFAULT_SOURCE, ref, True)
    changed = []
    updated = False
    with _lifecycle.saved_path(), bound_commands(_lifecycle.COMMAND_SECONDS):
        for agent in settings.agents:
            if not _targets.is_host_account(settings, agent):
                continue
            folder = _targets.account_folder(home, agent)
            if not _home.owner_path_safe(folder, home):
                raise ValueError("worker account path contains a link")
            entry = catalog_tool(catalog, agent.tool)
            command = _targets.account_command(home, entry, agent.command)
            if command is None:
                raise _lifecycle.LifecycleError(f"{entry.id} command is missing")
            entry = entry.model_copy(update={"command": command})
            before = _targets.installed_version(folder, entry)
            after, result = plugins.install(entry, folder, source, False, lambda _line: None, updating=updating)
            if after is None:
                raise _lifecycle.LifecycleError("worker plugin is missing after apply")
            version, _ = after
            if result != "already done":
                changed.append(version)
                updated |= before is not None
    if changed:
        _step("plugin", "updated" if updated else "installed", max(changed, key=cmp_to_key(compare_versions)))
    else:
        _step("plugin", "skip")


def _install_legion(home: Path, uv: str, bin_folder: Path, receipt_file: Path, before: str | None, ref: str) -> str:
    receipt = f"worker {ref}\n"
    if not shutil.which("legion", path=str(bin_folder)):
        # A stale receipt must not make the missing pinned launcher look current.
        receipt_file.unlink(missing_ok=True)
    result = _uv_tool.install(PLUGIN_ROOT, home, updating=before is not None, progress=lambda _line: None, receipt=receipt)
    after = _uv_tool.installed_version(uv, updating=True)
    if result.state == "scheduled" or after != _uv_tool.plugin_version(PLUGIN_ROOT):
        raise _uv_tool.UvToolError("worker Legion command was not installed")
    assert after is not None
    return after


def apply_worker(home: Path, tools: Sequence[str], ref: str) -> int:
    step = "legion"
    try:
        if _lifetime.administrator() or not _home.owner_path_safe(home / ".legion", home):
            raise ValueError("worker apply requires a dedicated login")
        receipt_file = _receipt_file(home)
        platform = _tool_install.current_platform()
        installer = _tool_install.ToolInstaller(home, platform, True, lambda _line: None, unattended=True)
        bin_folder = home / ".local" / "bin"
        with _lifecycle.saved_path(bin_folder):
            step = "git"
            git = _tool_install.installed_version(_tool_install.find_recipe("git"))
            if not git and platform != "windows":
                raise _tool_install.ToolInstallError("Git must be installed before worker apply")
            if git:
                _step(step, "skip", git)
            else:
                _vendor(installer, step, git)

            step = "legion"
            uv = _uv_tool.find_uv()
            if uv is None:
                raise _uv_tool.UvToolError(_uv_tool.UV_MISSING)
            before = _uv_tool.installed_version(uv, updating=True)
            # The bootstrap pins uv to this folder, even if another Legion is on PATH.
            target = _uv_tool.bin_directory(uv)
            if target is None or not _home.same_path(_home.resolve_directory(target), _home.resolve_directory(bin_folder)):
                raise _uv_tool.UvToolError("worker uv tool folder is not pinned")
            if before is not None and compare_versions(before, _uv_tool.plugin_version(PLUGIN_ROOT)) > 0 and shutil.which("legion", path=str(bin_folder)):
                after = before
                ref = installed_track(home)
            else:
                after = _install_legion(home, uv, bin_folder, receipt_file, before, ref)
            if not shutil.which("legion", path=str(bin_folder)):
                raise _uv_tool.UvToolError("worker Legion command was not installed")
            _version_step(step, before, after)

            # Recover a missing program needed by an existing account before refreshing its plugin.
            settings = _settings_io.load_or_empty(home)
            managed = {agent.tool for agent in settings.agents if _targets.is_host_account(settings, agent)}
            pending = dict.fromkeys(tools)
            for name in list(pending):
                step = name
                version = _tool_install.installed_version(_tool_install.find_recipe(name))
                if version is None and name in managed:
                    _vendor(installer, name, version)
                    del pending[name]
            if managed:
                step = "plugin"
                _plugins(home, ref, before is not None)
            for name in pending:
                step = name
                with _lifecycle.saved_path():
                    version = _tool_install.installed_version(_tool_install.find_recipe(name))
                    _vendor(installer, name, version)
    except (*_lifecycle.ERRORS, DispatchError, ValueError):
        _step(step, "failed")
        return 1
    return 0
