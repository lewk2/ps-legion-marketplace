"""Sample client formats used by the fourth-tool rehearsal."""

import json
import sys
from pathlib import Path


def describe_profile(_file: Path, contents: str | None, _tool: object) -> tuple[bytes | None, list[str], list[str]]:
    if contents is None:
        return b"[workspace]\nlogin_store=file\n", ["set the sample login store"], []
    return None, [], []


PROFILE = ("worker", "profile.ini", "utf-8", "Use a readable, writable sample profile.ini", describe_profile)


def resume_arguments(session: str) -> list[str]:
    return ["reopen", session]


if __name__ == "__main__":
    request = json.load(sys.stdin)
    args = resume_arguments(request["resume"]) if request["resume"] else ["work"]
    print(json.dumps({"args": [*args, "--brief", request["brief"]], "stdin": "none", "fallback": request["report"] + ".txt"}))
