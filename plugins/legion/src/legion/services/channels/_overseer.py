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
from pydantic import BaseModel, Field, TypeAdapter

from legion.services.channels import (
    _bridge,
    _channel,
    _receivers,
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
from legion.core._context import clean_context_folders, overseer_pack
from legion.core._launch_record import (
    LAUNCH_ID,
    PAIRING,
    PAIRING_KIND,
    GuardianLaunch,
    launch_path,
    publish_launch,
)
from legion.core._lease_record import Lease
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
    worker_only_tools,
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
    channels: dict[str, str] = Field(default_factory=dict)
    pairing: tuple[str, str] | None = None
    launch_id: str = Field(default_factory=lambda: uuid.uuid4().hex, pattern=r"^[0-9a-f]{32}$")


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
    eligible = [agent for agent in settings.agents if agent.tool not in worker_only_tools() and resolve_worker(settings, agent.worker).kind == "local" and (not tool or agent.tool == tool)]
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
        click.echo(f"Type a number from 1 to {len(eligible)}.")


def _default_channel(settings: PersonalisationSettings, agent: Agent, guardian: str) -> tuple[str, ...]:
    if agent.provider is not None:
        return ()
    return tuple(channel.id for channel in settings.channels if channel.guardian == guardian and agent.tool in _channel._descriptor(channel.kind).launch)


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
    repo: Path,
    guardian: str,
    pairing: tuple[str, str] | None = None,
) -> Launch:
    tool = get_tool(agent.tool)
    if tool.overseer_args is None:
        raise OverseerError(f"tool '{agent.tool}' cannot lead a session")
    full_home = str(_home.full_path(home))
    launch = Launch(account=agent.id, tool=agent.tool, home=full_home, arguments=[], guardian=guardian, environment={"LEGION_HOME": full_home}, pairing=pairing)
    channel_args: list[str] = []
    if channels and agent.provider is not None:
        raise OverseerError(f"account '{agent.id}' runs through Foundry: channels are not available on third-party providers")
    for channel_id in dict.fromkeys(channels):
        binding = _owned_channel(settings, channel_id, guardian)
        descriptor = _channel._descriptor(binding.kind)
        if agent.tool not in descriptor.launch:
            raise OverseerError(f"channel '{binding.id}' does not support tool '{agent.tool}'")
        launch.channels[binding.kind] = binding.id
        channel_args.extend(descriptor.launch[agent.tool])
    if pairing is not None:
        channel_args.extend(_channel._descriptor(pairing[0]).launch["claude"])
    if resume:
        launch.arguments.extend(_resume_arguments(agent.tool, session))
    elif agent.tool == "claude" and session:
        launch.arguments.extend(["--session-id", session])
    name_args = tool.overseer_name_args
    if name_args is not None and (not resume or name_args.on_resume):
        name = f"{guardian} · {repo.name}" if guardian else repo.name
        launch.arguments.extend(argument.replace("{name}", name) for argument in name_args.arguments)
    launch.arguments.extend([*arguments, *channel_args, *tool.overseer_args])
    if agent.tool == "claude" and "--channels" in launch.arguments:
        launch.arguments.append("--")
    launch.arguments.append("continue as the overseer")
    return launch


def _token_path(folder: Path, state: ChannelState, home: Path) -> Path:
    token = folder / state.token_file
    if not _home.owner_path_safe(token, home):
        raise OverseerError(_home.link_refusal(token))
    return token


def _require_token(folder: Path, state: ChannelState, home: Path) -> None:
    token = _token_path(folder, state, home)
    if not token.is_file():
        raise OverseerError(f"{token} is missing; {state.setup}")


def _check_receiver(path: Path, home: Path) -> None:
    if not _home.owner_path_safe(path, home):
        raise OverseerError(_home.link_refusal(path))
    try:
        pid = int(path.read_text(encoding="utf-8"))
    except (FileNotFoundError, ValueError):
        return
    except OSError:
        raise OverseerError(f"cannot read {path}") from None
    if _bridge.process_alive(pid):
        raise OverseerError(f"{path} names live process {pid}. Close that receiver, or delete the file if none runs.")


def _admit_channels(settings: PersonalisationSettings, agent: Agent, launch: Launch, home: Path) -> dict[str, Path]:
    if launch.channels and (agent.tool != launch.tool or agent.provider is not None):
        raise OverseerError(CHANNEL_CHANGED)
    folders: dict[str, Path] = {}
    for kind, channel_id in launch.channels.items():
        if not any(row.id == channel_id and row.kind == kind and row.guardian == launch.guardian for row in settings.channels):
            raise OverseerError(CHANNEL_CHANGED)
        descriptor = _channel._descriptor(kind)
        if agent.tool not in descriptor.launch:
            raise OverseerError(CHANNEL_CHANGED)
        state = (descriptor.state or {}).get(agent.tool)
        if state is not None:
            folder = _home.channel_folder(state.folder, channel_id, home)
            _require_token(folder, state, home)
            for filename in (descriptor.receiver_pid_files or {}).values():
                _check_receiver(folder / filename, home)
            folders[kind] = folder
    return folders


def _environment(launch: Launch) -> dict[str, str]:
    environment = {name: value for name, value in _run.launch_environment().items() if not any(fnmatch.fnmatchcase(name.upper(), pattern) for pattern in PARENT_VARIABLES)}
    return environment | launch.environment


def start_bridge(launch: Launch, repo: Path, home: Path, folders: dict[str, Path], environment: dict[str, str]) -> Optional[subprocess.Popen[bytes]]:
    folder = folders.get("telegram")
    if launch.tool != "codex" or folder is None:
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


def stop_bridge(process: subprocess.Popen[bytes], folder: Path, home: Path) -> None:
    # The direct interpreter owns the PID claim. Kill only the process this launch started.
    try:
        process.kill()
        process.wait(timeout=5)
    except (OSError, subprocess.TimeoutExpired):
        pass
    filenames = _channel._descriptor("telegram").receiver_pid_files or {}
    if filename := filenames.get("codex"):
        _bridge.release_pid_file(folder / filename, process.pid, home)


def _bridge_worker(launch: Launch, repo: Path, home: Path, folders: dict[str, Path], environment: dict[str, str], stop: threading.Event, cleanup: ExitStack) -> Callable[[], None] | None:
    registration = _stop_event.guardian_registration(home, launch.launch_id)
    if registration is None:
        return None
    # Start the first bridge in the launch thread so startup errors reach the existing launcher error path.
    pending = start_bridge(launch, repo, home, folders, environment)
    if pending is None:
        return None
    folder = folders["telegram"]

    def clean_pending() -> None:
        if pending is not None:
            stop_bridge(pending, folder, home)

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
            stop_bridge(process, folder, home)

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
    if launch.tool == "codex":
        worker = _bridge_worker(launch, repo, home, folders, environment, stop, cleanup)
        if worker is None:
            return
        thread = threading.Thread(target=worker)
    elif launch.tool == "claude":
        kind, channel = next(iter(launch.channels.items()))
        folder = folders.get(kind)
        filename = (_channel._descriptor(kind).receiver_pid_files or {}).get("claude")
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
                    _telegram.send(
                        channel,
                        binding.target,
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


def _pairing_descriptor(kind: str) -> tuple[ChannelDescriptor, ChannelState]:
    descriptor = _channel._descriptor(kind)
    state = (descriptor.state or {}).get("claude")
    if state is None or "claude" not in descriptor.launch:
        raise OverseerError(f"{kind} does not support pairing")
    return descriptor, state


def _check_pairing_rows(settings: PersonalisationSettings, kind: str, channel: str, guardian: str | None) -> None:
    if any(row.id == channel for row in settings.channels):
        raise OverseerError(f"channel {channel} already exists")
    for row in settings.channels:
        if guardian is not None and row.kind == kind and row.guardian == guardian:
            raise OverseerError(f"{guardian} already owns {kind} channel {row.id}")


def _check_pairing_agent(agent: Agent) -> None:
    if agent.tool != "claude":
        raise OverseerError("pairing requires a Claude account")
    if agent.provider is not None:
        raise OverseerError("pairing requires a Claude subscription account")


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
    _check_pairing_agent(agent)
    _check_pairing_rows(settings, kind, channel, guardian)
    descriptor, state = _pairing_descriptor(kind)
    token, lock = _pairing_paths(home, state, channel)
    if not token.is_file():
        return token, False
    for filename in (descriptor.receiver_pid_files or {}).values():
        _check_receiver(token.parent / filename, home)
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
    pairing = _channel._descriptor(kind).pairing
    if pairing is None:
        click.echo(f"Save the credential privately in {token}, then run {pairing_command}.")
        return
    for step in pairing.steps:
        click.echo(step.format(token_path=token, command=pairing_command))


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


def _refresh_telegram_menu(channel: str | None, home: Path) -> None:
    if channel is None:
        return
    try:
        click.echo(_telegram.menu(channel, home))
    except (_telegram.TelegramError, _channel.ChannelError, OSError, RuntimeError) as error:
        reason = " ".join(str(error).split())
        click.echo(f"warning: Telegram menu for channel {channel}: {reason}", err=True)


def _announce_context_size(home: Path, context: GuardianLaunch, pairing: tuple[str, str] | None) -> None:
    kind, channel = pairing or ("", "")
    try:
        warning = overseer_pack(home, context, channel, kind).size_warning
    except Exception:
        return  # The size preview must not prevent a session from starting.
    if warning:
        click.echo(warning)


def start_launch(repo: Path, launch: Launch, *, in_place: bool = False, pairing_command: str = "this again") -> int:
    if WINDOWS and not in_place:
        # Terminal rejoins arguments without escaping embedded quotes. Carry the JSON as one word.
        serialized = launch.model_dump_json()
        if _run.terminal_accepts([str(repo), sys.executable, serialized]) and (terminal := shutil.which("wt")):
            return subprocess.run([terminal, "new-tab", "-d", str(repo), *_launch_command(repo, serialized)], check=False).returncode
    home = Path(launch.home)
    lock = _home.guardians_lock(home)
    with ExitStack() as registration:
        with FileLock(lock):
            clean_context_folders(home)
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
                        needs_token = kind, token
                if launch.setup_project:
                    _prepare_repository(repo)
            if needs_token is not None:
                kind, token = needs_token
                _create_pairing_folder(kind, token, pairing_command)
                return 0
            registration.enter_context(_stop_event.registered(home, account=(agent.tool, agent.id), launch_id=launch.launch_id, guardian=guardian, repo=repo_key(repo)))
            receipt = launch_path(home, launch.launch_id)
            channel_kind, channel = next(iter(launch.channels.items()), ("", ""))
            publish_launch(receipt, agent.tool, agent.id, guardian=guardian, repo=repo, channel=channel, channel_kind=channel_kind)
            registration.callback(receipt.unlink, missing_ok=True)
        context = GuardianLaunch(Lease(agent.tool, agent.id, launch.launch_id), guardian, _home.resolve_directory(repo), channel, channel_kind)
        _announce_context_size(home, context, launch.pairing)
        if launch.saved is not None:
            save_last(repo, home, launch.saved)
        with ExitStack() as receivers:

            def prepare_session(environment: dict[str, str]) -> None:
                if launch.pairing is not None:
                    kind, channel = launch.pairing
                    environment[PAIRING_KIND] = kind
                    environment[PAIRING] = channel
                    click.echo(f"starting pairing for channel {channel} on {launch.account}")
                else:
                    _refresh_telegram_menu(launch.channels.get("telegram"), home)
                _start_receivers(launch, repo, home, settings, folders, environment, receivers)

            code = run_account(
                launch.account,
                launch.arguments,
                home,
                cwd=repo,
                environment=_environment(launch),
                guardian=guardian,
                launch_id=launch.launch_id,
                channels=folders,
                before_start=prepare_session,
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
    _, state = _pairing_descriptor(kind)
    if not interactive():
        raise OverseerError("pairing requires an interactive terminal")
    _check_pairing_rows(settings, kind, pair, guardian)
    _pairing_paths(home, state, pair)


def _check_pairing_account(settings: PersonalisationSettings, account: str | None, tool: str | None, pairing_agents: list[Agent]) -> None:
    if tool is not None and tool != "claude":
        raise OverseerError("pairing requires a Claude account")
    if account is not None:
        _check_pairing_agent(_channel.require_agent(settings, account))
    elif not pairing_agents:
        raise OverseerError("pairing requires a Claude subscription account")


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
    try:
        repo = _repository.code_root(repo)
    except _repository.RepositoryError:
        raise OverseerError("not a git repository; run legion inside one") from None
    if not _home.settings_path(home).is_file():
        raise OverseerError("No accounts yet. Add one: legion account add claude")
    settings = _settings_io.load(home)
    pairing_kind = "telegram" if kind is None else kind
    pairing_agents = [agent for agent in settings.agents if agent.tool == "claude" and agent.provider is None and resolve_worker(settings, agent.worker).kind == "local"]
    if pair is not None:
        _pairing_state(settings, pair, pairing_kind, home)
        _check_pairing_account(settings, account, tool, pairing_agents)
    project = repo / _repository.PROJECT_FILE
    needs_setup = not project.exists()
    if not needs_setup:
        _validate_project(project)
    assigned = _repository.read_guardian(repo, home)
    assign = guardian is not None
    profile = None
    fast_start = guardian is None and assigned is None and interactive()
    if fast_start:
        guardian, profile = _ask_guardian(home)
        assign = True
    guardian = _check_admission(repo, home, guardian, assigned, assign=assign, profile=profile)
    pairing_command = "this again"
    if fast_start and pair is None and not (pick or channels or no_channel) and tool in (None, "claude") and any(account is None or agent.id == account for agent in pairing_agents):
        owned = {row.kind for row in settings.channels if row.guardian == guardian}
        kinds = [(descriptor.id, descriptor.pairing.label) for descriptor in _channel.descriptors() if descriptor.pairing is not None and descriptor.id not in owned]
        if kinds:
            pairing = _ask_pairing(settings, home, guardian, kinds)
            no_channel = pairing is None and not owned
            if pairing is not None:
                pairing_kind, pair = pairing
                pairing_command = f"legion --pair {pair} --kind {pairing_kind}"
    if pair is not None:
        _check_pairing_rows(settings, pairing_kind, pair, guardian)
        eligible = settings.model_copy(update={"agents": pairing_agents})
        selected = _select(eligible, account, "claude", (), None, guardian)
        session, _ = _session("", selected, home)
        launch = _launch(settings, selected, (), arguments, session, False, home, repo=repo, guardian=guardian, pairing=(pairing_kind, pair))
        launch.assign, launch.profile = assign, profile
        return _start_pairing(repo, home, launch, needs_setup=needs_setup, pairing_command=pairing_command)
    if needs_setup and not interactive():
        raise OverseerError(SETUP_QUESTION)
    launch, resume = _select_launch(repo, home, settings, guardian, account, tool, channels, arguments, no_channel=no_channel, pick=pick)
    launch.assign, launch.profile = assign, profile
    if needs_setup and not _confirm_repository_setup(retry=profile is not None):
        return 0
    launch.setup_project = needs_setup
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
    known = {agent.id for agent in settings.agents if agent.tool not in worker_only_tools()}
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
        channels = tuple(dict.fromkeys((*channels, *_default_channel(settings, selected, guardian))))
    session, resume = _session(saved_session, selected, home)
    launch = _launch(settings, selected, channels, arguments, session, resume, home, repo=repo, guardian=guardian)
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
