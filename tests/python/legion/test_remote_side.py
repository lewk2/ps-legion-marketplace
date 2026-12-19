import io
import json
import runpy
import shlex
import shutil
import stat
import subprocess
import sys
import tarfile
import time
from collections.abc import Mapping, Sequence
from contextlib import redirect_stdout
from pathlib import Path
from types import SimpleNamespace

import fake_cli
import pytest
from click.testing import CliRunner, Result
from launcher_fakes import only_on_path, write_executable
from ssh_fake import (
    SYSTEM,
    Workers,
    seed_worker_identity,
    windows_executable,
)

from legion.cli import main
from legion.core import _home, _plugin
from legion.core._exchange_archive import EXCHANGE_PROTOCOL
from legion.core import _lifetime
from legion.core._run import RunResult
from legion.core._settings_models import Agent
from legion.services.dispatch._remote_run import probe_account
from legion.services.installation import _user_path
from legion.services.lifecycle import _plugins
from legion.services.runs._named_run import NamedRun, RunRefusalError
from legion.services.workers import _remote, run

if sys.platform == "win32":
    import _winapi

PROTOCOL = str(EXCHANGE_PROTOCOL)
TOKEN = "a" * 32
ACCOUNT = "worker-account"
OPERANDS = {
    "hello": (),
    "versions": (),
    "accounts": ("claude",),
    "account": (ACCOUNT,),
    "account-add": (ACCOUNT, "codex"),
    "account-remove": (ACCOUNT,),
    "signin": (ACCOUNT,),
    "probe": (ACCOUNT,),
    "stage": (TOKEN, "b" * 40),
    "start": (TOKEN, ACCOUNT),
    "state": (TOKEN,),
    "stop": (TOKEN,),
    "result": (TOKEN,),
    "progress": (TOKEN,),
    "discard": (TOKEN,),
}


def remote(home: Path, verb: str, *operands: str, protocol: str = PROTOCOL, stdin: bytes = b"") -> Result:
    return CliRunner().invoke(main, ["--home", str(home), "_remote", verb, protocol, *operands], input=stdin)


@pytest.fixture
def worker_home(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    monkeypatch.setattr(_lifetime, "administrator", lambda: False)
    if sys.platform == "win32":
        monkeypatch.setattr(_user_path, "persistent_folders", lambda: [folder for folder in _user_path.user_path().split(";") if folder])
    return tmp_path


@pytest.fixture
def identity(worker_home: Path) -> str:
    return seed_worker_identity(worker_home)


def test_hello_is_read_only_and_reports_the_worker_identity(worker_home: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    only_on_path(monkeypatch, worker_home)
    hello = remote(worker_home, "hello")
    assert hello.exit_code == 0, hello.output
    expected = {
        "protocol": EXCHANGE_PROTOCOL,
        "os": {"win32": "windows", "darwin": "macos", "linux": "linux"}[sys.platform],
        "root": str(worker_home / ".legion/run/remote"),
        "identity": None,
        "version": json.loads((_plugin.PLUGIN_ROOT / "plugin.json").read_text(encoding="utf-8"))["version"],
        "programs": {"claude": False, "codex": False, "copilot": False, "git": False},
    }
    assert hello.stdout == json.dumps(expected) + "\n"
    assert not (worker_home / ".legion").exists()
    identity = seed_worker_identity(worker_home)
    identity_file = worker_home / ".legion/run/remote/identity"
    before = identity_file.stat()
    for _ in range(2):
        hello = remote(worker_home, "hello")
        assert hello.exit_code == 0, hello.output
        assert hello.stdout == json.dumps(expected | {"identity": identity}) + "\n"
    assert identity_file.read_bytes() == f"{identity}\n".encode("ascii")
    assert identity_file.stat().st_mtime_ns == before.st_mtime_ns
    assert "_remote" not in CliRunner().invoke(main, ["--help"]).output


def test_fresh_worker_hello_finds_tools_on_worker_path(worker_home: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    binaries = worker_home / ".local/bin"
    binaries.mkdir(parents=True)
    vendor = worker_home / "vendor"
    vendor.mkdir()
    only_on_path(monkeypatch, worker_home)
    if sys.platform == "win32":
        monkeypatch.setattr(sys, "argv", [str(binaries / "legion.exe")])
        (binaries / "claude.exe").touch()
        for name in ("codex", "copilot", "git"):
            (vendor / f"{name}.exe").touch()
        monkeypatch.setenv("LEGION_TEST_USER_PATH_FILE", str(worker_home / "user-path"))
        (worker_home / "user-path").write_text(str(vendor), encoding="utf-8")
    else:
        monkeypatch.setattr(sys, "argv", [str(binaries / "legion")])
        for name in ("claude", "codex", "copilot", "git"):
            (binaries / name).touch(mode=0o700)
    result = remote(worker_home, "hello")
    assert result.exit_code == 0, result.output
    hello = json.loads(result.stdout)
    assert hello["programs"] == {"claude": True, "codex": True, "copilot": True, "git": True}
    assert "versions" not in hello


def test_copilot_versions_and_account_inventory_are_read_only(worker_home: Path, identity: str, monkeypatch: pytest.MonkeyPatch) -> None:
    binaries = worker_home / "bin"
    binaries.mkdir()
    only_on_path(monkeypatch, binaries)
    write_executable(binaries, "copilot", {})
    settings = _home.settings_path(worker_home)
    settings.parent.mkdir(parents=True, exist_ok=True)
    agent = {"id": ACCOUNT, "tool": "copilot", "configDir": f"~/.legion/agents/{ACCOUNT}"}
    configured = json.dumps({"schemaVersion": 1, "agents": [agent], "channels": []})
    settings.write_text(configured, encoding="utf-8")

    versions = remote(worker_home, "versions", identity)
    assert versions.exit_code == 0, versions.output
    assert json.loads(versions.stdout) == {"copilot": "1.0.125"}
    accounts = remote(worker_home, "accounts", identity, "copilot")
    assert accounts.exit_code == 0, accounts.output
    assert json.loads(accounts.stdout) == {"accounts": [ACCOUNT]}

    added = remote(worker_home, "account-add", identity, ACCOUNT, "copilot")
    reason = f"Copilot CLI does not support SSH workers running {SYSTEM}; its skill lists: none."
    assert (added.exit_code, added.stdout.strip()) == (2, reason)
    for verb in ("account", "account-remove", "signin", "probe"):
        refused = remote(worker_home, verb, identity, ACCOUNT)
        assert (refused.exit_code, refused.stdout.strip()) == (2, reason)
    assert settings.read_text(encoding="utf-8") == configured
    assert not (worker_home / ".legion/agents" / ACCOUNT).exists()


@pytest.mark.parametrize("verb", OPERANDS)
def test_every_verb_checks_operands_and_protocol(worker_home: Path, identity: str, verb: str) -> None:
    operands = (identity, *OPERANDS[verb]) if verb != "hello" else ()
    malformed = (*operands[:-1], "../bad") if operands else ("../bad",)
    result = remote(worker_home, verb, *malformed)
    assert (result.exit_code, result.stdout.strip()) == (2, "invalid worker verb or operands")
    result = remote(worker_home, verb, *operands, protocol="9")
    assert (result.exit_code, result.stdout.strip()) == (2, f"exchange protocol 9 expected, worker speaks {PROTOCOL}; update Legion on the side that is older.")
    if operands:
        wrong = "0" * 32 if identity != "0" * 32 else "1" * 32
        result = remote(worker_home, verb, wrong, *operands[1:])
        assert (result.exit_code, result.stdout.strip()) == (2, "worker identity does not match")


def test_new_protocol_takes_precedence_over_a_changed_operand_count(worker_home: Path) -> None:
    result = remote(worker_home, "stage", "b" * 32, TOKEN, protocol="4")
    assert (result.exit_code, result.stdout.strip()) == (2, "exchange protocol 4 expected, worker speaks 5; update Legion on the side that is older.")
    assert not (worker_home / ".legion").exists()


@pytest.mark.parametrize("verb", OPERANDS)
def test_every_verb_refuses_elevated_logins(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, verb: str) -> None:
    monkeypatch.setattr(_lifetime, "administrator", lambda: True)
    operands = ("c" * 32, *OPERANDS[verb]) if verb != "hello" else ()
    result = remote(tmp_path, verb, *operands)
    assert (result.exit_code, result.stdout.strip()) == (2, "Legion does not run as an administrator on a worker; use a dedicated login.")
    assert not (tmp_path / ".legion").exists()


@pytest.mark.parametrize("tool", ["claude", "codex"])
def test_account_add_names_a_missing_worker_program(worker_home: Path, identity: str, monkeypatch: pytest.MonkeyPatch, tool: str) -> None:
    empty_bin = worker_home / "bin"
    empty_bin.mkdir()
    monkeypatch.chdir(empty_bin)
    monkeypatch.setenv("PATH", str(empty_bin))
    result = remote(worker_home, "account-add", identity, ACCOUNT, tool)
    assert (result.exit_code, result.stdout.strip()) == (2, f"the {tool} program is not installed on this worker")
    assert not (worker_home / ".legion/agents" / ACCOUNT).exists()


@pytest.mark.parametrize(
    "overrides",
    [
        {},
        {"command": "custom-command"},
        {"worker": "container"},
        {"configDir": "~/other-folder"},
        {"provider": {"kind": "foundry", "endpoint": "https://example.invalid", "default": "test-deployment", "deployments": [{"name": "test-deployment"}]}},
    ],
)
def test_account_returns_the_actual_tool_and_detects_nonstock_accounts(worker_home: Path, identity: str, overrides: dict[str, object], monkeypatch: pytest.MonkeyPatch) -> None:
    binaries = worker_home / "bin"
    binaries.mkdir()
    only_on_path(monkeypatch, binaries)
    assert json.loads(remote(worker_home, "account", identity, ACCOUNT).stdout) == {"state": "absent", "tool": None}
    settings = _home.settings_path(worker_home)
    settings.parent.mkdir(parents=True, exist_ok=True)
    agent = {"id": ACCOUNT, "tool": "claude", "configDir": f"~/.legion/agents/{ACCOUNT}", **overrides}
    settings.write_text(json.dumps({"schemaVersion": 1, "agents": [agent], "channels": []}), encoding="utf-8")
    listed = remote(worker_home, "accounts", identity, "claude")
    assert listed.exit_code == 0, listed.output
    assert json.loads(listed.stdout) == {"accounts": [] if overrides else [ACCOUNT]}
    assert json.loads(remote(worker_home, "accounts", identity, "codex").stdout) == {"accounts": []}
    if not overrides:
        missing = remote(worker_home, "account", identity, ACCOUNT)
        assert (missing.exit_code, missing.stdout.strip()) == (2, "the claude program is not installed on this worker")
        program = binaries / ("claude.exe" if sys.platform == "win32" else "claude")
        program.touch(mode=0o700)
        pending = remote(worker_home, "account", identity, ACCOUNT)
        assert pending.exit_code == 0, pending.output
        assert json.loads(pending.stdout) == {"state": "absent", "tool": "claude"}
        folder = worker_home / ".legion/agents" / ACCOUNT
        assert not folder.exists()
        folder.mkdir(parents=True)
    result = remote(worker_home, "account", identity, ACCOUNT)
    assert result.exit_code == 0, result.output
    assert json.loads(result.stdout) == {"state": "mismatch" if overrides else "absent", "tool": "claude"}


def test_account_add_refuses_an_unrelated_empty_folder(worker_home: Path, identity: str) -> None:
    folder = worker_home / ".legion/agents" / ACCOUNT
    folder.mkdir(parents=True)

    probe = remote(worker_home, "account", identity, ACCOUNT)
    assert json.loads(probe.stdout) == {"state": "mismatch", "tool": None}
    added = remote(worker_home, "account-add", identity, ACCOUNT, "codex")
    assert (added.exit_code, added.stdout.strip()) == (2, "could not complete the worker request")
    assert folder.is_dir()
    assert not _home.settings_path(worker_home).exists()


def test_ssh_codex_prepares_profile_on_add_and_signin(worker_home: Path, identity: str, monkeypatch: pytest.MonkeyPatch) -> None:
    only_on_path(monkeypatch, worker_home)
    (worker_home / ("codex.exe" if sys.platform == "win32" else "codex")).touch(mode=0o700)
    monkeypatch.setenv("FAKE_CLI_MARKETPLACE_CHECKOUT", str(_plugin.PLUGIN_ROOT.parents[1]))

    def plugin_command(_command: str, args: Sequence[str], *, env: Mapping[str, str], **_options: object) -> RunResult:
        output = io.StringIO()
        with monkeypatch.context() as invocation, redirect_stdout(output):
            invocation.setenv("CODEX_HOME", env["CODEX_HOME"])
            code = fake_cli.main("codex", list(args))
        return RunResult(exit_code=code, output=output.getvalue(), error="", timed_out=False)

    monkeypatch.setattr(_plugins, "run_command", plugin_command)
    account = "fixture-ssh-profile"
    folder = worker_home / ".legion/agents" / account
    config = folder / "config.toml"
    expected = b'cli_auth_credentials_store = "file"\n'
    added = remote(worker_home, "account-add", identity, account, "codex")
    assert (added.exit_code, added.stdout.strip()) == (0, "added")
    assert config.read_bytes() == expected
    written = config.stat().st_mtime_ns
    again = remote(worker_home, "account-add", identity, account, "codex")
    assert (again.exit_code, again.stdout.strip()) == (0, f"skip: account {account} (already done)")
    assert config.stat().st_mtime_ns == written
    assert json.loads(remote(worker_home, "account", identity, account).stdout)["state"] == "ok"
    config.unlink()
    assert json.loads(remote(worker_home, "account", identity, account).stdout)["state"] == "absent"

    def signin(args: list[str], *, env: dict[str, str], check: bool) -> subprocess.CompletedProcess[bytes]:
        assert args[1:] == ["login", "--device-auth"]
        assert not check
        assert Path(env["CODEX_HOME"]) == folder
        assert config.read_bytes() == expected
        return subprocess.CompletedProcess(args, 0)

    monkeypatch.setattr(_remote, "subprocess", SimpleNamespace(run=signin))
    result = remote(worker_home, "signin", identity, account)
    assert result.exit_code == 0, result.output
    assert config.read_bytes() == expected


def archive(*entries: tuple[str, bytes]) -> bytes:
    raw = io.BytesIO()
    with tarfile.open(fileobj=raw, mode="w") as stream:
        for name, content in entries:
            item = tarfile.TarInfo(name)
            item.size = len(content)
            stream.addfile(item, io.BytesIO(content))
    return raw.getvalue()


@pytest.mark.parametrize("name", ["../outside", "inbox/../../outside", "BRIEF.md", "repo/file"])
def test_stage_refuses_bad_archive_entries(worker_home: Path, identity: str, name: str) -> None:
    staged = remote(worker_home, "stage", identity, TOKEN, "b" * 40, stdin=archive(("brief.md", b"brief"), (name, b"bad")))
    assert (staged.exit_code, staged.stdout.strip()) == (2, "could not stage the run")
    assert not (worker_home / "outside").exists()


@pytest.mark.integration
def test_stage_refuses_a_bad_pack_with_one_reply(worker_home: Path, identity: str, capfd: pytest.CaptureFixture[str]) -> None:
    payload = archive(("brief.md", b"brief"), ("input.pack", b"bad pack"), ("launch.json", b"{}"))
    staged = remote(worker_home, "stage", identity, TOKEN, "b" * 40, stdin=payload)
    assert (staged.exit_code, staged.output.strip()) == (2, "could not stage the run")
    assert capfd.readouterr().err == ""
    assert remote(worker_home, "discard", identity, TOKEN).stdout.strip() == "discarded"


def test_named_run_requires_a_path_inside_its_boundary(tmp_path: Path) -> None:
    boundary = tmp_path / "runs"
    boundary.mkdir()
    with pytest.raises(RunRefusalError, match="inside its run boundary"):
        NamedRun(boundary, within=boundary)
    with pytest.raises(RunRefusalError, match="inside its run boundary"):
        NamedRun(boundary / "token/../../outside", within=boundary)


def test_run_path_refuses_a_link_before_reading_or_discarding(worker_home: Path, identity: str) -> None:
    target = worker_home / "elsewhere"
    target.mkdir()
    link = worker_home / ".legion/run/remote" / TOKEN
    named_run = NamedRun(link, within=worker_home)
    if sys.platform == "win32":
        _winapi.CreateJunction(str(target), str(link))
    else:
        link.symlink_to(target, target_is_directory=True)
    try:
        with pytest.raises(RunRefusalError, match="contains a link"):
            named_run.discard()
        for verb in ("state", "discard", "stage"):
            result = remote(worker_home, verb, identity, *OPERANDS[verb])
            assert (result.exit_code, result.stdout.strip()) == (2, "run path contains a link")
        assert target.is_dir()
    finally:
        if sys.platform == "win32":
            link.rmdir()
        else:
            link.unlink()


@pytest.mark.integration
def test_stage_builds_a_shallow_checkout_and_discard_repeats(worker_home: Path, identity: str) -> None:
    checkout = worker_home / "source"
    checkout.mkdir()
    executable = shutil.which("git")
    assert executable is not None
    git = [executable, "-C", str(checkout), "-c", "user.name=Fixture", "-c", "user.email=fixture@example.invalid"]
    subprocess.run([*git, "init", "--quiet"], check=True)
    file = checkout / "source.txt"
    for content in ("older", "current"):
        file.write_text(content, encoding="ascii")
        subprocess.run([*git, "add", "source.txt"], check=True)
        subprocess.run([*git, "commit", "--quiet", "-m", content], check=True)
    commit = subprocess.check_output([*git, "rev-parse", "HEAD"], text=True).strip()
    objects = subprocess.check_output([*git, "rev-list", "--objects", "-n", "1", commit])
    pack = subprocess.run([*git, "pack-objects", "--stdout"], input=objects, capture_output=True, check=True).stdout
    launch = b'{"args":[],"stdin":false,"mode":"build","author":["Member","member@example.invalid"]}'
    payload = archive(("brief.md", b"brief"), ("input.pack", pack), ("launch.json", launch), ("inbox/file.txt", b"attachment"))
    assert remote(worker_home, "state", identity, TOKEN).stdout.strip() == "absent"
    staged = remote(worker_home, "stage", identity, TOKEN, commit, stdin=payload)
    assert (staged.exit_code, staged.stdout.strip()) == (0, "staged"), staged.output
    root = worker_home / ".legion/run/remote" / TOKEN
    if sys.platform != "win32":
        assert stat.S_IMODE(root.stat().st_mode) == 0o700
    assert (root / "repo/source.txt").read_text(encoding="ascii") == "current"
    assert (root / "inbox/file.txt").read_bytes() == b"attachment"
    assert subprocess.check_output([executable, "-c", "core.longpaths=true", "-C", str(root / "repo"), "log", "--format=%H"], text=True).splitlines() == [commit]
    assert remote(worker_home, "state", identity, TOKEN).stdout.strip() == "staged"
    assert remote(worker_home, "stage", identity, TOKEN, commit, stdin=payload).stdout.strip() == "run folder already exists"
    assert remote(worker_home, "discard", identity, TOKEN).stdout.strip() == "discarded"
    assert remote(worker_home, "discard", identity, TOKEN).stdout.strip() == "skip: worker run (already done)"
    assert remote(worker_home, "state", identity, TOKEN).stdout.strip() == "absent"


@pytest.mark.integration
def test_shell_pipe_runs_the_real_entry_and_the_stock_account_tool(worker_home: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    workers = Workers(worker_home)
    home = workers.add(
        "build-box",
        legion=(
            "import os, sys\n"
            "sys.path.pop(0)\n"
            "from legion.cli import main\n"
            "from legion.core import _lifetime\n"
            "_lifetime.administrator = lambda: False\n"
            "temp = os.path.abspath('login-temp')\n"
            "os.makedirs(temp, exist_ok=True)\n"
            "os.environ.update(TEMP=temp, TMP=temp, TMPDIR=temp, OPENAI_API_KEY='fixture-key', GIT_DIR='fixture-hook')\n"
            f"os.environ['FAKE_CLI_MARKETPLACE_CHECKOUT'] = {str(_plugin.PLUGIN_ROOT.parents[1])!r}\n"
            "os.environ['LEGION_TEST_USER_PATH_FILE'] = os.path.abspath('empty-user-path')\n"
            "main()\n"
        ),
    )
    fake = home.parent / "stock.py"
    fake.write_text(
        "import json, os, sys\n"
        "if sys.argv[1:] == ['--version']:\n"
        "    print('codex-cli 1.2.3')\n"
        "    raise SystemExit(0)\n"
        "if sys.argv[1:2] == ['plugin']:\n"
        f"    sys.path.insert(0, {str(Path(__file__).parent)!r})\n"
        "    from fake_cli import main\n"
        "    raise SystemExit(main('codex', sys.argv[1:]))\n"
        "reply = [os.environ['CODEX_HOME'], sys.argv[1:], sys.stdin.read()]\n"
        "if sys.argv[1:2] == ['app-server']:\n"
        "    reply += [os.getcwd(), *(os.environ.get(name) for name in ('GH_CONFIG_DIR', 'TMPDIR', 'OPENAI_API_KEY', 'GIT_DIR'))]\n"
        "print(json.dumps(reply))\n",
        encoding="utf-8",
    )
    worker_bin = home.parent / "bin"
    if sys.platform == "win32":
        windows_executable(worker_bin / "codex.exe", [sys.executable, str(fake)])
    else:
        executable = worker_bin / "codex"
        executable.write_text(f'#!/bin/sh\nexec {shlex.join([sys.executable, str(fake)])} "$@"\n', encoding="utf-8")
        executable.chmod(0o700)
    workers.on_path(monkeypatch)
    identity = seed_worker_identity(home)
    hello = run("build-box", SYSTEM, "hello", PROTOCOL, timeout=25)
    assert (hello.code, hello.failure) == (0, None), hello
    reply = json.loads(hello.out)
    assert reply["identity"] == identity
    assert reply["programs"]["codex"] is True
    assert "versions" not in reply
    versions = run("build-box", SYSTEM, "versions", PROTOCOL, identity, timeout=25)
    assert (versions.code, versions.failure) == (0, None), versions
    assert json.loads(versions.out) == {"codex": "1.2.3"}

    def call(verb: str, *operands: str, stdin: bytes = b"") -> bytes:
        reply = run("build-box", SYSTEM, verb, PROTOCOL, identity, ACCOUNT, *operands, stdin=stdin, timeout=25)
        assert (reply.code, reply.failure) == (0, None), reply
        return reply.out

    assert call("account-add", "codex").strip() == b"added"
    assert call("account-add", "codex").strip() == f"skip: account {ACCOUNT} (already done)".encode()
    folder = home / ".legion/agents" / ACCOUNT
    assert json.loads(call("account")) == {"state": "ok", "tool": "codex"}
    assert json.loads(call("signin", stdin=b"sign in")) == [str(folder), ["login", "--device-auth"], "sign in"]
    config, args, request, cwd, gh_config, login_temp, auth, hook = json.loads(call("probe", stdin=b"request"))
    assert (config, args, request) == (str(folder), ["app-server", "--listen", "stdio://"], "request")
    assert Path(cwd).parent.resolve() == (home / "login-temp").resolve()
    assert gh_config == cwd
    assert login_temp == str(home / "login-temp")
    assert (auth, hook) == (None, None)
    assert not Path(cwd).exists()

    config_file = folder / "config.toml"
    with config_file.open("a", encoding="utf-8") as config:
        config.write('\nmodel_provider = "custom"\n[model_providers.custom]\nbase_url = "http://127.0.0.1:19000/v1"\nrequires_openai_auth = false\n')
    agent = Agent.model_validate({"id": ACCOUNT, "tool": "codex", "worker": "build-box"})
    measurement = probe_account("build-box", SYSTEM, identity, agent, worker_home, time.monotonic() + 10)
    assert measurement.unlimited

    assert call("account-remove").strip() == b"removed"
    assert call("account-remove").startswith(b"skip: account remove ")
    assert folder.is_dir()

    state = run("build-box", SYSTEM, "state", PROTOCOL, identity, TOKEN, timeout=25)
    assert (state.code, state.failure, state.out) == (0, None, b"absent\n")
    unsealed = run("build-box", SYSTEM, "result", PROTOCOL, identity, TOKEN, timeout=25)
    assert (unsealed.code, unsealed.failure, unsealed.out.strip()) == (2, None, b"result is not sealed")

    run_dir = home / ".legion/run/remote" / TOKEN
    (run_dir / "result").mkdir(parents=True)
    (run_dir / "progress.log").write_bytes(b"\xffline\r\n")
    files = {"stdout.tail": b"\x00\xff\r\n", "result.json": b"{}"}
    for name, content in files.items():
        (run_dir / "result" / name).write_bytes(content)

    assert run("build-box", SYSTEM, "state", PROTOCOL, identity, TOKEN, timeout=25).out == b"finished\n"
    assert run("build-box", SYSTEM, "stop", PROTOCOL, identity, TOKEN, timeout=25).out == b"sealed\n"
    progress = run("build-box", SYSTEM, "progress", PROTOCOL, identity, TOKEN, timeout=25)
    assert (progress.code, progress.failure, progress.out) == (0, None, b"skipped 0 bytes\n\xef\xbf\xbdline\r\n")
    sealed = run("build-box", SYSTEM, "result", PROTOCOL, identity, TOKEN, timeout=25)
    assert (sealed.code, sealed.failure) == (0, None)
    with tarfile.open(fileobj=io.BytesIO(sealed.out), mode="r|") as bundle:
        extracted = {}
        for item in bundle:
            member = bundle.extractfile(item)
            assert member is not None
            extracted[item.name] = member.read()
    assert extracted == files
    assert run("build-box", SYSTEM, "discard", PROTOCOL, identity, TOKEN, timeout=25).out == b"discarded\n"
    assert run("build-box", SYSTEM, "discard", PROTOCOL, identity, TOKEN, timeout=25).out == b"skip: worker run (already done)\n"


@pytest.mark.parametrize("stopped", [False, True])
@pytest.mark.parametrize("copilot", [False, True])
def test_start_and_supervisor_recheck_the_stock_account(worker_home: Path, identity: str, monkeypatch: pytest.MonkeyPatch, stopped: bool, copilot: bool) -> None:
    reason = "account is not a stock worker account in its own folder"
    if copilot:
        settings = _home.settings_path(worker_home)
        settings.parent.mkdir(parents=True, exist_ok=True)
        agent = {"id": ACCOUNT, "tool": "copilot", "configDir": f"~/.legion/agents/{ACCOUNT}"}
        settings.write_text(json.dumps({"schemaVersion": 1, "agents": [agent], "channels": []}), encoding="utf-8")
        reason = f"Copilot CLI does not support SSH workers running {SYSTEM}; its skill lists: none."
    root = worker_home / ".legion/run/remote" / TOKEN
    (root / "repo").mkdir(parents=True)
    (root / "brief.md").write_bytes(b"task")
    (root / "launch.json").write_text('{"args":[],"stdin":false,"mode":"review","author":["Member","member@example.invalid"]}', encoding="utf-8")
    (root / "staged").write_text("b" * 40, encoding="ascii")
    refused = remote(worker_home, "start", identity, TOKEN, ACCOUNT)
    assert (refused.exit_code, refused.stdout.strip()) == (2, reason)
    assert not (root / "started").exists()

    if stopped:
        (root / "stop").touch()
    monkeypatch.setattr(sys, "argv", ["_remote.py", str(worker_home), TOKEN, ACCOUNT])
    runpy.run_path(str(Path(_remote.__file__)), run_name="__main__")
    manifest = json.loads((root / "result/result.json").read_text(encoding="utf-8"))
    assert manifest["stopped"] is stopped
    if stopped:
        assert not (root / "result/stderr.tail").exists()
    else:
        assert (root / "result/stderr.tail").read_bytes() == (reason + "\n").encode()
