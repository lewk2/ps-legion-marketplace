from collections.abc import Callable
from io import BufferedIOBase
from typing import IO

from legion.core._exchange_archive import MAX_REPORT_BYTES, PROGRESS_BYTES


class LineStream:
    def __init__(self, source: IO[bytes], consume: Callable[[bytes], None]) -> None:
        self.source = source
        self.consume = consume
        self.line: bytearray | None = bytearray()

    def copy(self, progress: IO[bytes] | None = None, *, final: bool = False) -> bool:
        # A pipe must deliver short lines as they arrive.
        read = self.source.read1 if isinstance(self.source, BufferedIOBase) else self.source.read
        while data := read(PROGRESS_BYTES):
            if progress is not None:
                progress.write(data)
            parts = data.split(b"\n")
            for index, part in enumerate(parts, start=1):
                if self.line is not None:
                    if len(self.line) + len(part) > MAX_REPORT_BYTES:
                        self.line = None
                    else:
                        self.line.extend(part)
                if index < len(parts):
                    self._emit(b"\n")
            # Let the named run service the other stream and poll the process.
            if not final:
                return True
        if final and (self.line is None or self.line):
            self._emit(b"")
        return False

    def _emit(self, ending: bytes) -> None:
        self.consume((b"[line exceeds stream limit]" if self.line is None else bytes(self.line)) + ending)
        self.line = bytearray()
