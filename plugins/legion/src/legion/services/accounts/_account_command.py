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
from legion.core._run import isolate_identity_environment, launch_environment
from legion.core._settings_models import Agent, ChannelDescriptor, IdentityEnvironment
from legion.core._validate import load_descriptors
from legion.services.accounts._accounts import get_tool
from legion.services.accounts._launchers import LauncherError, command_prefix, target
from legion.services.foundry import recipe
from legion.services.foundry._az import AzAccessToken, check_token
from legion.services.foundry._types import ProviderFile


@dataclass(frozen=True)
class AccountCommand:
    program: Path
    prefix: list[str]
    set_env: dict[str, str]
    clear_env: list[str] = field(default_factory=list[str])
    provider_file: Optional[tuple[Path, ProviderFile]] = None
    notice: Optional[str] = None
    home: Path | None = None
    identity_environment: IdentityEnvironment | None = None

    def words(self, arguments: Sequence[str]) -> list[str]:
        return [str(self.program), *self.prefix, *arguments]

    # The caller's environment (by default this process's, without legion's own virtual environment), changed for the account.
    def environment(self, base: Optional[Mapping[str, str]] = None, *, empty_config_dir: Path | None = None, keep: Callable[[str], bool] | None = None) -> dict[str, str]:
        clear = {name.casefold() for name in self.clear_env}
        environment = {name: value for name, value in (launch_environment() if base is None else base).items() if name.casefold() not in clear}
        # Probes supply a complete filter for inherited and account-provided variables.
        if keep is not None:
            environment |= self.set_env
        if (policy := self.identity_environment) is not None:
            if empty_config_dir is None and policy.directory is not None:
                assert self.home is not None
                empty_config_dir = self.home / ".legion" / "temp" / policy.directory
                if not owner_path_safe(empty_config_dir, self.home):
                    raise LauncherError(link_refusal(empty_config_dir))
                try:
                    empty_config_dir.mkdir(mode=0o700, parents=True, exist_ok=True)
                except FileExistsError:
                    raise LauncherError(f"{empty_config_dir} must be empty; move its files out by hand") from None
                if next(empty_config_dir.iterdir(), None) is not None:
                    raise LauncherError(f"{empty_config_dir} must be empty; move its files out by hand")
            environment = isolate_identity_environment(environment, policy, empty_config_dir, keep=keep)
        elif keep is not None:
            environment = {name: value for name, value in environment.items() if keep(name)}
        return environment | self.set_env if keep is None else environment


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
        folder = selected if selected is not None else channel_folder(state.folder, ".none", home)
        path = folder if selected is None else folder / state.token_file
        if not owner_path_safe(path, home):
            raise LauncherError(link_refusal(path))
        if selected is None:
            try:
                folder.mkdir(parents=True, exist_ok=True)
            except FileExistsError:
                raise LauncherError(f"{folder} must be empty; move its files out by hand") from None
            if next(folder.iterdir(), None) is not None:
                raise LauncherError(f"{folder} must be empty; move its files out by hand")
        environment[state.variable] = str(folder)
    if agent.provider is None:
        if tool.config_env is not None:
            environment[tool.config_env] = str(full_path(home_path(agent.config_dir, home)))
        return AccountCommand(program, prefix, environment, clear, home=home, identity_environment=tool.identity_environment)
    launch = recipe(agent).launch(agent, home, token_check())
    return AccountCommand(program, prefix, launch.set | environment, [*clear, *launch.clear], launch.provider_file, launch.notice, home, tool.identity_environment)
