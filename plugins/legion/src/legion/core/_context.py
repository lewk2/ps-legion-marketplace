# Build and store overseer context without importing any service or client.

import json
import math
import re
import shutil
import time
from collections.abc import Callable
from contextlib import suppress
from dataclasses import dataclass
from pathlib import Path

from legion.core._atomic_write import atomic_write_bytes
from legion.core._home import (
    guardian_profile,
    owner_path_safe,
    run_folder,
    settings_path,
)
from legion.core._knowledge_index import hub_block, knowledge_hub
from legion.core._launch_record import LAUNCH_ID_PATTERN, GuardianLaunch, launch_path
from legion.core._pack import (
    ContextPack,
    PackSources,
    build_pack,
    read_pack_sources,
)

_OWNER_SOURCES = {"repository overrides", "repository notes", "global overrides", "global notes", "workflow.md", "profile.md"}


def _connected_kind(home: Path, launch: GuardianLaunch) -> str:
    if launch.channel_kind:
        return launch.channel_kind
    path = settings_path(home)
    try:
        if owner_path_safe(path, home) and path.stat().st_size <= 1024 * 1024:
            rows = json.loads(path.read_text(encoding="utf-8-sig"))["channels"]
            for row in rows:
                if row["id"] == launch.channel and row["guardian"] == launch.guardian and row["kind"] in ("teams", "telegram"):
                    return row["kind"]
    except (OSError, ValueError, KeyError, TypeError):
        pass
    return ""


def guardian_text(home: Path, launch: GuardianLaunch, pairing: str = "", pairing_kind: str = "") -> str:
    if launch.channel:
        kind = _connected_kind(home, launch)
        label = f" ({kind.title()})" if kind else ""
        channel = f"Connected channel: {launch.channel}{label}."
        if kind == "teams":
            channel += "\nUse legion-teams for replies, pairing and repair."
    elif launch.lease.tool == "claude" and all(re.fullmatch(r"[a-z][a-z0-9-]*", value) for value in (pairing, pairing_kind)):
        if pairing_kind == "telegram":
            channel = f"Pairing channel {pairing}. Ask the owner to message the bot and approve access with /telegram:access."
        else:
            channel = f"Pairing channel {pairing}. Use legion-{pairing_kind} to finish pairing."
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
    pairing: str = "",
    pairing_kind: str = "",
    *,
    sources: PackSources | None = None,
    prior_owner: dict[str, str] | None = None,
    stale_skills: tuple[str, str] | None = None,
) -> ContextPack:
    if sources is None:
        sources = overseer_sources(home, launch)
    hub = knowledge_hub(str(home))
    session = f"Overseer lease: {launch.lease.tool}/{launch.lease.account}.\n{guardian_text(home, launch, pairing, pairing_kind)}"
    return build_pack(
        sources,
        tool=launch.lease.tool,
        channel=launch.channel_kind or None,
        session=session,
        knowledge=hub_block(hub).text if hub is not None else "",
        prior_owner=prior_owner,
        stale_skills=stale_skills,
    )


@dataclass(frozen=True)
class ContextState:
    read_at: float
    owner: dict[str, str]


class ContextFiles:
    def __init__(self, home: Path, launch: GuardianLaunch) -> None:
        launch_id = launch.lease.launch_id
        if not LAUNCH_ID_PATTERN.fullmatch(launch_id):
            raise ValueError("invalid context launch ID")
        folder = launch_path(home.absolute(), launch_id).with_suffix(".context")
        self.pack = folder / "pack.md"
        self.state = folder / "state.json"
        if any(char in str(self.pack) for char in "\r\n") or not all(owner_path_safe(file, home) for file in (self.pack, self.state)):
            raise ValueError("unsafe context pack path")

    def read_state(self) -> ContextState | None:
        try:
            if not self.state.is_file():
                return None
            data = json.loads(self.state.read_text(encoding="utf-8"))
            if not isinstance(data, dict) or data.keys() != {"read_at", "owner"}:
                return None
            read_at, owner = data["read_at"], data["owner"]
            if type(read_at) not in (int, float) or not math.isfinite(read_at) or read_at < 0 or read_at > time.time():
                return None
            if not isinstance(owner, dict) or not owner.keys() <= _OWNER_SOURCES:
                return None
            if any(not isinstance(value, str) or not re.fullmatch(r"[0-9a-f]{12}", value) for value in owner.values()):
                return None
            return ContextState(read_at, owner)
        except (OSError, ValueError, OverflowError, RecursionError):
            return None

    def write_pack(self, pack: ContextPack, *, verify: Callable[[], bool] | None = None) -> None:
        atomic_write_bytes(self.pack, pack.text.encode("utf-8"), keep_mode=False, verify=verify)

    def write_state(self, state: ContextState, *, verify: Callable[[], bool] | None = None) -> None:
        record = json.dumps({"read_at": state.read_at, "owner": state.owner}, separators=(",", ":"))
        atomic_write_bytes(self.state, (record + "\n").encode("utf-8"), keep_mode=False, verify=verify)

    def pointer(self) -> str:
        return f"legion: read {self.pack} now, in full. It replaces any earlier Legion context. If you were about to end your turn, end it again after reading."


def deliver_pack(home: Path, launch: GuardianLaunch, pairing: str = "", pairing_kind: str = "", *, stale_skills: tuple[str, str] | None = None) -> str:
    files = ContextFiles(home, launch)
    pack = overseer_pack(home, launch, pairing, pairing_kind, stale_skills=stale_skills)
    files.write_pack(pack)
    files.write_state(ContextState(time.time(), pack.fingerprints))
    return files.pointer()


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
