"""
Reads the dispatch request on stdin and prints the plan, including the session on resume.

Standard library only. It never starts the tool and never sees credentials.
"""

import json
import re
import sys
from collections.abc import Callable
from pathlib import Path
from typing import TYPE_CHECKING
from uuid import uuid4

if TYPE_CHECKING:
    from legion.core._settings_models import Provider, ToolDescriptor
    from legion.services.foundry import FoundryRecipe

TEXT_FIELDS = ("brief", "report", "worktree")
INTERACTIVE_MODES = ("--resume", "-r", "--continue", "-c")
NONINTERACTIVE_MODES = {"--help", "-h", "--version", "-V", "--print", "-p"}
FOUNDRY_ERROR = "settings.json is not valid JSON; fix or remove it"
SESSION_ID = re.compile(r'(?:session|thread)[ _-]?id\W{1,4}([0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12})(?=$|[\s",}])', re.IGNORECASE)


def installed_manifests(folder: Path, cache: Path | None, plugin_id: str, manifest: Path) -> tuple[Path, list[Path]] | None:
    if cache is None:
        return None
    try:
        records = json.loads((folder / "plugins/installed_plugins.json").read_text(encoding="utf-8-sig"))["plugins"][plugin_id]
        files = [Path(row["installPath"]) / manifest for row in records if row.get("scope", "user") == "user"]
        return (cache, files) if files else None
    except (OSError, ValueError, TypeError, KeyError, AttributeError):
        return None


def reported_session_id(text: str) -> str | None:
    ids = SESSION_ID.findall(text)
    return ids[-1].lower() if ids else None


def overseer_session(saved: str, folder: Path, _tool: "ToolDescriptor") -> tuple[str, list[str]]:
    projects = folder / "projects"
    if saved and not saved.startswith("-") and not any(char in saved for char in "/\\:") and projects.is_dir() and any((project / f"{saved}.jsonl").is_file() for project in projects.iterdir()):
        return saved, ["--resume", saved]
    session = str(uuid4())
    return session, ["--session-id", session]


def foundry_settings(provider: "Provider", text: str | None, _az_command: Callable[[], Path], _resource: str) -> str:
    try:
        settings = json.loads(text) if text is not None else {}
        if not isinstance(settings, dict):
            raise TypeError
    except (ValueError, TypeError):
        raise ValueError(FOUNDRY_ERROR) from None
    settings["modelPicker"] = {"replaceBuiltInOptions": True, "options": [{"model": item.name, "label": item.name} for item in provider.deployments]}
    return json.dumps(settings, ensure_ascii=False, indent=2) + "\n"


def foundry_environment(provider: "Provider", aliases: list[str]) -> tuple[dict[str, str], list[str]]:
    variables = {
        "CLAUDE_CODE_USE_FOUNDRY": "1",
        "ANTHROPIC_FOUNDRY_BASE_URL": provider.endpoint + "/anthropic",
        "ANTHROPIC_MODEL": provider.default,
    }
    variables.update({f"ANTHROPIC_DEFAULT_{item.alias.upper()}_MODEL": item.name for item in provider.deployments if item.alias})
    clear = [
        "ANTHROPIC_FOUNDRY_RESOURCE",
        "ANTHROPIC_FOUNDRY_API_KEY",
        "ANTHROPIC_FOUNDRY_AUTH_TOKEN",
        "ANTHROPIC_SMALL_FAST_MODEL",
        "CLAUDE_CODE_USE_BEDROCK",
        "CLAUDE_CODE_USE_VERTEX",
        "CLAUDE_CODE_USE_ANTHROPIC_AWS",
        "CLAUDE_CODE_USE_ANTHROPIC_GOOGLE_CLOUD",
        "CLAUDE_CODE_USE_MANTLE",
        "CLAUDE_CODE_USE_GATEWAY",
        *(f"ANTHROPIC_DEFAULT_{alias.upper()}_MODEL" for alias in aliases),
    ]
    return variables, clear


FOUNDRY: "FoundryRecipe" = {
    "config_file": "settings.json",
    "config_error": FOUNDRY_ERROR,
    "render_config": foundry_settings,
    "environment": foundry_environment,
}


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
    return {"args": args, "stdin": "brief", "fallback": request["report"] + ".stdout.md", **({"session": request["resume"]} if resume else {})}


if __name__ == "__main__":
    print(json.dumps(plan(read_request())))
