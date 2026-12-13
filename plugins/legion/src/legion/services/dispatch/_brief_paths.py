# Recognize literal file references in the owner's brief without opening the files.

import re
from collections.abc import Callable, Iterator
from pathlib import Path, PureWindowsPath

from legion.core import _home

# A basename in prose or inline code can name an inbox file. Markdown destinations
# and quoted filenames can name files at the checkout root.
_REFERENCE = re.compile(
    r"""(?<=\]\()<(?P<angle>[^>\r\n]+)>|(?<=\]\()(?P<link>[^\s)]+)|"""
    r""""(?P<double>[^"\r\n]+)"|(?<!\w)'(?P<single>[^'\r\n]+)'|"""
    r"""`(?P<code>[^`\r\n]+)`|(?P<bare>[^\s()[\]"'`]+)"""
)


def _references(brief: str) -> Iterator[str]:
    for match in _REFERENCE.finditer(brief):
        kind = match.lastgroup
        assert kind is not None
        value = match[kind]
        if kind in ("angle", "link"):
            yield value.partition("#")[0]
        elif kind in ("double", "single"):
            yield value
        elif kind == "code":
            # Inline code can be either a path or a command with path arguments.
            if "/" in value or "\\" in value:
                yield value
                yield from _references(value)
        elif "/" in value or "\\" in value:
            yield value.rstrip(".,!?;:")


def unseen_path(brief: str, worktree: Path, repo: Path, commit_paths: Callable[[], set[Path]]) -> str | None:
    worktree, repo = _home.resolve_directory(worktree), _home.resolve_directory(repo)
    roots = (worktree,) if _home.same_path(worktree, repo) else (worktree, repo)
    tracked: set[Path] | None = None
    for token in _references(brief):
        if token.startswith(("$", "%", "~")) or "://" in token or any(char in token for char in '<>{}"*?|\0'):
            continue
        literal = Path(token.replace("\\", "/"))
        if (PureWindowsPath(token).drive and not literal.is_absolute()) or any(":" in part for part in literal.parts if part != literal.anchor):
            continue
        lexical = worktree / literal
        path = _home.full_path(lexical)
        root = next((root for root in roots if _home.is_under(path, root)), None)
        if root is None:
            continue
        name = path.relative_to(root)
        # A parent traversal can hide a link when full_path collapses it.
        parents = lexical.parents if ".." in literal.parts else ()
        if not _home.owner_path_safe(path, root) or any(_home.is_under(parent, root) and not _home.owner_path_safe(parent, root) for parent in parents):
            return (lexical.relative_to(root) if lexical.is_relative_to(root) else name).as_posix()
        if path.is_file():
            if tracked is None:
                tracked = commit_paths()
            if name not in tracked:
                return name.as_posix()
    return None
