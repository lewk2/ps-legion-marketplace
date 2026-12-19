# Record uv tool changes without touching an interpreter or shell profile.

import json
import os
import runpy
import shutil
import sys
from pathlib import Path

from fake_cli import log_call, stall, write_shim


def main(args: list[str]) -> int:
    state_file = Path(os.environ["FAKE_UV_STATE"])
    log_call(state_file.with_suffix(".log"), args)
    group, *operands = args
    if group == "tool":
        verb, *operands = operands
    elif group == "export":
        verb = group
    else:
        raise ValueError(f"unexpected uv arguments: {args}")
    if os.environ.get("FAKE_UV_STALL") == verb:
        stall(Path(os.environ["LEGION_HOME"]) / "uv-stall-pid")
    if os.environ.get("FAKE_UV_FAIL") == verb:
        print(f"fake uv: {verb} failed", file=sys.stderr)
        return 1

    if verb == "list":
        plain = operands[-2:] == ["--color", "never"]
        if plain:
            operands = operands[:-2]
        assert operands in ([], ["--show-extras"]), args
        color = not plain and any(os.environ.get(name) == "1" for name in ("CLICOLOR_FORCE", "FORCE_COLOR"))
        return list_tools(state_file, show_extras=bool(operands), color=color)
    if verb == "dir":
        print(os.environ["UV_TOOL_BIN_DIR" if operands == ["--bin"] else "UV_TOOL_DIR"])
    elif verb == "export":
        assert (Path.cwd() / "plugin.json").is_file()
        print("fake-dependency==1.0.0")
        if "teams" in operands:
            print("keyring==25.7.0\nmicrosoft-teams-apps==2.2.1\nmicrosoft-teams-api==2.2.1")
    elif verb == "install":
        install(state_file, operands)
    elif verb == "uninstall":
        assert operands == ["legion"]
        state_file.unlink()
        shutil.rmtree(Path(os.environ["UV_TOOL_DIR"]) / "legion")
        bin_dir = Path(os.environ["UV_TOOL_BIN_DIR"])
        (bin_dir / ("legion.cmd" if sys.platform == "win32" else "legion")).unlink(missing_ok=True)
    elif verb == "update-shell":
        if sys.platform == "win32":
            Path(os.environ["LEGION_TEST_USER_PATH_FILE"]).write_text(os.environ["UV_TOOL_BIN_DIR"], encoding="utf-8")
        else:
            state_file.with_suffix(".path").write_text(os.environ["PATH"], encoding="utf-8")
    else:
        raise ValueError(f"unexpected uv arguments: {args}")
    return 0


def list_tools(state_file: Path, *, show_extras: bool, color: bool) -> int:
    if show_extras:
        listing = os.environ.get("FAKE_UV_EXTRAS_LISTING")
        if listing == "unsupported":
            # uv can report argument errors before applying --color.
            error = "error: unexpected argument '--show-extras' found"
            if "CLICOLOR_FORCE" in os.environ and "NO_COLOR" not in os.environ:
                error = f"\x1b[1m{error}\x1b[0m"
            print(error + "\n\nUsage: uv tool list [OPTIONS]\n\nFor more information, try '--help'.", file=sys.stderr)
            return 2
        if listing == "failed":
            print("error: failed to read installed tools", file=sys.stderr)
            return 2
    if state_file.exists():
        state = json.loads(state_file.read_text(encoding="utf-8"))
        if "version" in state:
            extras = f" [extras: {', '.join(state['extras'])}]" if show_extras else ""
            line = f"legion v{state['version']}{extras}"
            print((f"\x1b[1m{line}\x1b[0m" if color else line) + "\n- legion")
    return 0


def install(state_file: Path, operands: list[str]) -> None:
    spec, flag, constraints, reinstall = operands
    source, _, extras = spec.rpartition("[")
    assert extras in ("mcp]", "mcp,teams]")
    assert (flag, reinstall) == ("--constraints", "--reinstall")
    pins = Path(constraints).read_text(encoding="utf-8")
    assert "fake-dependency==1.0.0" in pins
    assert ("keyring==25.7.0" in pins) == (extras == "mcp,teams]")
    root = Path(source)
    version = json.loads((root / "plugin.json").read_text(encoding="utf-8"))["version"]
    tool = Path(os.environ["UV_TOOL_DIR"]) / "legion"
    tool.mkdir(parents=True, exist_ok=True)
    selected = extras[:-1].split(",")
    requirement = ", ".join(('name = "legion"', f"extras = {json.dumps(selected)}", f"directory = {json.dumps(str(root), ensure_ascii=False)}"))
    (tool / "uv-receipt.toml").write_text(f"[tool]\nrequirements = [{{ {requirement} }}]\n", encoding="utf-8")
    state_file.write_text(json.dumps({"version": version, "source": str(root), "extras": selected}), encoding="utf-8")
    bin_dir = Path(os.environ["UV_TOOL_BIN_DIR"])
    if os.environ.get("FAKE_UV_MISSING_ENTRY"):
        (bin_dir / ("legion.cmd" if sys.platform == "win32" else "legion")).unlink()
    else:
        write_shim(bin_dir, "legion", Path(__file__))


if __name__ == "__main__":
    if sys.argv[1] == "legion":
        del sys.argv[1]
        runpy.run_module("legion.cli", run_name="__main__")
    assert sys.argv[1] == "uv"
    raise SystemExit(main(sys.argv[2:]))
