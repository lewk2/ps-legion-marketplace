# Account choice, saved launches and interactive overseer sessions.
# Hand-built, reason: Legion's launch/resume policy is application behavior; no library supplies it.

import base64
import os
import re
import shutil
import subprocess
import sys
import uuid
from collections.abc import Iterator
from contextlib import ExitStack, contextmanager
from pathlib import Path
from typing import Literal, Optional

import click
from filelock import FileLock, Timeout
from pydantic import (
    BaseModel,
    Field,
    PrivateAttr,
    TypeAdapter,
)

from legion.core import (
    _home,
    _run,
    _settings_io,
    _stop_event,
    _validate,
)
from legion.core._atomic_write import atomic_write_bytes
from legion.core._context import clean_context_folders, overseer_pack
from legion.core._launch_record import (
    LAUNCH_ID,
    PAIRING,
    PAIRING_KIND,
    GuardianLaunch,
    launch_path,
    publish_launch,
    read_registered_guardian_launch,
    read_thread,
)
from legion.core._settings_models import (
    NAME_PATTERN,
    Agent,
    Channel,
    ChannelDescriptor,
    ChannelState,
    PersonalisationSettings,
    resolve_worker,
)
from legion.core._skill_limits import load_skill, tool_label
from legion.services.accounts import _launchers
from legion.services.accounts._accounts import get_tool
from legion.services.accounts._launch import run_account
from legion.services.channels import (
    _channel,
    _receivers,
    _teams,
    _teams_pairing,
    _telegram,
)
from legion.services.repository import _repository

WINDOWS = sys.platform == "win32"
SETUP_QUESTION = "This repository is not set up. Set it up (private)? [Y/n]"
PARENT_VARIABLES = {"NO_COLOR", "TERM", "LEGION_ROLE", "LEGION_TASK"}
CHANNEL_CHANGED = "channel settings changed since this launch was prepared; run legion again"


class OverseerError(Exception):
    pass


class LastLaunch(BaseModel):
    account: str
    guardian: str = ""
    launch_id: str = ""
    arguments: list[str] = Field(default_factory=list)
    session: str = ""


GuardianSelection = Literal["assigned", "explicit", "first"]


# The account starts through legion's own account launch, in this terminal or in a new Terminal tab.
class Launch(BaseModel):
    account: str
    home: str
    arguments: list[str]
    guardian: str
    tool: str = ""
    selection: GuardianSelection = "assigned"
    setup_project: bool = False
    had_scaffold: bool = False
    profile: str | None = None
    saved: LastLaunch | None = None
    environment: dict[str, str] = Field(default_factory=dict)
    channels: dict[str, str] = Field(default_factory=dict)
    pairing: tuple[str, str] | None = None
    launch_id: str = Field(default_factory=lambda: uuid.uuid4().hex, pattern=r"^[0-9a-f]{32}$")
    _vault_checked: bool = PrivateAttr(default=False)


_HISTORY = TypeAdapter(dict[str, LastLaunch])


def interactive() -> bool:
    return sys.stdin.isatty()


def _history_key(repo: Path, guardian: str) -> str:
    return f"{_home.repo_key(repo)}:{guardian}"


def _history_file(home: Path) -> Path:
    return home / ".legion/state/overseer-launches.json"


def _history(home: Path) -> dict[str, LastLaunch]:
    path = _history_file(home)
    return _HISTORY.validate_json(_validate.read_text(path)) if path.exists() else {}


def load_last(repo: Path, home: Path, guardian: str) -> Optional[LastLaunch]:
    return _history(home).get(_history_key(repo, guardian))


def save_last(repo: Path, home: Path, last: LastLaunch, *, only_if_current: bool = False) -> None:
    path = _history_file(home)
    path.parent.mkdir(parents=True, exist_ok=True)
    key = _history_key(repo, last.guardian)
    with FileLock(path.with_suffix(".lock")):
        saved = _history(home)
        current = saved.get(key)
        if only_if_current and (current is None or current.launch_id != last.launch_id):
            return
        saved[key] = last
        atomic_write_bytes(path, _HISTORY.dump_json(saved, indent=2) + b"\n", keep_mode=False)


def _owned_channel(settings: PersonalisationSettings, channel_id: str, guardian: str) -> Channel:
    for channel in settings.channels:
        if channel.id == channel_id:
            if channel.guardian != guardian:
                raise OverseerError(f"channel '{channel_id}' belongs to Guardian {channel.guardian}")
            return channel
    raise OverseerError(f"unknown channel '{channel_id}'")


def _can_oversee(tool: str) -> bool:
    return "overseer" in get_tool(tool).roles


def _leads(settings: PersonalisationSettings, agent: Agent) -> bool:
    return resolve_worker(settings, agent.worker).kind == "local" and _can_oversee(agent.tool)


def _require_overseer(tool: str) -> None:
    if not _can_oversee(tool):
        raise OverseerError(f"Tool {tool} cannot oversee this repository. Choose an overseer account.")


def _select(settings: PersonalisationSettings, account: Optional[str], tool: Optional[str], channels: tuple[str, ...], last: Optional[str], guardian: str) -> Agent:
    if account:
        selected = _channel.require_agent(settings, account)
        if tool and selected.tool != tool:
            raise OverseerError(f"account '{account}' is a {selected.tool} account, not {tool}")
        _require_overseer(selected.tool)
        return selected
    if tool:
        _require_overseer(tool)
    eligible = [agent for agent in settings.agents if _leads(settings, agent) and (not tool or agent.tool == tool)]
    for channel_id in channels:
        channel = _owned_channel(settings, channel_id, guardian)
        supported = _channel._descriptor(channel.kind).tools
        if tool and tool not in supported:
            raise OverseerError(f"channel '{channel.id}' does not support tool '{tool}'")
        eligible = [agent for agent in eligible if agent.tool in supported and agent.provider is None]
    if not settings.agents:
        raise OverseerError("No accounts yet. Add one: legion account add claude")
    if not eligible:
        raise OverseerError("no account fits; run legion setup first")
    if len(eligible) == 1:
        return eligible[0]
    if not interactive():
        raise OverseerError("Choose an account: --account " + " | ".join(agent.id for agent in eligible))
    for number, agent in enumerate(eligible, 1):
        line = f"{number}) {agent.id} ({agent.tool})"
        if agent.id == last:
            line += " (last)"
        click.echo(line)
    while True:
        number = click.prompt("Which account leads?", type=int)
        if 1 <= number <= len(eligible):
            return eligible[number - 1]
        click.echo(f"Type a number from 1 to {len(eligible)}.")


def _default_channels(settings: PersonalisationSettings, agent: Agent, guardian: str) -> tuple[str, ...]:
    if agent.provider is not None:
        return ()
    return tuple(channel.id for channel in settings.channels if channel.guardian == guardian and agent.tool in _channel._descriptor(channel.kind).tools)


def _unsupported_teams(settings: PersonalisationSettings, agent: Agent, guardian: str) -> str | None:
    row = next((channel for channel in settings.channels if channel.guardian == guardian and channel.kind == "teams"), None)
    if row is not None and (agent.provider is not None or agent.tool not in _channel._descriptor("teams").tools):
        return f"Teams channel {row.id} needs a local Claude or Codex subscription account"
    return None


def _launch(
    settings: PersonalisationSettings,
    agent: Agent,
    channels: tuple[str, ...],
    arguments: tuple[str, ...],
    saved_session: str,
    home: Path,
    *,
    repo: Path,
    guardian: str,
    pairing: tuple[str, str] | None = None,
) -> tuple[Launch, str, bool]:
    tool = get_tool(agent.tool)
    session_plan = getattr(load_skill(agent.tool, "plan.py"), "overseer_session", None)
    session, session_args = session_plan(saved_session, _home.home_path(agent.config_dir, home), tool) if session_plan else ("", [])
    resume = bool(session_args and saved_session and session == saved_session)
    full_home = str(_home.full_path(home))
    launch = Launch(account=agent.id, tool=agent.tool, home=full_home, arguments=session_args, guardian=guardian, environment={"LEGION_HOME": full_home}, pairing=pairing)
    if channels and agent.provider is not None:
        raise OverseerError(f"account '{agent.id}' runs through Foundry: channels are not available on third-party providers")
    for channel_id in dict.fromkeys(channels):
        binding = _owned_channel(settings, channel_id, guardian)
        descriptor = _channel._descriptor(binding.kind)
        if agent.tool not in descriptor.tools:
            raise OverseerError(f"channel '{binding.id}' does not support tool '{agent.tool}'")
        launch.channels[binding.kind] = binding.id
    name_args = tool.overseer_name_args
    if name_args is not None and (not resume or name_args.on_resume):
        name = f"{guardian} · {repo.name}" if guardian else repo.name
        launch.arguments.extend(argument.replace("{name}", name) for argument in name_args.arguments)
    launch.arguments.extend([*arguments, *tool.overseer_args, "continue as the overseer"])
    return launch, "" if tool.hooks.thread_evidence else session, resume


def _admitted_arguments(launch: Launch, tool: str) -> list[str]:
    kinds = [launch.pairing[0]] if launch.pairing is not None else launch.channels
    if not kinds:
        return launch.arguments
    # Only admitted channels contribute managed arguments. Leave the owner's literal arguments intact.
    integrations = [_channel._descriptor(kind).tools[tool] for kind in kinds]
    arguments = launch.arguments.copy()
    before_overseer = -1 - len(get_tool(tool).overseer_args)
    arguments[before_overseer:before_overseer] = [arg for ref in integrations for arg in ref.attach]
    if separator := next((ref.prompt_separator for ref in integrations if ref.prompt_separator), None):
        arguments.insert(-1, separator)
    return arguments


def _token_path(folder: Path, state: ChannelState, home: Path) -> Path:
    if state.token_file is None:
        raise OverseerError("the channel descriptor requires a token file for this operation")
    return _channel.token_path(folder, state.token_file, home, OverseerError)


def _require_token(folder: Path, state: ChannelState, home: Path) -> None:
    token = _token_path(folder, state, home)
    if not token.is_file():
        raise OverseerError(f"{token} is missing; {state.setup}")


def _admit_channels(settings: PersonalisationSettings, agent: Agent, launch: Launch, home: Path) -> dict[str, Path]:
    if launch.channels and (agent.tool != launch.tool or agent.provider is not None):
        raise OverseerError(CHANNEL_CHANGED)
    folders: dict[str, Path] = {}
    for kind, channel_id in launch.channels.items():
        row = next((row for row in settings.channels if row.id == channel_id and row.kind == kind and row.guardian == launch.guardian), None)
        if row is None:
            raise OverseerError(CHANNEL_CHANGED)
        descriptor = _channel._descriptor(kind)
        if agent.tool not in descriptor.tools:
            raise OverseerError(CHANNEL_CHANGED)
        state = descriptor.states.get(agent.tool)
        if state is not None:
            folder = _home.channel_folder(state.folder, channel_id, home)
            if state.credential == "os-vault":
                _teams.read_binding(home, row)
            else:
                _require_token(folder, state, home)
            for filename in descriptor.receiver_pid_files.values():
                _receivers.check_receiver(folder / filename, home)
            folders[kind] = folder
    return folders


def _check_launch_vault(launch: Launch, *, console_fallback: bool = False) -> None:
    if launch._vault_checked or (channel_id := launch.channels.get("teams")) is None:
        return
    home = Path(launch.home)
    row = _owned_channel(_settings_io.load(home), channel_id, launch.guardian)
    if row.kind != "teams":
        raise OverseerError(CHANNEL_CHANGED)
    try:
        _teams.vault_ready(home, row)
    except _teams.TeamsError as error:
        if not console_fallback:
            raise
        del launch.channels["teams"]
        action = "starting without Teams" if launch.channels else "starting console only"
        click.echo(f"{error}; {action}", err=True)
    else:
        launch._vault_checked = True


def _environment(launch: Launch) -> dict[str, str]:
    environment = {name: value for name, value in _run.launch_environment().items() if name.upper() not in PARENT_VARIABLES}
    return environment | launch.environment


<<<<<<< HEAD
def start_bridge(launch: Launch, repo: Path, home: Path, folders: dict[str, Path], environment: dict[str, str]) -> Optional[subprocess.Popen[bytes]]:
    if not launch.channels:
        return None
    kind, channel = next(iter(launch.channels.items()))
    folder = folders.get(kind)
    ref = _channel._descriptor(kind).tools.get(launch.tool)
    if folder is None or not ref or not ref.bridge:
        return None
    python = sys.executable
    child_env = environment | {LAUNCH_ID: launch.launch_id}
    if sys.platform == "win32" and sys.prefix != sys.base_prefix:
        # Use CPython's virtual-environment lookup without the Windows redirector process.
        python = getattr(sys, "_base_executable", sys.executable)
        child_env["__PYVENV_LAUNCHER__"] = sys.executable
    command = [python, "-m", "legion.cli", "--home", str(home), kind, "bridge", "--channel", channel, "--repo", str(repo), "--launch", launch.launch_id]
    output_path, error_path = folder / "bridge.log", folder / "bridge.err"
    for path in (output_path, error_path):
        if not _home.owner_path_safe(path, home):
            raise OverseerError(_home.link_refusal(path))
    with output_path.open("ab") as output, error_path.open("ab") as error:
        # Inherit the tab's console so closing it also ends the bridge, even without parent cleanup.
        if _stop_event.stop_raised(home, pid=os.getpid()):
            return None
        return subprocess.Popen(command, cwd=repo, env=child_env, stdin=subprocess.DEVNULL, stdout=output, stderr=error)


def stop_bridge(process: subprocess.Popen[bytes], pid_file: Path, home: Path, *, kind: str, launch_id: str) -> None:
    # The direct interpreter owns the PID claim. Kill only the process this launch started.
    try:
        process.kill()
        process.wait(timeout=5)
    except (OSError, subprocess.TimeoutExpired):
        if kind == "teams" and process.poll() is None:
            return
    if kind == "teams":
        _teams.release_receiver(pid_file, process.pid, home, launch_id)
    else:
        _bridge.release_pid_file(pid_file, process.pid, home)


def _wait_for_bridge(process: subprocess.Popen[bytes], launch: Launch, stopping: Callable[[], bool], wait: Callable[[float], bool]) -> int:
    kind, channel = next(iter(launch.channels.items()))
    while not stopping():
        if (code := process.poll()) is not None:
            if kind == "teams":
                reason = "stopped after refusing this launch" if code == _bridge.REFUSED else "stopped"
                details = "See bridge.err in the channel folder."
                if code == _bridge.REFUSED:
                    details += f" If Teams rejected the bot credentials, close the Guardian session and repair the channel with legion --pair {channel} --kind teams"
                click.echo(f"Teams receiver for channel {channel}: process {reason}. {details}", err=True)
            return code
        wait(_receivers.POLL_INTERVAL)
    return _bridge.STOPPED


def _bridge_worker(
    launch: Launch, repo: Path, home: Path, folders: dict[str, Path], environment: dict[str, str], stop: threading.Event, cleanup: ExitStack, filename: str
) -> Callable[[], None] | None:
    registration = _stop_event.guardian_registration(home, launch.launch_id)
    if registration is None:
        return None
    # Start the first bridge in the launch thread so startup errors reach the existing launcher error path.
    pending = start_bridge(launch, repo, home, folders, environment)
    if pending is None:
        return None
    kind = next(iter(launch.channels))
    pid_file = folders[kind] / filename

    def clean_pending() -> None:
        if pending is not None:
            stop_bridge(pending, pid_file, home, kind=kind, launch_id=launch.launch_id)

    def run_bridge() -> int:
        nonlocal pending
        process, pending = pending, None
        if process is None:
            try:
                process = start_bridge(launch, repo, home, folders, environment)
            except (OSError, OverseerError) as error:
                click.echo(f"{kind}: {' '.join(str(error).split())}", err=True)
                return _bridge.REFUSED
            if process is None:
                return _bridge.REFUSED
        try:
            return _wait_for_bridge(process, launch, stopping, stop.wait)
        finally:
            stop_bridge(process, pid_file, home, kind=kind, launch_id=launch.launch_id)

    def registration_live() -> bool:
        return _stop_event.guardian_registration(home, launch.launch_id) == registration

    def stopping() -> bool:
        return stop.is_set() or _stop_event.stop_raised(home, pid=os.getpid())

    def supervise() -> None:
        _receivers.supervise_bridge(run_bridge, registration_live, stopping, kind=kind, wait=stop.wait, clock=time.monotonic)

    cleanup.callback(clean_pending)
    return supervise


def _start_receivers(launch: Launch, repo: Path, home: Path, settings: PersonalisationSettings, folders: dict[str, Path], environment: dict[str, str], cleanup: ExitStack) -> None:
    if not launch.channels:
        return
    stop = threading.Event()
    kind, channel = next(iter(launch.channels.items()))
    ref = _channel._descriptor(kind).tools[launch.tool]
    if ref.bridge and ref.receiver_pid_file:
        worker = _bridge_worker(launch, repo, home, folders, environment, stop, cleanup, ref.receiver_pid_file)
        if worker is None:
            return
        thread = threading.Thread(target=worker)
    else:
        folder = folders.get(kind)
        filename = ref.receiver_pid_file
        if folder is None or filename is None:
            return
        pid_file = folder / filename
        binding = _owned_channel(settings, channel, launch.guardian)
        if kind == "teams":
            click.echo("Teams on Claude: look for 'Channel notifications registered' in Claude's MCP log for the Legion Teams server before sending a DM", err=True)

        def stopping() -> bool:
            return stop.is_set() or _stop_event.stop_raised(home, pid=os.getpid())

        def watch() -> None:
            if kind == "teams":
                _receivers.watch_teams_receiver(pid_file, channel, launch.account, stopping, wait=stop.wait, clock=time.monotonic, home=home)
                return
            failed = _receivers.watch_receiver(pid_file, stopping, wait=stop.wait, clock=time.monotonic, home=home)
            if failed and not stopping():
                click.echo(f"{kind} receiver for channel {channel} stopped; close and reopen this session", err=True)
                if kind == "telegram":
                    try:
                        _telegram.send(
                            channel,
                            binding.target,
                            "Telegram stopped listening for this session; close and reopen it to hear you again.",
                            "text",
                            None,
                            [],
                            home=home,
                            deadline=time.monotonic() + WARNING_SECONDS,
                        )
                    except _telegram.TelegramError as error:
                        click.echo(" ".join(str(error).split()), err=True)

        thread = threading.Thread(target=watch)
    thread.start()
    cleanup.callback(thread.join)
    cleanup.callback(stop.set)


||||||| 5bcfea52
def start_bridge(launch: Launch, repo: Path, home: Path, folders: dict[str, Path], environment: dict[str, str]) -> Optional[subprocess.Popen[bytes]]:
    folder = folders.get("telegram")
    ref = _channel._descriptor("telegram").tools.get(launch.tool)
    if folder is None or not ref or not ref.bridge:
        return None
    channel = launch.channels["telegram"]
    python = sys.executable
    child_env = environment | {LAUNCH_ID: launch.launch_id}
    if sys.platform == "win32" and sys.prefix != sys.base_prefix:
        # Use CPython's virtual-environment lookup without the Windows redirector process.
        python = getattr(sys, "_base_executable", sys.executable)
        child_env["__PYVENV_LAUNCHER__"] = sys.executable
    command = [python, "-m", "legion.cli", "--home", str(home), "telegram", "bridge", "--channel", channel, "--repo", str(repo), "--launch", launch.launch_id]
    output_path, error_path = folder / "bridge.log", folder / "bridge.err"
    for path in (output_path, error_path):
        if not _home.owner_path_safe(path, home):
            raise OverseerError(_home.link_refusal(path))
    with output_path.open("ab") as output, error_path.open("ab") as error:
        # Inherit the tab's console so closing it also ends the bridge, even without parent cleanup.
        if _stop_event.stop_raised(home, pid=os.getpid()):
            return None
        return subprocess.Popen(command, cwd=repo, env=child_env, stdin=subprocess.DEVNULL, stdout=output, stderr=error)


def stop_bridge(process: subprocess.Popen[bytes], pid_file: Path, home: Path) -> None:
    # The direct interpreter owns the PID claim. Kill only the process this launch started.
    try:
        process.kill()
        process.wait(timeout=5)
    except (OSError, subprocess.TimeoutExpired):
        pass
    _bridge.release_pid_file(pid_file, process.pid, home)


def _bridge_worker(
    launch: Launch, repo: Path, home: Path, folders: dict[str, Path], environment: dict[str, str], stop: threading.Event, cleanup: ExitStack, filename: str
) -> Callable[[], None] | None:
    registration = _stop_event.guardian_registration(home, launch.launch_id)
    if registration is None:
        return None
    # Start the first bridge in the launch thread so startup errors reach the existing launcher error path.
    pending = start_bridge(launch, repo, home, folders, environment)
    if pending is None:
        return None
    pid_file = folders["telegram"] / filename

    def clean_pending() -> None:
        if pending is not None:
            stop_bridge(pending, pid_file, home)

    def run_bridge() -> int:
        nonlocal pending
        process, pending = pending, None
        if process is None:
            try:
                process = start_bridge(launch, repo, home, folders, environment)
            except (OSError, OverseerError) as error:
                click.echo(f"telegram: {' '.join(str(error).split())}", err=True)
                return _bridge.REFUSED
            if process is None:
                return _bridge.REFUSED
        try:
            while not stopping():
                if (code := process.poll()) is not None:
                    return code
                stop.wait(_receivers.POLL_INTERVAL)
            return _bridge.STOPPED
        finally:
            stop_bridge(process, pid_file, home)

    def registration_live() -> bool:
        return _stop_event.guardian_registration(home, launch.launch_id) == registration

    def stopping() -> bool:
        return stop.is_set() or _stop_event.stop_raised(home, pid=os.getpid())

    def supervise() -> None:
        _receivers.supervise_bridge(run_bridge, registration_live, stopping, wait=stop.wait, clock=time.monotonic)

    cleanup.callback(clean_pending)
    return supervise


def _start_receivers(launch: Launch, repo: Path, home: Path, settings: PersonalisationSettings, folders: dict[str, Path], environment: dict[str, str], cleanup: ExitStack) -> None:
    if not launch.channels:
        return
    stop = threading.Event()
    kind, channel = next(iter(launch.channels.items()))
    ref = _channel._descriptor(kind).tools[launch.tool]
    if ref.bridge and ref.receiver_pid_file:
        worker = _bridge_worker(launch, repo, home, folders, environment, stop, cleanup, ref.receiver_pid_file)
        if worker is None:
            return
        thread = threading.Thread(target=worker)
    else:
        folder = folders.get(kind)
        filename = ref.receiver_pid_file
        if folder is None or filename is None:
            return
        pid_file = folder / filename
        binding = _owned_channel(settings, channel, launch.guardian)

        def stopping() -> bool:
            return stop.is_set() or _stop_event.stop_raised(home, pid=os.getpid())

        def watch() -> None:
            failed = _receivers.watch_receiver(pid_file, stopping, wait=stop.wait, clock=time.monotonic, home=home)
            if failed and not stopping():
                click.echo(f"{kind} receiver for channel {channel} stopped; close and reopen this session", err=True)
                if kind == "telegram":
                    try:
                        _telegram.send(
                            channel,
                            binding.target,
                            "Telegram stopped listening for this session; close and reopen it to hear you again.",
                            "text",
                            None,
                            [],
                            home=home,
                            deadline=time.monotonic() + WARNING_SECONDS,
                        )
                    except _telegram.TelegramError as error:
                        click.echo(" ".join(str(error).split()), err=True)

        thread = threading.Thread(target=watch)
    thread.start()
    cleanup.callback(thread.join)
    cleanup.callback(stop.set)


=======
>>>>>>> upstream/main
def _missing_guardian(repo: Path) -> OverseerError:
    return OverseerError(f"no Guardian is assigned to {repo}; run legion in a terminal or pass --guardian <id>")


def _ask_guardian(home: Path) -> tuple[str, str | None]:
    guardians, _ = _home.scan_guardians(home)
    if guardians:
        for number, guardian in enumerate(guardians, 1):
            click.echo(f"{number}) {guardian}")
        create = len(guardians) + 1
        click.echo(f"{create}) Create a new Guardian")
        choice = click.prompt(f"Type the number of a Guardian to assign, or {create} to create a new one", type=click.IntRange(1, create))
        if choice < create:
            return guardians[choice - 1], None
    while not (name := click.prompt("Guardian name", default="", show_default=False).strip()):
        click.echo("Guardian name cannot be blank.")
    words = [re.sub(r"[^a-z0-9-]", "", word) for word in name.lower().split()]
    base = re.sub(r"^[^a-z]+", "", "-".join(filter(None, words))) or "guardian"
    folder = _home.guardians_folder(home)
    guardian = base
    suffix = 2
    while os.path.lexists(folder / guardian):
        guardian = f"{base}-{suffix}"
        suffix += 1
    click.echo(f"Guardian id: {guardian}")
    tone = click.prompt("Persona and tone (optional, you can change it later in conversation)", default="", show_default=False).strip()
    profile = f"# {name}\n"
    if tone:
        profile += f"\n## Persona and tone\n{tone}\n"
    return guardian, profile


def _check_admission(home: Path, guardian: str, profile: str | None) -> None:
    path = _home.guardian_profile(home, guardian)
    awake = {name: (repository, launch_id) for name, repository, launch_id in _stop_event.awake_launches(home)}
    if guardian in awake:
        repository, launch_id = awake[guardian]
        receipt = read_registered_guardian_launch(home, launch_id, guardian, repository)
        where = f"awake in {receipt.repo}" if receipt else "already awake"
        raise OverseerError(f"{guardian} is {where}; close that session first")
    if profile is not None and path.parent.exists():
        raise OverseerError(f"{guardian} already exists; run legion again")
    if profile is None and not path.is_file():
        raise OverseerError(f"Guardian {guardian} does not exist")


def _select_guardian(repo: Path, home: Path, explicit: str | None) -> tuple[str, GuardianSelection, str | None]:
    assigned = _repository.read_guardian(repo, home)
    if explicit is not None:
        return explicit, "explicit", None
    if assigned is not None:
        return assigned, "assigned", None
    if not interactive():
        raise _missing_guardian(repo)
    guardian, profile = _ask_guardian(home)
    return guardian, "first", profile


def _check_selection(repo: Path, home: Path, guardian: str, selection: GuardianSelection, profile: str | None) -> str | None:
    assigned = _repository.read_guardian(repo, home)
    if assigned is None and selection == "assigned":
        raise _missing_guardian(repo)
    if assigned is not None and assigned != guardian and selection != "explicit":
        raise OverseerError("the assigned Guardian changed during launch; run legion again")
    _check_admission(home, guardian, profile)
    return assigned


@contextmanager
def _claim_repository(repo: Path, home: Path, guardian: str, *, selection: GuardianSelection, profile: str | None, had_scaffold: bool) -> Iterator[str]:
    if had_scaffold and not (repo / ".legion").exists():
        raise OverseerError("this repository was dismissed during launch; run legion again")
    _repository.check_guardian_untracked(repo)
    assigned = _check_selection(repo, home, guardian, selection, profile)
    # The caller checks the channel and prepares the project when needed before committing the claim.
    yield guardian
    if assigned is None:
        for line in _repository.write_guardian(repo, guardian):
            click.echo(line)
    if profile is not None:
        _home.create_guardian(home, guardian, profile)


def _pairing_descriptor(kind: str) -> tuple[ChannelDescriptor, ChannelState]:
    descriptor = _channel._descriptor(kind)
    state = descriptor.states.get(descriptor.pairing_tool or "")
    if state is None:
        raise OverseerError(f"{kind} does not support pairing")
    return descriptor, state


def _check_pairing_rows(settings: PersonalisationSettings, channel: str, guardian: str | None, kind: str) -> Channel | None:
    existing = next((row for row in settings.channels if row.id == channel), None)
    if existing is not None:
        if kind == existing.kind == "teams" and guardian in (None, existing.guardian):
            return existing
        raise OverseerError(f"channel {channel} already exists")
    for row in settings.channels:
        if guardian is not None and row.kind == kind and row.guardian == guardian:
            raise OverseerError(f"{guardian} already owns {kind} channel {row.id}")
    return None


def _check_pairing_agent(agent: Agent, required: str) -> None:
    if agent.tool != required:
        raise OverseerError(f"pairing requires a {tool_label(required)} account")
    if agent.provider is not None:
        raise OverseerError(f"pairing requires a {tool_label(required)} subscription account")
    _require_overseer(agent.tool)


def _pairing_paths(home: Path, state: ChannelState, channel: str) -> tuple[Path, Path]:
    folder = _home.channel_folder(state.folder, channel, home)
    token = _token_path(folder, state, home)
    lock = folder / "pairing.lock"
    if not _home.owner_path_safe(lock, home):
        raise OverseerError(_home.link_refusal(lock))
    for parent in (folder.parent, folder):
        if parent.exists() and not parent.is_dir():
            raise OverseerError(f"{parent} must be a directory")
    if token.exists() and not token.is_file():
        raise OverseerError(f"{token} must be a file")
    return token, lock


def _admit_pairing(settings: PersonalisationSettings, agent: Agent, home: Path, guardian: str, kind: str, channel: str, registration: ExitStack) -> tuple[Path, bool]:
    _check_pairing_rows(settings, channel, guardian, kind)
    descriptor, state = _pairing_descriptor(kind)
    _check_pairing_agent(agent, descriptor.pairing_tool or "")
    token, lock = _pairing_paths(home, state, channel)
    if not token.is_file():
        return token, False
    for filename in descriptor.receiver_pid_files.values():
        _receivers.check_receiver(token.parent / filename, home)
    try:
        registration.enter_context(FileLock(lock, timeout=0))
    except Timeout:
        raise OverseerError(f"channel {channel} is being paired in another session") from None
    return token, True


def _create_pairing_folder(kind: str, token: Path, pairing_command: str) -> None:
    folder = token.parent
    folder.parent.mkdir(parents=True, exist_ok=True)
    try:
        folder.mkdir()
    except FileExistsError:
        if not folder.is_dir():
            raise
    _pairing_instructions(kind, token, pairing_command)


def _pairing_instructions(kind: str, token: Path | None = None, pairing_command: str = "") -> None:
    pairing = _channel._descriptor(kind).pairing
    if pairing is None:
        if token is not None:
            click.echo(f"Save the credential privately in {token}, then run {pairing_command}.")
        return
    for step in pairing.steps:
        click.echo(step if token is None else step.format(token_path=token, command=pairing_command))


def _launch_command(repo: Path, serialized: str) -> list[str]:
    payload = base64.urlsafe_b64encode(serialized.encode("utf-8")).decode("ascii")
    return [sys.executable, "-m", "legion.services.channels._overseer", str(repo), payload]


def _refresh_telegram_menu(channel: str | None, home: Path) -> None:
    if channel is None:
        return
    try:
        click.echo(_telegram.menu(channel, home))
    except (_telegram.TelegramError, _channel.ChannelError, OSError, RuntimeError) as error:
        reason = " ".join(str(error).split())
        click.echo(f"warning: Telegram menu for channel {channel}: {reason}", err=True)


def _announce_context_size(home: Path, context: GuardianLaunch) -> None:
    try:
        warning = overseer_pack(home, context).size_warning
    except Exception:
        return  # The size preview must not prevent a session from starting.
    if warning:
        click.echo(warning)


def start_launch(repo: Path, launch: Launch, *, in_place: bool = False, pairing_command: str = "this again") -> int:
    _check_launch_vault(launch)
    launch.had_scaffold = launch.had_scaffold or (repo / ".legion").exists()
    if WINDOWS and not in_place:
        # Terminal rejoins arguments without escaping embedded quotes. Carry the JSON as one word.
        serialized = launch.model_dump_json()
        if _run.terminal_accepts([str(repo), sys.executable, serialized]) and (terminal := shutil.which("wt")):
            return subprocess.run([terminal, "new-tab", "-d", str(repo), *_launch_command(repo, serialized)], env=_teams.command_environment(), check=False).returncode
    home = Path(launch.home)
    lock = _home.guardians_lock(home)
    with ExitStack() as registration:
        with FileLock(lock):
            clean_context_folders(home)
            needs_token = None
            with _claim_repository(repo, home, launch.guardian, selection=launch.selection, profile=launch.profile, had_scaffold=launch.had_scaffold) as guardian:
                settings = _settings_io.load(home)
                try:
                    agent = _channel.require_agent(settings, launch.account)
                except _channel.ChannelError:
                    if launch.channels:
                        raise OverseerError(CHANNEL_CHANGED) from None
                    raise
                _require_overseer(agent.tool)
                folders = _admit_channels(settings, agent, launch, home)
                if launch.pairing is not None:
                    kind, channel = launch.pairing
                    token, ready = _admit_pairing(settings, agent, home, guardian, kind, channel, registration)
                    if ready:
                        folders[kind] = token.parent
                    else:
                        needs_token = kind, token
                arguments = _admitted_arguments(launch, agent.tool)
                if launch.setup_project:
                    _prepare_repository(repo)
            if needs_token is not None:
                kind, token = needs_token
                _create_pairing_folder(kind, token, pairing_command)
                return 0
            registration.enter_context(_stop_event.registered(home, account=(agent.tool, agent.id), launch_id=launch.launch_id, guardian=guardian, repo=_home.repo_key(repo)))
            channel_kind, channel = next(iter(launch.channels.items()), ("", ""))
        context = GuardianLaunch(agent.tool, agent.id, launch.launch_id, guardian, _home.resolve_directory(repo), channel, channel_kind, launch.pairing)
        _announce_context_size(home, context)
        if launch.saved is not None:
            save_last(repo, home, launch.saved)
        with ExitStack() as receivers:

            def prepare_session(environment: dict[str, str]) -> None:
                if not (launch_id := environment.get(LAUNCH_ID)):
                    return
                receipt = launch_path(home, launch_id)
                publish_launch(receipt, agent.tool, agent.id, guardian=guardian, repo=repo, channel=channel, channel_kind=channel_kind, pairing=launch.pairing)
                registration.callback(receipt.unlink, missing_ok=True)
                if launch.pairing is not None:
                    kind, pairing_channel = launch.pairing
                    environment[PAIRING_KIND] = kind
                    environment[PAIRING] = pairing_channel
                    click.echo(f"starting pairing for channel {pairing_channel} on {launch.account}")
                else:
                    _refresh_telegram_menu(launch.channels.get("telegram"), home)
                _receivers.start_receivers(launch, repo, home, settings, folders, environment, receivers)

            code = run_account(
                agent,
                arguments,
                home,
                cwd=repo,
                environment=_environment(launch),
                guardian=guardian,
                launch_id=launch.launch_id,
                channels=folders,
                before_start=prepare_session,
            )
        if (saved := launch.saved) is not None:
            session = read_thread(home, launch.launch_id)
            if session or (saved.session and code and not _stop_event.stop_raised(home)):
                save_last(repo, home, saved.model_copy(update={"session": session}), only_if_current=True)
        return code


def _validate_project(project: Path) -> None:
    issues = _validate.validate("project", project)
    if issues:
        raise OverseerError("; ".join(issues))


def _confirm_repository_setup(*, retry: bool) -> bool:
    while True:
        answer = click.prompt(SETUP_QUESTION, default="", show_default=False).strip().lower()
        if answer in ("", "y", "yes"):
            return True
        if answer in ("n", "no") or not retry:
            click.echo("Nothing changed.")
            return False
        click.echo("Answer yes or no.")


def _prepare_repository(repo: Path) -> None:
    project = repo / _repository.PROJECT_FILE
    if not project.exists():
        for line in _repository.setup(repo, "private", None, None):
            click.echo(line)
    _validate_project(project)


def _pairing_state(settings: PersonalisationSettings, pair: str, kind: str, home: Path, guardian: str | None = None) -> None:
    if not re.fullmatch(NAME_PATTERN, pair):
        raise OverseerError(f"id '{pair}' must match ^{NAME_PATTERN}$")
    state = _pairing_descriptor(kind)[1] if kind != "teams" else None
    if not interactive():
        raise OverseerError("pairing requires an interactive terminal")
    _check_pairing_rows(settings, pair, guardian, kind)
    if state is not None:
        _pairing_paths(home, state, pair)


def _pairing_agents(settings: PersonalisationSettings, required: str | None) -> list[Agent]:
    return [agent for agent in settings.agents if agent.tool == required and agent.provider is None and _leads(settings, agent)]


def _check_pairing_account(settings: PersonalisationSettings, kind: str, account: str | None, tool: str | None) -> None:
    required = _channel._descriptor(kind).pairing_tool or ""
    if tool is not None and tool != required:
        raise OverseerError(f"pairing requires a {tool_label(required)} account")
    _require_overseer(required)
    if account is not None:
        _check_pairing_agent(_channel.require_agent(settings, account), required)
    elif not _pairing_agents(settings, required):
        raise OverseerError(f"pairing requires a {tool_label(required)} subscription account")


def _guardian_name(home: Path, guardian: str) -> str:
    try:
        profile = _home.guardian_profile(home, guardian)
        if profile.is_file():
            for line in profile.read_text(encoding="utf-8").splitlines():
                if line.startswith("# ") and (name := line[2:].strip()):
                    return name
    except (OSError, ValueError):
        pass
    return guardian


def _pairing_channels(settings: PersonalisationSettings, kind: str, state: ChannelState, home: Path) -> dict[str, str | None]:
    channels: dict[str, str | None] = {row.id: _guardian_name(home, row.guardian) for row in settings.channels if row.kind == kind}
    bound = {row.id for row in settings.channels}
    folder = _home.channel_folder(state.folder, "", home)
    if _home.owner_path_safe(folder, home) and folder.is_dir():
        for entry in folder.iterdir():
            if entry.name not in bound and re.fullmatch(NAME_PATTERN, entry.name) and not _home.is_reparse(entry) and entry.is_dir():
                channels[entry.name] = None
    return channels


def _pairing_kinds(settings: PersonalisationSettings, guardian: str, account: str | None, tool: str | None, arguments: tuple[str, ...]) -> list[tuple[str, str]]:
    owned = {row.kind for row in settings.channels if row.guardian == guardian}
    kinds = []
    # Keep the file-backed actions in their usual order before the optional console action.
    for descriptor in sorted(_channel.descriptors(), key=lambda item: item.id == "teams"):
        if descriptor.pairing is None or descriptor.id in owned:
            continue
        if descriptor.id == "teams":
            available = not (account or tool or arguments) and _teams.installed()
        else:
            available = tool in (None, descriptor.pairing_tool) and any(account is None or agent.id == account for agent in _pairing_agents(settings, descriptor.pairing_tool))
        if available:
            kinds.append((descriptor.id, descriptor.pairing.label))
    return kinds


def _ask_pairing(settings: PersonalisationSettings, home: Path, guardian: str, kinds: list[tuple[str, str]]) -> tuple[str, str] | None:
    click.echo("1) Console only")
    for number, (_, label) in enumerate(kinds, 2):
        click.echo(f"{number}) {label}")
    choice = click.prompt("How do you want to connect?", type=click.IntRange(1, len(kinds) + 1))
    if choice == 1:
        return None
    kind, _ = kinds[choice - 2]
    _, state = _pairing_descriptor(kind)
    channels = _pairing_channels(settings, kind, state, home)
    existing = sorted(channels)
    for number, channel in enumerate(existing, 1):
        owner = channels[channel]
        entry = f"{channel} (occupied by {owner})" if owner is not None else channel
        click.echo(f"{number}) {entry}")
    create = len(existing) + 1
    click.echo(f"{create}) Create a new channel")
    while True:
        choice = click.prompt("Which channel?", type=click.IntRange(1, create))
        if choice == create:
            break
        pair = existing[choice - 1]
        if (owner := channels[pair]) is not None:
            click.echo(f"{pair} is occupied by {owner}.")
            continue
        try:
            _pairing_state(settings, pair, kind, home, guardian)
        except (OverseerError, ValueError) as error:
            click.echo(str(error))
            continue
        return kind, pair
    while True:
        pair = click.prompt("Channel id", default=f"{guardian}-{kind}").strip()
        try:
            _pairing_state(settings, pair, kind, home, guardian)
            if _home.channel_folder(state.folder, pair, home).exists():
                raise OverseerError(f"channel {pair} already exists; enter an unused channel id")
        except (OverseerError, ValueError) as error:
            click.echo(str(error))
            continue
        return kind, pair


def _start_pairing(repo: Path, home: Path, launch: Launch, *, needs_setup: bool, pairing_command: str) -> int:
    if needs_setup and not _confirm_repository_setup(retry=launch.profile is not None):
        return 0
    launch.setup_project = needs_setup
    code = start_launch(repo, launch, in_place=True, pairing_command=pairing_command)
    if code and not _stop_event.stop_raised(home):
        click.echo(f"the launch failed with exit code {code}", err=True)
    return code


def _pair_teams(repo: Path, home: Path, channel: str, guardian: str, *, selection: GuardianSelection, profile: str | None, needs_setup: bool) -> int:
    if needs_setup and not _confirm_repository_setup(retry=profile is not None):
        return 0
    had_scaffold = (repo / ".legion").exists()
    lock = _home.guardians_lock(home)
    with ExitStack() as claim:
        try:
            with FileLock(lock):
                _repository.check_guardian_untracked(repo)
                _check_selection(repo, home, guardian, selection, profile)
                existing = _check_pairing_rows(_settings_io.load_or_empty(home), channel, guardian, "teams")
                _teams_pairing.claim_bot_identities(home, channel, claim)
                pid_file = _teams.claim_receiver(home, channel)
                if pid_file is None:
                    raise OverseerError(f"Teams receiver for channel {channel} is still running; stop it first")
                claim.callback(_bridge.release_pid_file, pid_file, os.getpid(), home)
        except _bridge.ClaimError as error:
            raise OverseerError(str(error)) from None

        def current() -> PersonalisationSettings:
            _check_selection(repo, home, guardian, selection, profile)
            settings = _settings_io.load_or_empty(home)
            if _check_pairing_rows(settings, channel, guardian, "teams") != existing:
                raise OverseerError(f"channel {channel} changed during pairing; run legion again")
            try:
                if _bridge.live_pid_file(pid_file, home) == os.getpid():
                    return settings
            except _bridge.ClaimError:
                pass
            raise OverseerError(f"Teams receiver claim for channel {channel} changed; run legion again")

        def verify() -> None:
            with FileLock(lock):
                current()

        def publish(binding: _teams.TeamsBinding) -> None:
            with FileLock(lock), _settings_io.writer(home, require_existing=False):
                settings = current()
                with _claim_repository(repo, home, guardian, selection=selection, profile=profile, had_scaffold=had_scaffold):
                    if needs_setup:
                        _prepare_repository(repo)
                if existing is None:
                    settings.channels.append(Channel(id=channel, kind="teams", guardian=guardian, target=binding.key))
                    _settings_io.save_locked(home, settings)

        _pairing_instructions("teams")
        return _teams_pairing.pair(home, channel, existing, verify, publish)


def _report_launch_result(code: int, home: Path, repo: Path, launch: Launch, connection: str) -> None:
    if _stop_event.stop_raised(home):
        return
    if code:
        click.echo(f"the launch failed with exit code {code}", err=True)
    else:
        click.echo(f"launched {launch.account} ({launch.tool}) in {repo}, {connection}")


def _check_channel_options(pair: str | None, kind: str | None, channels: tuple[str, ...], no_channel: bool) -> None:
    if pair is not None and (channels or no_channel):
        raise OverseerError("--pair cannot be combined with --channel or --no-channel")
    if pair is None and kind is not None:
        raise OverseerError("--kind requires --pair")
    if channels and no_channel:
        raise OverseerError("choose --channel or --no-channel, not both")


def run(
    repo: Path,
    home: Path,
    *,
    account: Optional[str] = None,
    guardian: str | None = None,
    tool: Optional[str] = None,
    channels: tuple[str, ...] = (),
    arguments: tuple[str, ...] = (),
    no_channel: bool = False,
    pick: bool = False,
    pair: str | None = None,
    kind: str | None = None,
) -> int:
    _check_channel_options(pair, kind, channels, no_channel)
    try:
        repo = _repository.code_root(repo)
    except _repository.RepositoryError:
        raise OverseerError("not a git repository; run legion inside one") from None
    pairing_kind = "telegram" if kind is None else kind
    if pair is not None and pairing_kind == "teams":
        settings = _settings_io.load_or_empty(home)
        _pairing_state(settings, pair, "teams", home, guardian)
        if account or tool or arguments:
            raise OverseerError("Teams pairing uses the local console; omit --account, --tool and --argument")
    else:
        if not _home.settings_path(home).is_file():
            raise OverseerError("No accounts yet. Add one: legion account add claude")
        settings = _settings_io.load(home)
        if pair is not None:
            _pairing_state(settings, pair, pairing_kind, home)
            _check_pairing_account(settings, pairing_kind, account, tool)
    had_scaffold = (repo / ".legion").exists()
    project = repo / _repository.PROJECT_FILE
    needs_setup = not project.exists()
    if not needs_setup:
        _validate_project(project)
    guardian, selection, profile = _select_guardian(repo, home, guardian)
    _check_admission(home, guardian, profile)
    pairing_command = "this again"
    if selection == "first" and pair is None and not (pick or channels or no_channel):
        kinds = _pairing_kinds(settings, guardian, account, tool, arguments)
        if kinds:
            pairing = _ask_pairing(settings, home, guardian, kinds)
            no_channel = pairing is None and not any(row.guardian == guardian for row in settings.channels)
            if pairing is not None:
                pairing_kind, pair = pairing
                pairing_command = f"legion --pair {pair} --kind {pairing_kind}"
    if pair is not None:
        _check_pairing_rows(settings, pair, guardian, pairing_kind)
        if pairing_kind == "teams":
            return _pair_teams(repo, home, pair, guardian, selection=selection, profile=profile, needs_setup=needs_setup)
        required = _channel._descriptor(pairing_kind).pairing_tool
        eligible = settings.model_copy(update={"agents": _pairing_agents(settings, required)})
        selected = _select(eligible, account, required, (), None, guardian)
        launch, _, _ = _launch(settings, selected, (), arguments, "", home, repo=repo, guardian=guardian, pairing=(pairing_kind, pair))
        launch.selection, launch.profile = selection, profile
        launch.had_scaffold = had_scaffold
        return _start_pairing(repo, home, launch, needs_setup=needs_setup, pairing_command=pairing_command)
    if needs_setup and not interactive():
        raise OverseerError(SETUP_QUESTION)
    launch, resume = _select_launch(repo, home, settings, guardian, account, tool, channels, arguments, no_channel=no_channel, pick=pick)
    launch.selection, launch.profile = selection, profile
    launch.had_scaffold = had_scaffold
    if needs_setup and not _confirm_repository_setup(retry=profile is not None):
        return 0
    launch.setup_project = needs_setup
    _check_launch_vault(launch, console_fallback=True)
    connection = ", ".join(f"channel {channel}" for channel in launch.channels.values()) or "console only"
    click.echo(f"{'resuming' if resume else 'starting'} overseer: {launch.account}, {connection}")
    code = start_launch(repo, launch, in_place=not account)
    _report_launch_result(code, home, repo, launch, connection)
    return code


def _select_launch(
    repo: Path,
    home: Path,
    settings: PersonalisationSettings,
    guardian: str,
    account: str | None,
    tool: str | None,
    channels: tuple[str, ...],
    arguments: tuple[str, ...],
    *,
    no_channel: bool,
    pick: bool,
) -> tuple[Launch, bool]:
    bare = not (account or tool or channels or arguments)
    known = {agent.id for agent in settings.agents if _leads(settings, agent)}
    last = load_last(repo, home, guardian)
    saved_account = last.account if last is not None and last.account in known else None
    if bare and not pick:
        account = saved_account
    selected = _select(settings, account, tool, channels, saved_account, guardian)
    saved_session = ""
    if bare and last is not None and selected.id == saved_account:
        arguments = tuple(last.arguments)
        saved_session = last.session
    if not no_channel:
        channels = channels or _default_channels(settings, selected, guardian)
        if not channels and (reason := _unsupported_teams(settings, selected, guardian)) is not None:
            click.echo(f"{reason}; starting console only", err=True)
    launch, session, resume = _launch(settings, selected, channels, arguments, saved_session, home, repo=repo, guardian=guardian)
    launch.saved = LastLaunch(
        account=selected.id,
        guardian=guardian,
        launch_id=launch.launch_id,
        arguments=list(arguments),
        session=session,
    )
    return launch, resume


# A regular Windows Terminal tab runs the launch prepared by its parent.
if __name__ == "__main__":
    try:
        prepared = Launch.model_validate_json(base64.urlsafe_b64decode(sys.argv[2]))
        raise SystemExit(start_launch(Path(sys.argv[1]), prepared, in_place=True))
    except (OverseerError, _channel.ChannelError, _launchers.LauncherError, _settings_io.SettingsError, _repository.RepositoryError, OSError, ValueError) as error:
        line = " ".join(str(error).split())
        click.echo(line, err=True)
        raise SystemExit(1) from None
