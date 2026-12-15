# The worker side of the SSH exchange. Its replies travel on stdout, separate from SSH diagnostics.

import json
import os
import re
import stat
import subprocess
import sys
import tempfile
import time
from collections.abc import Callable, Iterator, Sequence
from contextlib import contextmanager, suppress
from functools import partial
from pathlib import Path
from typing import Literal

from legion.core import (
    _exchange_archive,
    _home,
    _lifetime,
    _plugin,
    _settings_io,
)
from legion.core._attachment_inbox import INBOX
from legion.core._plugin import DEFAULT_SOURCE
from legion.core._run import (
    CommandTimeoutError,
    _native_command,
    bound_commands,
    launch_environment,
)
from legion.core._settings_models import (
    NAME_PATTERN,
    REMOTE_TOOLS,
    Agent,
    PluginManifest,
    WorkerSystem,
    copilot_ssh_refusal,
    placement,
)
from legion.core._skill_limits import load_limits
from legion.services.accounts import _accounts, _launchers, _remove
from legion.services.accounts._account_command import AccountCommand
from legion.services.accounts._codex_config import ensure_file_store, file_store_ready
from legion.services.dispatch._security import SecurityError
from legion.services.dispatch._tool_version import host_tool_version
from legion.services.lifecycle import _plugins, _targets
from legion.services.lifecycle._catalog import catalog_tool, load_catalog
from legion.services.limits.limit_probes import PROBE_SECONDS, probe_account_environment
from legion.services.limits.limit_probes._shared import probe_words
from legion.services.runs._entry import (
    RunContext,
    RunRefusalError,
    run_entry,
    supervise,
)
from legion.services.runs._named_run import Launch, MemberCommand, require_member_reopen
from legion.services.workers import ADMIN_REFUSAL, UNENROLLED
from legion.services.workers._worker_apply import installed_track

_OS: dict[str, WorkerSystem] = {"win32": "windows", "linux": "linux", "darwin": "macos"}
_HEX_ID = r"[0-9a-f]{32}"
_PROTOCOL = r"[0-9]{1,9}"
_PATTERNS = {
    "identity": _HEX_ID,
    "token": _HEX_ID,
    "account": NAME_PATTERN,
    "tool": "|".join(_exchange_archive.EXCHANGE_TOOLS),
    "commit": r"[0-9a-f]{40}|[0-9a-f]{64}",
}
_ACCOUNT_VERBS = {"account", "account-remove", "signin", "probe"}
_OPERANDS = dict(_exchange_archive.VERBS)


class RemoteRefusalError(Exception):
    pass


def _checked_path(home: Path, path: Path) -> Path:
    if not _home.owner_path_safe(path, home):
        raise RemoteRefusalError("worker run path contains a link")
    return path


def _identity_file(root: Path, home: Path) -> Path:
    return _checked_path(home, root / "identity")


def _read_identity(path: Path) -> str | None:
    try:
        if not stat.S_ISREG(path.lstat().st_mode):
            raise RemoteRefusalError("worker identity file is invalid")
        with path.open("rb") as source:
            value = source.read(34)
    except FileNotFoundError:
        return None
    if not re.fullmatch(rb"[0-9a-f]{32}\n", value):
        raise RemoteRefusalError("worker identity file is invalid")
    return value[:32].decode("ascii")


def _worker_agents(home: Path) -> list[Agent]:
    if not _home.owner_path_safe(_home.settings_path(home), home):
        raise RemoteRefusalError("worker settings path contains a link")
    return _settings_io.load_or_empty(home).agents


def _worker_account_state(home: Path, agent: Agent) -> Literal["incomplete", "ok", "mismatch"]:
    if agent.tool not in _exchange_archive.EXCHANGE_TOOLS or placement(agent) != "local" or agent.provider or agent.command:
        return "mismatch"
    wanted = home / ".legion" / "agents" / agent.id
    configured = _home.home_path(agent.config_dir, home)
    if not _home.owner_path_safe(wanted, home) or not _home.same_path(_home.resolve_directory(configured), _home.resolve_directory(wanted)):
        return "mismatch"
    if wanted.is_dir():
        return "ok"
    return "mismatch" if os.path.lexists(wanted) else "incomplete"


def worker_account(home: Path, account: str) -> tuple[Literal["absent", "incomplete", "ok", "mismatch"], Agent | None]:
    agent = next((entry for entry in _worker_agents(home) if entry.id == account), None)
    if agent is None:
        return "absent", None
    if reason := copilot_ssh_refusal(agent.tool, _OS[sys.platform]):
        raise RunRefusalError(reason)
    return _worker_account_state(home, agent), agent


def _add_account(home: Path, account: str, tool: str) -> int:
    if tool not in REMOTE_TOOLS:
        raise RemoteRefusalError("this tool cannot run on an SSH worker")
    if reason := copilot_ssh_refusal(tool, _OS[sys.platform]):
        raise RemoteRefusalError(reason)
    source = _plugins.Source(DEFAULT_SOURCE, installed_track(home))
    state, agent = worker_account(home, account)
    if state == "absent":
        _accounts.add_subscription(home, account, tool)
    elif state == "mismatch" or agent is None or tool != agent.tool:
        raise RemoteRefusalError("account is not a stock worker account in its own folder")
    elif state == "incomplete":
        _accounts.finish_worker_subscription(home, agent)
    folder = home / ".legion" / "agents" / account
    configured = tool == "codex" and ensure_file_store(folder)
    entry = catalog_tool(load_catalog(DEFAULT_SOURCE, "release"), tool)
    with bound_commands(180):
        _, result = _plugins.install(entry, folder, source, False, lambda _line: None)
    print(f"skip: account {account} (already done)" if state == "ok" and not configured and result == "already done" else "added")
    return 0


def _account_ready(folder: Path, tool: str) -> bool:
    if tool == "codex" and not file_store_ready(folder):
        return False
    entry = catalog_tool(load_catalog(DEFAULT_SOURCE, "release"), tool)
    return _targets.installed_version(folder, entry) is not None


def _account(home: Path, verb: str, account: str) -> int:
    state, agent = worker_account(home, account)
    wanted = home / ".legion" / "agents" / account
    if verb == "account":
        if state == "absent":
            if account == "legion" or _launchers.find_command(account) is not None or not _home.owner_path_safe(wanted, home) or os.path.lexists(wanted):
                state = "mismatch"
        elif state in ("ok", "incomplete") and agent is not None:
            _launchers.target(agent, _accounts.get_tool(agent.tool), home)
            if state == "ok" and not _account_ready(wanted, agent.tool):
                state = "incomplete"
        print(json.dumps({"state": "absent" if state == "incomplete" else state, "tool": agent.tool if agent else None}))
        return 0
    if verb == "account-remove" and state == "absent":
        print(f"skip: account remove {account} (already done)")
        return 0
    if state == "mismatch" or agent is None:
        raise RemoteRefusalError("account is not a stock worker account in its own folder")
    if verb == "account-remove":
        _remove.remove(home, account)
        print("removed")
    elif state != "ok":
        raise RemoteRefusalError("account is not a stock worker account in its own folder")
    else:
        tool = _accounts.get_tool(agent.tool)
        if tool.config_env is None:
            raise RemoteRefusalError("the tool has no worker profile")
        target = _launchers.target(agent, tool, home)
        program, prefix = _launchers.command_prefix(target)
        folder = _home.resolve_directory(_home.home_path(agent.config_dir, home))
        account_command = AccountCommand(program, prefix, {tool.config_env: str(folder)}, home=home, identity_environment=tool.identity_environment)
        if (filename := tool.login_files.get("link")) and _home.is_reparse(folder / filename):
            raise SecurityError("The login file is linked; move the link out of the account folder")
        if verb == "signin":
            if tool.id == "codex":
                if (filename := tool.login_files.get("ready")) and _home.is_reparse(folder / filename):
                    raise SecurityError("The login file is linked; move the link out of the account folder")
                ensure_file_store(folder)
            code = subprocess.run(_native_command(str(program), [*prefix, *tool.signin_args]), env=account_command.environment(), check=False).returncode
            return 0 if code == 0 else 1
        return _probe_account(tool.id, tool.config_env, folder, account_command)
    return 0


def _probe_account(tool: str, config_env: str, folder: Path, account_command: AccountCommand) -> int:
    deadline = time.monotonic() + PROBE_SECONDS
    if tool == "codex":
        reader = load_limits(tool)
        if reader.local_provider(folder):
            sys.stdin.buffer.readline(4096)
            print(json.dumps({"id": 1, "result": {reader.LOCAL_PROVIDER_REPLY: True}}), flush=True)
            return 0
    executable, *arguments = probe_words(tool, account_command, deadline)
    command = _native_command(executable, arguments)
    try:
        with tempfile.TemporaryDirectory(prefix="legion-limits-") as scratch:
            cwd = Path(scratch)
            environment = probe_account_environment(account_command, config_env, cwd)
            with _lifetime.own(command, cwd=cwd, env=environment, stdin=0, stdout=1) as owned:
                return 0 if _lifetime.wait_bounded(owned, timeout=max(0, deadline - time.monotonic())) == 0 else 1
    except subprocess.TimeoutExpired:
        raise RemoteRefusalError("worker probe timed out") from None


def _environment(home: Path) -> dict[str, str]:
    parent = launch_environment()
    names = ("PATH", "SYSTEMROOT", "TEMP", "TMP", "PATHEXT", "COMSPEC", "APPDATA", "LOCALAPPDATA") if sys.platform == "win32" else ("PATH",)
    env = {name: parent[name] for name in names if name in parent}
    env["HOME"] = str(home)
    if sys.platform == "win32":
        env["USERPROFILE"] = str(home)
    return env


def _supervisor_command(home: Path, token: str, account: str) -> tuple[list[str], dict[str, str]]:
    state, _ = worker_account(home, account)
    if state != "ok":
        raise RemoteRefusalError("account is not a stock worker account in its own folder")
    return [sys.executable, "-I", "-m", "legion.services.workers._remote", str(home), token, account], _environment(home)


def _prepare(home: Path, run: Path, agent: Agent, launch: Launch) -> MemberCommand:
    try:
        tool = _accounts.get_tool(agent.tool)
        if tool.config_env is None:
            raise RunRefusalError("the tool has no worker profile")
        program, prefix = _launchers.command_prefix(_launchers.target(agent, tool, home))
        command = _native_command(str(program), [*prefix, *launch.args])
    except (_accounts.AccountError, _launchers.LauncherError) as error:
        raise ValueError("could not prepare the worker member") from error
    folder = _home.resolve_directory(_home.home_path(agent.config_dir, home))
    require_member_reopen(folder, agent.id, tool, launch)
    account_command = AccountCommand(program, prefix, {tool.config_env: str(folder)}, home=home, identity_environment=tool.identity_environment)
    try:
        env = account_command.environment(_environment(home))
    except _launchers.LauncherError as error:
        raise RunRefusalError(str(error)) from None
    env |= {
        "TZ": "UTC",
        "LEGION_ROLE": "member",
        "LEGION_TASK": str(run / _exchange_archive.INPUT_BRIEF),
        "LEGION_PRIVATE_CHECKOUT": "1",
    }
    inbox = run / INBOX
    if inbox.is_dir() and _home.owner_path_safe(inbox, run):
        env["LEGION_INBOX"] = str(inbox)
    return MemberCommand(tool.id, command, env)


@contextmanager
def _member_scope(home: Path, directory: Path, account: str) -> Iterator[Callable[[Launch], MemberCommand]]:
    try:
        account_state, verified = worker_account(home, account)
    except (_settings_io.SettingsError, RemoteRefusalError, OSError, ValueError):
        verified = None
        account_state = "mismatch"
    if account_state != "ok" or verified is None:
        raise RunRefusalError("account is not a stock worker account in its own folder")
    yield partial(_prepare, home, directory, verified)


def _context(home: Path) -> RunContext:
    return RunContext(_home.run_folder(home) / "remote", home, partial(_supervisor_command, home), partial(_member_scope, home))


def _tool_versions() -> dict[str, str]:
    versions = {}
    for tool in _exchange_archive.EXCHANGE_TOOLS:
        with suppress(SecurityError):
            if installed := host_tool_version(tool):
                versions[tool] = installed
    return versions


def _read_worker(verb: str, home: Path, operands: dict[str, str]) -> None:
    if verb == "versions":
        print(json.dumps(_tool_versions()))
    else:
        accounts = sorted(agent.id for agent in _worker_agents(home) if agent.tool == operands["tool"] and _worker_account_state(home, agent) != "mismatch")
        print(json.dumps({"accounts": accounts}))


def main(argv: Sequence[str], *, home: Path | None = None) -> int:
    try:
        if len(argv) < 2 or not re.fullmatch(_PROTOCOL, argv[1]):
            raise RemoteRefusalError("invalid worker verb or operands")
        protocol = int(argv[1])
        if protocol != _exchange_archive.EXCHANGE_PROTOCOL:
            raise RemoteRefusalError(f"exchange protocol {protocol} expected, worker speaks {_exchange_archive.EXCHANGE_PROTOCOL}; update Legion on the side that is older.")
        verb = argv[0]
        fields = _OPERANDS.get(verb)
        if fields is None or len(argv) != len(fields) + 1 or any(not re.fullmatch(_PATTERNS[field], value) for field, value in zip(fields[1:], argv[2:], strict=True)):
            raise RemoteRefusalError("invalid worker verb or operands")
        operands = dict(zip(fields[1:], argv[2:], strict=True))
        if _lifetime.administrator():
            raise RemoteRefusalError(ADMIN_REFUSAL)
        if sys.platform not in _OS:
            raise RemoteRefusalError("this worker operating system is not supported")
        home = _home.full_path(_home.legion_home(home))
        context = _context(home)
        identity_file = _identity_file(context.base, home)
        if verb == "hello":
            identity = _read_identity(identity_file)
            version = PluginManifest.model_validate_json((_plugin.PLUGIN_ROOT / "plugin.json").read_text(encoding="utf-8")).version
            programs = {name: _launchers.find_command(name) is not None for name in (*_exchange_archive.EXCHANGE_TOOLS, "git")}
            print(json.dumps({"protocol": protocol, "os": _OS[sys.platform], "root": str(context.base), "identity": identity, "version": version, "programs": programs}))
        else:
            identity = _read_identity(identity_file)
            expected = UNENROLLED if verb in ("account", "accounts", "versions") and identity is None else identity
            if operands["identity"] != expected:
                raise RemoteRefusalError("worker identity does not match")
            if verb in ("accounts", "versions"):
                _read_worker(verb, home, operands)
                return 0
            if verb == "account-add":
                return _add_account(home, operands["account"], operands["tool"])
            if verb in _ACCOUNT_VERBS:
                return _account(home, verb, operands["account"])
            run_entry(context, verb, operands["token"], tuple(argv[4:]), sys.stdin.buffer, sys.stdout.buffer)
            sys.stdout.buffer.flush()
        return 0
    except (RemoteRefusalError, RunRefusalError, SecurityError) as error:
        print(error)
    except _launchers.StockProgramMissingError as error:
        print(f"the {error.tool} program is not installed on this worker")
    except (CommandTimeoutError, _accounts.AccountError, _launchers.LauncherError, _plugins.PluginError, _settings_io.SettingsError, OSError, ValueError):
        print("could not complete the worker request")
    return 2


if __name__ == "__main__":
    supervise(_context(Path(sys.argv[1])), sys.argv[2], sys.argv[3])
