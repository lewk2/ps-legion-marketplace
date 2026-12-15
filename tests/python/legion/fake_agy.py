import os
import sys
from pathlib import Path

from fake_cli import log_call, write_shim


def install(bin_dir: Path) -> None:
    write_shim(bin_dir, "agy", Path(__file__).resolve())


if __name__ == "__main__":
    args = sys.argv[2:]
    log_call(Path.home() / "fake-agy.log", args)
    if args == ["--version"]:
        print(os.environ.get("FAKE_AGY_VERSION", "1.5.30"))
    elif args == ["login"]:
        assert os.environ["HOME"] == os.environ["FAKE_AGY_EXPECTED_HOME"]
        assert not any(name.upper().startswith(("GEMINI_", "GOOGLE_", "AGY_")) for name in os.environ)
        assert "LEGION_LAUNCH_ID" not in os.environ
        assert not list((Path(os.environ["LEGION_HOME"]) / ".legion/run").glob("*.launch"))
        print("session id: 12345678-1234-1234-1234-123456789abc")
    else:
        raise SystemExit("unexpected agy command")
