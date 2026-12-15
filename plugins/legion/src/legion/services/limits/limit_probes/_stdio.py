import io
import json
import re
import subprocess
import sys
import time
from collections.abc import (
    Callable,
    Iterator,
    Mapping,
    Sequence,
)
from contextlib import contextmanager, suppress
from decimal import Decimal
from pathlib import Path
from queue import Empty, SimpleQueue
from threading import Thread

from legion.core import _run
from legion.core._skill_limits import CLEANUP_SECONDS
from legion.services.limits._models import CheckFailure

MAX_REPLY = 256 * 1024


class ProbeError(Exception):
    def __init__(self, reason: CheckFailure) -> None:
        super().__init__(reason)
        self.reason: CheckFailure = reason


def _read_replies(source: io.FileIO, replies: SimpleQueue[bytes | None], framed: bool) -> None:
    try:
        with io.BufferedReader(source) as stream:
            remaining = MAX_REPLY
            while remaining > 0:
                line = stream.readline(remaining + 1)
                remaining -= len(line)
                if not line.endswith(b"\n") or remaining < 0:
                    break
                if framed:
                    match = re.fullmatch(rb"Content-Length: ([0-9]{1,6})\r\n", line, re.IGNORECASE)
                    if not match or stream.readline(3) != b"\r\n":
                        break
                    size = int(match[1])
                    if not 0 < size <= remaining - 2:
                        break
                    line = stream.read(size)
                    if len(line) != size:
                        break
                    remaining -= size + 2
                replies.put(line)
    except (OSError, ValueError):
        pass
    finally:
        replies.put(None)


class Stdio:
    def __init__(self, sink: io.FileIO, replies: SimpleQueue[bytes | None], exchange_deadline: float, framed: bool, stop_requested: Callable[[], bool] | None) -> None:
        self.sink = sink
        self.replies = replies
        self.deadline = exchange_deadline
        self.framed = framed
        self.stop_requested = stop_requested

    def send(self, message: dict[str, object]) -> None:
        if time.monotonic() >= self.deadline:
            raise ProbeError("check timed out")
        # Only the fixed, short control messages fit here; stdin is unbuffered.
        data = json.dumps(message, separators=(",", ":")).encode("utf-8")
        wire = f"Content-Length: {len(data)}\r\n\r\n".encode("ascii") + data if self.framed else data + b"\n"
        if self.sink.write(wire) != len(wire):
            raise ProbeError("could not send the probe request")

    def receive(self) -> dict[str, object]:
        while True:
            remaining = self.deadline - time.monotonic()
            if remaining <= 0:
                raise ProbeError("check timed out")
            if self.stop_requested is not None and self.stop_requested():
                raise ProbeError("check stopped")
            try:
                line = self.replies.get(timeout=min(0.1, remaining) if self.stop_requested is not None else remaining)
                break
            except Empty:
                continue
        if self.stop_requested is not None and self.stop_requested():
            raise ProbeError("check stopped")
        if time.monotonic() >= self.deadline:
            raise ProbeError("check timed out")
        if line is None:
            raise ProbeError("unreadable reply")
        try:
            value = json.loads(line, parse_float=Decimal)
        except (ArithmeticError, RecursionError, ValueError):
            raise ProbeError("unreadable reply") from None
        if not isinstance(value, dict):
            raise ProbeError("unreadable reply")
        return value


@contextmanager
def open_stdio(
    words: Sequence[str],
    env: Mapping[str, str],
    cwd: Path,
    deadline: float,
    *,
    framed: bool = False,
    wait_for_exit: bool = False,
    unreachable_exit_code: int | None = None,
    stop_requested: Callable[[], bool] | None = None,
) -> Iterator[Stdio]:
    exchange_deadline = deadline - CLEANUP_SECONDS
    if time.monotonic() >= exchange_deadline:
        raise ProbeError("check timed out")
    if stop_requested is not None and stop_requested():
        raise ProbeError("check stopped")
    windows = sys.platform == "win32"
    process = subprocess.Popen(
        _run._native_command(words[0], words[1:]),
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.DEVNULL,
        bufsize=0,
        cwd=cwd,
        env=env,
        start_new_session=not windows,
        creationflags=_run.hidden_creation_flags() | (_run._CREATE_SUSPENDED if windows else 0),
    )
    job = None
    reader = None
    try:
        if windows:
            job = _run._windows_job(process.pid)
        assert isinstance(process.stdin, io.FileIO)
        assert isinstance(process.stdout, io.FileIO)
        replies: SimpleQueue[bytes | None] = SimpleQueue()
        reader = Thread(target=_read_replies, args=(process.stdout, replies, framed), daemon=True)
        reader.start()
        yield Stdio(process.stdin, replies, exchange_deadline, framed, stop_requested)
    finally:
        try:
            try:
                if wait_for_exit and process.stdin is not None:
                    # Close input so the client can exit before the deadline.
                    process.stdin.close()
                    code = process.wait(timeout=max(0, deadline - time.monotonic() - CLEANUP_SECONDS / 2))
                    if code == unreachable_exit_code:
                        raise ProbeError("worker unreachable")
            finally:
                _run._kill_tree(process, job)
                process.wait(timeout=max(0, deadline - time.monotonic()))
        finally:
            if job:
                _run._close_job(job)
            if process.stdin is not None:
                with suppress(OSError):
                    process.stdin.close()
            if reader is not None:
                reader.join(timeout=max(0, deadline - time.monotonic()))
            if process.stdout is not None:
                process.stdout.close()
