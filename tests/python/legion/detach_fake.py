# Barrier-held runner, dispatcher and independent result collector.

import json
import os
import sqlite3
import sys
from contextlib import closing
from pathlib import Path

from legion.core._detach import DetachError, spawn_detached
from waiting import eventually


def wait_for(path: Path, seconds: int = 15) -> None:
    eventually(path.is_file, f"fixture file {path.name}", timeout=seconds)


def run(root: Path) -> None:
    assert Path.cwd() == root.resolve()
    assert "DETACH_HOST_ONLY" not in os.environ
    brief = sys.stdin.read()
    print(brief, end="", flush=True)
    print(os.environ["DETACH_TEST_VALUE"], file=sys.stderr, flush=True)
    (root / "ready").touch()
    wait_for(root / "release")
    with closing(sqlite3.connect(root / "runs.sqlite3")) as database, database:
        database.execute("CREATE TABLE run (state TEXT, code INTEGER)")
        database.execute("INSERT INTO run VALUES ('done', 0)")
    (root / "finished").touch()


def collect(root: Path) -> None:
    wait_for(root / "finished", 5)
    with closing(sqlite3.connect(root / "runs.sqlite3")) as database:
        print(json.dumps(database.execute("SELECT state, code FROM run").fetchone()))


def host(root: Path, case: str) -> None:
    pending = root / "host.pending"
    pending.write_text(str(os.getpid()), encoding="ascii")
    pending.replace(root / "host")
    if case.startswith("job-"):
        wait_for(root / "launch")
    command = [sys.executable, __file__, "runner", str(root)]
    environment = {**os.environ, "DETACH_TEST_VALUE": "detached log"}
    os.environ["DETACH_HOST_ONLY"] = "host"
    try:
        identity = spawn_detached(
            command,
            cwd=root,
            stdin=None if case == "stdio-eof" else root / "brief",
            stdout=root / "stdout",
            stderr=root / "stderr",
            environment=environment,
        )
    except DetachError as error:
        (root / "refused").write_text(str(error), encoding="utf-8")
    else:
        assert identity is not None
    (root / "launched").touch()
    if case not in ("parent-exit", "stdio-eof"):
        wait_for(root / "exit-host")
    elif case == "stdio-eof":
        sys.stdin.read()
    print("dispatcher stopped")


if __name__ == "__main__":
    role = sys.argv[1]
    root = Path(sys.argv[2])
    if role == "runner":
        run(root)
    elif role == "collect":
        collect(root)
    else:
        host(root, sys.argv[3])
