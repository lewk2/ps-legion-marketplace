# Where legion keeps its files in the owner's home; status, limits and the inbox share this layout.

import hashlib
import os
import re
import stat
import sys
from collections.abc import Callable
from pathlib import Path
from typing import Optional

if sys.platform == "win32":
    import ctypes
    from ctypes import wintypes


# A repository counts as set up for Legion when these files exist under .legion.
REQUIRED_FILES = (
    "configuration/project.json",
    "configuration/workflow.md",
    "scripts/index.md",
)


# An explicit home wins, then the home the session was launched with.
def selected_home(home: Optional[Path]) -> Optional[Path]:
    if home is not None:
        return full_path(home)
    launched = os.environ.get("LEGION_HOME")
    return full_path(Path(launched)) if launched else None


# No selected home means the owner's real home.
def legion_home(home: Optional[Path]) -> Path:
    return home if home is not None else Path.home()


def settings_path(home: Path) -> Path:
    return home / ".legion" / "configuration" / "personalisation.json"


def repository_notes_path(home: Path, repo: Path) -> Path:
    return home / ".legion" / "repos" / repo_key(repo) / "notes.md"


def container_locks(home: Path) -> Path:
    return settings_path(home).parent / "containers"


def footprint_index(home: Path) -> Path:
    return home / ".legion" / "footprints.json"


def full_path(path: Path) -> Path:
    # Link resolution would hide a linked component before the safety walk sees it.
    return Path(os.path.normpath(path.absolute()))


def resolve_directory(path: Path) -> Path:
    return full_path(path).resolve(strict=False)


def repo_key(repo: Path) -> str:
    identity = os.path.normcase(str(resolve_directory(repo)))
    folder = Path(identity.rstrip("/\\")).name
    folder = re.sub(r"[^a-zA-Z0-9_-]", "-", folder)[:48] or "repo"
    digest = hashlib.sha256(identity.encode("utf-8")).hexdigest()[:12]
    return f"{folder}-{digest}"


# The session folder may be below the repository root; the nearest .legion/state or .git marks the root.
def find_repo_root(folder: Path) -> Path:
    for candidate in (folder, *folder.parents):
        if (candidate / ".legion" / "state").exists() or (candidate / ".git").exists():
            return candidate
    return folder


def is_reparse(path: Path) -> bool:
    # Hand-built, reason: other reparse types beyond symlinks and junctions must be refused, as PowerShell does.
    try:
        info = path.lstat()
    except FileNotFoundError:
        return False
    except OSError:
        return True
    return is_reparse_stat(info)


def is_reparse_stat(info: os.stat_result) -> bool:
    return stat.S_ISLNK(info.st_mode) or bool(getattr(info, "st_file_attributes", 0) & getattr(stat, "FILE_ATTRIBUTE_REPARSE_POINT", 0))


def tree_has_reparse(path: Path) -> bool:
    # os.walk reports unreadable descendants; rglob can silently omit them during a deletion check.
    failed = False

    def on_error(_error: OSError) -> None:
        nonlocal failed
        failed = True

    for root, folders, files in os.walk(path, followlinks=False, onerror=on_error):
        if any(is_reparse(Path(root) / name) for name in folders + files):
            return True
    return failed


def same_path(left: Path, right: Path) -> bool:
    return os.path.normcase(str(left)) == os.path.normcase(str(right))


def path_contains(value: str, folder: Path, *, separator: str = os.pathsep) -> bool:
    target = resolve_directory(folder)
    for entry in value.split(separator):
        expanded = os.path.expandvars(entry.strip().strip('"')) if os.name == "nt" else entry
        if expanded and same_path(resolve_directory(Path(expanded)), target):
            return True
    return False


def is_under(path: Path, root: Path, allow_equal: bool = False) -> bool:
    candidate, base = full_path(path), full_path(root)
    if same_path(candidate, base):
        return allow_equal
    try:
        return same_path(Path(os.path.commonpath([candidate, base])), base)
    except ValueError:
        return False


# Hand-built, reason: check every lexical path component with is_reparse before a link can hide it.
def owner_path_safe(path: Path, stop_root: Path) -> bool:
    current, root = full_path(path), full_path(stop_root)
    if not is_under(current, root, allow_equal=True):
        raise ValueError("Path is outside the link-walk stop root")
    while not same_path(current, root):
        if is_reparse(current):
            return False
        current = current.parent
    return True


# An rmtree error handler for Windows read-only directories and regular files.
def unlink_readonly(root: Path, function: Callable[..., object], name: str, error: BaseException, *, allow_shared: bool = False) -> None:
    path = Path(name)
    if os.name != "nt" or function not in (os.unlink, os.rmdir) or not isinstance(error, PermissionError) or not owner_path_safe(path, root):
        raise error
    info = path.lstat()
    if is_reparse_stat(info):
        raise error
    if function is os.rmdir:
        if not stat.S_ISDIR(info.st_mode) or not info.st_file_attributes & stat.FILE_ATTRIBUTE_READONLY:
            raise error
    else:
        if not stat.S_ISREG(info.st_mode):
            raise error
        if info.st_nlink != 1:
            if not allow_shared or not info.st_file_attributes & stat.FILE_ATTRIBUTE_READONLY:
                raise error
            _unlink_shared_readonly(path)
            return
    path.chmod(stat.S_IWRITE)
    function(path)


def _unlink_shared_readonly(path: Path) -> None:
    if sys.platform != "win32":
        raise NotImplementedError("Read-only hardlink deletion requires Windows")

    # Remove this name without changing the read-only attribute shared by the other names.
    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel.CreateFileW.argtypes = (wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD, wintypes.LPVOID, wintypes.DWORD, wintypes.DWORD, wintypes.HANDLE)
    kernel.CreateFileW.restype = wintypes.HANDLE
    kernel.SetFileInformationByHandle.argtypes = (wintypes.HANDLE, ctypes.c_int, wintypes.LPVOID, wintypes.DWORD)
    kernel.CloseHandle.argtypes = (wintypes.HANDLE,)
    delete_access, share_all, open_existing, open_reparse_point = 0x10000, 7, 3, 0x00200000
    handle = kernel.CreateFileW(str(path), delete_access, share_all, None, open_existing, open_reparse_point, None)
    invalid_handle = ctypes.c_void_p(-1).value
    try:
        if handle != invalid_handle:
            disposition_info_ex = 21
            delete, posix_semantics, ignore_readonly = 0x01, 0x02, 0x10
            flags = wintypes.DWORD(delete | posix_semantics | ignore_readonly)
            if kernel.SetFileInformationByHandle(handle, disposition_info_ex, ctypes.byref(flags), ctypes.sizeof(flags)):
                return
        code = ctypes.get_last_error()
        raise OSError(0, ctypes.FormatError(code).strip(), str(path), code)
    finally:
        if handle != invalid_handle:
            kernel.CloseHandle(handle)


def link_refusal(path: Path) -> str:
    return f"{path} contains a link; use a real path"


# Registrations of running legion processes and the stop file that ends them (see _stop_event).
def run_folder(home: Path) -> Path:
    return home / ".legion" / "run"


class LinkedGuardiansLockError(ValueError):
    pass


def guardians_lock(home: Path) -> Path:
    lock = run_folder(home) / "guardians.lock"
    if not owner_path_safe(lock, home):
        raise LinkedGuardiansLockError("guardians.lock is linked; use a real file and folder")
    return lock


def dispatch_journal(home: Path) -> Path:
    journal = home / ".legion" / "dispatch.sqlite3"
    if not owner_path_safe(journal, home):
        raise ValueError("dispatch.sqlite3 is linked; use a real file and folder")
    return journal


def check_guardian_id(guardian: str) -> None:
    # Match the account ID pattern without pulling settings dependencies into the session hook.
    pattern = r"[a-z][a-z0-9-]*"
    if not re.fullmatch(pattern, guardian):
        raise ValueError(f"Guardian id {guardian!r} must match ^{pattern}$")


def handoff_path(repo: Path, guardian: str) -> Path:
    check_guardian_id(guardian)
    return repo / ".legion" / "state" / "handoff" / f"{guardian}.md"


def guardians_folder(home: Path) -> Path:
    folder = home / ".legion" / "guardians"
    if not owner_path_safe(folder, home):
        raise ValueError("guardians is a link; use a real folder")
    return folder


def guardian_profile(home: Path, guardian: str) -> Path:
    check_guardian_id(guardian)
    profile = guardians_folder(home) / guardian / "profile.md"
    if not owner_path_safe(profile, home):
        raise ValueError(f"{guardian}/profile.md is linked; use a real Guardian folder and profile")
    return profile


# Return valid Guardian IDs and issues with individual records.
def scan_guardians(home: Path) -> tuple[list[str], list[str]]:
    try:
        entries = sorted(guardians_folder(home).iterdir())
    except FileNotFoundError:
        return [], []
    guardians: list[str] = []
    issues: list[str] = []
    for entry in entries:
        try:
            if not is_reparse(entry) and not entry.is_dir():
                continue
            if guardian_profile(home, entry.name).is_file():
                guardians.append(entry.name)
            else:
                issues.append(f"{entry.name}/profile.md is missing")
        except (OSError, ValueError) as error:
            issues.append(str(error))
    return guardians, issues


def create_guardian(home: Path, guardian: str, text: str) -> Path:
    profile = guardian_profile(home, guardian)
    profile.parent.parent.mkdir(parents=True, exist_ok=True)
    try:
        profile.parent.mkdir()
    except FileExistsError:
        raise ValueError(f"{guardian} already exists") from None
    with profile.open("x", encoding="utf-8", newline="\n") as stream:
        stream.write(text)
    return profile


def update_cache_path(home: Path) -> Path:
    return home / ".legion" / "temp" / "update.json"


def inbox_root(home: Path) -> Path:
    return home / ".legion" / "inbox"


def message_folder(home: Path, guardian: str, channel: str) -> Path:
    check_guardian_id(guardian)
    check_guardian_id(channel)
    return home / ".legion" / "messages" / guardian / channel


def channel_folder(folder: str, channel: str, home: Path) -> Path:
    return full_path(home) / ".legion" / folder / channel


# '~/' or '~\' at the start means the legion home root.
def home_path(path: str, home: Path) -> Path:
    return home / path[2:] if path.startswith(("~/", "~\\")) else Path(path)
