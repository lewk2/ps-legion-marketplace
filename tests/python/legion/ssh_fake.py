# A fake ssh on PATH: it answers `ssh -G` from a fixture config and runs each remote command line in a fake worker home.
# The shim is `python ssh_fake.py <state folder> <ssh arguments>`; the Workers class sets it up for a test.

import json
import os
import re
import shlex
import shutil
import stat
import subprocess
import sys
import tempfile
from pathlib import Path
from typing import Any, Literal

import pytest
from fake_cli import write_shim
from fake_log import append_json_line

from legion.core import _validate

if sys.platform == "win32":
    from distlib.scripts import ScriptMaker

WORD = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]*")
SYSTEM: Literal["windows", "linux", "macos"] = "windows" if sys.platform == "win32" else "macos" if sys.platform == "darwin" else "linux"
PROGRAMS = {r".local\bin\legion.exe", ".local/bin/legion"}
NATIVE_PROGRAM = r".local\bin\legion.exe" if SYSTEM == "windows" else ".local/bin/legion"
FIXED = [
    "BatchMode=yes",
    "StrictHostKeyChecking=yes",
    "UpdateHostKeys=no",
    "ForwardAgent=no",
    "ForwardX11=no",
    "ClearAllForwardings=yes",
    "GSSAPIDelegateCredentials=no",
    "ControlMaster=no",
    "ControlPath=none",
    "PermitLocalCommand=no",
    "RemoteCommand=none",
    "RequestTTY={}",
    "ConnectTimeout=15",
    "ServerAliveInterval=15",
    "ServerAliveCountMax=4",
]
# What `ssh -G` prints for a host with no special settings, before the command-line options are applied.
BASE_CONFIG = ["hostname example.invalid", "batchmode no", "controlmaster false", "forwardx11 no", "forwardagent no", "permitlocalcommand no", "requesttty auto"]
FORWARDINGS = ("localforward", "remoteforward", "dynamicforward")
# What ssh prints for a value given with -o: yes and no read as true and false for these, and `none` prints nothing.
BOOLEAN_NAMES = ("controlmaster", "updatehostkeys", "requesttty")
OMITTED_WHEN_NONE = ("controlpath", "remotecommand")
ECHO_LEGION = "import json, sys\nprint(json.dumps(sys.argv[1:]))\n"
_COPILOT = """
import json, os, sys
from pathlib import Path

assert not any(name in os.environ for name in ("GH_TOKEN", "GITHUB_TOKEN", "COPILOT_GITHUB_TOKEN"))
folder = Path(os.environ["COPILOT_HOME"])
assert folder.is_dir()
assert not list(Path(os.environ["GH_CONFIG_DIR"]).iterdir())
args = sys.argv[2:]
login = folder / "fixture-login"
if args == ["--no-auto-update", "--version"]:
    version = Path(__file__).with_name("copilot-version")
    if version.is_file():
        print(f"GitHub Copilot CLI {version.read_text(encoding='ascii')}.")
elif args == ["login", "--device-code"]:
    if not (folder / "decline").exists():
        login.write_text("sample-user", encoding="ascii")
elif args == ["--headless", "--no-auto-update", "--stdio"]:
    source = sys.stdin.buffer
    while line := source.readline():
        size = int(line.split(b":")[1])
        assert source.readline() == b"\\r\\n"
        request = json.loads(source.read(size))
        method = request["method"]
        with (folder / "rpc-methods").open("a", encoding="ascii") as log:
            log.write(method + "\\n")
        reply = {"jsonrpc": "2.0", "id": request["id"]}
        if method != "auth.getStatus" or (folder / "probe-error").exists():
            reply["error"] = {"code": -32603, "message": "fixture error"}
        elif login.exists():
            reply["result"] = {"isAuthenticated": True, "authType": "oauth", "login": login.read_text(encoding="ascii")}
        else:
            reply["result"] = {"isAuthenticated": False}
        body = json.dumps(reply).encode()
        sys.stdout.buffer.write(f"Content-Length: {len(body)}\\r\\n\\r\\n".encode() + body)
        sys.stdout.buffer.flush()
else:
    (folder / "member-started").touch()
    sys.exit(1)
"""
REJECTED = 2
FAILURE_LOG = "failure.txt"


def proven_copilot_plugin(home: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    source = _validate.PLUGIN_ROOT
    plugin = home / "proven-plugin"
    shutil.copytree(source / "skills", plugin / "skills")
    shutil.copyfile(source / "tools.json", plugin / "tools.json")
    descriptor = plugin / "skills/legion-copilot/tool.json"
    data = json.loads(descriptor.read_bytes())
    data["install"]["sshSystems"] = [SYSTEM]
    descriptor.write_text(json.dumps(data), encoding="utf-8")
    monkeypatch.setattr(_validate, "PLUGIN_ROOT", plugin)


def write_copilot_shim(folder: Path) -> None:
    script = folder / "copilot.py"
    script.write_text(_COPILOT, encoding="utf-8")
    write_shim(folder / "bin", "copilot", script)


def seed_worker_identity(home: Path) -> str:
    identity = "1" * 32
    path = home / ".legion/run/remote/identity"
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    with path.open("xb") as file:
        file.write(f"{identity}\n".encode("ascii"))
    if sys.platform != "win32":
        path.chmod(0o600)
    return identity


def sshd_environment(home: Path, bin: Path, system_temp: str) -> dict[str, str]:
    # The environment of a login shell on the worker: nothing from the caller.
    extra = bin.parent / "path.txt"
    paths = [str(bin), *(extra.read_text(encoding="utf-8").splitlines() if extra.exists() else [])]
    if sys.platform == "win32":
        system = os.environ["SYSTEMROOT"]
        windows_paths = [rf"{system}\System32", rf"{system}\System32\WindowsPowerShell\v1.0", system]
        return {"PATH": os.pathsep.join([*paths, *windows_paths]), "USERPROFILE": str(home), "SYSTEMROOT": system, "TEMP": system_temp, "TMP": system_temp}
    return {"PATH": os.pathsep.join([*paths, "/usr/bin", "/bin"]), "HOME": str(home), "TMPDIR": system_temp}


def run_line(words: list[str], home: Path, env: dict[str, str], *, drop_reply: bool) -> int:
    line = " ".join(words)
    shell = ["cmd", "/c", line] if sys.platform == "win32" else ["/bin/sh", "-c", line]
    # Inherit the pipes so the child can answer a probe before the host closes its input.
    return subprocess.run(shell, stdout=subprocess.DEVNULL if drop_reply else None, env=env, cwd=home, check=False).returncode


def windows_executable(target: Path, command: list[str]) -> None:
    if sys.platform != "win32":
        raise RuntimeError("only Windows needs an executable stand-in")
    with tempfile.TemporaryDirectory(dir=target.parent) as source:
        script = Path(source) / target.with_suffix(".py").name
        script.write_text(
            f"#!/usr/bin/env python\nimport runpy, sys\nsys.argv = {command[1:]!r} + sys.argv[1:]\nrunpy.run_path({command[1]!r}, run_name='__main__')\n",
            encoding="utf-8",
        )
        ScriptMaker(source, str(target.parent)).make(script.name)


def expected_options(interactive: bool) -> list[str]:
    return ["-t" if interactive else "-T"] + [item for option in FIXED for item in ("-o", option.format("force" if interactive else "no"))]


def effective_config(state: Path, alias: str, options: list[str]) -> list[str]:
    # The lines ssh -G prints: the config with the command-line options on top.
    config = state / "config" / f"{alias}.txt"
    lines = [*BASE_CONFIG, *(config.read_text(encoding="utf-8").splitlines() if config.exists() else [])]
    given = {name.lower(): value.lower() for name, value in (option.split("=", 1) for option in options[1::2])}
    lines = [line for line in lines if line.split(" ", 1)[0].lower() not in given]
    if given.get("clearallforwardings") == "yes":
        lines = [line for line in lines if line.split(" ", 1)[0].lower() not in FORWARDINGS]
    for name, value in given.items():
        if value == "none" and name in OMITTED_WHEN_NONE:
            continue
        shown = {"yes": "true", "no": "false", "force": "true"}.get(value, value) if name in BOOLEAN_NAMES else value
        lines.append(f"{name} {shown}")
    return lines


def reject(state: Path, message: str) -> int:
    print(message, file=sys.stderr)
    if sys.platform == "win32":
        (state / FAILURE_LOG).write_text(message + "\n", encoding="utf-8")
    return REJECTED


def main(state: Path, args: list[str]) -> int:
    append_json_line(state / "calls.jsonl", {"argv": args, "env": dict(os.environ)})
    separator = args.index("--")
    if args[0] == "-G":
        if args[1:separator] != expected_options(False):
            return reject(state, "fake ssh: -G without the fixed options")
        print("\n".join(effective_config(state, args[separator + 1], args[2:separator])))
        return 0
    interactive = args[0] == "-t"
    if args[:separator] != expected_options(interactive):
        return reject(state, "fake ssh: unexpected options")
    alias, *words = args[separator + 1 :]
    if (state / f"untrusted-{alias}").exists():
        print("Host key verification failed.", file=sys.stderr)
        return 255
    if (state / f"down-{alias}").exists():
        print(f"ssh: connect to host {alias} port 22: Connection refused", file=sys.stderr)
        return 255
    if words == [r"""printf 'legion-os %s\n' "$(uname -s)"; git --version"""]:
        if SYSTEM == "windows":
            return 1
        print("legion-os Darwin" if SYSTEM == "macos" else "legion-os Linux")
        print("git version 2.43.0")
        return 0
    home = state / "workers" / alias / "home"
    if words[:4] == ["powershell.exe", "-NoProfile", "-NonInteractive", "-EncodedCommand"] and SYSTEM == "windows":
        return run_line(words, home, sshd_environment(home, home.parent / "bin", (state / "system-temp").read_text(encoding="utf-8")), drop_reply=False)
    if len(words) < 3 or words[0] not in PROGRAMS or words[1] != "_remote" or not all(WORD.fullmatch(word) for word in [alias, *words[2:]]):
        return reject(state, "fake ssh: operand is not a plain word")
    verb = words[2]
    if (state / f"drop-request-{verb}").exists():
        return 255
    extra = state / f"stderr-{alias}.txt"
    if extra.exists():
        sys.stderr.write(extra.read_text(encoding="utf-8"))
        sys.stderr.flush()
    env = sshd_environment(home, home.parent / "bin", (state / "system-temp").read_text(encoding="utf-8"))
    drop_reply = (state / f"drop-reply-{verb}").exists()
    code = run_line([NATIVE_PROGRAM, *words[1:]], home, env, drop_reply=drop_reply)
    if drop_reply:
        return 255
    if verb == "result" and (extra_size := state / "extra-result-bytes").exists():
        remaining = int(extra_size.read_text(encoding="ascii"))
        chunk = bytes(1024 * 1024)
        while remaining > 0:
            sys.stdout.buffer.write(chunk[:remaining])
            remaining -= len(chunk)
    return code


class Workers:
    # The fake ssh keeps its call log, fixture configs, markers and one home per worker alias in one folder.
    def __init__(self, folder: Path) -> None:
        self.state = folder / "ssh-state"
        self.failure_log = self.state / FAILURE_LOG
        self.bin = folder / "ssh-bin"
        (self.state / "config").mkdir(parents=True)
        # Legion's SSH environment omits temp variables, so save the host temp path for the fake login.
        (self.state / "system-temp").write_text(tempfile.gettempdir(), encoding="utf-8")
        self.bin.mkdir()
        command = [sys.executable, str(Path(__file__)), str(self.state)]
        if sys.platform == "win32":
            # ScriptMaker generates a native console launcher for this Python script.
            (self.state / "ssh.py").write_text(
                f"""#!/usr/bin/env python
import runpy
import sys
import traceback
from pathlib import Path

try:
    sys.argv[1:1] = [{command[2]!r}]
    sys.path.insert(0, str(Path({command[1]!r}).parent))
    runpy.run_path({command[1]!r}, run_name="__main__")
except Exception:
    Path({str(self.failure_log)!r}).write_text(traceback.format_exc(), encoding="utf-8")
    raise
""",
                encoding="utf-8",
            )
            ScriptMaker(str(self.state), str(self.bin)).make("ssh.py")
        else:
            shim = self.bin / "ssh"
            shim.write_text(f'#!/bin/sh\nexec {shlex.join(command)} "$@"\n', encoding="utf-8")
            shim.chmod(shim.stat().st_mode | stat.S_IXUSR)

    def add(self, alias: str, *, config: tuple[str, ...] = (), legion: str | None = ECHO_LEGION, path: tuple[Path, ...] = ()) -> Path:
        # The fixed worker program runs this script with the verb and operands. None leaves it absent.
        folder = self.state / "workers" / alias
        (folder / "home").mkdir(parents=True)
        (folder / "bin").mkdir()
        if path:
            (folder / "path.txt").write_text("\n".join(map(str, path)), encoding="utf-8")
        if config:
            self.configure(alias, *config)
        if legion is not None:
            bin_dir = folder / "home/.local/bin"
            bin_dir.mkdir(parents=True)
            script = folder / "legion.py"
            script.write_text(legion, encoding="utf-8")
            argv = [sys.executable, str(script)]
            if sys.platform == "win32":
                windows_executable(bin_dir / "legion.exe", argv)
            else:
                program = bin_dir / "legion"
                program.write_text(f'#!/bin/sh\nexec {shlex.join(argv)} "$@"\n', encoding="utf-8")
                program.chmod(program.stat().st_mode | stat.S_IXUSR)
        return folder / "home"

    def configure(self, alias: str, *lines: str) -> None:
        (self.state / "config" / f"{alias}.txt").write_text("\n".join(lines), encoding="utf-8")

    def mark(self, name: str, text: str = "") -> None:
        (self.state / name).write_text(text, encoding="utf-8")

    def calls(self) -> list[dict[str, Any]]:
        log = self.state / "calls.jsonl"
        return [json.loads(line) for line in log.read_text(encoding="utf-8").splitlines()] if log.exists() else []

    def remote_calls(self) -> list[list[str]]:
        return [call["argv"] for call in self.calls() if "-G" not in call["argv"]]

    def on_path(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setenv("PATH", str(self.bin))
        if sys.platform == "win32":
            monkeypatch.setenv("PATHEXT", ".COM;.EXE;.BAT;.CMD")


if __name__ == "__main__":
    sys.exit(main(Path(sys.argv[1]), sys.argv[2:]))
