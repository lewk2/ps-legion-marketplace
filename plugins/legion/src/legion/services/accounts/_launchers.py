# An account's program, found from settings and the tool descriptor.

import os
import shutil
from pathlib import Path
from typing import Optional

from legion.core import _settings_io
from legion.core._home import full_path, home_path
from legion.core._settings_models import (
    Agent,
    ResolvedWorker,
    ToolDescriptor,
    resolve_worker,
)


class LauncherError(Exception):
    pass


def nonlocal_refusal(agent: Agent, alias: str | None) -> str:
    destination = f"on worker {alias}" if alias is not None else "in a local container"
    return f"account {agent.id} runs {destination}; only accounts on this machine lead or run directly."


class StockProgramMissingError(LauncherError):
    def __init__(self, tool: ToolDescriptor) -> None:
        self.tool = tool.id
        hint = f"legion tool install --tool {tool.id}"
        if tool.plugin is None and tool.minimum_member_version:
            message = f"{tool.id} is not installed. Put version {tool.minimum_member_version} or later on PATH. For instructions, run {hint}"
        else:
            message = f"{tool.id} is not installed; run {hint}"
        super().__init__(message)


# shutil.which spells the extension as PATHEXT does (codex.CMD); the folder entry has the file's own spelling.
def _on_disk(path: Path) -> Path:
    for entry in path.parent.iterdir():
        if os.path.normcase(entry.name) == os.path.normcase(path.name):
            return entry
    return path


# A command on PATH.
def find_command(name: str) -> Optional[Path]:
    found = shutil.which(name)
    return _on_disk(Path(found).absolute()) if found else None


def stock_command(tool: ToolDescriptor) -> Optional[Path]:
    return find_command(tool.command)


def registered_command(path: str, home: Path) -> Optional[Path]:
    command = full_path(home_path(path, home))
    return command if command.is_file() else None


def command_prefix(program: Path) -> tuple[Path, list[str]]:
    if program.suffix.lower() == ".ps1":
        return Path("pwsh"), ["-NoProfile", "-File", str(program)]
    return program, []


def target(agent: Agent, tool: ToolDescriptor, home: Path, *, worker: ResolvedWorker | None = None) -> Path:
    if worker is None:
        worker = resolve_worker(_settings_io.load_or_empty(home, references=False), agent.worker)
    if worker.kind != "local":
        raise LauncherError(nonlocal_refusal(agent, worker.alias))
    if agent.command is not None:
        command = registered_command(agent.command, home)
        if command is not None:
            return command
        raise LauncherError(f"target needed: {agent.id}; ask the owner for the registered executable")
    stock = stock_command(tool)
    if stock is None:
        raise StockProgramMissingError(tool)
    return stock
