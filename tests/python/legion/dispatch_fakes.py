# Reserve a dispatch the way admission will: every field the request record carries.
import builtins
import os
import subprocess
import sys
import time
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from threading import Event
from typing import Any
from unittest.mock import patch

from legion.cli import main
from legion.services.dispatch import _journal


JOURNAL_INTENT = "Keep run history visible. Record the dispatch in the journal."


# This fragment runs in the fake member, which imports only the standard library.
MEMBER_INBOX_RECORD = (
    'record["inbox"] = os.environ.get("LEGION_INBOX")\n'
    'if record["inbox"] is not None:\n'
    '    inbox = Path(record["inbox"])\n'
    '    record["inbox_mode"] = stat.S_IMODE(inbox.stat().st_mode)\n'
    '    record["inbox_files"] = {file.name: [file.read_bytes().hex(), bool(file.stat().st_mode & stat.S_IWRITE)] for file in inbox.iterdir()}\n'
)


def reserve(
    home: Path,
    id: str = "task-1",
    *,
    account: str = "claude-a",
    tool: str = "claude",
    model: str | None = None,
    repo: Path | None = None,
    expected: int | None = None,
    launch_id: str = "",
    requested_at: float | None = None,
    claim_seconds: float = 60,
    launch: dict[str, object] | None = None,
    streams: dict[str, str] | None = None,
) -> bool:
    worktree = home / "wt"
    temp = worktree / ".legion" / "temp"
    return _journal.reserve(
        home,
        id,
        repo=str(repo if repo is not None else home / "repo"),
        worktree=str(worktree),
        worktree_key="wt",
        brief=str(temp / "brief.md"),
        task="Task 4 · Journal",
        intent=JOURNAL_INTENT,
        report=str(temp / "report.md"),
        stdout=str(temp / "report.md.stdout.md"),
        log=str(temp / "report.md.log"),
        fallback=str(temp / "report.md.last.md"),
        streams=streams,
        temp=str(temp),
        account=account,
        tool=tool,
        model=model,
        mode="build",
        caller="guardian-a",
        launch_id=launch_id,
        expected_minutes=expected,
        requested_at=requested_at,
        claim_seconds=claim_seconds,
        launch=launch,
    )


@contextmanager
def hold_attachment_open(source: Path) -> Iterator[Event]:
    copying, release = Event(), Event()
    real_open = builtins.open

    def open_source(path: Any, *args: Any, **kwargs: Any) -> Any:
        if path == source and not copying.is_set():
            copying.set()
            assert release.wait(45), "the test did not release the attachment source"
        return real_open(path, *args, **kwargs)

    with patch.object(builtins, "open", open_source):
        try:
            yield copying
        finally:
            release.set()


# Replace one external operation during real admission.
@contextmanager
def external_dispatch(action: str, value: str) -> Iterator[None]:
    real_run = subprocess.run
    real_popen = subprocess.Popen.__init__
    real_open = Path.open
    real_builtin_open = builtins.open

    def planner(command: list[str], **kwargs: Any) -> subprocess.CompletedProcess[Any]:
        if str(command[-1]).endswith("plan.py"):
            assert command[1:4] == ["-I", "-X", "utf8"]
            expected = {"SYSTEMROOT": os.environ["SYSTEMROOT"]} if sys.platform == "win32" and "SYSTEMROOT" in os.environ else {}
            assert kwargs["env"] == expected
            command = [*command[:-1], value]
        return real_run(command, **kwargs)

    def spawner(process: subprocess.Popen[Any], command: list[str], *args: Any, **kwargs: Any) -> None:
        if command[1:] == ["-I", "-m", "legion.core._detach"]:
            command = [sys.executable, "-I", "-c", f"import sys; sys.stdin.buffer.read(); print({value!r})"]
        real_popen(process, command, *args, **kwargs)

    def open_output(path: Path, mode: str = "r", *args: Any, **kwargs: Any) -> Any:
        if mode == "xb" and path == Path(value):
            raise FileExistsError(path)
        return real_open(path, mode, *args, **kwargs)

    def open_source(path: Any, *args: Any, **kwargs: Any) -> Any:
        if path == Path(value):
            if action == "deny-source":
                raise PermissionError(path)
            if action == "replace-source":
                path.with_suffix(".replacement").replace(path)
            if action == "slow-source":
                time.sleep(3.1)  # wait-ok: inject a slow read to exercise attachment progress reporting
        return real_builtin_open(path, *args, **kwargs)

    external = {
        "planner": patch.object(subprocess, "run", planner),
        "spawner": patch.object(subprocess.Popen, "__init__", spawner),
        "deny-open": patch.object(Path, "open", open_output),
        "deny-source": patch.object(builtins, "open", open_source),
        "replace-source": patch.object(builtins, "open", open_source),
        "slow-source": patch.object(builtins, "open", open_source),
    }
    with external[action]:
        yield


if __name__ == "__main__":
    with external_dispatch(sys.argv[2], sys.argv[3]):
        main(["--home", sys.argv[1], "mcp"])
