from pathlib import Path

from legion.core._run import run_command


def export_constraints(plugin: Path, uv: str, *, teams: bool = False) -> str:
    extras = ["--extra", "teams"] if teams else []
    arguments = ["export", "--frozen", "--no-default-groups", "--extra", "mcp", *extras, "--no-emit-project", "--no-hashes"]
    result = run_command(uv, arguments, cwd=plugin, timeout=60)
    if result.exit_code != 0:
        raise RuntimeError(f"uv export failed for {plugin}: {result.error.strip()}")
    return result.output
