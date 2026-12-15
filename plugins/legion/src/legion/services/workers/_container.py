# Container add plans host prerequisites. Owner sign-in uses only the packaged member image and the dedicated profile.

import os
import platform
import stat
import subprocess
import sys
from pathlib import Path
from uuid import uuid4

from pydantic import BaseModel, ConfigDict

from legion.core import _home, _settings_io
from legion.core._run import (
    GUEST_BIN,
    GUEST_UID,
    _native_command,
    display_command,
    run_command,
    tool_environment,
)
from legion.core._settings_models import (
    Agent,
    PersonalisationSettings,
    ToolDescriptor,
    container_name,
    resolve_worker,
)
from legion.core._skill_limits import load_limits, tool_label
from legion.services.accounts._accounts import get_tool
from legion.services.accounts._profile import account_profile
from legion.services.accounts._launchers import find_command
from legion.services.dispatch import _contained, _journal, _security
from legion.services.dispatch._admit import _git_dirs
from legion.services.dispatch._contained_engine import GUEST_ACCOUNT, AccountMount
from legion.services.dispatch._contained_run import guest_probe_words
from legion.services.dispatch._security import SecurityError
from legion.services.dispatch.container_environments import ContainerEnvironmentError
from legion.services.installation._tool_install import current_platform
from legion.services.limits import check_login, login_refusal
from legion.services.limits._pool import forget_identity
from legion.services.workers._setup import signin_command

_INSTALL_SECONDS = 600
_LINUX_FOLDER = "Use a Linux login with UID 1000 and a dedicated account folder owned and writable by that login"
_ENGINE_PROFILE = '{{if eq .OperatingSystem "Docker Desktop"}}desktop{{else}}native{{range .SecurityOptions}}{{println}}{{.}}{{end}}{{end}}'


class Prerequisite(BaseModel):
    model_config = ConfigDict(frozen=True)

    tool: str
    hint: str
    command: list[str] | None = None
    owner_only: bool = False


def _docker_package_available() -> bool:
    apt_cache = find_command("apt-cache")
    if not find_command("apt-get") or apt_cache is None:
        return False
    try:
        if platform.freedesktop_os_release().get("ID") != "ubuntu":
            return False
        result = run_command(str(apt_cache), ["policy", "docker.io"], 15, {**os.environ, "LC_ALL": "C"})
    except OSError:
        return False
    if result.exit_code or result.timed_out:
        return False
    for line in result.output.splitlines():
        label, _, value = line.strip().partition(":")
        if label == "Candidate":
            return value.strip() not in {"", "(none)"}
    return False


def _docker_prerequisite() -> Prerequisite:
    host = current_platform()
    command = None
    if host == "windows" and find_command("winget"):
        command = ["winget", "install", "--id", "Docker.DockerDesktop", "--exact"]
    elif host == "macos" and find_command("brew"):
        command = ["brew", "install", "--cask", "docker-desktop"]
    elif host == "linux" and _docker_package_available():
        command = ["sudo", "apt-get", "install", "docker.io"]
    hint = "Install a supported local Docker engine, start it and make sure this login can access it."
    if command:
        hint = f"Run {display_command(command)} yourself, then start Docker and make sure this login can access it."
    return Prerequisite(tool="docker", hint=hint, command=command, owner_only=True)


def container_prerequisites() -> list[Prerequisite]:
    steps: list[Prerequisite] = []
    docker = find_command("docker")
    devcontainer = find_command("devcontainer")
    if docker is None:
        steps.append(_docker_prerequisite())
    else:
        _contained.engine_id(docker, _contained.selected_local_endpoint(docker))
    if devcontainer is not None:
        _contained.check_devcontainer(devcontainer)
    elif find_command("npm"):
        command = ["npm", "install", "-g", "@devcontainers/cli"]
        steps.append(Prerequisite(tool="devcontainer", hint=f"Install the Dev Container CLI: {display_command(command)}", command=command))
    else:
        steps.append(Prerequisite(tool="devcontainer", hint="Install Node.js and put npm on PATH so Legion can install the Dev Container CLI.", owner_only=True))
    return steps


def apply_prerequisites(steps: list[Prerequisite]) -> None:
    pending = container_prerequisites()
    if any(step not in steps for step in pending):
        raise SecurityError("the container prerequisites changed; preview add again before approving the new steps")
    for step in pending:
        if step.owner_only or step.command is None:
            raise SecurityError(step.hint)
    for step in steps:
        if step not in pending:
            print(f"skip: {step.tool} (already done)", flush=True)
            continue
        assert step.command is not None
        program = find_command(step.command[0])
        if program is None:
            raise SecurityError(f"{step.command[0]} left PATH; restore it and run add again")
        print(step.hint, flush=True)
        try:
            result = run_command(str(program), step.command[1:], _INSTALL_SECONDS)
        except OSError:
            raise SecurityError(f"Could not start {step.command[0]}; check the installation and run add again") from None
        if result.timed_out or result.exit_code:
            raise SecurityError(f"Could not install {step.tool}; check that {step.command[0]} can install global packages and run add again")
    if pending and (remaining := container_prerequisites()):
        raise SecurityError(f"{remaining[0].tool} is still missing; {remaining[0].hint}")
    for step in pending:
        print(f"Installed {step.tool}.", flush=True)


def _profile_folder(home: Path, agent: Agent, settings: PersonalisationSettings) -> Path:
    protected: list[Path] = []
    # Only a Git checkout is protected: Legion's own .legion/state (a home folder holds it) marks no repository.
    cwd = Path.cwd()
    root = next((folder for folder in (cwd, *cwd.parents) if (folder / ".git").exists()), None)
    if root is not None:
        protected.append(root)
        marker = root / ".git"
        if marker.is_file() or (marker / "commondir").exists():
            try:
                protected.extend(_git_dirs(root))
            except _journal.DispatchError:
                raise SecurityError("Could not verify the current Git worktree; run from outside it and use a dedicated account folder") from None
    protected.extend(Path(value) for key in ["GIT_DIR", "GIT_COMMON_DIR", "GIT_WORK_TREE"] if (value := os.environ.get(key)))
    folder = _security.container_folder(home, agent, settings, protected)
    AccountMount(folder).argument()
    return folder


def _check_linux_access(folder: Path, docker: Path, endpoint: str) -> None:
    command = _contained.docker_command(docker, endpoint, "info", "--format", _ENGINE_PROFILE)
    result = _contained.run(command, env=_contained.docker_environment(endpoint))
    engine, *options = result.output.strip().splitlines() or [""]
    if result.exit_code or engine not in {"native", "desktop"}:
        raise SecurityError("Start Docker and make sure this login can inspect its engine")
    if engine == "desktop":
        return
    if any(option.split(",", 1)[0] in {"name=rootless", "name=userns"} for option in options):
        raise SecurityError("Select Docker Desktop or a local Docker engine without user namespace remapping")
    try:
        info = folder.stat()
    except FileNotFoundError:
        if getattr(os, "geteuid", lambda: None)() == GUEST_UID:
            return
    else:
        if info.st_uid == GUEST_UID and info.st_mode & stat.S_IRWXU == stat.S_IRWXU:
            return
    raise SecurityError(_LINUX_FOLDER)


def check_profile_access(folder: Path) -> None:
    if current_platform() == "linux" and (docker := find_command("docker")) is not None:
        _check_linux_access(folder, docker, _contained.selected_local_endpoint(docker))


def container_profile_folder(home: Path, agent: Agent) -> Path:
    return _profile_folder(home, agent, _settings_io.load_or_empty(home))


def prepare_container_profile(home: Path, agent: Agent) -> Path:
    folder = container_profile_folder(home, agent)
    folder.mkdir(mode=0o700, parents=True, exist_ok=True)
    if profile := account_profile(home, folder, get_tool(agent.tool), worker=True):
        profile.changes("apply")
    return folder


def _binding(home: Path, account_id: str) -> Agent:
    settings = _settings_io.load_or_empty(home)
    agent = next((row for row in settings.agents if row.id == account_id), None)
    if agent is None:
        raise SecurityError(f"No account named '{account_id}'; add a container account first")
    return agent


def _login_folder(home: Path, agent: Agent) -> Path:
    folder = _profile_folder(home, agent, _settings_io.load(home))
    if not folder.is_dir():
        name = container_name(agent.worker) or "default"
        raise SecurityError(f"The account folder is missing; run legion account add {agent.tool} {agent.id} --container {name}")
    tool = get_tool(agent.tool)
    _security.require_unlinked_login_config(folder, tool)
    if profile := account_profile(home, folder, tool, worker=True):
        profile.changes("apply")
    return folder


def _account_run(container: _contained.Container, folder: Path, *, tty: bool) -> list[str]:
    if _contained.engine_id(container.docker, container.endpoint) != container.engine:
        raise SecurityError("The selected Docker engine changed while preparing sign-in")
    if current_platform() == "linux":
        _check_linux_access(folder, container.docker, container.endpoint)
    return _contained.docker_command(
        container.docker,
        container.endpoint,
        "run",
        "--rm",
        "--interactive",
        *(["--tty"] if tty else []),
        "--pull=never",
        "--log-driver=none",
        "--network=bridge",
        "--user",
        _contained.GUEST_USER,
        *sorted(_contained.RUN_ARGS),
        "--mount",
        AccountMount(folder).argument() + ",bind-recursive=disabled",
        *(word for proxy in _contained.PROXY_ARGS for word in ["--env", proxy]),
        container.image,
    )


def _run_signin(container: _contained.Container, tool: ToolDescriptor, folder: Path) -> None:
    environment = tool_environment({"HOME": "/home/member", "PATH": "/usr/local/bin:/usr/bin:/bin", "TERM": "xterm"}, tool, guest=True)
    environment[tool.config_env] = GUEST_ACCOUNT
    command = [
        *_account_run(container, folder, tty=True),
        "/usr/bin/env",
        "-i",
        *(f"{key}={value}" for key, value in environment.items()),
        f"{GUEST_BIN}/{tool.command}",
        *tool.signin_args,
    ]
    print(f"Opening {tool.id} sign-in in the Legion member container...", flush=True)
    if subprocess.run(_native_command(command[0], command[1:]), env=_contained.docker_environment(container.endpoint), check=False).returncode:
        raise SecurityError("Container sign-in failed; check the tool's message and make sure the account folder is writable by the member")


def container_signin(home: Path, account_id: str) -> int:
    try:
        agent = _binding(home, account_id)
        tool = get_tool(agent.tool)
        if tool.identity_environment and tool.identity_environment.requires_terminal and not sys.stdin.isatty():
            raise SecurityError("Run sign-in in your own terminal to answer the tool's prompts")
        folder = _login_folder(home, agent)
        container = _contained.preflight(home=home, tool=agent.tool, signin=True)
        if _binding(home, account_id) != agent or not _home.same_path(_login_folder(home, agent), folder):
            raise SecurityError("The container account changed while preparing sign-in")
        worker = resolve_worker(_settings_io.load(home), agent.worker)
        if not tool.presence_only:
            forget_identity(home, agent, worker)
        _run_signin(container, tool, folder)
        if not tool.presence_only:
            if _binding(home, account_id) != agent or not _home.same_path(_login_folder(home, agent), folder):
                raise SecurityError("The container account changed during sign-in")
            prefix = _account_run(container, folder, tty=False)
            print(f"Checking {tool_label(agent.tool)} sign-in for {agent.id} in a fresh container...", flush=True)

            def probe_login(deadline: float) -> tuple[str, ...] | None:
                words = [*prefix, *guest_probe_words(agent, uuid4().hex, deadline)]
                reader = load_limits(agent.tool, "check_login_stdio").check_login_stdio
                return reader(words, _contained.docker_environment(container.endpoint), home, deadline)

            result = check_login(home, agent, worker, probe_login, enroll=True)
            if reason := login_refusal(agent, result):
                raise SecurityError(reason)
            print(f"Sign-in complete for account {account_id}.")
            return 0
        filename = tool.login_files.get("ready")
        if filename is None or not _home.owner_path_safe(folder, Path(folder.anchor)) or not _security.login_file_present(folder, filename):
            raise SecurityError("The tool exited without leaving a regular, non-linked login file in the account folder")
    except KeyboardInterrupt:
        return _signin_failed(home, account_id, "Sign-in interrupted")
    except (SecurityError, _journal.DispatchError, ContainerEnvironmentError) as error:
        return _signin_failed(home, account_id, str(error))
    except (_settings_io.SettingsError, OSError, ValueError):
        return _signin_failed(home, account_id, "Could not read Legion settings, open the profile or start Docker")
    print(f"Login file present for {account_id}.")
    return 0


def _signin_failed(home: Path, account_id: str, detail: str) -> int:
    print(f"{detail}. Retry with {signin_command(home, account_id)}", file=sys.stderr)
    return 1
