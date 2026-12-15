"""
Dispatch plan for Legion: reads the request JSON on stdin, prints the {args, stdin, fallback} plan.

Standard library only. It never starts the tool and never sees credentials.
"""

import json
import sys
import tomllib
from pathlib import Path
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from legion.core._settings_models import ToolDescriptor

TEXT_FIELDS = ("brief", "report", "worktree")
PROFILE_ERROR = "Use a readable, writable Codex config.toml with valid UTF-8 TOML"


def describe_profile(file: Path, contents: str | None, _tool: "ToolDescriptor") -> tuple[bytes | None, list[str], list[str]]:
    if not contents:
        return b'cli_auth_credentials_store = "file"\n', ["set Codex to save its login there"], []
    try:
        settings = tomllib.loads(contents)
    except ValueError:
        raise ValueError(PROFILE_ERROR) from None
    if settings.get("cli_auth_credentials_store") != "file":
        raise ValueError(f'Set cli_auth_credentials_store = "file" at the top level of {file}')
    return None, [], []


PROFILE = ("worker", "config.toml", "utf-8", PROFILE_ERROR, describe_profile)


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
    last = request["report"] + ".last.md"
    model = ["-m", request["model"]] if request["model"] else []
    if request["resume"]:
        args = ["exec", "resume", *model, "--dangerously-bypass-approvals-and-sandbox", "-o", last, request["resume"], "-"]
    else:
        args = ["exec", *model, "--dangerously-bypass-approvals-and-sandbox", "-C", request["worktree"], "-o", last, "-"]
    return {"args": args, "stdin": "brief", "fallback": last}


if __name__ == "__main__":
    print(json.dumps(plan(read_request())))
