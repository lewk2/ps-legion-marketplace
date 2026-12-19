import os
import re
import tempfile
from pathlib import Path

from legion.core._home import resolve_directory, same_path
from legion.core._run import (
    CommandTimeoutError,
    RunResult,
    run_command,
    tool_environment,
)
from legion.core._settings_models import ToolDescriptor
from legion.core._skill_limits import tool_label
from legion.services.accounts._accounts import get_tool
from legion.services.accounts._launchers import command_prefix, stock_command
from legion.services.dispatch._security import SecurityError
from legion.services.installation._update import compare_versions

_NUMBER = r"(?:0|[1-9][0-9]*)"
_VERSION = rf"{_NUMBER}\.{_NUMBER}\.{_NUMBER}(?:-[0-9A-Za-z-]+(?:\.[0-9A-Za-z-]+)*)?"
_LIMIT = 512
# A CLI can unpack itself into the empty profile on first start.
_VERSION_TIMEOUT_SECONDS = 60
_NATIVE_HEADERS = (b"MZ", b"\x7fELF", b"\xfe\xed\xfa\xcf", b"\xcf\xfa\xed\xfe", b"\xca\xfe\xba\xbe", b"\xca\xfe\xba\xbf")
_CACHE: dict[tuple[str, Path], tuple[os.stat_result, str]] = {}


class VersionProbeTimeoutError(SecurityError):
    pass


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


def reported_version(tool: ToolDescriptor, result: RunResult) -> str | None:
    if (banner := tool.version_banner) is None or result.exit_code or result.timed_out or len(result.output) > _LIMIT:
        return None
    match = re.fullmatch(banner.replace("{version}", f"(?P<version>{_VERSION})", 1), result.output)
    return match["version"] if match else None


def host_tool_version(tool: str, program: Path | None = None) -> str | None:
    descriptor = get_tool(tool)
    refusal = f"Could not read the installed {tool} version; check its local installation."
    try:
        program = stock_command(descriptor) if program is None else program
        if program is None:
            if _present_on_path(descriptor.command):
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
        with tempfile.TemporaryDirectory(prefix="legion-version-") as folder:
            scratch = Path(folder)
            environment.update(dict.fromkeys(("HOME", "USERPROFILE", "APPDATA", "LOCALAPPDATA", "XDG_CONFIG_HOME"), folder))
            environment = tool_environment(environment, descriptor, probe=scratch) | {descriptor.config_env: folder}
            result = run_command(str(executable), [*prefix, *descriptor.version_check_args, "--version"], _VERSION_TIMEOUT_SECONDS, environment, scratch, stdout_limit=_LIMIT)
        if result.timed_out:
            raise VersionProbeTimeoutError(refusal)
        if (version := reported_version(descriptor, result)) is None:
            raise SecurityError(refusal)
        if identity is not None:
            current_path = resolve_directory(program)
            current = _identity(current_path)
            if not same_path(resolved, current_path) or current is None or not _same_binary(identity, current):
                raise SecurityError(refusal)
            _CACHE[key] = identity, version
        return version
    except CommandTimeoutError:
        raise VersionProbeTimeoutError(refusal) from None
    except (OSError, ValueError):
        raise SecurityError(refusal) from None


def require_member_version(tool: ToolDescriptor, version: str | None, placement: str) -> None:
    if (minimum := tool.minimum_member_version) is None:
        return
    name = tool_label(tool.id, full=True)
    unreadable = f"cannot read the {name} version on {placement}; check the installation and dispatch again"
    if version is None:
        raise SecurityError(unreadable)
    try:
        comparison = compare_versions(version, minimum)
    except ValueError:
        raise SecurityError(unreadable) from None
    if comparison < 0:
        raise SecurityError(f"{name} {version} is older than {minimum}; update it and dispatch again")


def require_local_member_version(tool: ToolDescriptor, program: Path | None = None) -> None:
    if tool.minimum_member_version is None:
        return
    try:
        version = host_tool_version(tool.id, program)
    except SecurityError:
        version = None
    require_member_version(tool, version, "local")
