import hashlib
import json
import tempfile
from pathlib import Path

from filelock import FileLock


def _lock_path(path: Path) -> Path:
    # One lock per log, kept in the temp folder so POSIX lock files never land beside the logs tests inspect.
    digest = hashlib.sha256(str(path.resolve()).encode("utf-8")).hexdigest()[:16]
    return Path(tempfile.gettempdir()) / f"legion-fake-log-{digest}.lock"


def append_json_line(path: Path, record: object) -> None:
    line = json.dumps(record) + "\n"
    # Keep the lock through close, when the buffered append reaches the file.
    with FileLock(_lock_path(path)), path.open("a", encoding="utf-8") as log:
        log.write(line)
