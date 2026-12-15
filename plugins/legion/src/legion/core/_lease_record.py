# Lease file format shared by the hook and the takeover service.

import json
from collections.abc import Mapping
from dataclasses import dataclass, replace
from pathlib import Path
from typing import Optional

from legion.core._plugin import tool_file


def hook_rules(tool: str) -> tuple[str, str, list[str]]:
    hooks = json.loads(tool_file(tool, "tool.json").read_bytes())["hooks"]
    return hooks.get("threadEnv") or "", hooks.get("threadMeta") or "", hooks.get("turnEnd") or []


def conversation_id(evidence: Mapping[str, object], field: str) -> str:
    value = evidence.get(field) if field else None
    return value if isinstance(value, str) else ""


def hook_conversation(rule: list[str], event: Mapping[str, object]) -> str:
    return conversation_id(event, rule[2] if len(rule) == 3 else "")


class LeaseUnreadableError(ValueError):
    pass


@dataclass(frozen=True)
class Lease:
    tool: str
    account: str
    launch_id: str
    session: Optional[str] = None

    # Hand-built, reason: the lease record is also read by the standard-library-only hook.
    # Reject records that are not leases with ValueError or TypeError.
    @classmethod
    def from_json(cls, text: str) -> "Lease":
        data = json.loads(text)
        if not isinstance(data, dict):
            raise TypeError("lease is not a JSON object")
        lease = cls(
            tool=_text(data, "tool"),
            account=_text(data, "account"),
            launch_id=_text(data, "launchId"),
            session=_text(data, "session") or None,
        )
        if not (lease.tool and lease.account and lease.launch_id):
            raise ValueError("lease is missing its launch identity")
        return lease

    def to_json(self) -> str:
        data = {"tool": self.tool, "account": self.account, "launchId": self.launch_id}
        if self.session:
            data["session"] = self.session
        return json.dumps(data, separators=(",", ":")) + "\n"

    def matches_conversation(self, thread_env: str, thread: str) -> bool:
        return not thread_env or bool(thread and thread == self.session)

    def matches_launch(self, launch: "Lease") -> bool:
        return replace(self, session=None) == launch


def lease_path(repo: Path) -> Path:
    return Path(repo) / ".legion" / "temp" / "overseer.lock"


def read_lease(repo: Path) -> Optional[Lease]:
    try:
        return Lease.from_json(lease_path(repo).read_text(encoding="utf-8-sig"))
    except FileNotFoundError:
        return None
    except (OSError, ValueError, TypeError) as error:
        raise LeaseUnreadableError from error


# Hand-built, reason: the standard-library-only hook reads the raw lease JSON.
def _text(data: dict[str, object], key: str) -> str:
    value = data.get(key)
    if value is None:
        return ""
    if not isinstance(value, str):
        raise TypeError(f"lease {key} is not text")
    return value
