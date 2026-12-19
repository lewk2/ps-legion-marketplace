import hashlib
import os
import time
from pathlib import Path

import anyio
import pytest

from legion.mcp._paging import Page, paged


def read_page(home: Path, rendered: str | None = None, *, tool: str = "goals", scope: str = "", page: int = 1, tag: str | None = None, max_tokens: int | None = 1) -> str | Page:
    async def produce() -> str:
        assert rendered is not None, "A continuation must use its snapshot"
        return rendered

    async def read() -> str | Page:
        return await paged(tool, produce, home=home, scope=[scope], page=page, tag=tag, max_tokens=max_tokens)

    return anyio.run(read)


@pytest.mark.parametrize("budget", [0, 5_000, None])
def test_continuation_requires_the_original_budget(tmp_path: Path, budget: int | None) -> None:
    first = read_page(tmp_path, "A line of strategy text\n" * 2_000)
    assert isinstance(first, Page)
    with pytest.raises(ValueError, match="read again from page 1"):
        read_page(tmp_path, page=2, tag=first.tag, max_tokens=budget)
    same_budget = read_page(tmp_path, page=2, tag=first.tag, max_tokens=1_000)
    assert isinstance(same_budget, Page)
    assert same_budget.pages == first.pages


def test_unchanged_reread_renews_snapshot(tmp_path: Path) -> None:
    rendered = "a" * 1_999 + "\nsecond"
    first = read_page(tmp_path, rendered)
    assert isinstance(first, Page)
    (saved,) = (tmp_path / ".legion/temp/pages").iterdir()
    aged = time.time() - 590
    os.utime(saved, (aged, aged))
    assert read_page(tmp_path, rendered) == first
    assert saved.stat().st_mtime > aged + 580


@pytest.mark.parametrize(
    ("lines", "budget", "lengths"),
    [
        (["é" * 999 + "\r\n", "x" * 999 + "\n", "🦊"], 1, [1001, 1001]),
        (["é" * 1998 + "\r\n"], 1_000, []),
        (["short\n", "🦊" * 2_001 + "\n", "end"], 1_000, [6, 2002, 3]),
        (["🦊" * 40_001], 0, []),
        (["🦊" * 20_001 + "\n"] * 2, 25_000, []),
        ([], None, []),
    ],
)
def test_budget_preserves_rendered_lines(tmp_path: Path, lines: list[str], budget: int | None, lengths: list[int]) -> None:
    rendered = "".join(lines)
    first = read_page(tmp_path, rendered, max_tokens=budget)
    store = tmp_path / ".legion/temp/pages"
    if not lengths:
        assert first == rendered
        assert not store.exists()
        return
    assert isinstance(first, Page)
    assert first.tag == hashlib.sha256(rendered.encode("utf-8")).hexdigest()
    pages = [first]
    for number in range(2, first.pages + 1):
        part = read_page(tmp_path, page=number, tag=first.tag, max_tokens=budget)
        assert isinstance(part, Page)
        assert part.page == number
        pages.append(part)
    assert [len(page.text) for page in pages] == lengths
    assert "".join(page.text for page in pages) == rendered
    (saved,) = (path for path in store.rglob("*") if path.is_file())
    assert saved.read_bytes() == rendered.encode("utf-8")


def test_snapshot_lookup_and_expiry(tmp_path: Path) -> None:
    rendered = "a" * 1_999 + "\nsecond"
    first = read_page(tmp_path, rendered, scope="fixture")
    assert isinstance(first, Page)
    assert read_page(tmp_path, tag=first.tag, scope="fixture") == first
    for tag, tool in ((first.tag, "backlog"), ("0" * 64, "goals"), ("../pages", "goals")):
        with pytest.raises(ValueError, match="read again from page 1"):
            read_page(tmp_path, page=2, tag=tag, tool=tool, scope="fixture")
    with pytest.raises(ValueError, match="read again from page 1"):
        read_page(tmp_path, page=2, tag=first.tag, scope="other fixture")
    with pytest.raises(ValueError, match="tag is required"):
        read_page(tmp_path, page=2)
    with pytest.raises(ValueError, match="out of range"):
        read_page(tmp_path, page=3, tag=first.tag, scope="fixture")
    (saved,) = (path for path in (tmp_path / ".legion/temp/pages").rglob("*") if path.is_file())
    aged = time.time() - 601
    os.utime(saved, (aged, aged))
    with pytest.raises(ValueError, match="read again from page 1"):
        read_page(tmp_path, page=2, tag=first.tag, scope="fixture")
    assert not saved.exists()
    renewed = read_page(tmp_path, rendered.replace("second", "changed"), scope="fixture")
    assert isinstance(renewed, Page)
    assert renewed.tag != first.tag
    assert not saved.exists()
    second = read_page(tmp_path, page=2, tag=renewed.tag, scope="fixture")
    assert isinstance(second, Page)
    assert second.text == "changed"
    (saved,) = saved.parent.iterdir()
    os.utime(saved, (aged, aged))
    assert read_page(tmp_path, "whole answer", max_tokens=0) == "whole answer"
    assert not saved.exists()
