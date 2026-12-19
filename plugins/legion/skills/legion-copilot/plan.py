"""
Dispatch plan for Legion: reads the request JSON on stdin, prints the {args, stdin, fallback, session} plan.

The dispatch planner uses only the standard library. Legion calls the Foundry renderer separately.
"""

import json
import re
import sys
from pathlib import Path
from typing import TYPE_CHECKING
from uuid import uuid4

if TYPE_CHECKING:
    from legion.core._settings_models import Provider, ToolDescriptor
    from legion.services.foundry import FoundryRecipe

TEXT_FIELDS = ("brief", "report", "worktree", "run")
INTERACTIVE_MODES = ("--resume", "--continue", "-i", "--interactive")
NONINTERACTIVE_MODES = {"--help", "-h", "--version", "-V", "--print", "-p"}
PROFILE = None
UUID = r"[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}"
SESSION_ID = re.compile(rf'(?:session|thread)[ _-]?id\W{{1,4}}({UUID})(?=$|[\s",}}])', re.IGNORECASE)


def _marketplace_settings(folder: Path, marketplace: str) -> tuple[dict, dict]:
    settings = json.loads((folder / "settings.json").read_text(encoding="utf-8-sig"))
    return settings, settings["extraKnownMarketplaces"][marketplace]["source"]


def marketplace_ref(folder: Path, marketplace: str) -> object:
    return _marketplace_settings(folder, marketplace)[1]["ref"]


def installed_manifests(folder: Path, _cache: Path | None, plugin_id: str, manifest: Path) -> tuple[Path, list[Path]] | None:
    name, _, marketplace = plugin_id.partition("@")
    try:
        settings, source = _marketplace_settings(folder, marketplace)
        if source["source"] != "directory" or not isinstance(settings["enabledPlugins"][plugin_id], bool):
            return None
        root = Path(source["path"])
        registry = json.loads((root / ".claude-plugin/marketplace.json").read_text(encoding="utf-8-sig"))
        files = [root / row["source"] / manifest for row in registry["plugins"] if row["name"] == name and isinstance(row["source"], str)]
        if registry["name"] == marketplace and files:
            return root, files
    except (OSError, ValueError, TypeError, KeyError):
        return None
    return None


def reported_session_id(text: str) -> str | None:
    ids = SESSION_ID.findall(text)
    return ids[-1].lower() if ids else None


def overseer_session(saved: str, folder: Path, tool: "ToolDescriptor") -> tuple[str, list[str]]:
    if tool.member_resume is not None and re.fullmatch(UUID, saved, re.IGNORECASE):
        directory = folder / tool.member_resume.directory
        session = directory / saved
        if session.is_dir() and not any(path.is_symlink() or path.is_junction() for path in (directory, session)):
            return saved, [tool.member_resume.argument_prefix + saved]
    return "", []


def foundry_providers(provider: "Provider", bearer: str) -> bytes:
    data = {
        "providers": [{"name": "legion-foundry", "type": "anthropic", "baseUrl": provider.endpoint + "/anthropic", "bearerToken": bearer, "headers": {"anthropic-version": "2023-06-01"}}],
        "models": [{"id": item.name, "provider": "legion-foundry", "modelId": item.model or item.name, "wireModel": item.name} for item in provider.deployments],
    }
    return json.dumps(data, ensure_ascii=False, separators=(",", ":")).encode("utf-8")


FOUNDRY: "FoundryRecipe" = {
    "temporary_prefix": "copilot-providers",
    "temporary_suffix": ".json",
    "temporary_env": "COPILOT_PROVIDERS_CONFIG",
    "render_temporary": foundry_providers,
}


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
    resume = request["resume"]
    session = resume or str(uuid4())
    if resume:
        descriptor = json.loads(Path(__file__).with_name("tool.json").read_bytes())
        session_arg = descriptor["memberResume"]["argumentPrefix"] + session
    else:
        session_arg = f"--session-id={session}"
    model = ["--model", request["model"]] if request["model"] else []
    words = f"Read and follow the task in {request['brief']}. If a read is refused, name the refused path in the report at {request['report']}."
    args = [session_arg, *model, "-p", words, "-s", "--allow-all-tools", "--deny-tool=shell(git push)", f"--add-dir={request['run']}", "--disable-mcp-server", "legion"]
    return {"args": args, "stdin": "none", "fallback": request["report"] + ".stdout.md", "session": session}


if __name__ == "__main__":
    print(json.dumps(plan(read_request())))
