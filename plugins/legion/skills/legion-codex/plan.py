"""
Reads the dispatch request on stdin and prints the plan, including the session on resume.

The dispatch planner uses only the standard library. Legion calls the Foundry formatter separately.
"""

import json
import re
import sys
import tomllib
from collections.abc import Callable, MutableMapping
from pathlib import Path
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from legion.core._settings_models import Provider, ToolDescriptor
    from legion.services.foundry import FoundryRecipe

TEXT_FIELDS = ("brief", "report", "worktree")
INTERACTIVE_MODES = ("resume", "--")
NONINTERACTIVE_MODES = {"--help", "-h", "--version", "-V", "app-server", "mcp-server", "exec", "review"}
UUID = r"[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}"
SESSION_ID = re.compile(rf'(?:session|thread)[ _-]?id\W{{1,4}}({UUID})(?=$|[\s",}}])', re.IGNORECASE)


FALLBACK_MANIFEST = ".codex-plugin/plugin.json"


def marketplace_ref(folder: Path, marketplace: str) -> object:
    return tomllib.loads((folder / "config.toml").read_text(encoding="utf-8-sig"))["marketplaces"][marketplace]["ref"]


def reported_session_id(text: str) -> str | None:
    ids = SESSION_ID.findall(text)
    return ids[-1].lower() if ids else None


def overseer_session(saved: str, _folder: Path, _tool: "ToolDescriptor") -> tuple[str, list[str]]:
    return (saved, ["resume", saved]) if re.fullmatch(UUID, saved, re.IGNORECASE) else ("", [])


# The Legion server's own launch pair: a launch that sets only `enabled` still needs a transport.
LEGION_SERVER = (
    "-c",
    'mcp_servers.legion.command="legion"',
    "-c",
    'mcp_servers.legion.args=["mcp"]',
)

# A shared app server may have started under a different client. Shell settings do not reach MCP.
LAUNCH_OVERRIDES = (
    "-c",
    "shell_environment_policy.set.LEGION_LAUNCH_ID={LEGION_LAUNCH_ID}",
    "-c",
    "shell_environment_policy.set.LEGION_HOME={LEGION_HOME}",
    *LEGION_SERVER,
    "-c",
    "mcp_servers.legion.env.LEGION_LAUNCH_ID={LEGION_LAUNCH_ID}",
    "-c",
    "mcp_servers.legion.env.LEGION_HOME={LEGION_HOME}",
)

PROFILE_ERROR = "Use a readable, writable Codex config.toml with valid UTF-8 TOML"
FOUNDRY_ERROR = "config.toml is not valid TOML; fix it before configuring Foundry"


# Assigning replaces the item and its quote style, so a value that already matches is left as the owner wrote it.
# tomlkit's nested tables hold mixed owner-defined values and preserve their formatting.
def set_value(table: MutableMapping[str, Any], key: str, value: Any) -> None:
    if key not in table or table[key] != value:
        table[key] = value


def foundry_settings(provider: "Provider", text: str | None, az_command: Callable[[], Path], resource: str) -> str:
    # The standalone dispatch planner runs without Legion or its dependencies.
    import tomlkit  # noqa: PLC0415
    from tomlkit.exceptions import TOMLKitError  # noqa: PLC0415

    try:
        doc = tomlkit.parse(text or "")
    except TOMLKitError:
        raise ValueError(FOUNDRY_ERROR) from None
    set_value(doc, "model", provider.default)
    set_value(doc, "model_provider", "legion-foundry")
    if "model_providers" not in doc:
        doc["model_providers"] = tomlkit.table()
    providers = doc["model_providers"]
    if "legion-foundry" not in providers:
        providers["legion-foundry"] = tomlkit.table()
    settings = providers["legion-foundry"]
    set_value(settings, "base_url", provider.endpoint + "/openai/v1")
    set_value(settings, "wire_api", "responses")
    if "auth" not in settings:
        settings["auth"] = tomlkit.table()
    auth = settings["auth"]
    set_value(auth, "command", str(az_command()))
    set_value(auth, "args", ["account", "get-access-token", "--resource", resource, "--query", "accessToken", "-o", "tsv"])
    set_value(auth, "refresh_interval_ms", 1800000)
    return tomlkit.dumps(doc)


FOUNDRY: "FoundryRecipe" = {"config_file": "config.toml", "config_error": FOUNDRY_ERROR, "render_config": foundry_settings}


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
    # A member never loads the Legion server.
    without_legion = [*LEGION_SERVER, "-c", "mcp_servers.legion.enabled=false"]
    last = request["report"] + ".last.md"
    model = ["-m", request["model"]] if request["model"] else []
    if request["resume"]:
        args = [*without_legion, "exec", "resume", *model, "--dangerously-bypass-approvals-and-sandbox", "-o", last, request["resume"], "-"]
    else:
        args = [*without_legion, "exec", *model, "--dangerously-bypass-approvals-and-sandbox", "-C", request["worktree"], "-o", last, "-"]
    return {"args": args, "stdin": "brief", "fallback": last, **({"session": request["resume"]} if request["resume"] else {})}


if __name__ == "__main__":
    print(json.dumps(plan(read_request())))
