"""
Dispatch plan for Legion: reads the request JSON on stdin, prints the {args, stdin, fallback} plan.

Standard library only. It never starts the tool and never sees credentials.
"""

import json
import sys
from pathlib import Path
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from legion.core._settings_models import ToolDescriptor

TEXT_FIELDS = ("brief", "report", "worktree")


def describe_profile(file: Path, contents: str | None, tool: "ToolDescriptor") -> tuple[bytes | None, list[str], list[str]]:
    rules, defaults = tool.allow_rules or [], tool.account_settings or {}
    actions, notices = [], []
    try:
        data = json.loads(contents) if contents is not None else {}
        if not isinstance(data, dict):
            raise TypeError("not a JSON object")
        if rules:
            permissions = data.get("permissions")
            if permissions is None:
                permissions = data["permissions"] = {}
            if not isinstance(permissions, dict):
                raise ValueError("permissions is not an object")
            current = permissions.get("allow")
            current = [] if current is None else [current] if isinstance(current, str) else current
            if not isinstance(current, list):
                raise ValueError("permissions.allow is not a list or a rule")
            missing = [rule for rule in rules if rule not in current]
            if missing:
                permissions["allow"] = [*[rule for rule in current if rule], *missing]
                actions.append(f"Allow {', '.join(rules)} in {file}")
            else:
                notices.append(f"permission rules in {file.parent}")
    except (TypeError, ValueError) as error:
        raise ValueError(f"cannot read {file}: {error}") from None
    changed = []
    for key, entries in defaults.items():
        if key not in data:
            data[key] = entries.copy()
            changed.append(key)
        elif isinstance(current := data[key], dict):
            missing = {name: value for name, value in entries.items() if name not in current}
            if missing:
                current.update(missing)
                changed.append(key)
    notices.extend(f"{key} in {file.parent}" for key in defaults if key not in changed)
    if changed:
        actions.append(f"Set defaults for {', '.join(changed)} in {file}")
    return ((json.dumps(data, indent=2, ensure_ascii=False) + "\n").encode() if actions else None), actions, notices


PROFILE = ("local", "settings.json", None, "Use a readable, writable Claude settings.json with valid JSON", describe_profile)


def read_request() -> dict:
    try:
        request = json.load(sys.stdin)
    except ValueError:
        sys.exit("request is not valid JSON")
    if not isinstance(request, dict):
        sys.exit("request must be a JSON object")
    for name in TEXT_FIELDS:
        if not isinstance(request.get(name), str) or not request[name]:
            sys.exit(f"{name} must be a non-empty string")
    for name in ("model", "resume"):
        if name not in request:
            sys.exit(f"{name} is required (a non-empty string or null)")
        value = request[name]
        if value is not None and (not isinstance(value, str) or not value):
            sys.exit(f"{name} must be a non-empty string or null")
    return request


def plan(request: dict) -> dict:
    model = ["--model", request["model"]] if request["model"] else []
    resume = ["--resume", request["resume"]] if request["resume"] else []
    args = [
        "-p",
        *model,
        "--permission-mode",
        "bypassPermissions",
        "--strict-mcp-config",
        "--output-format",
        "stream-json",
        "--verbose",
        *resume,
    ]
    return {"args": args, "stdin": "brief", "fallback": request["report"] + ".stdout.md"}


if __name__ == "__main__":
    print(json.dumps(plan(read_request())))
