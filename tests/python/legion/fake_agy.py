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
    else:
        raise SystemExit("unexpected agy command")
