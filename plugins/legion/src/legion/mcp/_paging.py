import json
import os
import re
import stat
import time
from collections.abc import Awaitable, Callable
from contextlib import suppress
from pathlib import Path
from typing import Annotated

from pydantic import BaseModel, Field

from legion.core._atomic_write import atomic_write_bytes
from legion.core._home import owner_path_safe, resolve_directory
from legion.core._pack import text_tag

PageNumber = Annotated[int, Field(ge=1)]
PageBudget = Annotated[int | None, Field(ge=0)]
_DIGEST = r"[0-9a-f]{64}"
_RESTART = "Page snapshot unavailable. Please read again from page 1."
_LIFETIME = 600
type Scope = list[str | bool | None]


class Page(BaseModel):
    text: str
    page: int
    pages: int
    tag: str
    next: str


async def paged[T](
    tool: str,
    produce: Callable[[], Awaitable[T]],
    *,
    home: Path,
    scope: Scope,
    page: int = 1,
    tag: str | None = None,
    max_tokens: int | None = None,
    complete: Callable[[str], Awaitable[None]] | None = None,
) -> T | Page:
    # Protected tools must authorize the caller and supply a launch scope before entering.
    home = resolve_directory(home)
    folder = home / ".legion/temp/pages"
    cutoff = time.time() - _LIFETIME
    if owner_path_safe(folder, home):
        with suppress(OSError):
            for entry in folder.iterdir():
                if re.fullmatch(rf"{_DIGEST}-{_DIGEST}", entry.name):
                    with suppress(OSError):
                        info = entry.lstat()
                        if stat.S_ISREG(info.st_mode) and info.st_mtime <= cutoff:
                            entry.unlink()
    tokens = 20_000 if max_tokens is None else max_tokens
    budget = 2 * max(1_000, tokens) if tokens else 0
    if tag is not None:
        rendered = _load(_path(home, tool, scope, budget, tag))
        pages = _split(rendered, budget)
    else:
        if page != 1:
            raise ValueError("tag is required after page 1")
        data = await produce()
        if not budget and complete is None:
            return data
        value = data.model_dump(mode="json", by_alias=True) if isinstance(data, BaseModel) else data
        rendered = value if isinstance(value, str) else json.dumps(value, ensure_ascii=False, indent=2)
        pages = _split(rendered, budget) if budget else [rendered]
        if len(pages) == 1:
            if complete is not None:
                await complete(text_tag(rendered))
            return data
        tag = text_tag(rendered)
        _save(_path(home, tool, scope, budget, tag), rendered.encode())
    if page > len(pages):
        raise ValueError("page is out of range")
    if page == len(pages) and complete is not None:
        await complete(tag)
    next_page = f"Call {tool} with page {page + 1}, tag {tag} and max_tokens {tokens}. Repeat the other arguments." if page < len(pages) else ""
    return Page(text=pages[page - 1], page=page, pages=len(pages), tag=tag, next=next_page)


def _split(rendered: str, budget: int) -> list[str]:
    pages: list[str] = []
    start = end = 0
    for line in rendered.splitlines(keepends=True):
        if end > start and end - start + len(line) > budget:
            pages.append(rendered[start:end])
            start = end
        end += len(line)
    pages.append(rendered[start:])
    return pages


def _path(home: Path, tool: str, scope: Scope, budget: int, tag: str) -> Path:
    if not re.fullmatch(_DIGEST, tag):
        raise ValueError(_RESTART)
    operation = text_tag(f"{tool}\0{json.dumps(scope)}\0{budget}")
    path = home / ".legion/temp/pages" / f"{operation}-{tag}"
    if not owner_path_safe(path, home):
        raise ValueError("unsafe page snapshot path")
    return path


def _load(path: Path) -> str:
    with suppress(FileNotFoundError):
        info = path.lstat()
        if stat.S_ISREG(info.st_mode) and info.st_mtime > time.time() - _LIFETIME:
            return path.read_bytes().decode()
    raise ValueError(_RESTART)


def _save(path: Path, data: bytes) -> None:
    if path.is_file():
        os.utime(path)
    else:
        atomic_write_bytes(path, data, keep_mode=False)
