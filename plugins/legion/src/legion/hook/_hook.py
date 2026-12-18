# The session-start hook: tells a new session whether it is a legion member or in an orchestrated repo.
# Every session waits for it, so it uses only the standard library and the stdlib-only launch modules.

import json
import os
import sys
from collections.abc import Mapping
from pathlib import Path
from typing import Optional, TextIO

from legion.core._context import deliver_pack, guardian_text
from legion.core._home import (
    REQUIRED_FILES,
    find_repo_root,
    resolve_directory,
    same_path,
)
from legion.core._knowledge_index import hub_block, knowledge_hub
from legion.core._launch_record import (
    LAUNCH_ID,
    PAIRING,
    PAIRING_KIND,
    read_guardian_launch,
    record_thread,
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
    if not all((repo / ".legion" / name).is_file() for name in REQUIRED_FILES):
        return ""
    guardian = NO_GUARDIAN
    update = ""
    if launch_id := environment.get(LAUNCH_ID):
        try:
            home = Path(configured_home) if configured_home else Path.home()
            launch = read_guardian_launch(home, launch_id)
            if launch is not None and same_path(launch.repo, resolve_directory(repo)):
                if event and not environment.get("LEGION_TASK"):
                    record_thread(home, launch, event)
                pairing, kind = environment.get(PAIRING, ""), environment.get(PAIRING_KIND, "")
                guardian = guardian_text(home, launch, pairing, kind)
                if not environment.get("LEGION_TASK"):
                    return deliver_pack(home, launch, pairing, kind)
        except PackagedToolsError as error:
            update = f"\n{error}"
        except Exception:
            pass  # Keep the session-start guidance if the receipt or pack is unavailable.
    text = f"{ORCHESTRATED}\n{ASK_PLAINLY}\n{guardian}{update}"
    hub = knowledge_hub(configured_home)
    return text if hub is None else f"{text}\n{hub_block(hub).text}"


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
