# Build and store overseer context without importing any service or client.

import json
import math
import re
import shutil
import time
from contextlib import suppress
from dataclasses import dataclass
from pathlib import Path

from legion.core._atomic_write import atomic_write_bytes
from legion.core._home import guardian_profile, owner_path_safe, run_folder
from legion.core._knowledge_index import hub_block, knowledge_hub
from legion.core._launch_record import LAUNCH_ID_PATTERN, GuardianLaunch, context_path
from legion.core._pack import (
    ContextPack,
    PackSources,
    build_pack,
    read_pack_sources,
)
from legion.core._plugin import channel_pairing_tool

READ_CONTEXT = "Read your launch context with the context tool or `legion mcp context`. Follow next through every page."


def guardian_text(home: Path, launch: GuardianLaunch) -> str:
    if launch.channel:
<<<<<<< HEAD
        kind = launch.channel_kind
        label = f" ({kind.title()})" if kind else ""
        channel = f"Connected channel: {launch.channel}{label}."
    elif all(re.fullmatch(NAME_PATTERN, value) for value in (pairing, pairing_kind)) and launch.lease.tool == channel_pairing_tool(pairing_kind):
        channel = f"Pairing channel {pairing}. Use legion-{pairing_kind} to finish pairing."
||||||| 48c6879d
        channel = f"Connected channel: {launch.channel}."
    elif all(re.fullmatch(NAME_PATTERN, value) for value in (pairing, pairing_kind)) and launch.lease.tool == channel_pairing_tool(pairing_kind):
        channel = f"Pairing channel {pairing}. Use legion-{pairing_kind} to finish pairing."
=======
        channel = f"Connected channel: {launch.channel}."
    elif launch.pairing and launch.tool == channel_pairing_tool(launch.pairing[0]):
        kind, name = launch.pairing
        channel = f"Pairing channel {name}. Use legion-{kind} to finish pairing."
>>>>>>> upstream/main
    else:
        channel = "Console only: no channel connected."
    return f"You are Guardian {launch.guardian}; profile: {guardian_profile(home, launch.guardian)}\n{channel}"


def overseer_sources(home: Path, launch: GuardianLaunch) -> PackSources:
    # Setup puts an inner Git repository here in Private mode. The hook does not run Git.
    inner_git = launch.repo / ".legion/.git"
    mode = "Private" if owner_path_safe(inner_git, launch.repo) and inner_git.exists() else "Shared"
    return read_pack_sources(home, launch.repo, mode=mode, guardian=launch.guardian)


def overseer_pack(
    home: Path,
    launch: GuardianLaunch,
    *,
    sources: PackSources | None = None,
) -> ContextPack:
    if sources is None:
        sources = overseer_sources(home, launch)
    hub = knowledge_hub(str(home))
    session = f"Guardian launch: {launch.tool}/{launch.account}.\n{guardian_text(home, launch)}"
    return build_pack(
        sources,
        tool=launch.tool,
        channel=launch.channel_kind or None,
        session=session,
        knowledge=hub_block(hub).text if hub is not None else "",
    )


@dataclass(frozen=True)
class ContextState:
    tag: str
    read_at: float


class ContextFiles:
    def __init__(self, home: Path, launch: GuardianLaunch) -> None:
        self.state = context_path(home, launch.launch_id) / "state.json"
        self.home = home

    def read_state(self) -> ContextState | None:
        try:
            if not owner_path_safe(self.state, self.home) or not self.state.is_file():
                return None
            data = json.loads(self.state.read_text(encoding="utf-8"))
            if not isinstance(data, dict) or data.keys() != {"tag", "read_at"}:
                return None
            tag = data["tag"]
            if not isinstance(tag, str) or not re.fullmatch(r"[0-9a-f]{64}", tag):
                return None
            read_at = data["read_at"]
            if type(read_at) not in (int, float) or not math.isfinite(read_at) or read_at < 0 or read_at > time.time():
                return None
            return ContextState(tag, read_at)
        except (OSError, ValueError, OverflowError, RecursionError):
            return None

    def write_state(self, state: ContextState) -> None:
        if not owner_path_safe(self.state, self.home):
            raise ValueError("unsafe context state path")
        record = json.dumps({"tag": state.tag, "read_at": state.read_at}, separators=(",", ":"))
        atomic_write_bytes(self.state, (record + "\n").encode("utf-8"), keep_mode=False)


def clean_context_folders(home: Path) -> None:
    root = run_folder(home)
    if not owner_path_safe(root, home):
        return
    with suppress(OSError):
        for folder in root.glob("*.context"):
            if not LAUNCH_ID_PATTERN.fullmatch(folder.stem) or not owner_path_safe(folder, home) or not folder.is_dir():
                continue
            try:
                folder.with_suffix(".launch").lstat()
            except FileNotFoundError:
                with suppress(OSError):
                    shutil.rmtree(folder)
            except OSError:
                continue  # An unreadable receipt may still belong to a live launch.
