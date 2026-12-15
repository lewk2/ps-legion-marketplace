# The command and environment shared by launches, explicit probes and inbox nudges.

from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Optional

from legion.core._home import (
    channel_folder,
    full_path,
    home_path,
    link_refusal,
    owner_path_safe,
)
from legion.core._launch_record import PAIRING, PAIRING_KIND
from legion.core._run import launch_environment, tool_environment
from legion.core._settings_models import Agent, ChannelDescriptor, ToolDescriptor
from legion.core._validate import load_descriptors
from legion.services.accounts._accounts import get_tool
from legion.services.accounts._launchers import LauncherError, command_prefix, target
from legion.services.foundry import recipe
from legion.services.foundry._az import AzAccessToken, check_token
from legion.services.foundry._types import ProviderFile


def _empty_directory(folder: Path, home: Path, *, mode: int = 0o777) -> None:
    if not owner_path_safe(folder, home):
        raise LauncherError(link_refusal(folder))
    try:
        folder.mkdir(mode=mode, parents=True, exist_ok=True)
    except FileExistsError:
        raise LauncherError(f"{folder} must be empty; move its files out by hand") from None
    if next(folder.iterdir(), None) is not None:
        raise LauncherError(f"{folder} must be empty; move its files out by hand")


@dataclass(frozen=True)
class AccountCommand:
    program: Path
    prefix: list[str]
    set_env: dict[str, str]
    tool: ToolDescriptor
    clear_env: list[str] = field(default_factory=list[str])
    provider_file: Optional[tuple[Path, ProviderFile]] = None
    notice: Optional[str] = None
    home: Path | None = None

    def words(self, arguments: Sequence[str]) -> list[str]:
        return [str(self.program), *self.prefix, *arguments]

    # The caller's environment (by default this process's, without legion's own virtual environment), changed for the account.
    def environment(self, base: Optional[Mapping[str, str]] = None, *, probe: Path | None = None) -> dict[str, str]:
        tool = self.tool
        inherited = launch_environment() if base is None else base
        if probe is not None:
            return tool_environment({**inherited, **self.set_env}, tool, clear=self.clear_env, probe=probe, account_probe=True) | {tool.config_env: self.set_env[tool.config_env]}
        scratch = None
        if (policy := tool.identity_environment) is not None and policy.directory:
            assert self.home is not None
            scratch = self.home / ".legion" / "temp" / policy.directory
            _empty_directory(scratch, self.home, mode=0o700)
        return tool_environment(inherited, tool, clear=self.clear_env, empty_config=scratch) | self.set_env


# The account's own program, or the tool's stock one; the config folder variable comes from the tool, Foundry from its recipe.
def account_command(agent: Agent, home: Path, *, channels: Mapping[str, Path] | None = None, token_check: Callable[[], AzAccessToken] = check_token) -> AccountCommand:
    tool = get_tool(agent.tool)
    program, prefix = command_prefix(target(agent, tool, home))
    environment = {"LEGION_HOME": str(full_path(home))}
    clear = [PAIRING, PAIRING_KIND]
    for descriptor in load_descriptors(ChannelDescriptor, "channel.json"):
        states = descriptor.state or {}
        for state in states.values():
            clear.extend((state.variable, *state.remove))
        state = states.get(agent.tool)
        if state is None:
            continue
        selected = channels.get(descriptor.id) if channels else None
        if state.credential == "os-vault" and selected is None:
            continue
        folder = selected if selected is not None else channel_folder(state.folder, ".none", home)
        if selected is None:
            _empty_directory(folder, home)
        else:
            path = folder / state.token_file if state.token_file is not None else folder
            if not owner_path_safe(path, home):
                raise LauncherError(link_refusal(path))
        if state.token_file is not None:
            environment[state.variable] = str(folder)
    if agent.provider is None:
        folder = full_path(home_path(agent.config_dir, home))
        return AccountCommand(program, prefix, {tool.config_env: str(folder), **environment}, tool, clear, home=home)
    launch = recipe(agent).launch(agent, home, token_check())
    return AccountCommand(program, prefix, launch.set | environment, tool, [*clear, *launch.clear], launch.provider_file, launch.notice, home)
