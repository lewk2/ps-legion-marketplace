# Read project settings safely and protect container profile mounts.

from collections.abc import Sequence
from pathlib import Path

from legion.core import _home, _settings_io, _validate
from legion.core._settings_models import (
    Agent,
    PersonalisationSettings,
    ProjectSettings,
    ToolDescriptor,
    resolve_worker,
)
from legion.services.accounts._accounts import get_tool
from legion.services.repository._repository import PROJECT_FILE

# Folders of the owner's home that hold credentials; no account folder may be or sit in one.
OWNER_SECRETS = (".ssh", ".gnupg", ".aws", ".azure", ".kube", ".docker")


class SecurityError(Exception):
    pass


# Read from the host repository, never from a worktree.
def project_settings(repo: Path) -> ProjectSettings:
    path = repo / PROJECT_FILE
    if not _home.owner_path_safe(path, repo):
        raise SecurityError(_home.link_refusal(path))
    if not path.exists():
        return ProjectSettings.model_validate({"schemaVersion": 1})
    try:
        text = _validate.read_text(path)
    except (OSError, ValueError) as error:
        raise SecurityError(" ".join(str(error).split())) from None
    if issues := _validate.validate_text("project", text):
        raise SecurityError("project.json is not valid: " + "; ".join(issues))
    return ProjectSettings.model_validate_json(text)


def _overlap(left: Path, right: Path) -> bool:
    return _home.same_path(left, right) or _home.is_under(left, right) or _home.is_under(right, left)


def _folder(home: Path, agent: Agent) -> Path:
    return _home.resolve_directory(_home.home_path(agent.config_dir, home))


def check_container_lock_location(home: Path, *roots: Path) -> None:
    store = _home.resolve_directory(_home.container_locks(home))
    refusal = "The container approval folder must be private and outside exposed folders."
    if any(_overlap(store, _home.resolve_directory(root)) for root in roots):
        raise SecurityError(refusal)
    settings = _settings_io.load_or_empty(home)
    profiles = (_folder(home, agent) for agent in settings.agents if resolve_worker(settings, agent.worker).kind == "container")
    if any(_overlap(store, profile) for profile in profiles):
        raise SecurityError(refusal)


def _owner_homes(home: Path) -> list[Path]:
    return [_home.resolve_directory(root) for root in dict.fromkeys((home, Path.home()))]


def _refuse_owner_data(folder: Path, home: Path) -> None:
    tool_folders = [tool.plugin.default_config_dir for tool in _validate.load_descriptors(ToolDescriptor, "tool.json") if tool.plugin.default_config_dir]
    for owner in _owner_homes(home):
        if _home.same_path(folder, owner) or _home.is_under(owner, folder):
            raise SecurityError(f"{folder} holds the owner's home; use a folder made for the container")
        legion = owner / ".legion"
        if _home.is_under(folder, legion, allow_equal=True) and not _home.is_under(folder, legion / "agents"):
            raise SecurityError(f"{folder} is in the owner's Legion state; use a folder under {legion / 'agents'} or elsewhere")
        protected = [*(owner / name for name in OWNER_SECRETS), *(_home.home_path(path, owner) for path in tool_folders)]
        if any(_overlap(folder, _home.resolve_directory(path)) for path in protected):
            raise SecurityError(f"{folder} overlaps a host tool or credential folder of the owner; use a folder made for the container")


# The folder of a container account, once every rule allows mounting it.
# `protected` holds the host checkout, worktree and any per-run folder the member must not reach through the account mount.
def container_folder(home: Path, agent: Agent, settings: PersonalisationSettings, protected: Sequence[Path] = ()) -> Path:
    if resolve_worker(settings, agent.worker).kind != "container":
        raise SecurityError(f"account '{agent.id}' is not a container account")
    configured = _home.full_path(_home.home_path(agent.config_dir, home))
    if not _home.owner_path_safe(configured, Path(configured.anchor)):
        raise SecurityError(_home.link_refusal(configured))
    folder = _folder(home, agent)
    if folder.exists() and not folder.is_dir():
        raise SecurityError(f"{folder} is not a directory; use a folder made for the container")
    _refuse_owner_data(folder, home)
    for root in protected:
        if _overlap(folder, _home.resolve_directory(root)):
            raise SecurityError(f"account '{agent.id}' folder overlaps the repository or worktree {root}; use a folder made for the container")
    for other in settings.agents:
        if other.id != agent.id and other.config_dir is not None and _overlap(folder, _folder(home, other)):
            raise SecurityError(f"account '{agent.id}' shares its folder with account '{other.id}'; a container account needs a folder of its own")
    return folder


def login_file_present(folder: Path, filename: str) -> bool:
    login = folder / filename
    return not _home.is_reparse(login) and login.is_file()


def require_unlinked_login_config(folder: Path, tool: ToolDescriptor, *, include_ready: bool = True) -> None:
    for kind, filename in tool.login_files.items():
        if (include_ready or kind != "ready") and _home.is_reparse(folder / filename):
            raise SecurityError("The login file is linked; move the link out of the account folder")


def guest_folder(home: Path, agent: Agent, settings: PersonalisationSettings, protected: Sequence[Path] = ()) -> Path:
    folder = container_folder(home, agent, settings, protected)
    tool = get_tool(agent.tool)
    if (filename := tool.login_files.get("ready")) and not login_file_present(folder, filename):
        raise SecurityError(f"account '{agent.id}' has no file-backed login in {folder}; sign in once with the login stored in that folder")
    require_unlinked_login_config(folder, tool)
    return folder
