"""Sample client formats used by the fourth-tool rehearsal."""

import json
import sys
from pathlib import Path
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from legion.core._settings_models import Provider
    from legion.services.foundry import FoundryRecipe


INTERACTIVE_MODES = ("studio", "reopen")
NONINTERACTIVE_MODES = {"--batch"}


def describe_profile(_file: Path, contents: str | None, _tool: object) -> tuple[bytes | None, list[str], list[str]]:
    if contents is None:
        return b"[workspace]\nlogin_store=file\n", ["set the sample login store"], []
    return None, [], []


PROFILE = ("worker", "profile.ini", "utf-8", "Use a readable, writable sample profile.ini", describe_profile)


def foundry_environment(provider: "Provider", _aliases: list[str]) -> tuple[dict[str, str], list[str]]:
    return {"SAMPLE_DEPLOYMENT": provider.default}, []


FOUNDRY: "FoundryRecipe" = {"environment": foundry_environment}


def resume_arguments(session: str) -> list[str]:
    return ["reopen", session]


def overseer_session(saved: str, _folder: Path, _tool: object) -> tuple[str, list[str]]:
    return saved, resume_arguments(saved) if saved else []


if __name__ == "__main__":
    request = json.load(sys.stdin)
    session = request["resume"]
    args = resume_arguments(session) if session else ["work"]
    print(json.dumps({"args": [*args, "--brief", request["brief"]], "stdin": "none", "fallback": request["report"] + ".txt", **({"session": session} if session else {})}))
