# Fake tools and a PATH for the account and launcher tests; nothing here starts a real tool.

import os
import shlex
import shutil
import stat
import sys
from pathlib import Path

import pytest
from settings_fakes import save_settings, settings_for

from legion.core import _plugin, _validate
from legion.core._settings_models import Agent, CatalogTool, ToolDescriptor
from legion.core._validate import load_descriptors
from legion.services.lifecycle._catalog import catalog_tool, load_catalog

REPO = Path(__file__).resolve().parents[3]
WINDOWS = sys.platform == "win32"
LIMITS_FAKE_CLI = Path(__file__).with_name("limits_fake_cli.py")

# Prints the account variable and each argument on a line, then exits 3. cmd.exe needs the quotes around & in a path.
CMD_CLI = '@echo off\r\necho "var=%{variable}%"\r\nfor %%a in (%*) do echo "arg=%%~a"\r\nexit /b 3\r\n'
SH_CLI = '#!/bin/sh\necho "var=${variable}"\nfor a in "$@"; do echo "arg=$a"; done\nexit 3\n'
# The same readout as a Python script, so a launcher can be proven against a real .exe target.
PY_CLI = 'import os, sys\nprint("var=" + os.environ["{variable}"])\nfor argument in sys.argv[1:]:\n    print("arg=" + argument)\nraise SystemExit(3)\n'


def tool(tool_id: str) -> ToolDescriptor:
    return next(descriptor for descriptor in load_descriptors(ToolDescriptor, "tool.json") if descriptor.id == tool_id)


def agent(account: str, folder: Path, tool_id: str = "codex", command: str | None = None) -> Agent:
    data = {"id": account, "tool": tool_id, "configDir": str(folder)}
    if command is not None:
        data["command"] = command
    return Agent.model_validate(data)


def fake_cli(folder: Path, name: str, variable: str = "CODEX_HOME") -> Path:
    folder.mkdir(parents=True, exist_ok=True)
    if WINDOWS:
        path = folder / f"{name}.cmd"
        path.write_text(CMD_CLI.replace("{variable}", variable), encoding="utf-8", newline="")
    else:
        path = folder / name
        path.write_text(SH_CLI.replace("{variable}", variable), encoding="utf-8")
        path.chmod(path.stat().st_mode | stat.S_IXUSR)
    return path


def python_cli(folder: Path, variable: str = "CODEX_HOME") -> Path:
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / "fake_cli.py"
    path.write_text(PY_CLI.replace("{variable}", variable), encoding="utf-8")
    return path


def recording_cli(folder: Path, log: Path) -> Path:
    folder.mkdir(parents=True, exist_ok=True)
    script = folder / "record.py"
    script.write_text(
        "import json, os, sys\n"
        "from pathlib import Path\n"
        "names = ('TELEGRAM_STATE_DIR', 'LEGION_LAUNCH_ID', 'LEGION_HOME', 'LEGION_PAIRING', 'LEGION_PAIRING_KIND', 'FIXTURE_CLAUDE_DIR', 'FIXTURE_CODEX_DIR', 'LEGION_TEAMS_STATE_DIR')\n"
        "environment = {key: os.environ[key] for key in names if key in os.environ}\n"
        "environment['TELEGRAM_BOT_TOKEN'] = 'TELEGRAM_BOT_TOKEN' in os.environ\n"
        "for key in ('CLIENT_ID', 'CLIENT_SECRET', 'TENANT_ID', 'TEAMS_CLIENT_SECRET'):\n"
        "    environment[key] = key in os.environ\n"
        "receipt = Path(environment['LEGION_HOME']) / '.legion/run' / (environment['LEGION_LAUNCH_ID'] + '.launch')\n"
        f"Path({str(log)!r}).write_text(json.dumps(dict(argv=sys.argv[1:], environment=environment, receipt=json.loads(receipt.read_text()))), encoding='utf-8')\n",
        encoding="utf-8",
    )
    if WINDOWS:
        path = folder / "record.cmd"
        path.write_text(f'@echo off\r\n"{sys.executable}" "{script}" %*\r\n', encoding="utf-8", newline="")
    else:
        path = folder / "record"
        path.write_text(f'#!/bin/sh\nexec {shlex.quote(sys.executable)} {shlex.quote(str(script))} "$@"\n', encoding="utf-8")
        path.chmod(path.stat().st_mode | stat.S_IXUSR)
    return path


# What the owner runs once to log in: the tool itself started on the account's folder, in the shell of the system.
def login(variable: str, folder: Path, program: str) -> str:
    if WINDOWS:
        return f"$env:{variable}='{folder}'; {program}"
    return f"{variable}='{folder}' {program}"


# Only these folders are searched for commands, and Windows runs .cmd files from them.
def only_on_path(monkeypatch: pytest.MonkeyPatch, *folders: Path) -> None:
    monkeypatch.setenv("PATH", os.pathsep.join(str(folder) for folder in folders))
    if WINDOWS:
        monkeypatch.setenv("PATHEXT", ".COM;.EXE;.BAT;.CMD")


# A shipped catalog entry, a fake account and a plugin copy ready for generation.
def shipped_tool(tool_id: str, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> tuple[CatalogTool, Agent, Path]:
    entry = catalog_tool(load_catalog(REPO, "release"), tool_id)
    checkout = tmp_path / "source"
    plugin = checkout / "plugins/legion"
    shutil.copytree(REPO / "plugins/legion", plugin, ignore=shutil.ignore_patterns("__pycache__", ".venv", "dist"))
    for name in ("install.sh", "install.ps1"):
        shutil.copyfile(REPO / name, checkout / name)
    (checkout / "tools").mkdir()
    monkeypatch.setattr(_plugin, "PLUGIN_ROOT", plugin)
    monkeypatch.setattr(_validate, "PLUGIN_ROOT", plugin)

    profile = tmp_path / "profile"
    profile.mkdir()
    account = agent(f"{tool_id}-test", profile, tool_id)
    save_settings(tmp_path, settings_for(account))
    bin_dir = tmp_path / "bin"
    fake_cli(bin_dir, entry.command, entry.config_env)
    only_on_path(monkeypatch, bin_dir)
    monkeypatch.setenv(entry.config_env, str(profile))
    monkeypatch.setenv("FAKE_CLI_MARKETPLACE_CHECKOUT", str(REPO))
    return entry, account, plugin


# A fake executable that names itself to the fake CLI: <name>.cmd on Windows, a shell script elsewhere.
def write_executable(folder: Path, name: str, environment: dict[str, str]) -> Path:
    environment = {"LEGION_FAKE_NAME": name.split("-", maxsplit=1)[0], **environment}
    if sys.platform == "win32":
        path = folder / f"{name}.cmd"
        lines = ["@echo off", *(f'set "{key}={value}"' for key, value in environment.items()), f'"{sys.executable}" "{LIMITS_FAKE_CLI}" %*', "exit /b %ERRORLEVEL%"]
        path.write_text("\r\n".join(lines) + "\r\n", encoding="utf-8")
    else:
        path = folder / name
        lines = ["#!/bin/sh", *(f"export {key}='{value}'" for key, value in environment.items()), f"exec '{sys.executable}' '{LIMITS_FAKE_CLI}' \"$@\""]
        path.write_text("\n".join(lines) + "\n", encoding="utf-8")
        path.chmod(path.stat().st_mode | stat.S_IXUSR)
    return path
