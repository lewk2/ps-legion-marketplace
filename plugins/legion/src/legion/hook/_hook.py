# The session-start hook: tells a new session whether it is a legion member or in an orchestrated repo.
# Every session waits for it, so it uses only the standard library and the stdlib-only launch and lease modules.

import json
import os
import re
import sys
from collections.abc import Mapping
from pathlib import Path
from typing import Optional, TextIO

from legion.core._context import deliver_pack, guardian_text
from legion.core._home import find_repo_root, resolve_directory, same_path
from legion.core._knowledge_index import hub_block, knowledge_hub
from legion.core._launch_record import (
    LAUNCH_ID,
    PAIRING,
    PAIRING_KIND,
    read_guardian_launch,
)
from legion.core._lease_record import (
    Lease,
    LeaseUnreadableError,
    hook_conversation,
    hook_rules,
    read_lease,
)
from legion.core._plugin import PackagedToolsError

MEMBER = (
    "legion: you are a legion member. Load the legion-member skill to read your task from LEGION_TASK and follow it. "
    "Do not load legion-overseer. A summoned unit cannot summon: never start other agents. "
    "Read installed skills and plugin files in place. Keep interactive programs, real agent CLIs, credentials, session history, and other accounts' folders off-limits."
)
MEMBER_WITHOUT_TASK = "legion: LEGION_ROLE=member without LEGION_TASK; ignored."
ORCHESTRATED = "legion: this repo is orchestrated. Say continue to act as the overseer."
ASK_PLAINLY = "Ask the owner in plain messages; never use a blocking question dialog."
NO_GUARDIAN = "No Guardian: this session was not started by legion here."
LEASE_NOTES = {
    "holder": " An overseer lease names `{tool}/{account}`.",
    "unreadable": " Overseer lease file unreadable.",
}
MEMBER_KNOWLEDGE = "Before you start, open only the notes whose titles match your task; do not read the whole hub."
FAILURE = "legion: mode detection failed; continuing without mode context."


def main(argv: list[str]) -> int:
    as_json = argv[-2:] == ["--format", "context-json"]
    try:
        folder, event = session_input(sys.stdin)
        text = mode_text(folder, os.environ, event)
    except Exception:
        text = FAILURE  # Mode detection must never stop a session from starting.
    if as_json:
        write_line(json.dumps({"additionalContext": text}, separators=(",", ":")) if text else "{}")
    elif text:
        write_line(text)
    return 0


def write_line(text: str) -> None:
    sys.stdout.buffer.write((text + "\n").encode("utf-8", errors="replace"))


def mode_text(folder: Path, environment: Mapping[str, str], event: Mapping[str, object] | None = None) -> str:
    configured_home = environment.get("LEGION_HOME")
    if environment.get("LEGION_ROLE", "").lower() == "member":
        if not environment.get("LEGION_TASK"):
            return MEMBER_WITHOUT_TASK
        hub = knowledge_hub(configured_home)
        return MEMBER if hub is None else f"{MEMBER}\nKnowledge hub index: {hub / '_index.md'}\n{MEMBER_KNOWLEDGE}"
    repo = find_repo_root(folder)
    if not (repo / ".legion" / "state" / "handoff.md").exists():
        return ""
    try:
        lease = read_lease(repo)
        notice = lease_note(lease)
    except LeaseUnreadableError:
        lease, notice = None, LEASE_NOTES["unreadable"]

    guardian = NO_GUARDIAN
    update = ""
    if launch_id := environment.get(LAUNCH_ID):
        try:
            home = Path(configured_home) if configured_home else Path.home()
            launch = read_guardian_launch(home, launch_id)
            if launch is not None and same_path(launch.repo, resolve_directory(repo)):
                pairing, kind = environment.get(PAIRING, ""), environment.get(PAIRING_KIND, "")
                guardian = guardian_text(home, launch, pairing, kind)
                if not environment.get("LEGION_TASK") and lease is not None and lease.matches_launch(launch.lease):
                    thread_env, _, turn_end = hook_rules(lease.tool)
                    if lease.matches_conversation(thread_env, hook_conversation(turn_end, event or {})):
                        return deliver_pack(home, launch, pairing, kind)
        except PackagedToolsError as error:
            update = f"\n{error}"
        except Exception:
            pass  # Keep the session-start guidance if the receipt or pack is unavailable.
    text = f"{ORCHESTRATED}{notice}\n{ASK_PLAINLY}\n{guardian}{update}"
    hub = knowledge_hub(configured_home)
    return text if hub is None else f"{text}\n{hub_block(hub).text}"


def lease_note(lease: Lease | None) -> str:
    if lease is None:
        return ""
    # Only render identifiers in session context, where arbitrary lease text could act as instructions.
    if not all(re.fullmatch(r"[a-z][a-z0-9-]*", value) for value in (lease.tool, lease.account)):
        return LEASE_NOTES["unreadable"]
    return LEASE_NOTES["holder"].format(tool=lease.tool, account=lease.account)


# Hook runners pass the session as JSON on stdin; its cwd is the session folder, which may differ from ours.
def session_input(stdin: Optional[TextIO]) -> tuple[Path, dict[str, object]]:
    if stdin is not None and not stdin.isatty():
        try:
            event = json.loads(stdin.buffer.read().decode("utf-8-sig"))
            if isinstance(event, dict):
                cwd = event.get("cwd")
                if cwd is None or isinstance(cwd, str):
                    folder = Path(cwd) if cwd else Path.cwd()
                    return (folder if folder.exists() else Path.cwd()), event
        except (ValueError, TypeError):
            pass
    return Path.cwd(), {}
