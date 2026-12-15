# Load limits and display data from the selected packaged tool skill.

from collections.abc import Callable, Iterable, Sequence
from functools import cache
from importlib.util import module_from_spec, spec_from_file_location
from pathlib import Path
from types import ModuleType
from typing import IO, Protocol, Self

from legion.core._limit_hit import Hit
from legion.core._plugin import (
    UPDATE_PLUGIN,
    PackagedToolsError,
    packaged_skills,
    tool_file,
)


PROBE_SECONDS = 30
CLEANUP_SECONDS = 0.2


@cache
def _load_script(script: Path) -> ModuleType:
    spec = spec_from_file_location(f"{script.parent.name}_{script.stem}", script)
    if spec is None or spec.loader is None:
        raise PackagedToolsError(UPDATE_PLUGIN)
    module = module_from_spec(spec)
    try:
        spec.loader.exec_module(module)
    except (OSError, SyntaxError, ImportError, AttributeError):
        raise PackagedToolsError(UPDATE_PLUGIN) from None
    return module


def load_skill(tool: str, script: str, *names: str) -> ModuleType:
    module = _load_script(tool_file(tool, script))
    if not all(hasattr(module, name) for name in names):
        raise PackagedToolsError(UPDATE_PLUGIN)
    return module


def load_limits(tool: str, *names: str) -> ModuleType:
    return load_skill(tool, "limits.py", *names)


class OutputReader(Protocol):
    result: str | None
    session_id: str | None

    def __init__(self, on_hit: Callable[[Hit], None] | None = None) -> None: ...
    @classmethod
    def for_arguments(cls, arguments: Sequence[str]) -> Self | None: ...
    def read(self, stream: Iterable[bytes], sink: IO[bytes] | None = None) -> None: ...


def load_output_stream(tool: str) -> type[OutputReader] | None:
    script = getattr(load_limits(tool), "OUTPUT_STREAM", None)
    return load_skill(tool, script, "OutputStream").OutputStream if script is not None else None


def tool_label(tool: str, *, full: bool = False) -> str:
    if tool not in packaged_skills():
        return tool
    name = "TITLE" if full else "LABEL"
    return getattr(load_limits(tool, name), name)
