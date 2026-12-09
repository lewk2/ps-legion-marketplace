# The session-start hook: tells a new session whether it is a legion member or in an orchestrated repo.
# Every session waits for it, so it uses only the standard library and the stdlib-only launch and lease modules.

import json
import os
import re
import sys
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Optional, TextIO

from legion.core._home import (
    guardian_profile,
    find_repo_root,
    resolve_directory,
    same_path,
    settings_path,
)
from legion.core._knowledge_index import hub_block, knowledge_hub
from legion.core._launch_record import (
    LAUNCH_ID,
    PAIRING,
    GuardianLaunch,
    read_guardian_launch,
)
from legion.core._lease_record import LeaseUnreadableError, read_lease
from legion.core._text import read_json

MEMBER = (
    "legion: you are a legion member. Load the legion-member skill to read your task from LEGION_TASK and follow it. "
    "Do not load legion-overseer. A summoned unit cannot summon: never start other agents. "
    "Read installed skills and plugin files in place. Keep interactive programs, real agent CLIs, credentials, session history, and other accounts' folders off-limits."
)
MEMBER_WITHOUT_TASK = "legion: LEGION_ROLE=member without LEGION_TASK; ignored."
ORCHESTRATED = "legion: this repo is orchestrated. Say continue to act as the overseer."
NO_GUARDIAN = "No Guardian: this session was not started by legion here."
LEASE_NOTES = {
    "holder": " An overseer lease names `{tool}/{account}`.",
    "unreadable": " Overseer lease file unreadable.",
}
MEMBER_KNOWLEDGE = "Before you start, open only the notes whose titles match your task; do not read the whole hub."
FAILURE = "legion: mode detection failed; continuing without mode context."


@dataclass(frozen=True)
class HookInput:
    cwd: Optional[str] = None

    @classmethod
    def from_json(cls, text: str) -> "HookInput":
        data = json.loads(text)
        if not isinstance(data, dict):
            raise TypeError("hook input is not a JSON object")
        cwd = data.get("cwd")
        if cwd is not None and not isinstance(cwd, str):
            raise TypeError("hook input cwd is not text")
        return cls(cwd or None)


def main(argv: list[str]) -> int:
    as_json = argv[-2:] == ["--format", "context-json"]
    try:
        text = mode_text(session_folder(sys.stdin), os.environ)
    except Exception:
        text = FAILURE  # Mode detection must never stop a session from starting.
    if as_json:
        write_line(json.dumps({"additionalContext": text}, separators=(",", ":")) if text else "{}")
    elif text:
        write_line(text)
    return 0


# A title or path outside the console code page becomes "?" instead of stopping the hook.
def write_line(text: str) -> None:
    encoding = sys.stdout.encoding or "utf-8"
    sys.stdout.write((text + "\n").encode(encoding, errors="replace").decode(encoding))


def mode_text(folder: Path, environment: Mapping[str, str]) -> str:
    configured_home = environment.get("LEGION_HOME")
    if environment.get("LEGION_ROLE", "").lower() == "member":
        if not environment.get("LEGION_TASK"):
            return MEMBER_WITHOUT_TASK
        hub = knowledge_hub(configured_home)
        return MEMBER if hub is None else f"{MEMBER}\nKnowledge hub index: {hub / '_index.md'}\n{MEMBER_KNOWLEDGE}"
    repo = find_repo_root(folder)
    if not (repo / ".legion" / "state" / "handoff.md").exists():
        return ""
    text = ORCHESTRATED + lease_note(repo) + "\n" + guardian_note(repo, configured_home, environment.get(LAUNCH_ID, ""), environment.get(PAIRING, ""))
    hub = knowledge_hub(configured_home)
    return text if hub is None else f"{text}\n{hub_block(hub).text}"


def guardian_note(repo: Path, configured_home: str | None, launch_id: str, pairing: str = "") -> str:
    if launch_id:
        try:
            home = Path(configured_home) if configured_home else Path.home()
            launch = read_guardian_launch(home, launch_id)
            if launch is not None and same_path(launch.repo, resolve_directory(repo)):
                if launch.channel:
                    channel = connected_channel_note(home, launch)
                elif launch.lease.tool == "claude" and re.fullmatch(r"[a-z][a-z0-9-]*", pairing):
                    channel = f"Pairing channel {pairing}: run /telegram:access, then send the bot a message. Use legion-telegram to save the verified chat."
                else:
                    channel = "Console only: no channel connected."
                return f"You are Guardian {launch.guardian}; profile: {guardian_profile(home, launch.guardian)}\n{channel}"
        except (OSError, RuntimeError, ValueError):
            pass  # Keep the mode guidance if the home or Guardian path is unavailable.
    return NO_GUARDIAN


def connected_channel_note(home: Path, launch: GuardianLaunch) -> str:
    channel = launch.channel
    note = f"Connected channel: {channel}."
    try:
        path = settings_path(home)
        if path.stat().st_size > 1024 * 1024:
            return note
        rows = read_json(path).get("channels")
        if not isinstance(rows, list):
            return note
        row = next((row for row in rows if isinstance(row, dict) and row.get("id") == channel and row.get("guardian") == launch.guardian), {})
    except (OSError, RuntimeError, TypeError, ValueError):
        return note
    kind = row.get("kind")
    if kind in ("telegram", "teams"):
        note = f"Connected channel: {channel} ({kind.title()})."
    if kind == "teams":
        note += "\nUse legion-teams for replies, pairing and repair."
    return note


def lease_note(repo: Path) -> str:
    try:
        lease = read_lease(repo)
    except LeaseUnreadableError:
        return LEASE_NOTES["unreadable"]
    if lease is None:
        return ""
    # Only render identifiers in session context, where arbitrary lease text could act as instructions.
    if not all(re.fullmatch(r"[a-z][a-z0-9-]*", value) for value in (lease.tool, lease.account)):
        return LEASE_NOTES["unreadable"]
    return LEASE_NOTES["holder"].format(tool=lease.tool, account=lease.account)


# Hook runners pass the session as JSON on stdin; its cwd is the session folder, which may differ from ours.
def session_folder(stdin: Optional[TextIO]) -> Path:
    if stdin is not None and not stdin.isatty():
        try:
            cwd = HookInput.from_json(stdin.buffer.read().decode("utf-8-sig")).cwd
        except (ValueError, TypeError):
            cwd = None
        if cwd and Path(cwd).exists():
            return Path(cwd)
    return Path.cwd()
