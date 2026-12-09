# Account choice, saved launches and interactive overseer sessions.
# Hand-built, reason: Legion's launch/resume policy is application behavior; no library supplies it.

import base64
import fnmatch
import os
import re
import shutil
import subprocess
import sys
import threading
import time
import uuid
from collections.abc import Callable, Iterator
from contextlib import ExitStack, contextmanager
from pathlib import Path
from typing import Optional

import click
from filelock import FileLock, Timeout
from pydantic import (
    BaseModel,
    Field,
    PrivateAttr,
    TypeAdapter,
)

from legion.services.channels import (
    _bridge,
    _channel,
    _receivers,
    _teams,
    _teams_pairing,
    _telegram,
)
from legion.services.repository import _lease, _repository
from legion.core import (
    _home,
    _run,
    _settings_io,
    _stop_event,
    _validate,
)
from legion.core._atomic_write import atomic_write_bytes
from legion.core._launch_record import (
    LAUNCH_ID,
    PAIRING,
    launch_path,
    publish_launch,
)
from legion.services.accounts import _launchers
from legion.services.accounts._accounts import get_tool
from legion.services.accounts._launch import run_account
from legion.core._settings_models import (
    Agent,
    Channel,
    ChannelDescriptor,
    ChannelState,
    NAME_PATTERN,
    PersonalisationSettings,
    resolve_worker,
)

WINDOWS = sys.platform == "win32"
SETUP_QUESTION = "This repository is not set up. Set it up (private)? [Y/n]"
PARENT_VARIABLES = ("NO_COLOR", "TERM", "CLAUDECODE", "CLAUDE_CODE_*", "LEGION_ROLE", "LEGION_TASK")
CONVERSATION_ID = re.compile(r"[0-9a-fA-F]{8}(?:-[0-9a-fA-F]{4}){3}-[0-9a-fA-F]{12}")
CHANNEL_CHANGED = "channel settings changed since this launch was prepared; run legion again"


class OverseerError(Exception):
    pass


class LastLaunch(BaseModel):
    account: str
    guardian: str = ""
    launch_id: str = ""
    channels: list[str] = Field(default_factory=list)
    arguments: list[str] = Field(default_factory=list)
    session: str = ""


# The account starts through legion's own account launch, in this terminal or in a new Terminal tab.
class Launch(BaseModel):
    account: str
    home: str
    arguments: list[str]
    guardian: str
    tool: str = ""
    assign: bool = False
    setup_project: bool = False
    profile: str | None = None
    saved: LastLaunch | None = None
    environment: dict[str, str] = Field(default_factory=dict)
    channels: dict[str, str] = Field(default_factory=dict, max_length=1)
    pairing: tuple[str, str] | None = None
    launch_id: str = Field(default_factory=lambda: uuid.uuid4().hex, pattern=r"^[0-9a-f]{32}$")
    _vault_checked: bool = PrivateAttr(default=False)


_HISTORY = TypeAdapter(dict[str, LastLaunch])


def interactive() -> bool:
    return sys.stdin.isatty()


def repo_key(repo: Path) -> str:
    return os.path.normcase(str(_home.resolve_directory(repo)))


def _history_file(home: Path) -> Path:
    return home / ".legion/state/overseer-launches.json"


def _history(home: Path) -> dict[str, LastLaunch]:
    path = _history_file(home)
    return _HISTORY.validate_json(_validate.read_text(path)) if path.exists() else {}


def load_last(repo: Path, home: Path) -> Optional[LastLaunch]:
    return _history(home).get(repo_key(repo))


def save_last(repo: Path, home: Path, last: LastLaunch, *, only_if_current: bool = False) -> None:
    path = _history_file(home)
    path.parent.mkdir(parents=True, exist_ok=True)
    key = repo_key(repo)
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


def _select(settings: PersonalisationSettings, account: Optional[str], tool: Optional[str], channels: tuple[str, ...], last: Optional[str], guardian: str) -> Agent:
    if account:
        selected = _channel.require_agent(settings, account)
        if tool and selected.tool != tool:
            raise OverseerError(f"account '{account}' is a {selected.tool} account, not {tool}")
        return selected
    eligible = [agent for agent in settings.agents if resolve_worker(settings, agent.worker).kind == "local" and (not tool or agent.tool == tool)]
    for channel_id in channels:
        channel = _owned_channel(settings, channel_id, guardian)
        supported = _channel._descriptor(channel.kind).launch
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


def _default_channel(settings: PersonalisationSettings, agent: Agent, guardian: str) -> tuple[str, ...]:
    if agent.provider is not None:
        return ()
    return tuple(channel.id for channel in settings.channels if channel.guardian == guardian and agent.tool in _channel._descriptor(channel.kind).launch)


def _unsupported_teams(settings: PersonalisationSettings, agent: Agent, guardian: str) -> str | None:
    row = next((channel for channel in settings.channels if channel.guardian == guardian and channel.kind == "teams"), None)
    if row is not None and (agent.provider is not None or agent.tool not in _channel._descriptor("teams").launch):
        return f"Teams channel {row.id} needs a local Claude or Codex subscription account"
    return None


def _session(saved_session: str, agent: Agent, home: Path) -> tuple[str, bool]:
    if agent.tool in ("codex", "copilot") and CONVERSATION_ID.fullmatch(saved_session):
        return saved_session, True
    if agent.tool != "claude":
        return "", False
    projects = _home.home_path(agent.config_dir, home) / "projects"
    # Compare names rather than interpolating the session into a wildcard pattern.
    if saved_session and projects.is_dir() and any((folder / f"{saved_session}.jsonl").is_file() for folder in projects.iterdir()):
        return saved_session, True
    return str(uuid.uuid4()), False


def _resume_arguments(tool: str, session: str) -> list[str]:
    if tool == "claude":
        return ["--resume", session]
    if tool == "copilot":
        return [f"--resume={session}"]
    return ["resume", session]


def _launch(
    settings: PersonalisationSettings,
    agent: Agent,
    channels: tuple[str, ...],
    arguments: tuple[str, ...],
    session: str,
    resume: bool,
    home: Path,
    *,
    guardian: str,
    pairing: tuple[str, str] | None = None,
) -> Launch:
    tool = get_tool(agent.tool)
    full_home = str(_home.full_path(home))
    launch = Launch(account=agent.id, tool=agent.tool, home=full_home, arguments=[], guardian=guardian, environment={"LEGION_HOME": full_home}, pairing=pairing)
    if channels and agent.provider is not None:
        raise OverseerError(f"account '{agent.id}' runs through Foundry: channels are not available on third-party providers")
    for channel_id in dict.fromkeys(channels):
        binding = _owned_channel(settings, channel_id, guardian)
        descriptor = _channel._descriptor(binding.kind)
        if agent.tool not in descriptor.launch:
            raise OverseerError(f"channel '{binding.id}' does not support tool '{agent.tool}'")
        launch.channels[binding.kind] = binding.id
    if resume:
        launch.arguments.extend(_resume_arguments(agent.tool, session))
    elif agent.tool == "claude" and session:
        launch.arguments.extend(["--session-id", session])
    launch.arguments.extend([*arguments, *tool.overseer_args, "continue as the overseer"])
    return launch


def _admitted_arguments(launch: Launch, tool: str) -> list[str]:
    kinds = [launch.pairing[0]] if launch.pairing is not None else launch.channels
    channel_args = [argument for kind in kinds for argument in _channel._descriptor(kind).launch[tool]]
    if not channel_args:
        return launch.arguments
    if tool == "claude" and "--channels" in channel_args:
        channel_args.append("--")
    # The prepared overseer prompt is the final word. Insert the managed suffix before it.
    return [*launch.arguments[:-1], *channel_args, *launch.arguments[-1:]]


def _token_path(folder: Path, state: ChannelState, home: Path) -> Path:
    if state.token_file is None:
        raise OverseerError("the channel descriptor requires a token file for this operation")
    token = folder / state.token_file
    if not _home.owner_path_safe(token, home):
        raise OverseerError(_home.link_refusal(token))
    return token


def _require_token(folder: Path, state: ChannelState, home: Path) -> None:
    token = _token_path(folder, state, home)
    if not token.is_file():
        raise OverseerError(f"{token} is missing; {state.setup}")


def _receiver_paths(folder: Path, descriptor: ChannelDescriptor, *, tool: str | None = None) -> list[Path]:
    if descriptor.id == "teams":
        return [folder / _teams.RECEIVER_FILE]
    return [folder / filename for receiver_tool, filename in (descriptor.receiver_pid_files or {}).items() if tool is None or tool == receiver_tool]


def _check_receiver(path: Path, home: Path, kind: str) -> None:
    try:
        if kind == "teams":
            claim = _teams.live_receiver_claim(path, home)
            if claim is None:
                return
            if claim.state == "maintenance":
                raise OverseerError("Pairing or removal of this Teams channel is in progress. Try again when it finishes.")
            pid = claim.pid
        else:
            pid = _bridge.live_pid_file(path, home)
    except (_bridge.ClaimError, _teams.TeamsError) as error:
        raise OverseerError(str(error)) from None
    if pid is not None:
        raise OverseerError(f"{path} names live process {pid}. Close that receiver, or delete the file if none runs.")


def _admit_channels(settings: PersonalisationSettings, agent: Agent, launch: Launch, home: Path) -> dict[str, Path]:
    if launch.channels and (agent.tool != launch.tool or agent.provider is not None):
        raise OverseerError(CHANNEL_CHANGED)
    folders: dict[str, Path] = {}
    for kind, channel_id in launch.channels.items():
        row = next((row for row in settings.channels if row.id == channel_id and row.kind == kind and row.guardian == launch.guardian), None)
        if row is None:
            raise OverseerError(CHANNEL_CHANGED)
        descriptor = _channel._descriptor(kind)
        if agent.tool not in descriptor.launch:
            raise OverseerError(CHANNEL_CHANGED)
        state = (descriptor.state or {}).get(agent.tool)
        if state is not None:
            folder = _home.channel_folder(state.folder, channel_id, home)
            _require_credentials_structure(home, row, state)
            for path in _receiver_paths(folder, descriptor):
                _check_receiver(path, home, kind)
            folders[kind] = folder
    return folders


def _require_credentials_structure(home: Path, row: Channel, state: ChannelState) -> None:
    if state.credential == "os-vault":
        _teams.read_binding(home, row)
    else:
        _require_token(_home.channel_folder(state.folder, row.id, home), state, home)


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
        click.echo(f"{error}; starting console only", err=True)
        launch.channels.clear()
    else:
        launch._vault_checked = True


def _environment(launch: Launch) -> dict[str, str]:
    environment = {name: value for name, value in _run.launch_environment().items() if not any(fnmatch.fnmatchcase(name.upper(), pattern) for pattern in PARENT_VARIABLES)}
    return environment | launch.environment


def start_bridge(launch: Launch, repo: Path, home: Path, folders: dict[str, Path], environment: dict[str, str]) -> Optional[subprocess.Popen[bytes]]:
    if launch.tool != "codex" or not launch.channels:
        return None
    kind, channel = next(iter(launch.channels.items()))
    folder = folders.get(kind)
    if kind not in ("telegram", "teams") or folder is None:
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


def stop_bridge(process: subprocess.Popen[bytes], folder: Path, home: Path, *, kind: str, launch_id: str) -> None:
    # The direct interpreter owns the PID claim. Kill only the process this launch started.
    try:
        process.kill()
        process.wait(timeout=5)
    except (OSError, subprocess.TimeoutExpired):
        if kind == "teams" and process.poll() is None:
            return
    for path in _receiver_paths(folder, _channel._descriptor(kind), tool="codex"):
        if kind == "teams":
            _teams.release_receiver(path, process.pid, home, launch_id)
        else:
            _bridge.release_pid_file(path, process.pid, home)


def _wait_for_bridge(process: subprocess.Popen[bytes], launch: Launch, home: Path, stopping: Callable[[], bool], wait: Callable[[float], bool]) -> int:
    channel = launch.channels.get("teams")
    socket: _teams.HealthState | None = None
    claim_seen = False
    while not stopping():
        if (code := process.poll()) is not None:
            if channel is not None:
                reason = "stopped after refusing this launch" if code == _bridge.REFUSED else "stopped"
                details = "See bridge.err in the channel folder."
                if code == _bridge.REFUSED:
                    details += f" If Teams rejected the bot credentials, close the Guardian session and repair the channel with legion --pair {channel} --kind teams"
                click.echo(f"Teams receiver for channel {channel}: process {reason}. {details}", err=True)
            return code
        if channel is not None:
            claimed, state = _teams.receiver_status(home, channel, launch.launch_id, pid=process.pid)
            claim_seen = claim_seen or claimed
            if state == "stopped" and not claim_seen:
                state = "starting"
            if state != socket:
                _receivers.report_teams_socket(channel, state)
                socket = state
        wait(_receivers.POLL_INTERVAL)
    return _bridge.STOPPED


def _bridge_worker(launch: Launch, repo: Path, home: Path, folders: dict[str, Path], environment: dict[str, str], stop: threading.Event, cleanup: ExitStack) -> Callable[[], None] | None:
    registration = _stop_event.guardian_registration(home, launch.launch_id)
    if registration is None:
        return None
    # Start the first bridge in the launch thread so startup errors reach the existing launcher error path.
    pending = start_bridge(launch, repo, home, folders, environment)
    if pending is None:
        return None
    kind = next(iter(launch.channels))
    folder = folders[kind]

    def clean_pending() -> None:
        if pending is not None:
            stop_bridge(pending, folder, home, kind=kind, launch_id=launch.launch_id)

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
            return _wait_for_bridge(process, launch, home, stopping, stop.wait)
        finally:
            stop_bridge(process, folder, home, kind=kind, launch_id=launch.launch_id)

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
    if launch.tool == "codex":
        worker = _bridge_worker(launch, repo, home, folders, environment, stop, cleanup)
        if worker is None:
            return
        thread = threading.Thread(target=worker)
    elif launch.tool == "claude":
        kind, channel = next(iter(launch.channels.items()))
        folder = folders.get(kind)
        if folder is None:
            return
        paths = _receiver_paths(folder, _channel._descriptor(kind), tool="claude")
        if not paths:
            return
        [pid_file] = paths
        telegram_target = _owned_channel(settings, channel, launch.guardian).target if kind == "telegram" else None
        if kind == "teams":
            click.echo("Teams on Claude: look for 'Channel notifications registered' in Claude's MCP log for the Legion Teams server before sending a DM", err=True)

        def stopping() -> bool:
            return stop.is_set() or _stop_event.stop_raised(home, pid=os.getpid())

        def watch() -> None:
            if kind == "teams":
                _receivers.watch_teams_receiver(channel, launch.launch_id, launch.account, stopping, wait=stop.wait, clock=time.monotonic, home=home)
                return
            failed = _receivers.watch_receiver(pid_file, stopping, wait=stop.wait, clock=time.monotonic, home=home)
            if failed and not stopping():
                click.echo(f"{kind} receiver for channel {channel} stopped; close and reopen this session", err=True)
                if telegram_target is not None:
                    _telegram.send(
                        channel,
                        telegram_target,
                        "Telegram stopped listening for this session; close and reopen it to hear you again.",
                        "plain",
                        None,
                        [],
                        home=home,
                        quiet=True,
                    )

        thread = threading.Thread(target=watch)
    else:
        return
    thread.start()
    cleanup.callback(thread.join)
    cleanup.callback(stop.set)


def _missing_guardian(repo: Path) -> OverseerError:
    return OverseerError(f"no Guardian is assigned to {repo}; run legion in a terminal or pass --guardian <id>")


def _ask_guardian(home: Path) -> tuple[str, str | None]:
    guardians, _ = _home.scan_guardians(home)
    if guardians:
        for number, guardian in enumerate(guardians, 1):
            click.echo(f"{number}) {guardian}")
        create = len(guardians) + 1
        click.echo(f"{create}) Create a new Guardian")
        while True:
            answer = click.prompt(f"Type the number of a Guardian to assign, or {create} to create a new one", default="", show_default=False).strip()
            choice = int(answer) if answer.isdecimal() else 0
            if choice == create:
                break
            if 1 <= choice < create:
                return guardians[choice - 1], None
            click.echo(f"Type a number from 1 to {create}.")
    guardian = click.prompt("Guardian id").strip()
    _home.check_guardian_id(guardian)
    name = click.prompt("Display name", default="", show_default=False).strip()
    if not name:
        raise OverseerError("Display name cannot be blank")
    tone = click.prompt("Persona and tone (one line)", default="", show_default=False).strip()
    if not tone:
        raise OverseerError("Persona and tone cannot be blank")
    return guardian, f"# {name}\n\n## Persona and tone\n{tone}\n"


def _check_admission(repo: Path, home: Path, guardian: str | None, assigned: str | None, *, assign: bool = False, profile: str | None = None) -> str:
    if guardian is None:
        if assigned is None:
            raise _missing_guardian(repo)
        guardian = assigned
    path = _home.guardian_profile(home, guardian)
    key = repo_key(repo)
    awake = dict(_stop_event.awake_guardians(home))
    if guardian in awake:
        raise OverseerError(f"{guardian} is awake in {awake[guardian]}; close that session first")
    for other, repository in awake.items():
        if repository == key:
            raise OverseerError(f"{other} is awake in this repository; close that session first")
    if assigned is not None and assigned != guardian:
        raise OverseerError(f"this repository belongs to {assigned}; delete .legion/guardian to choose again")
    if assigned is None and not assign:
        raise _missing_guardian(repo)
    if profile is not None and path.parent.exists():
        raise OverseerError(f"{guardian} already exists; run legion again")
    if profile is None and not path.is_file():
        raise OverseerError(f"Guardian {guardian} does not exist")
    return guardian


def _choose_guardian(repo: Path, home: Path, guardian: str | None) -> tuple[str, bool, str | None, bool]:
    assigned = _repository.read_guardian(repo, home)
    assign = guardian is not None
    profile = None
    fast_start = guardian is None and assigned is None and interactive()
    if fast_start:
        guardian, profile = _ask_guardian(home)
        assign = True
    guardian = _check_admission(repo, home, guardian, assigned, assign=assign, profile=profile)
    return guardian, assign, profile, fast_start


@contextmanager
def _claim_repository(repo: Path, home: Path, guardian: str, *, assign: bool, profile: str | None) -> Iterator[str]:
    _repository.check_guardian_untracked(repo)
    assigned = _repository.read_guardian(repo, home)
    guardian = _check_admission(repo, home, guardian, assigned, assign=assign, profile=profile)
    # The caller checks the channel and prepares the project when needed before committing the claim.
    yield guardian
    if assigned is None:
        for line in _repository.write_guardian(repo, guardian):
            click.echo(line)
    if profile is not None:
        _home.create_guardian(home, guardian, profile)


def _file_pairing_descriptor(kind: str) -> tuple[ChannelDescriptor, ChannelState]:
    descriptor = _channel._descriptor(kind)
    state = (descriptor.state or {}).get("claude")
    if state is None:
        raise OverseerError(f"{kind} does not support pairing")
    return descriptor, state


def _check_pairing_rows(settings: PersonalisationSettings, channel: str, guardian: str | None, kind: str = "telegram") -> Channel | None:
    existing = next((row for row in settings.channels if row.id == channel), None)
    if existing is not None:
        if kind == existing.kind == "teams" and guardian in (None, existing.guardian):
            return existing
        raise OverseerError(f"channel {channel} already exists")
    for row in settings.channels:
        if row.guardian == guardian:
            raise OverseerError(f"{guardian} already owns {row.kind} channel {row.id}; remove it first")
    return None


def _check_pairing_agent(agent: Agent) -> None:
    if agent.tool != "claude":
        raise OverseerError("pairing requires a Claude account")
    if agent.provider is not None:
        raise OverseerError("pairing requires a Claude subscription account")


def _pairing_paths(home: Path, state: ChannelState, channel: str) -> tuple[Path | None, Path]:
    folder = _home.channel_folder(state.folder, channel, home)
    token = _token_path(folder, state, home) if state.token_file is not None else None
    lock = folder / "pairing.lock"
    if not _home.owner_path_safe(lock, home):
        raise OverseerError(_home.link_refusal(lock))
    for parent in (folder.parent, folder):
        if parent.exists() and not parent.is_dir():
            raise OverseerError(f"{parent} must be a directory")
    if token is not None and token.exists() and not token.is_file():
        raise OverseerError(f"{token} must be a file")
    return token, lock


def _hold_pairing(home: Path, channel: str, descriptor: ChannelDescriptor, lock: Path, claim: ExitStack) -> None:
    for path in _receiver_paths(lock.parent, descriptor):
        _check_receiver(path, home, descriptor.id)
    try:
        claim.enter_context(FileLock(lock, timeout=0))
    except Timeout:
        raise OverseerError(f"channel {channel} is being paired in another session") from None


def _admit_pairing(settings: PersonalisationSettings, agent: Agent, home: Path, guardian: str, kind: str, channel: str, registration: ExitStack) -> tuple[Path, bool]:
    _check_pairing_agent(agent)
    _check_pairing_rows(settings, channel, guardian)
    descriptor, state = _file_pairing_descriptor(kind)
    token, lock = _pairing_paths(home, state, channel)
    if token is None:
        raise OverseerError(f"{kind} does not support Claude pairing")
    if not token.is_file():
        return token, False
    _hold_pairing(home, channel, descriptor, lock, registration)
    return token, True


def _create_pairing_folder(token: Path, pairing_command: str) -> None:
    folder = token.parent
    folder.parent.mkdir(parents=True, exist_ok=True)
    try:
        folder.mkdir()
    except FileExistsError:
        if not folder.is_dir():
            raise
    click.echo(f"Put the bot token in {token}, then run {pairing_command}")


def _save_codex_thread(repo: Path, home: Path, launch: Launch) -> None:
    saved = load_last(repo, home)
    if saved is None or saved.launch_id != launch.launch_id:
        return
    lease = _lease.state(repo).lease
    thread = ""
    if lease is not None and lease.launch_id == launch.launch_id:
        thread = lease.session or ""
    if not CONVERSATION_ID.fullmatch(thread):
        thread = ""
    if saved.session != thread:
        save_last(repo, home, saved.model_copy(update={"session": thread}), only_if_current=True)


def _launch_command(repo: Path, serialized: str) -> list[str]:
    payload = base64.urlsafe_b64encode(serialized.encode("utf-8")).decode("ascii")
    return [sys.executable, "-m", "legion.services.channels._overseer", str(repo), payload]


def start_launch(repo: Path, launch: Launch, *, in_place: bool = False, pairing_command: str = "this again") -> int:
    _check_launch_vault(launch)
    if WINDOWS and not in_place:
        # Terminal rejoins arguments without escaping embedded quotes. Carry the JSON as one word.
        serialized = launch.model_dump_json()
        if _run.terminal_accepts([str(repo), sys.executable, serialized]) and (terminal := shutil.which("wt")):
            return subprocess.run([terminal, "new-tab", "-d", str(repo), *_launch_command(repo, serialized)], env=_teams.command_environment(), check=False).returncode
    home = Path(launch.home)
    lock = _home.guardians_lock(home)
    with ExitStack() as registration:
        with FileLock(lock):
            needs_token = None
            with _claim_repository(repo, home, launch.guardian, assign=launch.assign, profile=launch.profile) as guardian:
                settings = _settings_io.load(home)
                try:
                    agent = _channel.require_agent(settings, launch.account)
                except _channel.ChannelError:
                    if launch.channels:
                        raise OverseerError(CHANNEL_CHANGED) from None
                    raise
                folders = _admit_channels(settings, agent, launch, home)
                if launch.pairing is not None:
                    kind, channel = launch.pairing
                    token, ready = _admit_pairing(settings, agent, home, guardian, kind, channel, registration)
                    if ready:
                        folders[kind] = token.parent
                    else:
                        needs_token = token
                arguments = _admitted_arguments(launch, agent.tool)
                if launch.setup_project:
                    _prepare_repository(repo)
            if needs_token is not None:
                _create_pairing_folder(needs_token, pairing_command)
                return 0
            registration.enter_context(_stop_event.registered(home, account=(agent.tool, agent.id), launch_id=launch.launch_id, guardian=guardian, repo=repo_key(repo)))
            receipt = launch_path(home, launch.launch_id)
            publish_launch(receipt, agent.tool, agent.id, guardian=guardian, repo=repo, channel=next(iter(launch.channels.values()), ""))
            registration.callback(receipt.unlink, missing_ok=True)
        if launch.saved is not None:
            save_last(repo, home, launch.saved)
        with ExitStack() as receivers:

            def start_receiver(environment: dict[str, str]) -> None:
                if launch.pairing is not None:
                    environment[PAIRING] = launch.pairing[1]
                    click.echo(f"starting pairing for channel {launch.pairing[1]} on {launch.account}")
                _start_receivers(launch, repo, home, settings, folders, environment, receivers)

            code = run_account(
                launch.account,
                arguments,
                home,
                cwd=repo,
                environment=_environment(launch),
                guardian=guardian,
                launch_id=launch.launch_id,
                channels=folders,
                before_start=start_receiver,
            )
        if agent.tool == "codex":
            _save_codex_thread(repo, home, launch)
        elif code and launch.saved is not None and not _stop_event.stop_raised(home):
            save_last(repo, home, launch.saved.model_copy(update={"session": ""}), only_if_current=True)
        return code


def _validate_project(project: Path) -> None:
    issues = _validate.validate("project", project)
    if issues:
        raise OverseerError("; ".join(issues))


def _confirm_repository_setup() -> bool:
    answer = click.prompt(SETUP_QUESTION, default="", show_default=False).strip().lower()
    if answer not in ("", "y", "yes"):
        click.echo("Nothing changed.")
        return False
    return True


def _prepare_repository(repo: Path) -> None:
    project = repo / _repository.PROJECT_FILE
    if not project.exists():
        for line in _repository.setup(repo, "private", None, None):
            click.echo(line)
    _validate_project(project)


def _project_needs_setup(repo: Path) -> bool:
    project = repo / _repository.PROJECT_FILE
    if not project.exists():
        return True
    _validate_project(project)
    return False


def _pairing_state(settings: PersonalisationSettings, pair: str, kind: str, home: Path) -> None:
    if not re.fullmatch(NAME_PATTERN, pair):
        raise OverseerError(f"id '{pair}' must match ^{NAME_PATTERN}$")
    state = _file_pairing_descriptor(kind)[1] if kind != "teams" else None
    if not interactive():
        raise OverseerError("pairing requires an interactive terminal")
    _check_pairing_rows(settings, pair, None, kind)
    if state is not None:
        _pairing_paths(home, state, pair)


def _check_pairing_account(settings: PersonalisationSettings, account: str | None, tool: str | None, pairing_agents: list[Agent]) -> None:
    if tool is not None and tool != "claude":
        raise OverseerError("pairing requires a Claude account")
    if account is not None:
        _check_pairing_agent(_channel.require_agent(settings, account))
    elif not pairing_agents:
        raise OverseerError("pairing requires a Claude subscription account")


def _ask_pairing(settings: PersonalisationSettings, home: Path) -> str | None:
    click.echo("1) Console only\n2) Pair a Telegram channel")
    if click.prompt("How do you want to connect?", type=click.Choice(["1", "2"])) == "1":
        return None
    pair = click.prompt("Channel id").strip()
    _pairing_state(settings, pair, "telegram", home)
    return pair


def _start_pairing(repo: Path, home: Path, launch: Launch, *, needs_setup: bool, pairing_command: str) -> int:
    if needs_setup and not _confirm_repository_setup():
        return 0
    launch.setup_project = needs_setup
    code = start_launch(repo, launch, in_place=True, pairing_command=pairing_command)
    if code and not _stop_event.stop_raised(home):
        click.echo(f"the launch failed with exit code {code}", err=True)
    return code


def _pair_teams(repo: Path, home: Path, channel: str, guardian: str | None, *, launch_options: bool) -> int:
    _pairing_state(_settings_io.load_or_empty(home), channel, "teams", home)
    if launch_options:
        raise OverseerError("Teams pairing uses the local console; omit --account, --tool and --argument")
    needs_setup = _project_needs_setup(repo)
    guardian, assign, profile, _ = _choose_guardian(repo, home, guardian)
    if needs_setup and not _confirm_repository_setup():
        return 0
    lock = _home.guardians_lock(home)
    with ExitStack() as claim:
        try:
            with FileLock(lock):
                _repository.check_guardian_untracked(repo)
                _check_admission(repo, home, guardian, _repository.read_guardian(repo, home), assign=assign, profile=profile)
                existing = _check_pairing_rows(_settings_io.load_or_empty(home), channel, guardian, "teams")
                _teams_pairing.claim_bot_identities(home, channel, claim)
                require_claim = claim.enter_context(_teams.reserve_receiver(home, channel))
        except _teams.TeamsError as error:
            raise OverseerError(str(error)) from None

        def current() -> PersonalisationSettings:
            _check_admission(repo, home, guardian, _repository.read_guardian(repo, home), assign=assign, profile=profile)
            settings = _settings_io.load_or_empty(home)
            if _check_pairing_rows(settings, channel, guardian, "teams") != existing:
                raise OverseerError(f"channel {channel} changed during pairing; run legion again")
            require_claim()
            return settings

        def verify() -> None:
            with FileLock(lock):
                current()

        def publish(binding: _teams.TeamsBinding) -> None:
            with FileLock(lock), _settings_io.writer(home, require_existing=False):
                settings = current()
                with _claim_repository(repo, home, guardian, assign=assign, profile=profile):
                    if needs_setup:
                        _prepare_repository(repo)
                if existing is None:
                    settings.channels.append(Channel(id=channel, kind="teams", guardian=guardian, target=binding.key))
                    _settings_io.save_locked(home, settings)

        return _teams_pairing.pair(home, channel, existing, verify, publish)


def _report_launch_result(code: int, home: Path, repo: Path, launch: Launch, connection: str) -> None:
    if _stop_event.stop_raised(home):
        return
    if code:
        click.echo(f"the launch failed with exit code {code}", err=True)
    else:
        click.echo(f"launched {launch.account} ({launch.tool}) in {repo}, {connection}")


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
    if pair is not None and (channels or no_channel):
        raise OverseerError("--pair cannot be combined with --channel or --no-channel")
    if pair is None and kind is not None:
        raise OverseerError("--kind requires --pair")
    if channels and no_channel:
        raise OverseerError("choose --channel or --no-channel, not both")
    if len(set(channels)) > 1:
        raise OverseerError("choose one --channel")
    try:
        repo = _repository.code_root(repo)
    except _repository.RepositoryError:
        raise OverseerError("not a git repository; run legion inside one") from None
    pairing_kind = "telegram" if kind is None else kind
    if pair is not None and pairing_kind == "teams":
        return _pair_teams(repo, home, pair, guardian, launch_options=any((account, tool, arguments)))
    if not _home.settings_path(home).is_file():
        raise OverseerError("No accounts yet. Add one: legion account add claude")
    settings = _settings_io.load(home)
    pairing_agents = [agent for agent in settings.agents if agent.tool == "claude" and agent.provider is None and resolve_worker(settings, agent.worker).kind == "local"]
    if pair is not None:
        _pairing_state(settings, pair, pairing_kind, home)
        _check_pairing_account(settings, account, tool, pairing_agents)
    needs_setup = _project_needs_setup(repo)
    guardian, assign, profile, fast_start = _choose_guardian(repo, home, guardian)
    pairing_command = "this again"
    if (
        fast_start
        and pair is None
        and not (pick or channels or no_channel)
        and tool in (None, "claude")
        and any(account is None or agent.id == account for agent in pairing_agents)
        and not any(row.guardian == guardian for row in settings.channels)
    ):
        pair = _ask_pairing(settings, home)
        no_channel = pair is None
        if pair is not None:
            pairing_command = f"legion --pair {pair}"
    if pair is not None:
        _check_pairing_rows(settings, pair, guardian)
        eligible = settings.model_copy(update={"agents": pairing_agents})
        selected = _select(eligible, account, "claude", (), None, guardian)
        session, _ = _session("", selected, home)
        launch = _launch(settings, selected, (), arguments, session, False, home, guardian=guardian, pairing=(pairing_kind, pair))
        launch.assign, launch.profile = assign, profile
        return _start_pairing(repo, home, launch, needs_setup=needs_setup, pairing_command=pairing_command)
    if needs_setup and not interactive():
        raise OverseerError(SETUP_QUESTION)
    launch, resume = _select_launch(repo, home, settings, guardian, account, tool, channels, arguments, no_channel=no_channel, pick=pick)
    launch.assign, launch.profile = assign, profile
    if needs_setup and not _confirm_repository_setup():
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
    known = {agent.id for agent in settings.agents}
    last = load_last(repo, home)
    saved_account = last.account if last is not None and last.guardian == guardian and last.account in known else None
    if bare and not pick:
        account = saved_account
        if account is None:
            lease = _lease.state(repo).lease
            if lease is not None and lease.account in known:
                account = lease.account
    selected = _select(settings, account, tool, channels, saved_account, guardian)
    saved_session = ""
    if bare and last is not None and selected.id == saved_account:
        arguments = tuple(last.arguments)
        saved_session = last.session
    if not no_channel:
        channels = channels or _default_channel(settings, selected, guardian)
        if not channels and (reason := _unsupported_teams(settings, selected, guardian)) is not None:
            click.echo(f"{reason}; starting console only", err=True)
        elif not channels and bare and last is not None and selected.id == saved_account and last.channels:
            click.echo(f"channel {last.channels[0]} is no longer available to {guardian}; starting console only", err=True)
        channels = tuple(dict.fromkeys(channels))
    session, resume = _session(saved_session, selected, home)
    launch = _launch(settings, selected, channels, arguments, session, resume, home, guardian=guardian)
    launch.saved = LastLaunch(
        account=selected.id,
        guardian=guardian,
        launch_id=launch.launch_id,
        channels=list(channels),
        arguments=list(arguments),
        session="" if selected.tool == "codex" else session,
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
