import stat
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Literal

from legion.core import _home
from legion.core._atomic_write import atomic_write_bytes
from legion.core._plugin import UPDATE_PLUGIN, PackagedToolsError
from legion.core._settings_models import ToolDescriptor
from legion.core._skill_limits import load_skill
from legion.core._text import decode_text
from legion.services.dispatch._security import SecurityError

Describe = Callable[[Path, str | None, ToolDescriptor], tuple[bytes | None, list[str], list[str]]]


@dataclass(frozen=True)
class Profile:
    path: Path
    home: Path
    tool: ToolDescriptor
    encoding: str | None
    read_error: str
    describe: Describe

    def _read(self) -> bytes | None:
        if _home.is_under(self.path, self.home) and not _home.owner_path_safe(self.path.parent, self.home):
            raise SecurityError(f"{self.path} has a linked parent folder. Replace the link with a regular folder.")
        try:
            info = self.path.lstat()
        except FileNotFoundError:
            return None
        regular = stat.S_ISREG(info.st_mode)
        if _home.is_reparse_stat(info) or (regular and info.st_nlink != 1):
            raise SecurityError(f"{self.path} is linked. Replace the link with a regular file.")
        if not regular:
            raise SecurityError(f"{self.path} must be a regular file.")
        return self.path.read_bytes()

    def changes(self, mode: Literal["preview", "check", "apply"]) -> tuple[list[str], list[str]]:
        try:
            contents = self._read()
            text = None
            if contents is not None:
                text = contents.decode(self.encoding) if self.encoding else decode_text(contents)[0]
            replacement, actions, notices = self.describe(self.path, text, self.tool)
            if mode == "apply" and replacement is not None and replacement != contents:
                atomic_write_bytes(self.path, replacement, verify=lambda: self._read() == contents)
        except (SecurityError, OSError, ValueError) as error:
            if mode != "preview":
                raise SecurityError(self.read_error if isinstance(error, (OSError, UnicodeError)) else str(error)) from None
            _, actions, notices = self.describe(self.path, None, self.tool)
        return actions, notices


def account_profile(home: Path, folder: Path, tool: ToolDescriptor, *, worker: bool = False) -> Profile | None:
    recipe: tuple[str, str, str | None, str, Describe] | None = load_skill(tool.id, "plan.py", "PROFILE").PROFILE
    if recipe is None:
        return None
    scope, name, encoding, read_error, describe = recipe
    if scope not in ("local", "worker") or not name or Path(name).name != name or name in {".", "..", *tool.login_files.values()} or not callable(describe):
        raise PackagedToolsError(UPDATE_PLUGIN)
    return Profile(folder / name, home, tool, encoding, read_error, describe) if scope == ("worker" if worker else "local") else None
