# The launcher's receipt for the client it spawned.

import json
import re
from dataclasses import dataclass
from pathlib import Path

from legion.core._atomic_write import atomic_write_bytes
from legion.core._home import check_guardian_id, resolve_directory, run_folder
from legion.core._lease_record import Lease

LAUNCH_ID = "LEGION_LAUNCH_ID"
PAIRING = "LEGION_PAIRING"
PAIRING_KIND = "LEGION_PAIRING_KIND"
LAUNCH_ID_PATTERN = re.compile(r"[0-9a-f]{32}")


@dataclass(frozen=True)
class GuardianLaunch:
    lease: Lease
    guardian: str
    repo: Path
    channel: str
    channel_kind: str = ""


def launch_path(home: Path, launch_id: str) -> Path:
    return run_folder(home) / f"{launch_id}.launch"


def publish_launch(launch: Path, tool: str, account: str, *, guardian: str, repo: Path | None, channel: str, channel_kind: str = "") -> None:
    receipt = {"tool": tool, "account": account, "launchId": launch.stem}
    if guardian and repo is not None:
        receipt.update(guardian=guardian, repo=str(resolve_directory(repo)), channel=channel)
        if channel_kind:
            receipt["channelKind"] = channel_kind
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
        repo = Path(repo)
        if repo.is_absolute():
            return GuardianLaunch(Lease(tool, account, launch_id), guardian, resolve_directory(repo), channel, channel_kind)
    except (OSError, ValueError, TypeError):
        pass
    return None
