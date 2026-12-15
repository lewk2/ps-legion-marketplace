import os
import re
import tempfile
from pathlib import Path

from legion.core._home import resolve_directory, same_path
from legion.core._run import (
    CommandTimeoutError,
    run_command,
)
from legion.services.accounts._launchers import command_prefix, find_command
from legion.core._settings_models import ToolDescriptor
from legion.services.accounts._accounts import get_tool
from legion.services.accounts._account_command import AccountCommand
from legion.services.dispatch._security import SecurityError
from legion.services.installation._update import compare_versions

_NUMBER = r"(?:0|[1-9][0-9]*)"
_VERSION = rf"({_NUMBER}\.{_NUMBER}\.{_NUMBER}(?:-[0-9A-Za-z-]+(?:\.[0-9A-Za-z-]+)*)?)"
_LIMIT = 512
_NATIVE_HEADERS = (b"MZ", b"\x7fELF", b"\xfe\xed\xfa\xcf", b"\xcf\xfa\xed\xfe", b"\xca\xfe\xba\xbe", b"\xca\xfe\xba\xbf")
_CACHE: dict[tuple[str, Path], tuple[os.stat_result, str]] = {}


def _identity(program: Path) -> os.stat_result | None:
    info = program.stat()
    # Small executables, scripts, hardlinked multicall programs and known shim directories can outlive the tool they launch.
    if info.st_size < 1024**2 or info.st_nlink != 1 or {"shims", "volta", "mise", "asdf"} & {part.lower() for part in program.parts}:
        return None
    if program.with_suffix(".shim").is_file():
        return None
    try:
        with program.open("rb") as stream:
            return info if stream.read(4).startswith(_NATIVE_HEADERS) else None
    except PermissionError:
        return None


def _same_binary(previous: os.stat_result, current: os.stat_result) -> bool:
    return os.path.samestat(previous, current) and (previous.st_size, previous.st_mtime_ns, previous.st_ctime_ns) == (
        current.st_size,
        current.st_mtime_ns,
        current.st_ctime_ns,
    )


def _present_on_path(tool: str) -> bool:
    # which() skips dangling links and non-executable files. Those still represent a broken installation.
    names = [tool]
    if os.name == "nt":
        names.extend(tool + suffix for suffix in os.environ.get("PATHEXT", ".EXE;.CMD;.BAT").split(";") if suffix)
    for folder in os.get_exec_path():
        for name in names:
            candidate = Path(folder) / name
            if candidate.is_file() or candidate.is_symlink():
                return True
    return False


def version_pattern(descriptor: ToolDescriptor) -> re.Pattern[str]:
    if descriptor.version_banner is None:
        raise ValueError(f"missing version banner for {descriptor.id}")
    return re.compile(descriptor.version_banner.replace("{version}", _VERSION))


def host_tool_version(tool: str, program: Path | None = None) -> str | None:
    descriptor = get_tool(tool)
    refusal = f"Could not read the installed {tool} version; check its local installation."
    try:
        pattern = version_pattern(descriptor)
        if program is None:
            program = find_command(tool)
        if program is None:
            if _present_on_path(tool):
                raise SecurityError(refusal)
            return None
        resolved = resolve_directory(program)
        identity = _identity(resolved)
        key = tool, resolved
        cached = _CACHE.get(key)
        if identity is not None and cached is not None and _same_binary(cached[0], identity):
            return cached[1]

        executable, prefix = command_prefix(program)
        environment = {key: os.environ[key] for key in ("PATH", "PATHEXT", "SYSTEMROOT", "COMSPEC", "WINDIR") if key in os.environ}
        environment["DISABLE_AUTOUPDATER"] = "1"
        environment["CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC"] = "1"
        with tempfile.TemporaryDirectory(prefix="legion-version-") as scratch:
            environment.update(dict.fromkeys(("HOME", "USERPROFILE", "APPDATA", "LOCALAPPDATA", "XDG_CONFIG_HOME", "CODEX_HOME", "CLAUDE_CONFIG_DIR"), scratch))
            if descriptor.identity_environment is not None:
                profile = {descriptor.config_env: scratch} if descriptor.config_env is not None else {}
                command = AccountCommand(executable, prefix, profile, identity_environment=descriptor.identity_environment)
                environment = command.environment(environment, empty_config_dir=Path(scratch))
            result = run_command(str(executable), [*prefix, *descriptor.version_check_args, "--version"], 5, environment, Path(scratch), stdout_limit=_LIMIT)
        match = pattern.fullmatch(result.output) if len(result.output) <= _LIMIT else None
        if result.exit_code or result.timed_out or match is None:
            raise SecurityError(refusal)
        version = match[1]
        if identity is not None:
            current_path = resolve_directory(program)
            current = _identity(current_path)
            if not same_path(resolved, current_path) or current is None or not _same_binary(identity, current):
                raise SecurityError(refusal)
            _CACHE[key] = identity, version
        return version
    except (OSError, ValueError, CommandTimeoutError):
        raise SecurityError(refusal) from None


def require_member_version(tool: ToolDescriptor, version: str | None, placement: str) -> None:
    minimum = tool.minimum_member_version
    if minimum is None:
        return
    name = f"{tool.id.capitalize()} CLI"
    unreadable = f"cannot read the {name} version on {placement}; check the installation and dispatch again"
    if tool.plugin is None:
        unreadable = f"cannot read the {name} version on {placement}. Version {minimum} or later is required."
    try:
        if version is None:
            raise SecurityError(unreadable)
        comparison = compare_versions(version, minimum)
    except (SecurityError, ValueError):
        raise SecurityError(unreadable) from None
    if comparison < 0:
        if tool.plugin is None:
            raise SecurityError(f"{name} {version} is older than {minimum}. Update it and try again.")
        raise SecurityError(f"{name} {version} is older than {minimum}; update it and dispatch again")


def require_local_member_version(tool: ToolDescriptor, program: Path | None = None) -> None:
    try:
        version = host_tool_version(tool.id, program)
    except SecurityError:
        version = None
    require_member_version(tool, version, "local")
