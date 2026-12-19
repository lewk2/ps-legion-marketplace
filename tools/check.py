import os
import shutil
import subprocess
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
UV = ["uv", "run", "--project", "plugins/legion", "--frozen", "--extra", "mcp", "--extra", "teams", "--group", "dev"]
RUFF_PATHS = ["plugins/legion/src", "tests/python", "tests/integration", "tools", "tests/playground", "plugins/legion/skills"]


def main(pytest_args: list[str]) -> int:
    env = os.environ.copy()
    env.setdefault("UV_PROJECT_ENVIRONMENT", str(REPO / ".legion/temp/python/env-gate"))
    if "LEGION_TEST_PWSH" not in env:
        pwsh = shutil.which("pwsh")
        if pwsh is not None:
            env["LEGION_TEST_PWSH"] = pwsh
        elif env.get("CI"):
            print(f"FAILED to find pwsh in {REPO}", flush=True)
            return 1
        else:
            print("PowerShell 7 not found: its test cases are skipped on this machine", flush=True)

    # Put the gate's marker after caller options and before any literal paths.
    path_separator = pytest_args.index("--") if "--" in pytest_args else len(pytest_args)
    unit_args = [*pytest_args[:path_separator], "-m", "not integration", *pytest_args[path_separator:]]
    steps = (
        ("ruff check", [*UV, "ruff", "check", *RUFF_PATHS]),
        ("ruff format check", [*UV, "ruff", "format", "--check", *RUFF_PATHS]),
        ("pyright", [*UV, "pyright", "--project", "pyproject.toml"]),
        ("pytest", [*UV, "pytest", *unit_args]),
    )
    for name, command in steps:
        print(f"== {name}", flush=True)
        try:
            result = subprocess.run(command, cwd=REPO, env=env, check=False)  # noqa: S603 - The caller chooses PowerShell and pytest arguments.
        except OSError as error:
            print(error, file=sys.stderr, flush=True)
            print(f"FAILED at {name} (exit 1) in {REPO}", flush=True)
            return 1
        if result.returncode:
            print(f"FAILED at {name} (exit {result.returncode}) in {REPO}", flush=True)
            return result.returncode

    print(f"PASSED all checks in {REPO}", flush=True)
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
