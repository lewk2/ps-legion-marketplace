"""Plan a local read-only review without starting the tool."""

import json
import sys
from pathlib import Path


def read_grant(value: str) -> str:
    path = Path(value)
    # Permission patterns must name one literal target, even before the run is staged.
    ambiguous = "*?[]{}()," + ("\\" if sys.platform != "win32" else "")
    if not path.is_absolute() or not path.name or ".." in path.parts or str(path) != value or not value.isprintable() or any(char in value for char in ambiguous):
        sys.exit("read permissions require literal absolute paths")
    return f"read_file({value})"


def plan(request: dict) -> dict:
    if request.get("mode") != "review" or request.get("resume") is not None:
        sys.exit("agy supports fresh reviews only")
    for field in ("brief", "worktree", "report", "inbox"):
        if field == "inbox" and field not in request:
            continue
        if not isinstance(request.get(field), str) or not request[field]:
            sys.exit(f"{field} must be a non-empty string")
    brief, repo = request["brief"], request["worktree"]
    allow = [read_grant(brief), read_grant(repo)]
    if "inbox" in request:
        allow.append(read_grant(request["inbox"]))
    settings = {
        "agentMode": "",
        "toolPermission": "request-review",
        "modelProvider": "",
        "useG1Credits": False,
        "allowNonWorkspaceAccess": False,
        "permissions": {
            "allow": allow,
            "ask": [],
            "deny": ["write_file(*)", "command(*)", "mcp(*)", "read_url(*)", "execute_url(*)"],
        },
    }
    args = [
        "-p",
        f"Read {brief} and review {repo} as instructed. Return only the Markdown report.",
        "--output-format",
        "json",
        "--disable-slash-commands",
        "--print-timeout",
        "30m",
        "--settings",
        json.dumps(settings),
    ]
    model = request.get("model")
    if model is not None:
        if not isinstance(model, str) or not model:
            sys.exit("model must be a non-empty string or null")
        args.extend(["--model", model])
    return {"args": args, "stdin": "none", "fallback": request["report"]}


try:
    request = json.load(sys.stdin)
except ValueError:
    sys.exit("request is not valid JSON")
if not isinstance(request, dict):
    sys.exit("request must be a JSON object")
print(json.dumps(plan(request)))
