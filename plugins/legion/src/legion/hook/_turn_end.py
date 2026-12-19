# The turn-end hook finishes Telegram pairing and checks for pending runs and context rereads.
# Anything unclear, late or marked for shutdown allows the turn to end.

import json
import time
from collections.abc import Mapping
from contextlib import suppress
from pathlib import Path

import psutil

from legion.core._context import READ_CONTEXT, ContextFiles, overseer_pack
from legion.core._home import (
    find_repo_root,
    owner_path_safe,
    resolve_directory,
    same_path,
    settings_path,
)
from legion.core._launch_record import (
    LAUNCH_ID,
    PAIRING,
    PAIRING_KIND,
    GuardianLaunch,
    hook_rule,
    read_guardian_launch,
)
from legion.core._pack import text_tag
from legion.core._run import is_member
from legion.core._settings_io import SettingsError, load_or_empty
from legion.core._settings_models import DEFAULT_REREAD_HOURS
from legion.core._stop_event import stop_raised
from legion.services.channels import _channel
from legion.services.channels._telegram import finish_pairing
from legion.services.dispatch import attention, attention_reason
from legion.services.installation._update import stale_skills

BUDGET_SECONDS = 3.0


def turn_end(text: str, home: Path, environment: Mapping[str, str]) -> str:
    # The budget starts when the process started, so startup and reading the input spend it too.
    deadline = psutil.Process().create_time() - time.time() + time.monotonic() + BUDGET_SECONDS
    try:
        answer = _decide(text, resolve_directory(home), environment, deadline)
    except Exception:
        answer = {}
    return json.dumps(answer, separators=(",", ":"))


def _decide(text: str, home: Path, environment: Mapping[str, str], deadline: float) -> dict[str, str]:
    event = json.loads(text)
    if not isinstance(event, dict) or is_member(environment):
        return {}
    # A missing or non-boolean guard allows, so only an explicit first stop can block.
    if event.get("stop_hook_active") is not False or event.get("agent_id"):
        return {}
    # Launch markers come first: a session Legion did not launch never makes the hook read repository files.
    launch_id = environment.get(LAUNCH_ID, "")
    launch = read_guardian_launch(home, launch_id)
    if launch is None or stop_raised(home):
        return {}
    rule = hook_rule(launch.tool, "turnEnd")
    if not rule or event.get(rule[0]) != rule[1]:
        return {}
    cwd = event.get("cwd")
    repo = find_repo_root(resolve_directory(Path(cwd if isinstance(cwd, str) and cwd else Path.cwd())))
    # Only the session Legion launched for this repository can act.
    if not same_path(launch.repo, resolve_directory(repo)):
        return {}
    pairing = environment.get(PAIRING, "")
    if pairing and launch.pairing == ("telegram", pairing) and environment.get(PAIRING_KIND) == "telegram" and not launch.channel and launch.tool == _channel._descriptor("telegram").pairing_tool:
        result = finish_pairing(pairing, home, launch.guardian)
        return {"systemMessage": result} if result else {}
    remaining = deadline - time.monotonic()
    if remaining <= 0:
        return {}
    found = attention(home, repo, budget_seconds=remaining)
    if found.error:
        return {}
    reason = attention_reason(found)
    try:
        if time.monotonic() < deadline and (context_reason := _context_reason(home, launch)):
            reason = f"{reason}\n{context_reason}" if reason else context_reason
            if versions := stale_skills(launch.tool, environment):
                loaded, installed = versions
                reason += f"\nThis session loaded Legion skills {loaded}; {installed} is installed. Ask the owner to restart the session."
    except (OSError, RuntimeError, ValueError):
        pass  # A context error still permits an attention reminder.
    return {"decision": "block", "reason": reason} if reason and time.monotonic() < deadline else {}


def _context_reason(home: Path, launch: GuardianLaunch) -> str:
    prior = ContextFiles(home, launch).read_state()
    if prior is None:
        return READ_CONTEXT
    if prior.tag != text_tag(overseer_pack(home, launch).text):
        return f"Your context changed since your last read. {READ_CONTEXT} If the change affects work in progress, tell the owner in one line."
    hours = DEFAULT_REREAD_HOURS
    if owner_path_safe(settings_path(home), home):
        with suppress(SettingsError):
            hours = load_or_empty(home, references=False).reread_hours
    return f"Your context reread is due. {READ_CONTEXT}" if hours > 0 and time.time() - prior.read_at >= hours * 3600 else ""
