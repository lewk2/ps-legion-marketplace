# The turn-end hook finishes Telegram pairing, reminds the overseer about runs, or refreshes context.
# Anything unclear, late or marked for shutdown allows the turn to end.

import json
import time
from collections.abc import Mapping
from dataclasses import replace
from pathlib import Path

import psutil

from legion.core._context import (
    ContextFiles,
    ContextState,
    overseer_pack,
    overseer_sources,
)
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
    read_guardian_launch,
)
from legion.core._run import is_member
from legion.core._settings_io import SettingsError, load_or_empty
from legion.core._settings_models import DEFAULT_REREAD_HOURS
from legion.core._stop_event import stop_raised
from legion.services.channels._telegram import finish_pairing
from legion.services.dispatch import attention, attention_reason
from legion.services.installation._update import stale_skills
from legion.services.repository import _lease

BUDGET_SECONDS = 3.0
# Claude Code and Codex name their main-agent turn-end event; any other name, or none, allows.
TURN_END_EVENT = {"claude": "Stop", "codex": "Stop"}
# subagentStop also says end_turn; it is told apart by its own hook routing and stop_hook_active.
# Copilot sends no event name: only its agentStop hook runs this command, and a finished turn carries this stop reason.
COPILOT_TURN_END_REASON = "end_turn"


def turn_end(text: str, home: Path, environment: Mapping[str, str]) -> str:
    # The budget starts when the process started, so startup and reading the input spend it too.
    deadline = psutil.Process().create_time() - time.time() + time.monotonic() + BUDGET_SECONDS
    try:
        answer = _decide(text, home, environment, deadline)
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
    cwd = event.get("cwd")
    repo = find_repo_root(resolve_directory(Path(cwd if isinstance(cwd, str) and cwd else Path.cwd())))
    # Only the session Legion launched for this repository can act.
    if not same_path(launch.repo, resolve_directory(repo)):
        return {}
    pairing = environment.get(PAIRING, "")
    if pairing and environment.get(PAIRING_KIND) == "telegram" and not launch.channel and launch.lease.tool == "claude" and event.get("hook_event_name") == TURN_END_EVENT["claude"]:
        result = finish_pairing(pairing, home, launch.guardian)
        return {"systemMessage": result} if result else {}
    session = event.get("session_id")
    holder = _lease.state(repo, codex_thread=session if isinstance(session, str) else "")
    if holder.state != "yours" or holder.lease is None:
        return {}
    if not _is_turn_end(event, holder.lease.tool):
        return {}
    remaining = deadline - time.monotonic()
    if remaining <= 0:
        return {}
    found = attention(home, repo, budget_seconds=remaining)
    if found.error:
        return {}
    reason = attention_reason(found)
    if replace(holder.lease, session=None) == launch.lease and time.monotonic() < deadline:
        try:
            with _lease.guard(repo):
                if _lease.state(repo, codex_thread=session if isinstance(session, str) else "") == holder:
                    answer = _pack_answer(home, launch, environment, deadline, reason)
                    if answer:
                        return answer
        except (OSError, RuntimeError, ValueError, _lease.LeaseError):
            pass  # A pack failure still permits an attention reminder within the budget.
    return {"decision": "block", "reason": reason} if reason and time.monotonic() < deadline else {}


def _is_turn_end(event: dict[str, object], tool: str) -> bool:
    if tool == "copilot":
        return event.get("stopReason") == COPILOT_TURN_END_REASON
    return event.get("hook_event_name") == TURN_END_EVENT.get(tool)


def _reread_hours(home: Path) -> int:
    if owner_path_safe(settings_path(home), home):
        try:
            return load_or_empty(home, references=False).reread_hours
        except SettingsError:
            pass
    return DEFAULT_REREAD_HOURS


def _pack_answer(home: Path, launch: GuardianLaunch, environment: Mapping[str, str], deadline: float, reason: str | None) -> dict[str, str]:
    files = ContextFiles(home, launch)
    prior = files.read_state()
    hours = _reread_hours(home)
    due = prior is None or (hours > 0 and (time.time() - prior.read_at) / 3600 >= hours)
    sources = overseer_sources(home, launch)
    if not due and prior is not None and prior.owner == sources.fingerprints:
        return {}
    if time.monotonic() >= deadline:
        return {}
    pack = overseer_pack(
        home,
        launch,
        environment.get(PAIRING, ""),
        environment.get(PAIRING_KIND, ""),
        sources=sources,
        prior_owner=prior.owner if prior else None,
        stale_skills=stale_skills(launch.lease.tool, environment),
    )

    def within_budget() -> bool:
        return time.monotonic() < deadline

    pointer = files.pointer()
    answer = {"decision": "block", "reason": f"{reason}\n{pointer}" if reason else pointer}
    if not within_budget():
        return {}
    files.write_pack(pack, verify=within_budget)
    files.write_state(ContextState(time.time(), pack.fingerprints), verify=within_budget)
    return answer
