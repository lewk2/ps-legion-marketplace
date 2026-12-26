import json
import os
import sqlite3
import sys
from collections.abc import Iterator
from contextlib import closing, contextmanager
from dataclasses import dataclass
from pathlib import Path
from time import time

from keyring.backend import KeyringBackend

from . import ProgramError

if sys.platform == "win32":
    from keyring.backends.Windows import WinVaultKeyring as SystemBackend
elif sys.platform == "darwin":
    from keyring.backends.macOS import Keyring as SystemBackend
else:
    from keyring.backends.SecretService import Keyring as SystemBackend


def settings_path() -> Path:
    if sys.platform == "win32":
        folder = Path(os.environ["APPDATA"])
    elif sys.platform == "darwin":
        folder = Path.home() / "Library" / "Application Support"
    else:
        folder = Path(os.environ.get("XDG_CONFIG_HOME") or Path.home() / ".config")
    return folder / "legion-teams" / "settings.db"


@contextmanager
def safe() -> Iterator[KeyringBackend]:
    # Automatic backend selection can choose a plaintext keyring plugin.
    try:
        yield SystemBackend()
    except Exception:
        raise ProgramError("The system keyring is unavailable or locked.") from None


ENTRY = ("Legion Teams", "personal")


@dataclass(frozen=True)
class Settings:
    address: str
    writer: str
    chat: str


def secrets() -> dict[str, str] | None:
    with safe() as backend:
        saved = backend.get_password(*ENTRY)
    return json.loads(saved) if saved else None


@contextmanager
def database(path: Path) -> Iterator[sqlite3.Connection]:
    # One foreground program owns the chat and its delivery records.
    with closing(sqlite3.connect(path, timeout=0, autocommit=True)) as db:
        db.execute("PRAGMA locking_mode=EXCLUSIVE")
        db.execute("BEGIN EXCLUSIVE")
        db.execute("COMMIT")
        yield db


def save(path: Path, settings: Settings, keys: dict[str, str]) -> None:
    path.parent.mkdir(parents=True, mode=0o700, exist_ok=True)
    path.touch(mode=0o600, exist_ok=False)
    try:
        with database(path) as db:
            db.execute("CREATE TABLE settings(address TEXT, writer TEXT, chat TEXT)")
            db.execute("INSERT INTO settings VALUES (?, ?, ?)", (settings.address, settings.writer, settings.chat))
            db.execute("CREATE TABLE sending(entry TEXT PRIMARY KEY)")
            db.execute("CREATE TABLE answered(activity TEXT, reason TEXT, at REAL, PRIMARY KEY(activity, reason))")
        with safe() as backend:
            backend.set_password(*ENTRY, json.dumps(keys))
    except Exception:
        path.unlink()
        raise


def forget(path: Path) -> None:
    if input("Remove this pairing and its saved credentials? Type yes to remove them. ").strip() != "yes":
        print("Nothing removed.")
        return
    if path.exists():
        with database(path):
            remove_secrets()
        path.unlink()
    else:
        remove_secrets()
    print("Local pairing and credentials removed.")


def remove_secrets() -> None:
    with safe() as backend:
        if backend.get_password(*ENTRY) is not None:
            backend.delete_password(*ENTRY)


def first_answer(db: sqlite3.Connection, activity: str, reason: str) -> bool:
    # Keep IDs for the same three days as Post. Never store message text.
    now = time()
    db.execute("DELETE FROM answered WHERE at < ?", (now - 3 * 86400,))
    return db.execute("INSERT OR IGNORE INTO answered VALUES (?, ?, ?)", (activity, reason, now)).rowcount == 1
