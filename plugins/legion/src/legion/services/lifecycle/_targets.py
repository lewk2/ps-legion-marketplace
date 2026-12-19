# Managed folders and the plugin copies on disk.

import hashlib
import os
import shutil
from pathlib import Path

from legion.core._apply import Say
from legion.core._home import (
    full_path,
    home_path,
    is_reparse,
    owner_path_safe,
    resolve_directory,
    same_path,
)
from legion.core._plugin import packaged_skills
from legion.core._settings_models import (
    Agent,
    CatalogTool,
    PersonalisationSettings,
    PluginManifest,
    PluginPin,
    ToolDescriptor,
    UnknownWorkerError,
    resolve_worker,
)
from legion.core._skill_limits import load_skill, tool_label
from legion.core._validate import load_tool_descriptor, read_text
from legion.services.accounts._launchers import registered_command
from legion.services.dispatch._security import SecurityError
from legion.services.dispatch._tool_version import VersionProbeTimeoutError, host_tool_version
from legion.services.installation._update import compare_versions

LEGION_MARKETPLACE = "ps-legion-marketplace"
LEGION_PLUGIN = f"legion@{LEGION_MARKETPLACE}"
LEGION_PATH = Path("plugins/legion")


class PluginError(ValueError):
    pass


# Host setup and update maintain local accounts.
def is_host_account(settings: PersonalisationSettings, agent: Agent) -> bool:
    try:
        return resolve_worker(settings, agent.worker).kind == "local"
    except UnknownWorkerError:
        # Lifecycle can inspect settings that still contain an unenrolled SSH account.
        return False


def account_folder(home: Path, agent: Agent) -> Path:
    return full_path(home_path(agent.config_dir, home))


def account_command(home: Path, tool: CatalogTool | ToolDescriptor, configured: str | None) -> str | None:
    if configured is None:
        return tool.command if shutil.which(tool.command) else None
    command = registered_command(configured, home)
    return str(command) if command else None


def folder_key(folder: Path) -> str:
    return os.path.normcase(str(resolve_directory(folder)))


def default_folder(home: Path, tool: CatalogTool | ToolDescriptor) -> Path | None:
    value = tool.plugin.default_config_dir
    return full_path(home_path(value, home)) if value else None


def outlander(home: Path, tool: CatalogTool | ToolDescriptor) -> tuple[Path, str] | None:
    folder = default_folder(home, tool)
    return (folder, tool.command) if folder is not None and shutil.which(tool.command) else None


def stock_problem(tool: CatalogTool, progress: Say | None = None) -> str | None:
    program = shutil.which(tool.command)
    if not program:
        return None
    descriptor = load_tool_descriptor(tool.id)
    if descriptor is None or descriptor.version_banner is None:
        return None
    name = tool_label(tool.id, full=True)
    if progress:
        progress(f"Checking the {name} version on PATH...")
    unreadable = f"could not verify the {name} version on PATH"
    try:
        version = host_tool_version(tool.id, Path(program).absolute())
        if version is None:
            return unreadable
        minimum = descriptor.minimum_member_version
        if minimum and compare_versions(version, minimum) < 0:
            return f"version {version} is older than {minimum}. Update it"
    except VersionProbeTimeoutError:
        return f"timed out verifying the {name} version on PATH"
    except (SecurityError, ValueError):
        return unreadable
    return None


def folders(home: Path, tool: CatalogTool, settings: PersonalisationSettings, *, include_stock: bool = True) -> list[tuple[Path, str | None]]:
    accounts = [(account_folder(home, agent), account_command(home, tool, agent.command)) for agent in settings.agents if agent.tool == tool.id and is_host_account(settings, agent)]
    targets: dict[str, tuple[Path, str | None]] = {}
    stock = outlander(home, tool) if include_stock else None
    for folder, command in ([stock] if stock else []) + accounts:
        key = folder_key(folder)
        if key not in targets or targets[key][1] is None:
            targets[key] = folder, command
    return list(targets.values())


def plugin_names(pin: PluginPin) -> dict[str, str]:
    return {LEGION_MARKETPLACE: pin.marketplace, LEGION_PLUGIN: pin.plugin_id, "legion": pin.plugin_id.split("@", 1)[0]}


def plugin_copy(
    folder: Path,
    tool: CatalogTool | ToolDescriptor,
    pin: PluginPin | None = None,
    *,
    version: str | None = None,
    origin: Path | tuple[str, object] | None = None,
) -> tuple[str, Path] | None:
    names = plugin_names(pin) if pin else {}
    name = names.get("legion", "legion")
    manifest_path = Path(tool.plugin.manifest_path)
    installed_root = tool.plugin.installed_root
    cache = folder.joinpath(*(names.get(part, part) for part in installed_root.split("/"))) if installed_root else None
    if cache is not None and (is_reparse(folder) or not owner_path_safe(cache, folder)):
        raise PluginError("installed plugin root contains a link")
    plan = load_skill(tool.id, "plan.py") if not pin and tool.id in packaged_skills() else None
    discover = getattr(plan, "installed_manifests", None)
    candidates = discover(folder, cache, LEGION_PLUGIN, manifest_path) if discover else None
    if candidates is None:
        if cache is None:
            return None
        candidates = cache, cache.rglob(manifest_path.as_posix())
    root, files = candidates
    expected = root / LEGION_PATH if root != cache else None
    if expected is not None and (not root.is_absolute() or is_reparse(root) or (origin is not None and (not isinstance(origin, Path) or not same_path(resolve_directory(root), origin)))):
        raise PluginError("installed plugin origin differs from its marketplace or contains a link")
    copies: list[tuple[str, Path]] = []
    for candidate in files:
        file = full_path(candidate)
        copy = file.parents[len(manifest_path.parts) - 1]
        if not pin and copy != root and copy.name.startswith("."):
            continue
        try:
            safe = owner_path_safe(file, root)
        except ValueError:
            safe = False
        if not safe or (expected is not None and not same_path(copy, full_path(expected))):
            raise PluginError("installed plugin manifest is outside its expected root or contains a link")
        try:
            manifest = PluginManifest.model_validate_json(read_text(file))
            if manifest.name != name or (version is not None and manifest.version != version):
                continue
            order = compare_versions(manifest.version, copies[0][0] if copies else manifest.version)
        except (OSError, ValueError):
            continue
        if order > 0:
            copies.clear()
        match = (manifest.version, copy)
        if order >= 0 and match not in copies:
            copies.append(match)
    if len(copies) > 1:
        raise PluginError("ambiguous installed plugin copies")
    return copies[0] if copies else None


def installed_version(folder: Path, tool: CatalogTool | ToolDescriptor, pin: PluginPin | None = None) -> str | None:
    try:
        copy = plugin_copy(folder, tool, pin)
    except PluginError:
        return None
    return copy[0] if copy else None


def is_default_folder(home: Path, tool: CatalogTool | ToolDescriptor, folder: Path) -> bool:
    default = default_folder(home, tool)
    return default is not None and same_path(resolve_directory(default), resolve_directory(folder))


# Hash shipped plugin files without build and CLI cache metadata.
def plugin_digest(root: Path) -> str:
    digest = hashlib.sha256()
    for name in (".claude-plugin", ".codex-plugin", ".mcp.json", "hatch_build.py", "helpers.json", "hooks", "plugin.json", "pyproject.toml", "schemas", "skills", "src", "tools.json", "uv.lock"):
        item = root / name
        files = sorted(item.rglob("*")) if item.is_dir() else [item]
        for file in files:
            relative = file.relative_to(root)
            if file.is_file() and "__pycache__" not in relative.parts and not any(part.endswith(".egg-info") for part in relative.parts):
                digest.update(relative.as_posix().encode())
                digest.update(b"\0")
                digest.update(hashlib.sha256(file.read_bytes()).digest())
    return digest.hexdigest()
