# uv installs Legion from the plugin copy, using its version and locked dependencies.

import os
import shutil
import sys
import tempfile
from collections.abc import Callable, Iterator
from contextlib import nullcontext, suppress
from dataclasses import dataclass
from pathlib import Path
from typing import Literal, Optional

import psutil

from legion.core import _process, _settings_io, _stop_event
from legion.core._home import (
    owner_path_safe,
    path_contains,
    resolve_directory,
    same_path,
    settings_path,
)
from legion.core._run import (
    CommandTimeoutError,
    display_command,
    launch_environment,
    run_command,
)
from legion.core._settings_models import PluginManifest
from legion.services.dispatch import (
    DispatchError,
    dispatch_lock,
    pending_containers,
    read_dispatches,
    reconcile,
    record_update_stop,
)
from legion.services.dispatch._journal import (
    COLLECT_COMMAND,
    FORGET_CONTAINER_HINT,
    Dispatch,
)
from legion.services.installation import _handover, _user_path
from legion.services.installation._constraints import export_constraints

UV_MISSING = "uv is missing. Ask the owner before installing it, then run the legion installer again."
TOOL = "legion"
STOP_NOTICE = "stop     running legion sessions (mcp servers and runs) end first"
HANDOVER_LOG = Path(".legion/temp/uv-tool.log")
SOURCE_RECEIPT = Path(".legion/uv-source")


@dataclass(frozen=True)
class Result:
    state: Literal["previewed", "already done", "installed", "on PATH", "not on PATH", "scheduled", "removed"]
    lines: tuple[str, ...]


class UvToolError(ValueError):
    pass


def find_uv() -> Optional[str]:
    return shutil.which("uv")


def plugin_version(plugin_root: Path) -> str:
    try:
        return PluginManifest.model_validate_json((plugin_root / "plugin.json").read_text(encoding="utf-8-sig")).version
    except ValueError as error:
        raise UvToolError(str(error)) from error


def _installed_tool(uv: str, *, extras: Literal["optional", "required"] | None = None, updating: bool = False) -> str | None:
    # uv can report argument errors before applying --color.
    result = run_command(uv, ["tool", "list", *(["--show-extras"] if extras else []), "--color", "never"], env=launch_environment() | {"NO_COLOR": "1"})
    if result.exit_code != 0:
        if extras is None:
            if updating:
                raise UvToolError(f"Could not list installed uv tools (exit {result.exit_code}). Check uv and retry.")
            return None
        if result.exit_code == 2 and result.error.partition("\n")[0].rstrip() == "error: unexpected argument '--show-extras' found":
            if extras == "required":
                raise UvToolError("Teams setup needs a newer uv. Update uv with `uv self update` or your package manager, then try again.")
            # Legion only enables Teams with a uv that can report installed extras.
            return None
        raise UvToolError("Could not check installed Legion extras. Use a uv version that supports `uv tool list --show-extras`.")
    for line in result.output.splitlines():
        words = line.split()
        if len(words) > 1 and words[0] == TOOL and words[1].startswith("v"):
            return line
    return None


# The version of the installed legion tool, or None when uv lists none.
def installed_version(uv: str, *, updating: bool = False) -> Optional[str]:
    line = _installed_tool(uv, updating=updating)
    return line.split()[1].removeprefix("v") if line else None


# Read uv's selection from its tool environment, including for callers outside the tool.
def installed_teams(uv: str, *, require_support: bool = False) -> bool:
    line = _installed_tool(uv, extras="required" if require_support else "optional") or ""
    extras = line.partition(" [extras: ")[2].partition("]")[0]
    return any(extra.strip() == "teams" for extra in extras.split(","))


def bin_directory(uv: str) -> Optional[Path]:
    result = run_command(uv, ["tool", "dir", "--bin"])
    return Path(result.output.strip()) if result.exit_code == 0 and result.output.strip() else None


def path_missing(uv: str) -> bool:
    folder = bin_directory(uv)
    return folder is not None and not path_contains(_saved_path(), folder)


def _saved_path() -> str:
    if sys.platform == "win32":
        return os.pathsep.join(_user_path.persistent_folders())
    return os.environ.get("LEGION_BOOTSTRAP_PATH", os.environ.get("PATH", ""))


# The lock file's exact versions, written into a folder of its own, which the caller removes.
def _write_constraints(uv: str, plugin_root: Path, *, updating: bool = False, teams: bool = False) -> Path:
    folder = Path(tempfile.mkdtemp(prefix="legion-constraints-"))
    try:
        (folder / "constraints.txt").write_text(export_constraints(plugin_root, uv, teams=teams), encoding="utf-8")
    except CommandTimeoutError:
        shutil.rmtree(folder, ignore_errors=True)
        raise
    except (RuntimeError, OSError) as error:
        shutil.rmtree(folder, ignore_errors=True)
        if updating:
            if isinstance(error, RuntimeError):
                raise UvToolError("Could not export the locked dependencies. Check that uv can read the plugin's lockfile and retry.") from None
            raise UvToolError(f"Could not prepare the locked dependencies ({error.strerror or type(error).__name__}).") from None
        raise UvToolError(str(error)) from error
    return folder


# True when this process runs from the legion tool itself, whose files uv is about to replace.
def running_from_tool(uv: str) -> bool:
    result = run_command(uv, ["tool", "dir"])
    return result.exit_code == 0 and bool(result.output.strip()) and same_path(resolve_directory(Path(sys.prefix)), resolve_directory(Path(result.output.strip()) / TOOL))


def dispatch_stop_warnings(home: Path) -> list[str]:
    try:
        reconcile(home)
        return [
            f"Warning: dispatch {row.id} ({row.account}, started {row.started or 'pending'}) will be stopped and force-ended "
            f"if it is still running after {_stop_event.WAIT_SECONDS:g} seconds. "
            f"In the Guardian session for the dispatch's repository, run {COLLECT_COMMAND} {row.id} before reusing its worktree."
            for row in read_dispatches(home, include_update_stopped=True)
            if row.state != "stopped" or _dispatch_runner(row) is not None
        ]
    except (DispatchError, ValueError, psutil.Error) as error:
        raise UvToolError(str(error)) from error


def require_no_active_dispatches(home: Path) -> None:
    try:
        reconcile(home)
        active = read_dispatches(home)
        _require_container_cleanup(home)
    except (DispatchError, ValueError) as error:
        raise UvToolError(str(error)) from error
    if active:
        ids = ", ".join(row.id for row in active)
        raise UvToolError(f"uninstall refused while there are active dispatches: {ids}; let them finish and try again")


def _require_container_cleanup(home: Path) -> None:
    pending = pending_containers(home)
    if pending:
        ids = ", ".join(row["id"] for row in pending)
        hint = FORGET_CONTAINER_HINT.format(id="<dispatch-id>")
        raise UvToolError(f"Contained container cleanup is pending for dispatches {ids}. Retry shortly if startup is still in progress or bring the same Docker engine online. Otherwise, {hint}.")


# Raise the stop event in order with dispatch admission, then wait for processes to exit.
def stop_running(home: Path, *, updating: bool = False, removing: bool = False) -> None:
    if not owner_path_safe(_stop_event.stop_path(home), home):
        raise UvToolError("The legion stop file path contains a link; resolve it before continuing")
    stopping = False
    try:
        with dispatch_lock(home) if updating or removing else nullcontext():
            if removing:
                require_no_active_dispatches(home)
            if updating:
                reconcile(home)
            runners = tuple(runner for _, runner in _dispatch_runners(home)) if updating else ()
            stopping = True
            remaining = set(_stop_event.stop_all(home, timeout=_stop_event.WAIT_SECONDS, updating=updating, runners=runners))
            dispatch_survivors: dict[int, str] = {}
            if updating:
                dispatch_survivors = _force_stop_dispatches(home)
                remaining.update(dispatch_survivors)
                remaining = {pid for pid in remaining if _pid_still_running(pid)}
                reconcile(home, after_update_stop=True)
                _require_container_cleanup(home)
        if remaining:
            ids = ", ".join(f"{pid} (dispatch {dispatch_survivors[pid]})" if pid in dispatch_survivors else str(pid) for pid in sorted(remaining))
            raise UvToolError(f"legion is still running after {_stop_event.WAIT_SECONDS:g} seconds (process {ids}); close those sessions and run the command again")
    except (DispatchError, psutil.Error) as error:
        if stopping:
            _stop_event.clear_stop(home)
        raise UvToolError(str(error)) from error
    except BaseException:
        if stopping:
            _stop_event.clear_stop(home)
        raise


def _pid_still_running(pid: int) -> bool:
    with suppress(psutil.NoSuchProcess):
        return _stop_event.still_running(psutil.Process(pid))
    return False


def _dispatch_runner(row: Dispatch) -> psutil.Process | None:
    if row.runner_pid is None or row.runner_started is None:
        return None
    with suppress(psutil.NoSuchProcess):
        runner = psutil.Process(row.runner_pid)
        if runner.create_time() == row.runner_started and _stop_event.still_running(runner):
            return runner
    return None


def _dispatch_runners(home: Path) -> Iterator[tuple[Dispatch, psutil.Process]]:
    for row in read_dispatches(home, include_update_stopped=True):
        if (runner := _dispatch_runner(row)) is not None:
            yield row, runner


def _force_stop_dispatches(home: Path) -> dict[int, str]:
    caller = os.getpid()
    protected = {caller, *(process.pid for process in _process.ancestors(caller))}
    remaining = {}
    for row, runner in _dispatch_runners(home):
        if runner.pid in protected:
            remaining[runner.pid] = row.id
            continue
        # Record the stop before signalling so the runner cannot overwrite the outcome.
        record_update_stop(home, row)
        with suppress(psutil.AccessDenied, psutil.NoSuchProcess):
            _process.end_tree(runner)
        if _stop_event.still_running(runner):
            remaining[runner.pid] = row.id
    return remaining


def _hand_over(home: Path, command: list[str], cleanup: list[Path], purge: list[Path], receipt: tuple[Path, str] | None = None, *, update_version: str | None = None) -> None:
    log = home / HANDOVER_LOG
    if not owner_path_safe(log, home):
        if command:
            raise UvToolError("The uv tool log path contains a link; resolve it before continuing")
        # A cleanup-only purge can remove the link without writing through it.
        _handover.start(command, cleanup, purge=purge, log=None)
        return
    if purge and log.parent not in purge and log.parent.parent not in purge:
        # Keeping the hub can leave a new log directory outside the original purge list.
        purge = [*purge, log.parent]
    _handover.start(command, cleanup, purge=purge, log=log, receipt=receipt, update_version=update_version)


def handover_failure(home: Path) -> str | None:
    log = home / HANDOVER_LOG
    if not owner_path_safe(log, home):
        return None
    try:
        with log.open("rb") as stream:
            stream.seek(max(0, os.fstat(stream.fileno()).st_size - 4096))
            if any(line.startswith(_handover.FAILURE_PREFIX.encode("ascii")) for line in stream.read(4096).splitlines()):
                return f"Legion handover failed. See {log} for details."
    except OSError:
        pass
    return None


def _has_bootstrap_path() -> bool:
    return sys.platform != "win32" and "LEGION_BOOTSTRAP_PATH" in os.environ


def reachable() -> bool:
    if _has_bootstrap_path():
        return shutil.which(TOOL, path=_saved_path()) is not None
    return shutil.which(TOOL, path=launch_environment().get("PATH", "")) is not None or (sys.platform == "win32" and shutil.which(TOOL, path=_saved_path()) is not None)


def path_repair_needed(uv: str) -> bool:
    return not reachable() and path_missing(uv)


def _path_result(uv: str, *, update_shell: bool) -> str | None:
    if update_shell and path_missing(uv):
        env = launch_environment() | {"PATH": _saved_path()} if _has_bootstrap_path() else None
        run_command(uv, ["tool", "update-shell"], env=env)
    if reachable():
        return None
    folder = bin_directory(uv)
    return f"Open a new terminal. If legion is still unavailable, add {folder or "uv's tool folder"} to your PATH."


def replacement_needed(version: str, existing: str | None, home: Path, receipt: str | None) -> bool:
    if existing != version:
        return True
    if receipt is None:
        return False
    path = home / SOURCE_RECEIPT
    return not owner_path_safe(path, home) or not path.is_file() or path.read_text(encoding="utf-8") != receipt


def _check_install_home(home: Path) -> None:
    if not owner_path_safe(home / ".legion", home):
        raise _settings_io.SettingsError("The legion folder contains a link; resolve it before installing")
    with _settings_io.writer(home, require_existing=False):
        if settings_path(home).is_file():
            _settings_io.load(home)


# Replaces legion with the plugin at `plugin_root`. A repeat only repairs PATH if needed and approved.
# The stop event precedes replacement. On Windows a helper waits for the running tool to exit
# before replacing it. `update_shell` also runs `uv tool update-shell`,
# which edits the owner's shell profile or user PATH: callers pass it only inside the owner's yes.
def install(
    plugin_root: Path,
    home: Path,
    dry_run: bool = False,
    update_shell: bool = False,
    *,
    updating: bool = False,
    progress: Callable[[str], None],
    receipt: str | None = None,
    teams: bool = False,
) -> Result:
    if not dry_run:
        _check_install_home(home)
    uv = find_uv()
    if uv is None:
        if dry_run:
            return Result("previewed", (UV_MISSING,))
        raise UvToolError(UV_MISSING)
    version = plugin_version(plugin_root)
    if updating:
        progress("Checking whether the Legion command needs replacement...")
    existing = installed_version(uv, updating=updating)
    replacing = replacement_needed(version, existing, home, receipt)
    enabled_teams = (teams or (existing is not None and replacing)) and installed_teams(uv, require_support=teams)
    if not replacing and (not teams or enabled_teams):
        if update_shell and path_repair_needed(uv):
            if dry_run:
                return Result("previewed", (display_command([uv, "tool", "update-shell"]),))
            instruction = _path_result(uv, update_shell=True)
            if instruction:
                return Result("not on PATH", (f"legion command {version} is installed but not on PATH in this terminal. {instruction}",))
            return Result("on PATH", (f"legion command {version} is on PATH.",))
        return Result("already done", (f"skip: legion command {version} (already done)",))
    teams = teams or enabled_teams
    spec = f"{plugin_root}[mcp,teams]" if teams else f"{plugin_root}[mcp]"
    if dry_run:
        shell = [display_command([uv, "tool", "update-shell"])] if update_shell else []
        return Result("previewed", (STOP_NOTICE, display_command([uv, "tool", "install", spec, "--constraints", "<exported uv.lock>", "--reinstall"]), *shell))
    scheduled = _replace(uv, spec, home, plugin_root, version, updating, update_shell, progress, receipt, teams=teams)
    if scheduled:
        return Result("scheduled", (scheduled,))
    outcome = f"legion command {version} installed"
    instruction = _path_result(uv, update_shell=update_shell)
    if instruction:
        return Result("not on PATH", (f"legion command {version} is installed but not on PATH in this terminal. {instruction}",))
    return Result("installed", (outcome,))


def _replace(uv: str, spec: str, home: Path, plugin_root: Path, version: str, updating: bool, update_shell: bool, progress: Callable[[str], None], receipt: str | None, *, teams: bool) -> str | None:
    detached = sys.platform == "win32" and running_from_tool(uv)
    progress("Waiting for running Legion sessions to exit...")
    stop_running(home, updating=updating)
    folder: Optional[Path] = None
    handed_over = False
    try:
        progress(f"Preparing dependencies for Legion {version}..." if updating else f"Preparing locked dependencies for legion {version}...")
        folder = _write_constraints(uv, plugin_root, updating=updating, teams=teams)
        command = [uv, "tool", "install", spec, "--constraints", str(folder / "constraints.txt"), "--reinstall"]
        source_file = home / SOURCE_RECEIPT
        if not owner_path_safe(source_file, home):
            raise UvToolError("The uv source receipt path contains a link; resolve it before installing")
        if detached:
            source_file.unlink(missing_ok=True)
            if update_shell and path_missing(uv):
                run_command(uv, ["tool", "update-shell"])
            cleanup = [folder, _stop_event.stop_path(home)]
            _hand_over(home, command, cleanup, [], (source_file, receipt) if receipt else None, update_version=version if updating else None)
            handed_over = True
            if updating:
                return f"Legion command replacement scheduled. Check {home / HANDOVER_LOG} before restarting."
            return f"legion command {version} replacement scheduled. Check the result in {home / HANDOVER_LOG}."
        progress(f"Installing Legion {version}..." if updating else f"Installing legion {version} with uv...")
        source_file.unlink(missing_ok=True)
        exit_code = run_command(uv, command[1:]).exit_code if updating else _run_install(uv, command[1:], progress)
        if exit_code:
            raise UvToolError(f"uv tool install exited {exit_code}")
        if receipt is not None:
            source_file.write_text(receipt, encoding="utf-8")
    except CommandTimeoutError:
        raise UvToolError(f"timed out while preparing or installing Legion {version}") from None
    finally:
        if not handed_over:
            _stop_event.clear_stop(home)
            if folder is not None:
                shutil.rmtree(folder, ignore_errors=True)
    return None


def _run_install(uv: str, arguments: list[str], progress: Callable[[str], None]) -> int:
    def report(line: str) -> None:
        if not (line.startswith("warning:") and "is not on your PATH" in line):
            progress(line)

    return run_command(uv, arguments, progress=report).exit_code


# Remove the tool and any approved folders after exit. The helper also lifts the stop event.
def uninstall(home: Path, dry_run: bool = False, *, stopped: bool = False, purge: list[Path] | None = None, progress: Callable[[str], None] | None = None) -> Result | None:
    uv = find_uv()
    command = [uv, "tool", "uninstall", TOOL] if uv is not None and installed_version(uv) is not None else []
    purge = purge or []
    if not (command or purge):
        return None
    if dry_run:
        return Result("previewed", (STOP_NOTICE, display_command(command))) if command else None
    if command and not stopped:
        stop_running(home)
        stopped = True
    if sys.platform != "win32":
        try:
            if command:
                if progress:
                    progress("Removing the legion command with uv...")
                result = run_command(command[0], command[1:], progress=progress)
                if result.exit_code:
                    raise UvToolError(f"uv tool uninstall exited {result.exit_code}")
                (home / SOURCE_RECEIPT).unlink(missing_ok=True)
            for path in purge:
                if progress:
                    progress(f"Removing {path}...")
                _handover.purge_folder(path)
        finally:
            if stopped:
                _stop_event.clear_stop(home)
        line = "legion command removed and Legion data purged." if command and purge else "legion command removed." if command else "Legion data purged."
        return Result("removed", (line,))

    try:
        _hand_over(home, command, [_stop_event.stop_path(home)] if stopped else [], purge)
    except BaseException:
        if stopped:
            _stop_event.clear_stop(home)
        raise
    if purge:
        line = "legion command removal scheduled, followed by Legion data removal." if command else "Legion folder removal scheduled."
        return Result("scheduled", (line,))
    return Result("scheduled", (f"legion command removal scheduled. Check the result in {home / HANDOVER_LOG}.",))
