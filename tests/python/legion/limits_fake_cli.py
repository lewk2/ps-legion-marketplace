# A stand-in for claude, codex, copilot, git and az. Its wrapper names it in LEGION_FAKE_NAME; the test
# chooses its behavior through LEGION_FAKE_* variables, or LEGION_FAKE_<NAME>_* for one fake only.
from contextlib import suppress
import json
import os
import subprocess
import sys
import time
from datetime import UTC, datetime
from pathlib import Path
from fake_log import append_json_line
from waiting import WaitTimeoutError, eventually

# Publish readiness only after closing the PID file. Readers never need to open the marker.
SLEEPER = """
import os, sys, time
from pathlib import Path

pid = Path(sys.argv[1])
part = pid.with_suffix(".part")
part.write_text(str(os.getpid()), encoding="utf-8")
part.replace(pid)
pid.with_suffix(".ready").touch()
time.sleep(60)
"""


def setting(name: str) -> str:
    return os.environ.get(f"LEGION_FAKE_{name}", "")


# az and git read only their own AZ_ and GIT_ settings, so a tool's answer is never theirs.
def own_setting(name: str, key: str) -> str:
    value = setting(f"{name.upper()}_{key}")
    return value if value or name in ("az", "git") else setting(key)


def write_session(codex_home: Path) -> None:
    folder = codex_home / "sessions" / "2026" / "11" / "22"
    folder.mkdir(parents=True, exist_ok=True)
    records = [json.loads(line) for line in Path(own_setting("codex", "SESSION")).read_text(encoding="utf-8").splitlines() if '"session_meta"' not in line]
    session = setting("SESSION_ID") or "0a1b2c3d-4e5f-4a6b-8c7d-9e0f1a2b3c4d"
    metadata = {"type": "session_meta", "payload": {"id": session}}
    observed = datetime.now(UTC).isoformat()
    lines = [metadata, *[{"timestamp": observed, **record} for record in records]]
    (folder / f"rollout-2026-11-22T00-00-00-{session}.jsonl").write_text("".join(json.dumps(line) + "\n" for line in lines), encoding="utf-8")
    print(f"session id: {session}", file=sys.stderr)
    if setting("CONCURRENT"):
        other = {"type": "session_meta", "payload": {"id": "9a1b2c3d-4e5f-4a6b-8c7d-9e0f1a2b3c4d"}}
        reading = {"timestamp": observed, "rate_limits": {"primary": {"used_percent": 99, "window_minutes": 300}}}
        (folder / f"rollout-2026-11-21T00-00-00-{other['payload']['id']}.jsonl").write_text(f"{json.dumps(other)}\n{json.dumps(reading)}\n", encoding="utf-8")


def metadata(name: str, fixture: str) -> int:
    responses = json.loads(Path(fixture).read_text(encoding="utf-8"))
    framed = name == "copilot"
    stream = sys.stdin.buffer
    output = sys.stdout.buffer
    requests = Path(setting("LOG")) / f"{name}.requests.jsonl"
    while line := stream.readline():
        if framed:
            length = int(line.removeprefix(b"Content-Length: "))
            assert stream.readline() == b"\r\n"
            line = stream.read(length)
        request = json.loads(line)
        append_json_line(requests, request)
        method = request["method"]
        if method == "initialized":
            continue
        response = responses[method]
        if response == "hang":
            marker = Path(setting("LOG")) / "grandchild.pid"
            subprocess.Popen([sys.executable, "-c", SLEEPER, str(marker)])
            time.sleep(60)  # wait-ok: emulate a hung metadata request until the probe times out
            return 1
        if isinstance(response, str):
            output.write(response.encode("utf-8") + b"\n")
        else:
            if method == "session.create" and "result" in response:
                response["result"]["sessionId"] = request["params"]["sessionId"]
            if method == "session.quota.refresh" and "result" in response:
                for quota in response["result"].get("providerQuotas", []):
                    if quota.get("observedAt") == "now":
                        quota["observedAt"] = datetime.now(UTC).isoformat(timespec="milliseconds")
            envelope = {"jsonrpc": "2.0", "id": request["id"], **response}
            data = json.dumps(envelope).encode("utf-8")
            output.write(f"Content-Length: {len(data)}\r\n\r\n".encode("ascii") + data if framed else data + b"\n")
        output.flush()
    return 0


def main() -> int:
    name = setting("NAME")
    if name == "copilot" and "--version" in sys.argv[1:]:
        print("GitHub Copilot CLI 1.0.125.")
        return 0
    native = "app-server" in sys.argv or "--stdio" in sys.argv
    fixture = own_setting(name, "METADATA") if native else ""
    call = {
        "pid": os.getpid(),
        "arguments": sys.argv[1:],
        "folder": str(Path.cwd()),
        "stdin": "" if native else sys.stdin.read(),
        "config": {key: os.environ.get(key) for key in ("CLAUDE_CONFIG_DIR", "CODEX_HOME", "COPILOT_HOME", "AZURE_CONFIG_DIR")},
        "telegram": [os.environ.get("TELEGRAM_STATE_DIR"), any(name.upper() == "TELEGRAM_BOT_TOKEN" for name in os.environ)],
        "ambient_auth": sorted(key for key in os.environ if key.upper() in ("OPENAI_API_KEY", "GH_TOKEN", "CLAUDE_CODE_OAUTH_TOKEN")),
        "gh_config": os.environ.get("GH_CONFIG_DIR"),
    }
    # Keep only the variables asserted by the Foundry tests; the parent may carry credentials.
    names = (
        "LEGION_HOME",
        "CLAUDE_CONFIG_DIR",
        "CODEX_HOME",
        "COPILOT_HOME",
        "COPILOT_PROVIDERS_CONFIG",
        "CLAUDE_CODE_USE_FOUNDRY",
        "ANTHROPIC_FOUNDRY_BASE_URL",
        "ANTHROPIC_MODEL",
        "ANTHROPIC_DEFAULT_OPUS_MODEL",
        "CLAUDE_CODE_USE_BEDROCK",
        "PATH",
        "UV_PROJECT_ENVIRONMENT",
        "VIRTUAL_ENV",
    )
    call["environment"] = {name: os.environ[name] for name in names if name in os.environ}
    call["foundry_names"] = sorted(name for name in os.environ if name.startswith("ANTHROPIC_FOUNDRY"))
    providers = Path(os.environ.get("COPILOT_PROVIDERS_CONFIG", ""))
    fake_home = setting("HOME")
    fixture_temp = Path(fake_home) / ".legion" / "temp" if fake_home else None
    call["providers"] = providers.read_text(encoding="utf-8") if fixture_temp and providers.resolve().parent == fixture_temp.resolve() and providers.is_file() else None
    append_json_line(Path(setting("LOG")) / f"{name}.jsonl", call)
    if name == "claude" and sys.argv[1:3] == ["-p", "/usage"] and own_setting(name, "RENEW"):
        credentials = Path(os.environ["CLAUDE_CONFIG_DIR"]) / ".credentials.json"
        credentials.write_text('{"claudeAiOauth":{"accessToken":"renewed-fixture","expiresAt":4102444800000}}', encoding="utf-8")
    if fixture:
        return metadata(name, fixture)
    if native:
        if error := own_setting(name, "STDERR"):
            sys.stderr.write(Path(error).read_text(encoding="utf-8"))
        return int(own_setting(name, "EXIT") or "1")
    if name == "az" and setting("AZ_ANSWERS"):
        # Foundry tests choose one fake response per az argument list; no Azure command or network runs.
        answers = json.loads(Path(setting("AZ_ANSWERS")).read_text(encoding="utf-8"))
        answer = answers.get(" ".join(sys.argv[1:]), {"exit": 1, "stderr": "unexpected fake az call"})
        sys.stdout.write(answer.get("stdout", ""))
        sys.stderr.write(answer.get("stderr", ""))
        return int(answer.get("exit", 0))
    if delay := own_setting(name, "DELAY"):
        time.sleep(float(delay))  # wait-ok: inject the configured fake CLI response latency
    if name == "git" and not own_setting(name, "EXIT") and not own_setting(name, "SLEEP"):
        (Path(sys.argv[2]) / ".git").mkdir()
        return 0
    if own_setting(name, "SLEEP"):
        marker = Path(setting("LOG")) / "grandchild.pid"
        subprocess.Popen([sys.executable, "-c", SLEEPER, str(marker)], start_new_session=bool(own_setting(name, "DETACH")))
        with suppress(WaitTimeoutError):
            eventually(marker.is_file, "fake CLI grandchild PID file", timeout=20)
        time.sleep(float(own_setting(name, "SLEEP")))  # wait-ok: model an unresponsive CLI for the configured duration
    if own_setting(name, "STDOUT"):
        sys.stdout.write(Path(own_setting(name, "STDOUT")).read_text(encoding="utf-8"))
    if own_setting(name, "STDERR"):
        sys.stderr.write(Path(own_setting(name, "STDERR")).read_text(encoding="utf-8"))
    if name == "codex" and own_setting(name, "SESSION"):
        write_session(Path(os.environ["CODEX_HOME"]))
    return int(own_setting(name, "EXIT") or "0")


if __name__ == "__main__":
    sys.exit(main())
