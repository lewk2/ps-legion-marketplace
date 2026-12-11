import stat
import tomllib
from pathlib import Path

from legion.core import _home
from legion.core._atomic_write import atomic_write_bytes
from legion.services.dispatch._security import SecurityError


def _config_contents(config: Path) -> bytes | None:
    if _home.is_reparse(config):
        raise SecurityError("Replace the linked Codex config.toml with a regular file")
    try:
        info = config.lstat()
    except FileNotFoundError:
        return None
    if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1:
        raise SecurityError("Use a regular, unshared file for Codex config.toml")
    return config.read_bytes()


def _file_store(folder: Path, *, prepare: bool) -> bool:
    config = folder / "config.toml"
    try:
        contents = _config_contents(config)
        if not contents:
            if prepare:
                atomic_write_bytes(config, b'cli_auth_credentials_store = "file"\n', verify=lambda: _config_contents(config) == contents)
            return False
        if tomllib.loads(contents.decode("utf-8")).get("cli_auth_credentials_store") != "file":
            raise SecurityError(f'Set cli_auth_credentials_store = "file" at the top level of {config}')
        return True
    except (OSError, ValueError):
        raise SecurityError("Use a readable, writable Codex config.toml with valid UTF-8 TOML") from None


def file_store_ready(folder: Path) -> bool:
    try:
        return _file_store(folder, prepare=False)
    except SecurityError:
        return False


def ensure_file_store(folder: Path) -> bool:
    return not _file_store(folder, prepare=True)
