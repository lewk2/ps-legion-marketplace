"""Send a bounded evidence batch to one isolated, headless Haiku session."""

import json
import os
import re
import subprocess
from pathlib import Path
from tempfile import TemporaryDirectory

from sources import Event

COMMAND = [
    "claude",
    "-p",
    "--model",
    "haiku",
    "--tools",
    "",
    "--strict-mcp-config",
    "--mcp-config",
    '{"mcpServers":{}}',
    "--no-session-persistence",
    "--setting-sources",
    "",
    "--verbose",
    "--output-format",
    "stream-json",
]
RUNTIME = ("PATH", "HOME", "USER", "USERNAME", "USERPROFILE", "SYSTEMROOT", "WINDIR", "APPDATA", "LOCALAPPDATA", "TMPDIR", "TMP", "TEMP", "LANG", "LC_ALL", "LC_CTYPE")

CREDENTIAL = re.compile(
    r"(?i)-----BEGIN |\bbearer\s+|(?:api[-_ ]?key|access[-_ ]?key|private[-_ ]?key|token|password|passwd|secret|authorization)[\"']?\s*[:=]"
    r"|\b(?:gh[pousr]_|github_pat_|sk-|xox[baprs]-|eyJ[\w-]+\.eyJ)"
)
PATH_START = re.compile(r"file:/|[a-zA-Z]:[/\\]|\\\\|(?<![\w.])[/\\]|~[/\\]")


def redact(text: str) -> str:
    if CREDENTIAL.search(text):
        return "[redacted]"
    path = PATH_START.search(text)
    if path:
        text = text[: path.start()] + "[path]"
    return text.encode("utf-8")[:1024].decode("utf-8", "ignore")


class IsolationError(ValueError):
    """The client did not establish an isolated session."""


class ProviderError(ValueError):
    """The provider rejected an isolated call."""


def prompt(events: list[Event], handoff: dict) -> bytes:
    instructions = (Path(__file__).with_name("references") / "prompt.md").read_bytes().strip()
    body = bytearray(instructions)
    for field in ("stage", "activity"):
        if value := handoff.get(field):
            body.extend(f"\n\n{field}: {redact(value)}".encode())
    # Show the newest evidence first so the attribution is present even in a large batch.
    for event in reversed(events):
        text = f"{event['type']}: {event['detail']}"
        body.extend(b"\n\n" + redact(text).encode())
        if len(body) >= 8192:
            break
    return body[:8192].decode("utf-8", "ignore").encode()


def unique_fields(pairs: list[tuple]) -> dict:
    obj = dict(pairs)
    if len(obj) != len(pairs):
        raise ValueError("duplicate JSON field")
    return obj


def validate_reply(raw: str) -> dict:
    fence = re.fullmatch(r"```(?:json)?\r?\n(.*?)\r?\n```", raw.strip(), re.DOTALL)
    if fence:
        raw = fence[1]
    obj = json.loads(raw, object_pairs_hook=unique_fields)
    if not isinstance(obj, dict) or obj.keys() != {"whatHappened"}:
        raise ValueError("unexpected narration fields")
    value = obj["whatHappened"]
    if value is not None:
        if not isinstance(value, str) or len(value) > 240:
            raise ValueError("invalid narration text")
        value.encode("utf-8")  # Reject unpaired surrogate escapes before publication.
    return obj


def result_text(event: dict) -> str:
    if event.get("is_error") is True:
        raise ProviderError
    result = event.get("result")
    if event.get("subtype") != "success" or event.get("is_error") is not False or not isinstance(result, str):
        raise ValueError("Invalid narration result")
    return result


def stream_reply(output: bytes) -> dict:
    initialized = False
    result = None
    for line in output.splitlines():
        try:
            event = json.loads(line, object_pairs_hook=unique_fields)
            if not isinstance(event, dict):
                raise TypeError("Invalid stream event")
        except (TypeError, ValueError, RecursionError) as error:
            if not initialized:
                raise IsolationError from error
            raise
        if event.get("type") == "system" and event.get("subtype") == "init":
            if initialized or event.get("tools") != [] or event.get("mcp_servers") != []:
                raise IsolationError
            initialized = True
        elif event.get("type") == "assistant":
            if not initialized:
                raise IsolationError
            if any(block.get("type") == "tool_use" for block in event["message"]["content"]):
                raise IsolationError
        elif event.get("type") == "result":
            if not initialized:
                raise IsolationError
            if result is not None:
                raise ValueError("duplicate narration result")
            result = result_text(event)
    if not initialized:
        raise IsolationError
    if result is None:
        raise ValueError("missing narration result")
    return validate_reply(result)


def narrate(repo: Path, login: Path, batch: list[Event], handoff: dict) -> dict:
    env = {name: os.environ[name] for name in RUNTIME if name in os.environ}
    env["CLAUDE_CONFIG_DIR"] = str(login)
    evidence = prompt(batch, handoff)
    with TemporaryDirectory(prefix="legion-narrator-") as cwd:
        if Path(cwd).resolve().is_relative_to(repo):
            raise IsolationError
        response = subprocess.run(COMMAND, cwd=cwd, env=env, input=evidence, capture_output=True, timeout=45, check=False)  # noqa: S603
    reply = stream_reply(response.stdout)
    response.check_returncode()
    return reply
