# The launcher's receipt for the client it spawned.

import json
import re
from collections.abc import Mapping
from contextlib import suppress
from dataclasses import dataclass
from pathlib import Path

from legion.core._atomic_write import atomic_write_bytes
from legion.core._home import (
    check_guardian_id,
    owner_path_safe,
    repo_key,
    resolve_directory,
    run_folder,
)
from legion.core._plugin import tool_file

LAUNCH_ID = "LEGION_LAUNCH_ID"
PAIRING = "LEGION_PAIRING"
PAIRING_KIND = "LEGION_PAIRING_KIND"
LAUNCH_ID_PATTERN = re.compile(r"[0-9a-f]{32}")


@dataclass(frozen=True)
class GuardianLaunch:
    tool: str
    account: str
    launch_id: str
    guardian: str
    repo: Path
    channel: str
    channel_kind: str = ""
    pairing: tuple[str, str] | None = None


# A hook rule from the tool's descriptor, such as "turnEnd" or "threadEvidence"; empty when the tool declares none.
def hook_rule(tool: str, name: str) -> list[str]:
    return json.loads(tool_file(tool, "tool.json").read_bytes())["hooks"].get(name) or []


def launch_path(home: Path, launch_id: str) -> Path:
    return run_folder(home) / f"{launch_id}.launch"


def context_path(home: Path, launch_id: str) -> Path:
    if not LAUNCH_ID_PATTERN.fullmatch(launch_id):
        raise ValueError("invalid context launch ID")
    return launch_path(home.absolute(), launch_id).with_suffix(".context")


def record_thread(home: Path, launch: GuardianLaunch, event: Mapping[str, object]) -> None:
    with suppress(OSError, ValueError):
        if not (rule := hook_rule(launch.tool, "threadEvidence")):
            return
        field, expected, session_field = rule
        thread = event.get(session_field)
        if event.get(field) != expected or not isinstance(thread, str) or not thread:
            return
        path = context_path(home, launch.launch_id) / "thread.json"
        if owner_path_safe(path, home):
            path.parent.mkdir(parents=True, exist_ok=True)
            with path.open("x", encoding="utf-8") as stream:
                json.dump(thread, stream)


def read_thread(home: Path, launch_id: str) -> str:
    with suppress(OSError, ValueError, RecursionError):
        path = context_path(home, launch_id) / "thread.json"
        if owner_path_safe(path, home):
            thread = json.loads(path.read_bytes())
            if isinstance(thread, str):
                return thread
    return ""


def publish_launch(launch: Path, tool: str, account: str, *, guardian: str, repo: Path | None, channel: str, channel_kind: str = "", pairing: tuple[str, str] | None = None) -> None:
    receipt: dict[str, str | tuple[str, str]] = {"tool": tool, "account": account, "launchId": launch.stem}
    if guardian and repo is not None:
        receipt.update(guardian=guardian, repo=str(resolve_directory(repo)), channel=channel)
        if channel_kind:
            receipt["channelKind"] = channel_kind
        if pairing is not None:
            receipt["pairing"] = pairing
    atomic_write_bytes(launch, (json.dumps(receipt, separators=(",", ":")) + "\n").encode(), keep_mode=False)


def read_guardian_launch(home: Path, launch_id: str) -> GuardianLaunch | None:
    if not LAUNCH_ID_PATTERN.fullmatch(launch_id):
        return None
    try:
        data = json.loads(launch_path(home, launch_id).read_text(encoding="utf-8"))
        if not isinstance(data, dict) or data.get("launchId") != launch_id:
            return None
        tool, account, guardian, repo = (data.get(key) for key in ("tool", "account", "guardian", "repo"))
        if not (isinstance(tool, str) and isinstance(account, str) and isinstance(guardian, str) and isinstance(repo, str)):
            return None
        channel = data.get("channel", "")
        channel_kind = data.get("channelKind", "")
        if not (tool and account and isinstance(channel, str) and isinstance(channel_kind, str)):
            return None
        check_guardian_id(guardian)
        if channel:
            check_guardian_id(channel)
        if channel_kind:
            check_guardian_id(channel_kind)
        pairing = data.get("pairing")
        if pairing is not None:
            if not isinstance(pairing, list) or len(pairing) != 2 or not all(isinstance(value, str) for value in pairing):
                return None
            for value in pairing:
                check_guardian_id(value)
        repo = Path(repo)
        if repo.is_absolute():
            return GuardianLaunch(tool, account, launch_id, guardian, resolve_directory(repo), channel, channel_kind, (pairing[0], pairing[1]) if pairing else None)
    except (OSError, ValueError, TypeError):
        pass
    return None


def read_registered_guardian_launch(home: Path, launch_id: str, guardian: str, registration_key: str) -> GuardianLaunch | None:
    # The registration stores a repository key. Only the matching receipt holds the path.
    if not LAUNCH_ID_PATTERN.fullmatch(launch_id) or not owner_path_safe(launch_path(home, launch_id), home):
        return None
    receipt = read_guardian_launch(home, launch_id)
    if receipt is not None and receipt.guardian == guardian and repo_key(receipt.repo) == registration_key:
        return receipt
    return None
