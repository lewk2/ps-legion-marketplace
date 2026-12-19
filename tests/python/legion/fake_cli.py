# Local stand-ins for the plugin CLIs and the sample client's listing format.

import json
import os
import shlex
import shutil
import subprocess
import sys
from pathlib import Path
from typing import Any

import psutil
from fake_log import append_json_line

CONFIG = {"claude": "CLAUDE_CONFIG_DIR", "codex": "CODEX_HOME", "copilot": "COPILOT_HOME"}
BANNERS = {"claude": "2.1.0 (Claude Code)", "codex": "codex-cli 0.172.0", "copilot": "GitHub Copilot CLI 1.0.125."}
MARKETPLACE = "ps-legion-marketplace"
PLUGIN = f"legion@{MARKETPLACE}"


def write_shim(bin_dir: Path, name: str, script: Path) -> None:
    bin_dir.mkdir(parents=True, exist_ok=True)
    if sys.platform == "win32":
        (bin_dir / f"{name}.cmd").write_text(f'@echo off\n"{sys.executable}" "{script}" "%~n0" %*\n', encoding="utf-8")
    else:
        shim = bin_dir / name
        command = shlex.join([sys.executable, str(script)])
        shim.write_text(f'#!/bin/sh\nexec {command} "${{0##*/}}" "$@"\n', encoding="utf-8")
        shim.chmod(0o755)


def log_call(path: Path, args: list[str]) -> None:
    append_json_line(path, args)


def stall(path: Path) -> None:
    with subprocess.Popen([sys.executable, "-c", "import sys; sys.stdin.buffer.read(1)"], stdin=subprocess.PIPE) as child:
        pending = path.with_suffix(".tmp")
        pending.write_text(json.dumps([child.pid, psutil.Process(child.pid).create_time()]), encoding="ascii")
        pending.replace(path)
        try:
            child.wait(timeout=180)
        except subprocess.TimeoutExpired:
            child.kill()
            raise


def plugin_root(tool: str, folder: Path, plugin: str = PLUGIN) -> Path:
    name, market = plugin.split("@")
    if tool == "copilot":
        return folder / "installed-plugins" / market / name
    return folder / "plugins/cache" / market / name


def list_plugins(tool: str, folder: Path, installed: list[str], disabled: list[str], operands: list[str]) -> None:
    if tool == "codex":
        json_option, marketplace_option, marketplace = operands
        assert [json_option, marketplace_option] == ["--json", "--marketplace"], operands
    else:
        assert operands == ["--json"], operands
        marketplace = None
    rows = []
    for plugin in installed:
        name, market = plugin.split("@")
        if marketplace is not None and market != marketplace:
            continue
        root = plugin_root(tool, folder, plugin)
        try:
            version = json.loads((root / "plugin.json").read_text(encoding="utf-8"))["version"]
        except FileNotFoundError:
            # Listing reflects the registration even when the owner removed its files.
            version = "0.0.0"
        enabled = plugin not in disabled
        if tool == "claude":
            rows.append({"id": plugin, "version": version, "installPath": str(root), "enabled": enabled})
        elif tool == "codex":
            rows.append({"pluginId": plugin, "version": version, "installed": True, "enabled": enabled})
        else:
            rows.append({"name": name, "marketplace": market, "version": version, "enabled": enabled})
    print(json.dumps({"installed": rows, "available": []} if tool == "codex" else rows))


def read_listing(formats: Path, args: list[str]) -> Any:
    return json.loads(formats.read_bytes())["listings"][" ".join(args)]


def sample_listing(args: list[str]) -> int:
    formats = Path(__file__).resolve().parents[2] / "fixtures/tools/legion-fixture/formats.json"
    listing = read_listing(formats, args)
    if args[0] == "source":
        listing["workspace"]["marketplaces"][0]["source"] = os.environ["FAKE_CLI_MARKETPLACE_CHECKOUT"]
    print(json.dumps(listing))
    return 0


def main(tool: str, args: list[str]) -> int:
    if args == (["--no-auto-update", "--version"] if tool == "copilot" else ["--version"]):
        print(BANNERS[tool])
        return 0
    return plugin_command(tool, args)


def plugin_command(tool: str, args: list[str]) -> int:
    folder = Path(os.environ[CONFIG[tool]])
    folder.mkdir(parents=True, exist_ok=True)
    log_call(folder / "fake-cli.log", args)
    group, verb, *operands = args
    if group != "plugin":
        raise ValueError(f"unexpected {tool} arguments: {args}")
    marketplace = verb == "marketplace"
    if marketplace:
        verb, *operands = operands
    qualified = f"marketplace {verb}" if marketplace else f"plugin {verb}"
    if os.environ.get("FAKE_CLI_STALL") == qualified:
        stall(folder / "cli-stall-pid")
    fail_folder = os.environ.get("FAKE_CLI_FAIL_FOLDER")
    if os.environ.get("FAKE_CLI_FAIL") in (verb, qualified) and (fail_folder is None or Path(fail_folder) == folder):
        return fail_command(tool, qualified)

    state_file = folder / "fake-cli.json"
    state = json.loads(state_file.read_text(encoding="utf-8")) if state_file.exists() else {"marketplaces": {}, "plugins": []}
    markets: dict[str, str | dict[str, object]] = state["marketplaces"]
    installed: list[str] = state["plugins"]
    if verb == "list":
        if marketplace:
            assert operands == ["--json"], args
            rows = [{"name": name, **(root if isinstance(root, dict) else {"root": root})} for name, root in markets.items()]
            print(json.dumps({"marketplaces": rows} if tool == "codex" else rows))
        else:
            list_plugins(tool, folder, installed, state.get("disabled", []), operands)
        return 0

    if marketplace and verb == "add":
        name, registration = marketplace_registration(tool, operands)
        markets[name] = registration
    elif marketplace and verb == "remove":
        name, *flags = operands
        assert flags == (["--force"] if tool == "copilot" else []), args
        del markets[name]
    elif marketplace and verb == ("upgrade" if tool == "codex" else "update"):
        # Local sources are already current. Plugin update reads the latest files there.
        # Codex refuses to upgrade a local marketplace by name; a bare upgrade skips it.
        assert (tool == "codex" and not operands) or (tool != "codex" and len(operands) == 1 and operands[0] in markets), args
    elif not marketplace and verb in (("add",) if tool == "codex" else ("install", "update")):
        [plugin] = operands
        copy_marketplace_plugin(tool, folder, plugin, markets)
        if plugin not in installed:
            installed.append(plugin)
        if plugin in state.get("disabled", []):
            state["disabled"].remove(plugin)
    elif not marketplace and verb == ("remove" if tool == "codex" else "uninstall"):
        [plugin] = operands
        installed.remove(plugin)
        shutil.rmtree(plugin_root(tool, folder, plugin))
    else:
        raise ValueError(f"unexpected {tool} arguments: {args}")
    state_file.write_text(json.dumps(state), encoding="utf-8")
    return 0


def marketplace_registration(tool: str, operands: list[str]) -> tuple[str, str | dict[str, object]]:
    location, *flags = operands
    if flags:
        assert tool == "codex", operands
        flag, ref = flags
        assert flag == "--ref", operands
        location += f"#{ref}"
    repo = os.environ.get("FAKE_CLI_MARKETPLACE_REPO", "BlackGad/ps-legion-marketplace")
    checkout = os.environ.get("FAKE_CLI_MARKETPLACE_CHECKOUT") if location in (f"{repo}#stable", f"{repo}#main", repo) else None
    source = Path(checkout or location).resolve()
    manifest = json.loads((source / ".claude-plugin/marketplace.json").read_text(encoding="utf-8"))
    if checkout:
        repo, _, ref = location.partition("#")
        return manifest["name"], {"root": str(source), "source": {"repo": repo, "ref": ref}}
    return manifest["name"], str(source)


def copy_marketplace_plugin(tool: str, folder: Path, plugin: str, markets: dict[str, str | dict[str, object]]) -> None:
    name, market = plugin.split("@")
    location = markets[market]
    if isinstance(location, dict):
        location = location.get("root")
    assert isinstance(location, str), "fake installs require a marketplace fixture"
    source = Path(location)
    manifest = json.loads((source / ".claude-plugin/marketplace.json").read_text(encoding="utf-8"))
    relative = next(row["source"] for row in manifest["plugins"] if row["name"] == name)
    root = plugin_root(tool, folder, plugin)
    root.mkdir(parents=True, exist_ok=True)
    shutil.copytree(source / relative, root, dirs_exist_ok=True)


def fail_command(tool: str, qualified: str) -> int:
    print(f"fake {tool}: {qualified} failed", file=sys.stderr)
    return 1


if __name__ == "__main__":
    tool, *args = sys.argv[1:]
    if tool == "sample-cli":
        raise SystemExit(sample_listing(args))
    formats = os.environ.get("FAKE_CLI_LISTING_FORMATS")
    if tool not in CONFIG and formats:
        print(json.dumps(read_listing(Path(formats), args)))
        raise SystemExit(0)
    raise SystemExit(main(tool, args))
