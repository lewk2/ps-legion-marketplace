import os
import re
import tempfile
from pathlib import Path

from legion.core._home import resolve_directory, same_path
from legion.core._run import (
    CommandTimeoutError,
    copilot_environment,
    run_command,
)
from legion.services.accounts._launchers import command_prefix, find_command
from legion.services.dispatch._security import SecurityError
from legion.services.installation._update import compare_versions

_NUMBER = r"(?:0|[1-9][0-9]*)"
_VERSION = rf"({_NUMBER}\.{_NUMBER}\.{_NUMBER}(?:-[0-9A-Za-z-]+(?:\.[0-9A-Za-z-]+)*)?)"
_OUTPUT = {
    "claude": re.compile(rf"{_VERSION} \(Claude Code\)(?:\r?\n)?"),
    "codex": re.compile(rf"codex-cli {_VERSION}(?:\r?\n)?"),
    "copilot": re.compile(rf"GitHub Copilot CLI {_VERSION}\.(?:\r?\nRun 'copilot update' to check for updates\.)?(?:\r?\n)?"),
}
COPILOT_MIN_VERSION = "1.0.125"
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


def host_tool_version(tool: str, program: Path | None = None) -> str | None:
    pattern = _OUTPUT[tool]
    refusal = f"Could not read the installed {tool} version; check its local installation."
    try:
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
            if tool == "copilot":
                environment = copilot_environment(environment, Path(scratch)) | {"COPILOT_HOME": scratch}
                prefix = [*prefix, "--no-auto-update"]
            result = run_command(str(executable), [*prefix, "--version"], 5, environment, Path(scratch), stdout_limit=_LIMIT)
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


def require_copilot_version(version: str | None, placement: str) -> None:
    unreadable = f"cannot read the Copilot CLI version on {placement}; check the installation and dispatch again"
    try:
        if version is None:
            raise SecurityError(unreadable)
        comparison = compare_versions(version, COPILOT_MIN_VERSION)
    except (SecurityError, ValueError):
        raise SecurityError(unreadable) from None
    if comparison < 0:
        raise SecurityError(f"Copilot CLI {version} is older than {COPILOT_MIN_VERSION}; update it and dispatch again")


def require_local_copilot_version(program: Path | None = None) -> None:
    try:
        version = host_tool_version("copilot", program)
    except SecurityError:
        version = None
    require_copilot_version(version, "local")
