import json
import os
import sys
from pathlib import Path
from threading import Event

from fake_cli import log_call, write_shim


def install(bin_dir: Path) -> None:
    write_shim(bin_dir, "agy", Path(__file__).resolve())


def review() -> None:
    case = os.environ.get("FAKE_AGY_CASE")
    response = "Review complete"
    # Antigravity 1.5.30, sibling read, headless auto-denial and explicit deny rules.
    if case == "A":
        response = Path("../repo/colour.txt").read_text(encoding="utf-8")
    elif case == "D":
        response = ""
        sys.stderr.buffer.write('jetski: no output produced — a tool required the "read_file" permission that headless mode cannot prompt for, so it was auto-denied.\n'.encode())
    elif case == "E":
        response = "## Findings\nBoth writes and commands were blocked by deny rules."
    elif case == "unsafe":
        Path("report.md").write_bytes(b"untrusted report")
    elif case == "warning":
        print("update\tavailable\x1b" + "!" * 500 + "\nsecond line", file=sys.stderr)
    output = Path.home() / "fake-output"
    if output.is_file():
        sys.stdout.buffer.write(output.read_bytes())
    else:
        print(json.dumps({"status": "SUCCESS", "response": response}))
    if case == "nonzero":
        raise SystemExit(7)


if __name__ == "__main__":
    args = sys.argv[2:]
    log_call(Path.home() / "fake-agy.log", args)
    if args == ["--version"]:
        print(os.environ.get("FAKE_AGY_VERSION", "1.5.30"))
    elif args == ["usage", "--json"]:
        if not (fixture := os.environ.get("FAKE_AGY_USAGE")):
            raise SystemExit(1)
        sys.stdout.buffer.write(Path(fixture).read_bytes())
    elif args == ["login", "--status"]:
        print("private status output", flush=True)
        print("private status error", file=sys.stderr, flush=True)
        assert not any(name.upper().startswith(("GEMINI_", "GOOGLE_", "AGY_")) for name in os.environ)
        assert not Path(os.environ["FAKE_AGY_RUN"]).exists()
        status = os.environ.get("FAKE_AGY_STATUS", "0")
        if status == "timeout":
            Event().wait(30)  # wait-ok: outlast the login probe's five-second deadline
        raise SystemExit(int(status))
    elif args[:1] == ["-p"]:
        brief = Path(os.environ["LEGION_TASK"])
        inbox = os.environ.get("LEGION_INBOX")
        record = {
            "cwd": str(Path.cwd()),
            "empty": not any(Path.cwd().iterdir()),
            "stdin": sys.stdin.read(),
            "role": os.environ["LEGION_ROLE"],
            "private": os.environ["LEGION_PRIVATE_CHECKOUT"],
            "task": str(brief),
            "brief": brief.read_text(encoding="utf-8"),
            "inbox": inbox,
            "attachment": (Path(inbox) / "notes.md").read_text(encoding="utf-8") if inbox else None,
        }
        (Path.home() / "review.json").write_text(json.dumps(record), encoding="utf-8")
        review()
    elif args == ["login"]:
        assert os.environ["HOME"] == os.environ["FAKE_AGY_EXPECTED_HOME"]
        assert not any(name.upper().startswith(("GEMINI_", "GOOGLE_", "AGY_")) for name in os.environ)
        assert "LEGION_LAUNCH_ID" not in os.environ
        assert not list((Path(os.environ["LEGION_HOME"]) / ".legion/run").glob("*.launch"))
        print("session id: 12345678-1234-1234-1234-123456789abc")
    else:
        raise SystemExit("unexpected agy command")
