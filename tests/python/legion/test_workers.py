import base64
import json
import os
import re
import shutil
import shlex
import subprocess
import sys
from collections.abc import Callable
from contextlib import suppress
from io import BytesIO
from pathlib import Path
from typing import IO

import pytest
from click.testing import CliRunner, Result
from dispatch_fakes import reserve
from filelock import FileLock, Timeout
from launcher_fakes import only_on_path
from settings_fakes import save_settings

from legion.cli import main
from legion.core import _home, _settings_io
from legion.core._plugin import PLUGIN_ROOT
from legion.core._run import TransferLimitError, receive_bytes
from legion.core._settings_models import WorkerSystem
from legion.core._settings_models import (
    Agent,
    PersonalisationSettings,
    resolve_worker,
    ssh_selector,
)
from legion.services.accounts import _accounts, _remove
from legion.services.dispatch import _admit
from legion.services.installation._uv_tool import plugin_version
from legion.services.limits import _pool
from legion.services.workers import (
    Failure,
    Reply,
    WorkerError,
    _deploy,
    _setup,
)
from legion.services.workers import _ssh


IDENTITY = "5b1e" * 8
OTHER = "9c2d" * 8
MARKER = "synthetic-secret-value"
PROTOCOL_LINE = "exchange protocol 5 expected, worker speaks 4; update Legion on the side that is older."
ADMIN = "Legion does not run as an administrator on a worker; use a dedicated login."
FREE_LOGIN = "When no Legion host or alias uses this login, delete ~/.legion/run/remote/identity on the worker."
CLAUDE_MISSING = Reply(2, b"the claude program is not installed on this worker", None)
INCOMPLETE = "preparation stopped before it finished; the worker may still be finishing. Wait a few minutes, then run the same command again."
LEGION_VERSION = plugin_version(PLUGIN_ROOT)


def hello(identity: str | None, os: str = "linux", protocol: object = 5, version: str = LEGION_VERSION, claude: str = "2.1.38", *, copilot: bool = False) -> Reply:
    programs = {"claude": True, "codex": False, "copilot": copilot, "git": True}
    reply = {"protocol": protocol, "os": os, "root": "/run/remote", "identity": identity, "version": version, "programs": programs, "versions": {"claude": claude}}
    return Reply(0, json.dumps(reply).encode(), None)


def account(state: str, tool: str | None = "claude") -> Reply:
    return Reply(0, json.dumps({"state": state, "tool": tool}).encode(), None)


class Transport:
    def __init__(self, home: Path) -> None:
        self.home = home
        self.alias = "build-box"
        self.git: str | None = "2.43.0"
        self.replies: dict[str, list[Reply]] = {}
        self.calls: list[tuple[str, ...]] = []
        self.versions: dict[str, str] = {}
        self.signin_code = 0

    def process(self, command: list[str], **_kwargs: object) -> subprocess.CompletedProcess[bytes]:
        assert command[0] == "fake-ssh"
        if "-G" in command:
            return subprocess.CompletedProcess(command, 0, b"", b"")
        worker, program, *words = command[command.index("--") + 1 :]
        assert worker == self.alias
        if program.startswith("printf 'legion-os"):
            assert not words
            git = f"git version {self.git}\n" if self.git else ""
            return subprocess.CompletedProcess(command, 0, f"legion-os Linux\n{git}".encode(), b"")
        assert program in (".local/bin/legion", r".local\bin\legion.exe")
        entry, verb, *operands = words
        assert entry == "_remote"
        if verb == "signin":
            assert command[1] == "-t"
            self.calls.append((verb, *operands))
            return subprocess.CompletedProcess(command, self.signin_code)
        reply = self.answer(verb, *operands)
        if reply.failure == "ssh failed":
            raise OSError("fixture SSH failure")
        stderr = {
            "host key not trusted": b"Host key verification failed.",
            "legion not found": b"the system cannot find the path specified.",
        }.get(reply.failure or "", b"")
        return subprocess.CompletedProcess(command, reply.code, reply.out, stderr)

    def answer(self, verb: str, *operands: str) -> Reply:
        if verb == "versions" and verb not in self.replies:
            return Reply(0, json.dumps(self.versions).encode(), None)
        if verb == "accounts" and verb not in self.replies:
            # Unless a test says otherwise, the worker holds exactly the accounts the host recorded for the tool.
            settings = _settings_io.load_or_empty(self.home)
            return Reply(0, json.dumps({"accounts": [agent.id for agent in settings.agents if agent.tool == operands[-1]]}).encode(), None)
        self.calls.append((verb, *operands))
        answers = self.replies[verb]
        reply = answers.pop(0) if len(answers) > 1 else answers[0]
        if verb == "hello" and reply.code == 0:
            with suppress(ValueError, AttributeError):
                self.versions = json.loads(reply.out).get("versions", {})
        return reply

    def reply(self, **replies: Reply) -> None:
        self.replies.update({verb.replace("_", "-"): [answer] for verb, answer in replies.items()})

    def verbs(self) -> list[str]:
        return [call[0] for call in self.calls]


@pytest.fixture
def home(tmp_path: Path) -> Path:
    (tmp_path / "home").mkdir()
    return tmp_path / "home"


@pytest.fixture
def transport(home: Path, monkeypatch: pytest.MonkeyPatch) -> Transport:
    transport = Transport(home)
    which = shutil.which
    monkeypatch.setattr(shutil, "which", lambda command, **kwargs: "fake-ssh" if command in ("ssh", "ssh.exe") else which(command, **kwargs))
    monkeypatch.setattr(subprocess, "run", transport.process)
    return transport


def stored(home: Path) -> PersonalisationSettings:
    return _settings_io.load(home)


def test_fresh_remote_add_previews_install_without_writing(home: Path, transport: Transport, monkeypatch: pytest.MonkeyPatch) -> None:
    only_on_path(monkeypatch, home / "bin")
    transport.reply(hello=Reply(127, b"", "legion not found"))
    result = CliRunner().invoke(main, ["--home", str(home), "account", "add", "claude", "--remote", "build-box"])
    assert result.exit_code == 0, result.output
    assert "Legion will run these steps over SSH if you answer yes." in result.stdout
    assert "Read-only preview." not in result.stdout
    assert "standard SSH user" in result.stdout
    assert "without elevation" in result.stdout
    assert "Legion identity on the worker and this machine" in result.stdout
    assert "Set up the Claude Code account claude1 on build-box" in result.stdout
    assert "Register the account on this machine" in result.stdout
    assert "account signin" not in result.stdout
    command = applied(result)
    assert command[:-3] == ["--home", str(home), "account", "add", "claude", "claude1", "--remote", "build-box"]
    assert command[-3] == "--approval"
    assert re.fullmatch(r"[0-9a-f]{64}", command[-2])
    assert command[-1] == "--yes"
    assert transport.verbs() == ["hello"]
    assert not (home / ".legion").exists()


def test_deploy_refuses_unsettled_runs_before_ssh(home: Path, transport: Transport) -> None:
    record(home, account_ids=["claude-remote"])
    assert reserve(home, "first", account="claude-remote", launch={"worker": "build-box", "remote": "pending"})
    result = CliRunner().invoke(main, ["--home", str(home), "remote", "deploy", "build-box", "--yes"])
    assert result.exit_code == 1
    assert result.stderr.strip() == "worker build-box has runs to settle: first; collect them, then run this again."
    assert not transport.calls


@pytest.mark.parametrize(("worker_accounts", "named"), [(["claude-remote", "claude-lost"], "claude-lost"), ([], "claude-remote")])
def test_deploy_stops_when_the_worker_and_the_host_list_different_accounts(home: Path, transport: Transport, worker_accounts: list[str], named: str) -> None:
    record(home, account_ids=["claude-remote"])
    transport.reply(hello=hello(IDENTITY))
    # The worker lists claude accounts first, then codex accounts (none).
    transport.replies["accounts"] = [Reply(0, json.dumps({"accounts": worker_accounts}).encode(), None), Reply(0, b'{"accounts":[]}', None)]
    before = _home.settings_path(home).read_bytes()
    result = deploy(home, "--yes")
    assert result.exit_code == 1
    assert result.stderr.strip() == f"worker build-box and this machine list different accounts: {named}; add or remove them so both agree, then run this again."
    assert _home.settings_path(home).read_bytes() == before


def test_deploy_refuses_a_held_dispatch_lock(home: Path, transport: Transport, monkeypatch: pytest.MonkeyPatch) -> None:
    record(home, account_ids=["claude-remote"])
    transport.reply(hello=hello(IDENTITY))
    before = _home.settings_path(home).read_bytes()

    def file_lock(path: Path, *, timeout: int) -> FileLock:
        assert timeout == 10
        return FileLock(path, timeout=0)

    monkeypatch.setattr(_admit, "FileLock", file_lock)
    with FileLock(_home.run_folder(home) / "dispatch.lock"):
        result = deploy(home, "--yes")
    assert result.exit_code == 1
    assert result.output.strip() == "another deploy or dispatch is being admitted on this machine; try again when it ends."
    assert _home.settings_path(home).read_bytes() == before


@pytest.mark.parametrize(
    ("hello_reply", "recorded", "message"),
    [
        (hello(OTHER), True, _setup.DIFFERENT_MACHINE),
        (hello(OTHER), False, _setup.OTHER_HOST),
        (Reply(2, ADMIN.encode(), None), False, _setup.ADMIN),
        (
            Reply(2, b"exchange protocol 5 expected, worker speaks 6; update Legion on the side that is older.", None),
            True,
            "worker {w} speaks exchange protocol 6; update Legion on this machine first, then run this again.",
        ),
    ],
)
def test_deploy_refuses_before_changing_the_record(home: Path, transport: Transport, hello_reply: Reply, recorded: bool, message: str) -> None:
    if recorded:
        record(home, account_ids=["claude-remote"])
    previous = _home.settings_path(home).read_bytes() if recorded else None
    transport.reply(hello=hello_reply)
    result = deploy(home, "--yes")
    assert result.exit_code == 1
    assert result.output.strip() == message.format(w="build-box")
    if previous is not None:
        assert _home.settings_path(home).read_bytes() == previous
    else:
        assert not (home / ".legion").exists()


@pytest.mark.parametrize("recorded", [False, True])
def test_deploy_refuses_duplicate_identity_with_conditional_cleanup_advice(home: Path, transport: Transport, recorded: bool) -> None:
    record(home, alias="other-box")
    settings = stored(home)
    [entry] = settings.workers or []
    if recorded:
        settings.workers = [entry, entry.model_copy(update={"id": "build-box"})]
        save_settings(home, settings)
    transport.reply(hello=hello(IDENTITY))
    result = deploy(home, "--yes")
    assert result.exit_code == 1
    assert result.stderr.strip() == f"worker build-box is managed by another Legion host or alias; Legion manages a login from one host only. {FREE_LOGIN}"
    assert transport.verbs() == ([] if recorded else ["hello"])


def test_remove_with_a_shared_identity_gives_conditional_cleanup_advice(home: Path) -> None:
    record(home)
    settings = stored(home)
    [entry] = settings.workers or []
    settings.workers = [entry, entry.model_copy(update={"id": "other-box"})]
    save_settings(home, settings)
    assert _setup.remove(home, "build-box") == [f"removed: worker build-box (nothing was changed on the worker). {FREE_LOGIN}"]
    assert [entry.id for entry in stored(home).workers or []] == ["other-box"]


def test_host_reads_copilot_in_worker_inventory(transport: Transport) -> None:
    transport.reply(hello=hello(IDENTITY, copilot=True), versions=Reply(0, b'{"copilot":"1.0.125","unknown":"1.0.0"}', None))
    inventory = _setup.deploy_hello("build-box", "linux", recorded=True)
    assert inventory.programs == {"claude": True, "codex": False, "copilot": True, "git": True}
    assert _setup.with_versions("build-box", "linux", inventory).versions == {"copilot": "1.0.125"}


def test_host_refuses_a_protocol_four_worker(transport: Transport) -> None:
    transport.reply(hello=Reply(2, PROTOCOL_LINE.encode(), None))
    with pytest.raises(WorkerError, match="exchange protocol 5 expected, worker speaks 4"):
        _setup.ask("build-box", "linux", "hello")
    assert transport.calls == [("hello", "5")]


def test_host_refuses_a_protocol_five_inventory_missing_copilot(transport: Transport) -> None:
    response = json.loads(hello(IDENTITY).out)
    del response["programs"]["copilot"]
    transport.reply(hello=Reply(0, json.dumps(response).encode(), None))
    with pytest.raises(WorkerError, match="the worker gave an answer this Legion does not understand"):
        _setup.deploy_hello("build-box", "linux", recorded=True)


def test_deploy_refuses_a_current_protocol_worker_missing_versions(home: Path, transport: Transport) -> None:
    record(home, account_ids=["claude-remote"])
    transport.reply(hello=hello(IDENTITY), versions=Reply(2, b"invalid worker verb or operands", None))
    before = _home.settings_path(home).read_bytes()
    result = deploy(home)
    assert result.exit_code == 1
    assert result.stderr.strip() == "worker build-box: the worker refused the request."
    assert transport.calls == [("hello", _setup.PROTOCOL), ("versions", _setup.PROTOCOL, IDENTITY)]
    assert _home.settings_path(home).read_bytes() == before


def test_deploy_refuses_missing_posix_git_before_hello(home: Path, transport: Transport) -> None:
    transport.git = None
    result = deploy(home, "--yes")
    assert result.exit_code == 1
    assert result.stderr.strip() == _setup.NO_GIT.format(w="build-box")
    assert not transport.calls


def test_deploy_checks_older_workers_identity_at_bootstrap(home: Path, transport: Transport, monkeypatch: pytest.MonkeyPatch) -> None:
    record(home, account_ids=["claude-remote"])
    previous = _home.settings_path(home).read_bytes()
    transport.reply(hello=Reply(2, PROTOCOL_LINE.encode(), None))

    def ssh(command: list[str], _environment: dict[str, str], output: IO[bytes], **_kwargs: object) -> tuple[int, bytes]:
        assert command[command.index("--") + 1 :] == ["build-box", "sh", "-s", "--", "--identity", IDENTITY, "--intent", "verify", "--tool", "claude"]
        output.write(b"legion-step identity refused\n")
        return 2, b""

    monkeypatch.setattr(_ssh, "receive_bytes", ssh)
    preview = deploy(home)
    assert preview.exit_code == 0, preview.output
    assert "Verify and refresh Legion" in preview.stdout
    result = deploy(home, "--yes")
    assert result.exit_code == 1, result.output
    assert result.stderr.strip() == _setup.DIFFERENT_MACHINE.format(w="build-box")
    assert transport.calls == [("hello", _setup.PROTOCOL)] * 3
    assert _home.settings_path(home).read_bytes() == previous


def test_posix_bootstrap_uses_fixed_command_and_plain_text(monkeypatch: pytest.MonkeyPatch) -> None:
    def ssh(command: list[str], _environment: dict[str, str], output: IO[bytes], **kwargs: object) -> tuple[int, bytes]:
        assert command[command.index("--") + 1 :] == [
            "build-box",
            "sh",
            "-s",
            "--",
            "--identity",
            IDENTITY,
            "--intent",
            "verify",
            "--tool",
            "claude",
            "--tool",
            "codex",
            "--tool",
            "copilot",
            "--main",
        ]
        assert kwargs["stdin"] == b"printf 'fixture\\n'\n"
        output.write(b"legion-deploy done\n")
        return 0, b""

    monkeypatch.setattr(_ssh.shutil, "which", lambda *_args, **_kwargs: "fake-ssh")
    monkeypatch.setattr(_ssh, "check_config", lambda *_args, **_kwargs: None)
    monkeypatch.setattr(_ssh, "receive_bytes", ssh)
    result = _ssh.send_bootstrap("build-box", "linux", "printf 'fixture\\n'\n", IDENTITY, "verify", ["copilot", "codex", "claude"], "main")
    assert result.out == b"legion-deploy done\n"


def deploy(home: Path, *flags: str) -> Result:
    return CliRunner().invoke(main, ["--home", str(home), "remote", "deploy", "build-box", *flags])


@pytest.mark.parametrize("ready", [False, True])
def test_approved_deploy_reports_copilot_progress_or_prerequisite(home: Path, transport: Transport, monkeypatch: pytest.MonkeyPatch, ready: bool) -> None:
    transport.reply(hello=Reply(127, b"", "legion not found"))

    def ssh(command: list[str], _environment: dict[str, str], output: IO[bytes], *, progress: Callable[[bytes], None], **_kwargs: object) -> tuple[int, bytes]:
        [pending] = stored(home).workers or []
        assert command[command.index("--intent") :] == ["--intent", "enroll", "--tool", "copilot"]
        if ready:
            transport.reply(hello=hello(pending.identity, copilot=True), versions=Reply(0, b'{"copilot":"1.0.125"}', None))
            out = b"legion-step guard ready\nlegion-step copilot installed 1.0.125\nlegion-deploy done\n"
        else:
            out = b"legion-step copilot-prerequisites missing\n"
        for line in out.splitlines(keepends=True):
            progress(line)
        output.write(out)
        return int(not ready), b""

    monkeypatch.setattr(_ssh, "receive_bytes", ssh)
    preview = deploy(home, "--tool", "copilot")
    assert preview.exit_code == 0, preview.output
    assert not (home / ".legion").exists()
    result = CliRunner().invoke(main, applied(preview))
    assert result.exit_code == int(not ready), result.output
    settings = stored(home)
    assert settings.agents == []
    if ready:
        assert "build-box: Copilot CLI 1.0.125 installed" in result.stdout
        assert "Copilot CLI unavailable → 1.0.125" in result.stdout
        assert [worker.os for worker in settings.workers or []] == ["linux"]
    else:
        assert "Node.js 22 or later and npm on PATH" in result.stderr
        assert "writable npm global install folder" in result.stderr
        assert not settings.workers


def applied(preview: Result) -> list[str]:
    line = next(line for line in preview.stdout.splitlines() if line.startswith("Apply with:"))
    return shlex.split(line.removeprefix("Apply with: legion "))


@pytest.mark.parametrize("interactive", [True, False], ids=["interactive", "bound-command"])
def test_fresh_add_applies_the_printed_id_with_one_yes(home: Path, transport: Transport, monkeypatch: pytest.MonkeyPatch, interactive: bool) -> None:
    only_on_path(monkeypatch, home / "bin")
    transport.reply(hello=Reply(127, b"", "legion not found"))
    args = ["--home", str(home), "account", "add", "claude", "--remote", "build-box"]
    runner = CliRunner()
    preview = runner.invoke(main, args, input="n\n")
    assert preview.stdout.count("Apply? [y/N]") == 1
    preview_lines = preview.stdout.splitlines()
    assert "Worker preparation requires a standard SSH user. Any installs go into that user's home without elevation." in preview_lines
    assert "New dispatches on this machine pause during worker preparation." in preview_lines
    assert "4. Install or refresh Claude Code with its official installer." in preview_lines
    assert "Plan left unapplied. Nothing changed." in preview.stdout
    assert "account signin" not in preview.stdout
    assert not (home / ".legion").exists()
    command = applied(preview)
    assert command[command.index("claude") + 1] == "claude1"

    def send(worker: str, system: str, script: str, identity: str, intent: str, tools: list[str], ref: str, *, progress: Callable[[bytes], None]) -> Reply:
        [pending] = stored(home).workers or []
        assert (worker, system, identity, intent, tools, ref) == ("build-box", "linux", pending.identity, "enroll", ["claude"], "release")
        assert pending.os is None
        lock = FileLock(_home.run_folder(home) / "dispatch.lock", timeout=0)
        with pytest.raises(Timeout), lock:
            pytest.fail("deployment did not hold the admission lock")
        assert "\r" not in script
        assert script.endswith('main "$@"\n}')
        transport.reply(hello=hello(identity), account_add=Reply(0, f"{MARKER}\nadded\n".encode(), None))
        transport.replies["account"] = [account("absent", None), account("ok")]
        reply = (
            f"{MARKER}\nlegion-step git ready\nlegion-step uv installed\nlegion-step python ready\n"
            f"legion-step git skip 2.43.0.windows.1\nlegion-step legion installed {LEGION_VERSION}\n"
            "legion-step claude installed 2.1.38\nlegion-deploy done\n"
        ).encode()
        for line in reply.splitlines(keepends=True):
            progress(line)
        return Reply(0, reply, None)

    monkeypatch.setattr(_ssh, "send_bootstrap", send)
    changed = runner.invoke(main, [word if word != "claude1" else "claude2" for word in command])
    assert changed.exit_code == 1
    assert changed.stderr.strip() == "The add plan changed. Review the current plan before applying."
    assert not (home / ".legion").exists()

    result = runner.invoke(main, args, input="y\n") if interactive else runner.invoke(main, command)
    assert result.exit_code == 0, result.output
    assert result.stdout.count("Apply? [y/N]") == int(interactive)
    assert "Apply with:" not in result.stdout
    assert MARKER not in result.output
    expected = [
        "build-box: uv installed",
        "build-box: Python ready",
        "skip: Git 2.43.0.windows.1 on build-box (already done)",
        f"build-box: Legion {LEGION_VERSION} installed",
        "build-box: Claude Code 2.1.38 installed",
        "enrolled: worker build-box",
    ]
    assert [line for line in result.stdout.splitlines() if line in expected] == expected
    assert "is ready for sign-in." not in result.stdout
    assert result.stdout.splitlines()[-1] == f"Ready to sign in: legion --home '{home}' account signin claude1"
    assert [agent.id for agent in stored(home).agents] == ["claude1"]
    assert [entry.os for entry in stored(home).workers or []] == ["linux"]

    before = _home.settings_path(home).read_bytes()
    repeated = runner.invoke(main, command)
    assert repeated.exit_code == 0, repeated.output
    assert repeated.stdout.strip() == "skip: account claude1 (already done)"
    assert transport.verbs().count("account-add") == 1
    assert _home.settings_path(home).read_bytes() == before


def test_deploy_requires_matching_bound_approval_for_pending_refresh(home: Path, transport: Transport, monkeypatch: pytest.MonkeyPatch) -> None:
    record(home, account_ids=["claude-remote"])
    transport.reply(hello=hello(IDENTITY))
    command = applied(deploy(home))
    before = _home.settings_path(home).read_bytes()
    calls = []

    def send(_worker: str, _system: str, _script: str, identity: str, intent: str, tools: list[str], ref: str, *, progress: Callable[[bytes], None]) -> Reply:
        calls.append((identity, intent, tools, ref))
        progress(b"legion-step uv skip\n")
        return Reply(0, b"legion-step uv skip\nlegion-deploy done\n", None)

    monkeypatch.setattr(_ssh, "send_bootstrap", send)
    transport.reply(hello=hello(IDENTITY, claude="2.1.39"))
    stale = CliRunner().invoke(main, command)
    assert stale.exit_code == 1
    assert "The deploy plan changed." in stale.stderr
    assert "Refresh Claude Code" in stale.stdout
    assert stale.stdout.count("New dispatches on this machine pause") == 1
    assert calls == []
    assert _home.settings_path(home).read_bytes() == before

    result = CliRunner().invoke(main, applied(stale))
    assert result.exit_code == 0, result.output
    assert "skip: uv on build-box (already done)" in result.stdout.splitlines()
    assert result.stdout.splitlines()[-1].startswith("skip: worker build-box (already current:")
    assert calls == [(IDENTITY, "verify", ["claude"], "release")]


def test_deploy_rejects_a_refreshed_marker_for_a_part_without_a_name(home: Path, transport: Transport, monkeypatch: pytest.MonkeyPatch) -> None:
    record(home, account_ids=["claude-remote"])
    transport.reply(hello=hello(IDENTITY))

    def send(_worker: str, _system: str, _script: str, _identity: str, _intent: str, _tools: list[str], _ref: str, *, progress: Callable[[bytes], None]) -> Reply:
        progress(b"legion-step guard refreshed\n")
        return Reply(0, b"legion-step guard refreshed\nlegion-deploy done\n", None)

    monkeypatch.setattr(_ssh, "send_bootstrap", send)
    result = deploy(home, "--yes")
    assert result.exit_code == 1
    assert "preparation stopped before it finished" in result.output
    assert "Traceback" not in result.output


@pytest.mark.parametrize("plugin_step", ["plugin skip", f"plugin updated {LEGION_VERSION}"])
def test_deploy_reports_the_plugin_change_result_and_the_vendor_refresh(home: Path, transport: Transport, monkeypatch: pytest.MonkeyPatch, plugin_step: str) -> None:
    record(home, account_ids=["claude-remote"])
    transport.reply(hello=hello(IDENTITY))

    def send(_worker: str, _system: str, _script: str, _identity: str, _intent: str, _tools: list[str], _ref: str, *, progress: Callable[[bytes], None]) -> Reply:
        body = f"legion-step {plugin_step}\nlegion-step claude refreshed 2.1.38\nlegion-deploy done\n".encode()
        for line in body.splitlines(keepends=True):
            progress(line)
        return Reply(0, body, None)

    monkeypatch.setattr(_ssh, "send_bootstrap", send)
    result = deploy(home, "--yes")
    assert result.exit_code == 0, result.output
    lines = result.stdout.splitlines()
    assert "build-box: Claude Code 2.1.38 refreshed with its official installer" in lines
    # A refreshed installer or changed plugin files is a change, not "already current".
    assert not lines[-1].startswith("skip:")
    assert "Refreshed with the official installer: Claude Code." in lines[-1]


@pytest.mark.parametrize(
    ("reply", "protocol", "message"),
    [
        (Reply(0, b"legion-step uv installed\n", None), 5, INCOMPLETE),
        (
            Reply(255, MARKER.encode(), "cannot connect"),
            5,
            (
                "cannot connect over ssh; check Host build-box in your SSH config and that ssh build-box connects without a prompt. "
                "The worker may still be finishing. Wait a few minutes, then run the same command again."
            ),
        ),
        (Reply(0, b"legion-deploy done\n", None), 4, INCOMPLETE),
        (Reply(0, b"x" * (1024**2) + b"\nlegion-deploy done\n", None), 5, INCOMPLETE),
        (Reply(2, b"legion-step codex failed\n", None), 5, "preparing Codex failed; run this again, and check HTTPS access from there if it repeats."),
    ],
)
def test_deploy_keeps_worker_unavailable_after_interruption(home: Path, transport: Transport, monkeypatch: pytest.MonkeyPatch, reply: Reply, protocol: int, message: str) -> None:
    older_version = "0.1.0"
    record(home, account_ids=["claude-remote"])
    transport.reply(hello=hello(IDENTITY, version=older_version))
    calls = []

    def send(_worker: str, _system: str, _script: str, identity: str, intent: str, _tools: list[str], _ref: str, **_kwargs: object) -> Reply:
        assert [entry.os for entry in stored(home).workers or []] == [None]
        calls.append(identity)
        assert intent == "verify"
        if len(calls) == 1:
            transport.reply(hello=hello(IDENTITY, protocol=protocol, version=older_version))
            return reply
        transport.reply(hello=hello(IDENTITY))
        return Reply(0, b"legion-deploy done\n", None)

    monkeypatch.setattr(_ssh, "send_bootstrap", send)
    failed = deploy(home, "--yes")
    assert failed.exit_code == 1, failed.output
    assert failed.stderr.strip() == f"worker build-box: {message}"
    assert MARKER not in failed.output
    assert [entry.os for entry in stored(home).workers or []] == [None]
    transport.reply(hello=hello(IDENTITY, version=older_version))
    preview = deploy(home)
    assert preview.exit_code == 0, preview.output
    assert "Use the recorded Legion identity to finish enrolling the worker on both ends." in preview.stdout
    assert "Refresh Claude Code" in preview.stdout
    assert "Install Claude Code" not in preview.stdout
    assert IDENTITY not in preview.output
    retried = deploy(home, "--yes")
    assert retried.exit_code == 0, retried.output
    assert retried.stdout.splitlines()[-1] == f"worker build-box updated: Legion {older_version} → {LEGION_VERSION} (protocol 5)."
    assert "enrolled: worker" not in retried.stdout
    assert calls == [IDENTITY, IDENTITY]
    assert [entry.os for entry in stored(home).workers or []] == ["linux"]
    repeated = deploy(home, "--yes")
    assert repeated.exit_code == 0, repeated.output
    assert repeated.stdout.splitlines()[-1] == f"skip: worker build-box (already current: Legion {LEGION_VERSION}, Claude Code 2.1.38)"


@pytest.mark.parametrize(
    ("marker", "recorded", "message"),
    [
        ("admin refused", False, _setup.ADMIN),
        ("identity refused", False, _setup.OTHER_HOST),
        ("identity refused", True, _setup.DIFFERENT_MACHINE),
        (
            "runs refused",
            True,
            "worker {w} still holds runs; collect them from the host that started them. For an abandoned run, delete its folder under ~/.legion/run/remote on the worker once nothing runs there.",
        ),
        ("policy refused", False, "worker {w}: Windows blocked Legion's installer (execution policy or application control); ask its administrator to allow it for this login."),
        ("curl missing", False, "worker {w}: curl is missing; install it on the worker, then run this again."),
    ],
)
def test_deploy_translates_worker_guards(home: Path, transport: Transport, monkeypatch: pytest.MonkeyPatch, marker: str, recorded: bool, message: str) -> None:
    if recorded:
        record(home, account_ids=["claude-remote"])
    transport.reply(hello=hello(IDENTITY) if recorded else Reply(127, b"", "legion not found"))
    if marker == "policy refused":
        monkeypatch.setattr(_ssh, "probe", lambda _worker: _ssh.SystemProbe("windows"))

    def send(*_values: object, progress: Callable[[bytes], None]) -> Reply:
        ready = "legion-step git ready\n" if marker == "runs refused" else ""
        out = f"{MARKER}\n{ready}legion-step {marker}\n".encode()
        for line in out.splitlines(keepends=True):
            progress(line)
        return Reply(2, out, None)

    monkeypatch.setattr(_ssh, "send_bootstrap", send)
    result = deploy(home, "--yes")
    assert result.exit_code == 1
    assert result.stderr.strip() == message.format(w="build-box")
    assert MARKER not in result.output
    assert transport.verbs() == ["hello", "hello"]
    assert [(entry.identity, entry.os) for entry in stored(home).workers or []] == ([(IDENTITY, "linux")] if recorded else [])
    if marker == "runs refused":
        assert result.stdout.splitlines() == ["Preparing build-box (this can take several minutes)..."]
        transport.reply(account_remove=Reply(0, b"removed", None))
        assert _remove.remove(home, "claude-remote") == ["Config folder kept on worker build-box."]
        assert transport.calls[-1] == ("account-remove", _setup.PROTOCOL, IDENTITY, "claude-remote")


@pytest.mark.parametrize(
    ("code", "stderr", "system"),
    [
        (127, b"bash: line 1: .local/bin/legion: No such file or directory", "linux"),
        (127, b"zsh:1: no such file or directory: .local/bin/legion", "macos"),
        (127, b"sh: 1: .local/bin/legion: not found", "linux"),
        (127, b"", "linux"),
        (1, b"'.local\\bin\\legion.exe' is not recognized as an internal or external command", "windows"),
        (1, b"The term '.local\\bin\\legion.exe' is not recognized as the name of a cmdlet", "windows"),
    ],
)
def test_missing_legion_shell_diagnostics(code: int, stderr: bytes, system: WorkerSystem) -> None:
    assert _ssh.classify(code, stderr, system=system) == "legion not found"


def test_add_current_worker_does_not_block_on_another_accounts_run(home: Path, transport: Transport) -> None:
    record(home, account_ids=["claude-remote"])
    assert reserve(home, "first", account="claude-remote", launch={"worker": "build-box", "remote": "pending"})
    transport.reply(hello=hello(IDENTITY), account=account("absent", None))
    result = ssh_add(home)
    assert result.exit_code == 0, result.output
    assert "New dispatches on this machine pause" in result.stdout
    assert "Create the Claude Code account" in result.stdout


def test_remove_account_from_unprepared_worker(home: Path, transport: Transport) -> None:
    record(home, account_ids=["claude-remote"])
    settings = stored(home)
    assert settings.workers
    settings.workers = [settings.workers[0].model_copy(update={"os": None})]
    save_settings(home, settings)
    with pytest.raises(_accounts.AccountError, match=r"legion remote deploy build-box first, or add --forget"):
        _remove.remove(home, "claude-remote")
    assert not transport.calls
    assert _remove.remove(home, "claude-remote", forget=True) == ["account claude-remote is still set up on build-box; remove it there yourself if you no longer need it."]
    assert stored(home).agents == []
    assert not transport.calls


@pytest.mark.integration
def test_bootstrap_progress_arrives_before_process_exit(home: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    ack = home / "ack"
    code = (
        "import sys, time\n"
        "from pathlib import Path\n"
        "sys.stdin.buffer.read()\n"
        "sys.stderr.buffer.write(b'x' * 131072)\n"
        "sys.stderr.flush()\n"
        "print('legion-step git skip 2.43.0.windows.1', flush=True)\n"
        f"for _ in range(200):\n if Path({str(ack)!r}).is_file(): break\n time.sleep(.02)\n"
        "else: raise SystemExit(9)\n"
        "print('legion-deploy done', flush=True)\n"
    )

    def ssh(
        command: list[str],
        environment: dict[str, str],
        output: IO[bytes],
        *,
        limit: int,
        timeout: float,
        label: str,
        stdin: bytes,
        progress: Callable[[bytes], None] | None,
    ) -> tuple[int, bytes]:
        assert command[command.index("--") + 1 :][:2] == ["build-box", "powershell.exe"]
        return receive_bytes([sys.executable, "-c", code], environment, output, limit=limit, timeout=timeout, label=label, stdin=stdin, progress=progress)

    monkeypatch.setattr(shutil, "which", lambda *_args, **_kwargs: "fake-ssh")
    monkeypatch.setattr(subprocess, "run", lambda command, **_kwargs: subprocess.CompletedProcess(command, 0, b"", b""))
    monkeypatch.setattr(_ssh, "receive_bytes", ssh)

    def progress(line: bytes) -> None:
        if line.rstrip(b"\r\n") == b"legion-step git skip 2.43.0.windows.1":
            ack.touch()

    reply = _ssh.send_bootstrap("build-box", "windows", "", IDENTITY, "verify", [], "release", progress=progress)
    assert reply.code == 0
    assert ack.is_file()


@pytest.mark.integration
@pytest.mark.parametrize(
    ("body", "error"),
    [
        ("print('x' * 1000, flush=True)", TransferLimitError),
        ("import time; time.sleep(20)", subprocess.TimeoutExpired),
    ],
)
def test_streamed_worker_reply_obeys_the_limit_and_deadline(body: str, error: type[Exception]) -> None:
    lines: list[bytes] = []
    out = BytesIO()
    command = [sys.executable, "-c", f"print('ready', flush=True)\n{body}"]
    with pytest.raises(error):
        receive_bytes(command, os.environ, out, limit=20, timeout=2, label="fixture", progress=lines.append)
    assert lines == [b"ready\r\n" if sys.platform == "win32" else b"ready\n"]


@pytest.mark.integration
@pytest.mark.skipif(sys.platform != "win32", reason="requires Windows PowerShell")
@pytest.mark.parametrize("shell", ["powershell.exe", "pwsh.exe"], ids=["5.1", "7"])
def test_windows_deploy_loader_checks_the_whole_frame(shell: str, home: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    executable = shutil.which(shell)
    assert executable is not None
    run = subprocess.run
    commands = []

    env = {**os.environ, "HOME": str(home), "USERPROFILE": str(home)}

    def ssh(command: list[str], _environment: dict[str, str], output: IO[bytes], **kwargs: object) -> tuple[int, bytes]:
        program, *arguments = command[command.index("--") + 2 :]
        assert program == "powershell.exe"
        commands.append(arguments)
        frame = kwargs["stdin"]
        assert isinstance(frame, bytes)
        assert b"\r" not in frame
        code = ["legion-payload end", "unterminated", "bad header", "packaged bootstrap"][len(commands) - 1]
        if code == "unterminated":
            frame = frame.replace(b"legion-payload end\n", b"")
        elif code == "bad header":
            frame = frame.replace(b" verify ", b" injected; ")
        result = run([executable, *arguments], input=frame, capture_output=True, check=False, timeout=30, env=env)
        output.write(result.stdout)
        return result.returncode, result.stderr

    monkeypatch.setattr(_ssh.shutil, "which", lambda *_args, **_kwargs: "fake-ssh.exe")
    monkeypatch.setattr(_ssh, "check_config", lambda *_args, **_kwargs: None)
    monkeypatch.setattr(_ssh, "receive_bytes", ssh)
    script = 'param($Identity, $Intent, [string[]]$Tool, $Ref)\nWrite-Output "$Identity $Intent $($Tool -join ",") $Ref"\n'
    full = _ssh.send_bootstrap("build-box", "windows", script, IDENTITY, "verify", ["copilot", "codex", "claude"], "main")
    assert full.code == 0
    assert full.out.strip() == f"{IDENTITY} verify claude,codex,copilot main".encode()
    for _ in range(2):
        cut = _ssh.send_bootstrap("build-box", "windows", script, IDENTITY, "verify", ["codex"], "release")
        assert cut.code != 0
        assert cut.out == b""
    bootstrap = PLUGIN_ROOT / "bootstrap/install.ps1"
    inspect_login = "[Console]::WriteLine($HOME); . $env:LEGION_TEST_BOOTSTRAP -NoRun; [Console]::WriteLine((Test-InstallAdministrator))"
    login = run([executable, "-NoProfile", "-NonInteractive", "-Command", inspect_login], capture_output=True, check=True, timeout=30, env={**env, "LEGION_TEST_BOOTSTRAP": str(bootstrap)})
    known_home, administrator = os.fsdecode(login.stdout).splitlines()
    assert Path(known_home) == home
    assert administrator in ("True", "False")
    identity = home / ".legion/run/remote/identity"
    identity.parent.mkdir(parents=True)
    identity.write_bytes(f"{OTHER}\n".encode("ascii"))
    before = list(home.rglob("*"))
    identity_mtime = identity.stat().st_mtime_ns
    package = bootstrap.read_text(encoding="utf-8")
    refused = _ssh.send_bootstrap("build-box", "windows", package, IDENTITY, "verify", ["codex"], "release")
    assert refused.code != 0
    expected = b"legion-step admin refused" if administrator == "True" else b"legion-step identity refused"
    assert refused.out.strip() == expected
    assert list(home.rglob("*")) == before
    assert identity.stat().st_mtime_ns == identity_mtime
    assert identity.read_bytes() == f"{OTHER}\n".encode("ascii")
    assert all(command == commands[0] for command in commands)


def record(home: Path, *, account_ids: list[str] | None = None, identity: str = IDENTITY, alias: str = "build-box") -> None:
    settings = {
        "schemaVersion": 1,
        "agents": [{"id": name, "tool": "claude", "worker": ssh_selector(alias)} for name in account_ids or []],
        "channels": [],
        "workers": [{"id": alias, "identity": identity, "os": "linux"}],
    }
    save_settings(home, PersonalisationSettings.model_validate(settings))


def test_remote_remove_requires_the_alias_as_configured_in_ssh(home: Path) -> None:
    record(home)
    before = _home.settings_path(home).read_bytes()
    result = CliRunner().invoke(main, ["--home", str(home), "remote", "remove", "ssh:build-box"])
    assert result.exit_code == 1
    assert _home.settings_path(home).read_bytes() == before


def test_remove_and_existing_identity_refusal_explain_how_to_free_login(home: Path, transport: Transport) -> None:
    record(home)
    removed = _setup.remove(home, "build-box")
    advice = FREE_LOGIN
    assert removed == [f"removed: worker build-box (nothing was changed on the worker). {advice}"]
    transport.reply(hello=hello(IDENTITY))
    result = deploy(home, "--yes")
    assert result.exit_code == 1
    assert result.stderr.strip().endswith(advice)


def test_unnamed_add_offers_the_interrupted_workers_account(home: Path, transport: Transport, monkeypatch: pytest.MonkeyPatch) -> None:
    only_on_path(monkeypatch, home / "bin")
    record(home, account_ids=["in-use"])
    transport.reply(hello=hello(IDENTITY), accounts=Reply(0, b'{"accounts":["in-use","interrupted"]}', None), account=account("ok"))
    argv = ["--home", str(home), "account", "add", "claude", "--remote", "build-box"]
    runner = CliRunner()
    preview = runner.invoke(main, argv, input="n\n")
    assert preview.exit_code == 0, preview.output
    assert "Add Claude Code account interrupted on SSH worker build-box" in preview.stdout
    assert "The account interrupted on build-box is ready. Register the account on this machine." in preview.stdout
    assert [agent.id for agent in stored(home).agents] == ["in-use"]
    transport.reply(account_add=Reply(0, b"skip: account interrupted (already done)", None))
    result = runner.invoke(main, applied(preview))
    assert result.exit_code == 0, result.output
    assert [agent.id for agent in stored(home).agents] == ["in-use", "interrupted"]


@pytest.mark.parametrize("occupied", [account("ok", "codex"), account("absent", "codex"), CLAUDE_MISSING])
def test_add_previews_first_enrollment_and_skips_remote_id_collision(home: Path, transport: Transport, monkeypatch: pytest.MonkeyPatch, occupied: Reply) -> None:
    only_on_path(monkeypatch, home / "bin")
    transport.reply(hello=hello(None))
    transport.replies["account"] = [occupied, account("absent", None)]
    result = CliRunner().invoke(main, ["--home", str(home), "account", "add", "codex", "--remote", "build-box"])
    assert result.exit_code == 0, result.output
    assert "Add Codex account codex2 on SSH worker build-box (linux)." in result.output
    assert "Legion identity" in result.output
    assert "Apply? [y/N]" in result.output
    assert not (home / ".legion").exists()
    assert transport.verbs() == ["hello", "account", "account"]


@pytest.mark.parametrize(
    ("failure", "message"),
    [
        pytest.param(Reply(255, b"", "ssh failed"), "SSH failed while checking the worker account.", id="transport"),
        pytest.param(Reply(2, b"worker identity does not match", None), "now reaches a different machine or login", id="identity"),
    ],
)
def test_add_stops_automatic_naming_when_the_candidate_check_fails(home: Path, transport: Transport, failure: Reply, message: str) -> None:
    record(home)
    transport.reply(hello=hello(IDENTITY))
    transport.replies["account"] = [failure, account("absent", None)]

    result = CliRunner().invoke(main, ["--home", str(home), "account", "add", "codex", "--remote", "build-box"])

    assert result.exit_code == 1
    assert message in result.output
    assert transport.verbs() == ["hello", "account"]


@pytest.mark.parametrize(
    ("posix", "windows", "system", "git"),
    [
        (b"legion-os Linux\ngit version 2.43.0\n", b"", "linux", "2.43.0"),
        (b"legion-os Darwin\n", b"", "macos", None),
        (b"", b"legion-os Windows\r\nlegion-launcher absent\r\n", "windows", None),
        (b"git version 2.52.0.windows.1\n", b"legion-os Windows\r\nlegion-launcher present\r\n", "windows", "2.52.0.windows.1"),
        (b"legion-os MINGW64_NT-10.0-26100\n", b"", None, None),
        (b"legion-os FreeBSD\n", b"", None, None),
    ],
)
def test_probe_uses_full_lines_and_fixed_commands(monkeypatch: pytest.MonkeyPatch, posix: bytes, windows: bytes, system: str | None, git: str | None) -> None:
    calls: list[list[str]] = []

    def run(command: list[str], **_kwargs: object) -> subprocess.CompletedProcess[bytes]:
        words = command[command.index("--") + 2 :]
        if "-G" in command:
            return subprocess.CompletedProcess(command, 0, b"", b"")
        calls.append(words)
        return subprocess.CompletedProcess(command, 127 if len(calls) == 1 else 0, posix if len(calls) == 1 else windows, b"")

    monkeypatch.setattr(_ssh.shutil, "which", lambda *_args, **_kwargs: "fake-ssh")
    monkeypatch.setattr(_ssh.subprocess, "run", run)
    if system is None:
        with pytest.raises(WorkerError, match="this one answered as neither"):
            _ssh.probe("build-box")
    else:
        probe = _ssh.probe("build-box")
        assert probe.system == system
        assert probe.git_version == git
    assert calls[0] == [r"""printf 'legion-os %s\n' "$(uname -s)"; git --version"""]
    assert len(calls) == (2 if system in (None, "windows") else 1)


def test_deploy_prepares_a_fresh_windows_login_without_localized_diagnostics(home: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    identity: str | None = None
    probes: list[bytes] = []

    def run(command: list[str], **_kwargs: object) -> subprocess.CompletedProcess[bytes]:
        words = command[command.index("--") + 2 :]
        if "-G" in command:
            return subprocess.CompletedProcess(command, 0, b"", b"")
        if words == ["cmd.exe", "/c", "ver"]:
            return subprocess.CompletedProcess(command, 0, b"Microsoft Windows [Versione 10.0.22631]\r\n", b"")
        if words[0] == "powershell.exe":
            assert words[:4] == ["powershell.exe", "-NoProfile", "-NonInteractive", "-EncodedCommand"]
            assert r"Test-Path -LiteralPath '.local\bin\legion.exe'" in base64.b64decode(words[4]).decode("utf-16-le")
            status = b"absent" if identity is None else b"present"
            probes.append(status)
            return subprocess.CompletedProcess(command, 0, b"legion-os Windows\r\nlegion-launcher " + status + b"\r\n", b"")
        if words == [r".local\bin\legion.exe", "_remote", "hello", _setup.PROTOCOL]:
            assert identity is not None, "the missing launcher must not be called"
            return subprocess.CompletedProcess(command, 0, hello(identity, os="windows").out, b"")
        if words[:3] == [r".local\bin\legion.exe", "_remote", "accounts"]:
            return subprocess.CompletedProcess(command, 0, b'{"accounts": []}', b"")
        return subprocess.CompletedProcess(command, 1, b"", b"")

    def send(command: list[str], _environment: dict[str, str], output: IO[bytes], *, stdin: bytes, **_kwargs: object) -> tuple[int, bytes]:
        nonlocal identity
        assert command[command.index("--") + 2] == "powershell.exe"
        new_identity, intent, tools, ref = stdin.splitlines()[0].decode().split()
        assert (intent, tools, ref) == ("enroll", "-", "release")
        identity = new_identity
        output.write(b"legion-step guard ready\nlegion-deploy done\n")
        return 0, b""

    monkeypatch.setattr(_ssh.shutil, "which", lambda *_args, **_kwargs: "fake-ssh")
    monkeypatch.setattr(_ssh.subprocess, "run", run)
    monkeypatch.setattr(_ssh, "receive_bytes", send)
    result = deploy(home, "--yes")
    assert result.exit_code == 0, result.output
    assert "enrolled: worker build-box" in result.stdout
    assert [(entry.identity, entry.os) for entry in stored(home).workers or []] == [(identity, "windows")]
    preview = deploy(home)
    assert preview.exit_code == 0, preview.output
    assert "Verify and refresh Legion" in preview.stdout
    assert probes == [b"absent", b"absent", b"present"]


def test_probe_stops_on_ssh_failure_even_with_a_marker(monkeypatch: pytest.MonkeyPatch) -> None:
    calls: list[list[str]] = []

    def run(command: list[str], **_kwargs: object) -> subprocess.CompletedProcess[bytes]:
        if "-G" in command:
            return subprocess.CompletedProcess(command, 0, b"", b"")
        calls.append(command)
        return subprocess.CompletedProcess(command, 255, b"legion-os Linux\n", b"Host key verification failed.")

    monkeypatch.setattr(_ssh.shutil, "which", lambda *_args, **_kwargs: "fake-ssh")
    monkeypatch.setattr(_ssh.subprocess, "run", run)
    with pytest.raises(WorkerError, match="host key is not trusted"):
        _ssh.probe("build-box")
    assert len(calls) == 1


@pytest.mark.parametrize("windows", [False, True], ids=["posix", "windows"])
def test_probe_refuses_startup_text_even_with_valid_markers(monkeypatch: pytest.MonkeyPatch, windows: bool) -> None:
    def run(command: list[str], **_kwargs: object) -> subprocess.CompletedProcess[bytes]:
        if "-G" in command:
            return subprocess.CompletedProcess(command, 0, b"", b"")
        if windows and "powershell.exe" not in command:
            return subprocess.CompletedProcess(command, 1, b"", b"")
        markers = "legion-os Windows\nlegion-launcher absent\n" if windows else "legion-os Linux\ngit version 2.43.0\n"
        return subprocess.CompletedProcess(command, 0, f"{MARKER}\n{markers}".encode(), b"")

    monkeypatch.setattr(_ssh.shutil, "which", lambda *_args, **_kwargs: "fake-ssh")
    monkeypatch.setattr(_ssh.subprocess, "run", run)
    with pytest.raises(WorkerError) as failure:
        _ssh.probe("build-box")
    assert str(failure.value) == (
        "worker build-box: this login prints text on every SSH connection, which breaks file transfer; silence its shell startup files for non-interactive sessions, then run this again."
    )


def test_setup_refuses_a_worker_that_is_now_another_machine(home: Path, transport: Transport) -> None:
    record(home)
    transport.reply(hello=hello(OTHER))
    with pytest.raises(WorkerError) as refusal:
        _deploy.inspect(home, _settings_io.load_or_empty(home), "build-box", [])
    assert str(refusal.value) == "worker build-box now reaches a different machine or login; settle its runs, then legion remote remove build-box and add it again."
    transport.reply(hello=hello(None))
    with pytest.raises(WorkerError, match="different machine or login"):
        _deploy.inspect(home, _settings_io.load_or_empty(home), "build-box", [])
    assert transport.verbs() == ["hello", "hello"]


@pytest.mark.parametrize("protocol", [None, True, 5.0, "5"])
@pytest.mark.parametrize("recorded", [False, True])
def test_setup_refuses_bad_hello_protocol(home: Path, transport: Transport, protocol: object, recorded: bool) -> None:
    if recorded:
        record(home)
    transport.reply(hello=hello(IDENTITY, protocol=protocol))
    line = "does not understand"
    with pytest.raises(WorkerError, match=re.escape(line)):
        _deploy.inspect(home, _settings_io.load_or_empty(home), "build-box", [])
    assert transport.verbs() == ["hello"]


@pytest.mark.parametrize(
    ("failure", "line"),
    [
        ("host key not trusted", "worker build-box: the host key is not trusted; check it yourself with ssh build-box, then run this again."),
        ("cannot connect", "worker build-box: cannot connect over ssh; check Host build-box in your SSH config and that ssh build-box connects without a prompt."),
    ],
)
def test_setup_names_each_transport_failure_without_raw_text(home: Path, transport: Transport, failure: Failure, line: str) -> None:
    transport.reply(hello=Reply(255, MARKER.encode(), failure))
    with pytest.raises(WorkerError) as refusal:
        _deploy.inspect(home, _settings_io.load_or_empty(home), "build-box", [])
    assert str(refusal.value) == line


@pytest.mark.parametrize(
    ("text", "line"),
    [
        (ADMIN, _setup.ADMIN.format(w="build-box")),
        ("this worker operating system is not supported", "worker build-box: Legion workers on this operating system are not supported yet."),
        (f"unrecognised {MARKER}", "worker build-box: the worker refused the request."),
    ],
)
def test_setup_shows_only_the_workers_known_refusals(home: Path, transport: Transport, text: str, line: str) -> None:
    transport.reply(hello=Reply(2, text.encode(), None))
    with pytest.raises(WorkerError) as refusal:
        _deploy.inspect(home, _settings_io.load_or_empty(home), "build-box", [])
    assert str(refusal.value) == line


def test_setup_refuses_a_system_outside_windows_linux_and_macos(home: Path, transport: Transport) -> None:
    transport.reply(hello=hello(None, os="freebsd"))
    with pytest.raises(WorkerError, match="different machine or login"):
        _deploy.inspect(home, _settings_io.load_or_empty(home), "build-box", [])


def test_setup_refuses_an_answer_it_cannot_read(home: Path, transport: Transport) -> None:
    transport.reply(hello=Reply(0, b"[1, 2]", None))
    with pytest.raises(WorkerError, match="does not understand"):
        _deploy.inspect(home, _settings_io.load_or_empty(home), "build-box", [])
    transport.reply(hello=Reply(0, b"plain words", None))
    with pytest.raises(WorkerError, match="does not understand"):
        _deploy.inspect(home, _settings_io.load_or_empty(home), "build-box", [])


def test_remove_changes_the_record_only_and_repeats_as_a_skip(home: Path, transport: Transport) -> None:
    assert _setup.remove(home, "build-box") == ["skip: worker build-box (already done)"]
    record(home)
    assert _setup.remove(home, "build-box")[0].startswith("removed: worker build-box (nothing was changed on the worker).")
    assert stored(home).workers is None
    assert _setup.remove(home, "build-box") == ["skip: worker build-box (already done)"]
    assert transport.calls == []


def test_remove_is_refused_while_accounts_are_placed_there(home: Path) -> None:
    record(home, account_ids=["claude-remote", "claude-other"])
    with pytest.raises(WorkerError) as refusal:
        _setup.remove(home, "build-box")
    assert str(refusal.value) == "worker build-box still has accounts: claude-remote, claude-other; remove them first."
    assert [entry.id for entry in stored(home).workers or []] == ["build-box"]


def ssh_add(home: Path, name: str = "claude-remote", *flags: str, tool: str = "claude", worker: str = "build-box") -> Result:
    return CliRunner().invoke(main, ["--home", str(home), "account", "add", tool, name, "--remote", worker, *flags])


def test_stale_add_approval_leaves_a_changed_account_unapplied(home: Path, transport: Transport) -> None:
    record(home)
    transport.reply(hello=hello(IDENTITY), account=account("absent", None))
    command = applied(ssh_add(home))
    before = _home.settings_path(home).read_bytes()
    transport.reply(account=account("ok"))

    result = CliRunner().invoke(main, command)

    assert result.exit_code == 1
    assert "The add plan changed." in result.stderr
    assert "The account claude-remote on build-box is ready. Register the account on this machine." in result.stdout
    assert "account-add" not in transport.verbs()
    assert _home.settings_path(home).read_bytes() == before


@pytest.mark.parametrize("yes", [False, True], ids=["interactive", "yes"])
def test_stale_add_approval_skips_an_already_current_account(home: Path, transport: Transport, yes: bool) -> None:
    record(home)
    transport.reply(hello=hello(IDENTITY), account=account("absent", None))
    command = applied(ssh_add(home))
    record(home, account_ids=["claude-remote"])
    transport.reply(account=account("ok"))
    before = _home.settings_path(home).read_bytes()

    result = CliRunner().invoke(main, command if yes else command[:-1])

    assert result.exit_code == 0, result.output
    assert result.stdout.splitlines()[-1] == "skip: account claude-remote (already done)"
    assert "Apply?" not in result.stdout
    assert not result.stderr
    assert "account-add" not in transport.verbs()
    assert _home.settings_path(home).read_bytes() == before


@pytest.mark.parametrize("ready", [True, False], ids=["ready", "incomplete"])
def test_add_remote_plans_adopts_and_repeats(home: Path, transport: Transport, ready: bool) -> None:
    record(home)
    state = account("ok" if ready else "absent")
    transport.reply(hello=hello(IDENTITY), account=state, account_add=Reply(0, b"skip: account claude-remote (already done)", None))
    preview = ssh_add(home)
    assert preview.exit_code == 0, preview.output
    if ready:
        assert "The account claude-remote on build-box is ready. Register the account on this machine." in preview.stdout
    else:
        assert "Finish the Claude Code account claude-remote on build-box" in preview.stdout
    assert "install uv" not in preview.stdout
    assert "Nothing changed." in preview.output
    assert stored(home).agents == []

    transport.replies["account"] = [state, state, state, account("ok")]
    result = ssh_add(home, "claude-remote", "--yes")
    assert result.exit_code == 0, result.output
    assert result.output.splitlines()[-1].endswith("account signin claude-remote")
    [agent] = stored(home).agents
    assert agent.id == "claude-remote"
    assert agent.worker == "build-box"
    assert agent.config_dir is None
    repeated = ssh_add(home, "claude-remote", "--yes")
    assert "skip: account claude-remote (already done)" in repeated.output
    assert transport.verbs().count("account-add") == 1


def test_automatic_add_retries_the_chosen_id_after_host_save_fails(home: Path, transport: Transport, monkeypatch: pytest.MonkeyPatch) -> None:
    only_on_path(monkeypatch, home / "bin")
    record(home)
    transport.reply(hello=hello(IDENTITY), account_add=Reply(0, b"added", None))
    transport.replies["account"] = [account("absent", None)] * 3 + [account("ok")]
    args = ["--home", str(home), "account", "add", "claude", "--remote", "build-box"]
    runner = CliRunner()

    def fail(_home: Path, _settings: PersonalisationSettings) -> None:
        raise _settings_io.SettingsError("fixture write failure")

    with monkeypatch.context() as failure:
        failure.setattr(_settings_io, "save_locked", fail)
        result = runner.invoke(main, [*args, "--yes"])
    assert result.exit_code == 1
    assert result.stderr.splitlines()[-1].endswith("account add claude claude1 --remote build-box")
    assert stored(home).agents == []

    command = shlex.split(result.stderr.splitlines()[-1].removeprefix("Retry: legion "))
    transport.reply(account_add=Reply(0, b"skip: account claude1 (already done)", None))
    retried = runner.invoke(main, [*command, "--yes"])
    assert retried.exit_code == 0, retried.output
    assert [agent.id for agent in stored(home).agents] == ["claude1"]


def test_account_provisioning_waits_for_a_slow_first_plugin_install(home: Path, transport: Transport, monkeypatch: pytest.MonkeyPatch) -> None:
    only_on_path(monkeypatch, home / "bin")
    record(home)
    transport.reply(hello=hello(IDENTITY))
    transport.replies["account"] = [account("absent", None)] * 3 + [account("ok")]
    waits: dict[str, float] = {}

    def run(command: list[str], **kwargs: object) -> subprocess.CompletedProcess[bytes]:
        timeout = kwargs["timeout"]
        assert isinstance(timeout, float | int)
        if "_remote" in command:
            verb = command[command.index("_remote") + 1]
            waits[verb] = timeout
            if verb == "account-add" and timeout <= _setup.STEP_SECONDS:
                # The worker answers after the short read deadline but inside the provisioning one.
                raise subprocess.TimeoutExpired(command, timeout)
        return transport.process(command, **kwargs)

    transport.reply(account_add=Reply(0, b"added", None))
    monkeypatch.setattr(subprocess, "run", run)
    result = CliRunner().invoke(main, ["--home", str(home), "account", "add", "claude", "claude1", "--remote", "build-box", "--yes"])
    assert result.exit_code == 0, result.output
    assert waits["account-add"] == _setup.PROVISION_SECONDS
    assert waits["account"] == _setup.STEP_SECONDS
    assert [agent.id for agent in stored(home).agents] == ["claude1"]


def test_interrupted_account_provisioning_names_the_id_and_the_repeat_finishes_it(home: Path, transport: Transport, monkeypatch: pytest.MonkeyPatch) -> None:
    only_on_path(monkeypatch, home / "bin")
    record(home)
    transport.reply(hello=hello(IDENTITY), account_add=Reply(255, b"", "ssh timeout"))
    transport.replies["account"] = [account("absent", None)] * 3 + [account("absent")]
    args = ["--home", str(home), "account", "add", "claude", "--remote", "build-box", "--yes"]
    runner = CliRunner()
    result = runner.invoke(main, args)
    assert result.exit_code == 1
    assert "The worker may still be finishing account claude1; run the same command again with account claude1." in " ".join(result.stderr.split())
    assert result.stderr.splitlines()[-1].endswith("account add claude claude1 --remote build-box")
    assert stored(home).agents == []

    command = shlex.split(result.stderr.splitlines()[-1].removeprefix("Retry: legion "))
    transport.reply(account_add=Reply(0, b"added", None))
    transport.replies["account"] = [account("absent")] * 3 + [account("ok")]
    retried = runner.invoke(main, [*command, "--yes"])
    assert retried.exit_code == 0, retried.output
    assert [agent.id for agent in stored(home).agents] == ["claude1"]


def test_add_remote_requires_the_named_accounts_stock_program(home: Path, transport: Transport) -> None:
    record(home)
    transport.reply(hello=hello(IDENTITY), account=CLAUDE_MISSING)

    result = ssh_add(home, "claude-remote", "--yes")

    assert result.exit_code == 1
    assert "the claude program is not installed there; install it for this login first." in result.output
    assert stored(home).agents == []


@pytest.mark.parametrize("recorded", [False, True])
def test_add_remote_adds_on_the_worker_only_with_yes(home: Path, transport: Transport, recorded: bool) -> None:
    record(home, account_ids=["claude-remote"] if recorded else None)
    transport.reply(hello=hello(IDENTITY), account=account("absent", None), account_add=Reply(0, b"added", None))
    preview = ssh_add(home)
    assert preview.exit_code == 0, preview.output
    assert "Create the Claude Code account claude-remote on build-box" in preview.stdout
    assert transport.verbs() == ["hello", "account"]

    transport.replies["account"] = [account("absent", None), account("absent", None), account("absent", None), account("ok")]
    result = ssh_add(home, "claude-remote", "--yes")
    assert result.exit_code == 0, result.output
    assert result.stdout.count("New dispatches on this machine pause during worker preparation.") == 1
    assert ("account-add", "5", IDENTITY, "claude-remote", "claude") in transport.calls
    assert [agent.id for agent in stored(home).agents] == ["claude-remote"]
    assert [worker.os for worker in stored(home).workers or []] == ["linux"]


@pytest.mark.parametrize(
    "reply",
    [
        Reply(2, b"worker identity does not match", None),
        Reply(127, b"", "legion not found"),
    ],
)
def test_forget_drops_the_local_record_when_the_worker_refuses(home: Path, transport: Transport, reply: Reply) -> None:
    record(home, account_ids=["claude-remote"])
    transport.reply(account_remove=reply)
    assert _remove.remove(home, "claude-remote", forget=True) == ["account claude-remote is still set up on build-box; remove it there yourself if you no longer need it."]
    assert stored(home).agents == []


@pytest.mark.parametrize("recorded", [False, True])
@pytest.mark.parametrize("answer", [account("ok", "codex"), account("absent", "codex"), account("mismatch", "claude"), account("mismatch", None)])
def test_add_remote_refuses_an_account_that_is_not_a_stock_account_of_the_tool(home: Path, transport: Transport, answer: Reply, recorded: bool) -> None:
    record(home, account_ids=["claude-remote"] if recorded else None)
    transport.reply(hello=hello(IDENTITY), account=answer)
    refusal = ssh_add(home, "claude-remote", "--yes")
    assert refusal.exit_code == 1
    assert "account claude-remote on build-box is not a stock claude account in its own folder; choose another id." in refusal.output
    assert [agent.id for agent in stored(home).agents] == (["claude-remote"] if recorded else [])
    assert "account-add" not in transport.verbs()


def test_add_remote_refuses_a_worker_replaced_during_verification(home: Path, transport: Transport, monkeypatch: pytest.MonkeyPatch) -> None:
    record(home)
    transport.reply(hello=hello(IDENTITY), account=account("ok"))

    def run(command: list[str], **kwargs: object) -> subprocess.CompletedProcess[bytes]:
        if command[-4:] == ["account", _setup.PROTOCOL, IDENTITY, "claude-remote"]:
            assert kwargs["input"] == b""
            assert kwargs["timeout"] == _setup.STEP_SECONDS
            record(home, identity=OTHER)
        return transport.process(command, **kwargs)

    monkeypatch.setattr(subprocess, "run", run)
    result = ssh_add(home, "claude-remote", "--yes")
    assert result.exit_code == 1
    assert "different machine or login" in result.output
    assert stored(home).agents == []


def test_add_remote_refusals_call_nothing(home: Path, transport: Transport) -> None:
    record(home)
    save_settings(home, stored(home).model_copy(update={"agents": [Agent.model_validate({"id": "claude-a", "tool": "claude", "configDir": str(home / "a")})]}))
    unsupported = ssh_add(home, "copilot-remote", "--yes", tool="copilot")
    assert unsupported.exit_code == 1
    assert "Copilot CLI does not support SSH workers running linux; its skill lists: none." in unsupported.output
    conflict = ssh_add(home, "claude-a", "--yes")
    assert conflict.exit_code == 1
    assert "account 'claude-a' already exists" in conflict.output
    assert transport.calls == []


@pytest.mark.parametrize(
    ("case", "message"),
    [
        ("public-key", "cannot connect over ssh; check Host build-box in your SSH config and that ssh build-box connects without a prompt."),
        ("alias", "cannot connect over ssh; check Host build-box in your SSH config and that ssh build-box connects without a prompt."),
        ("connection-timeout", "SSH connection timed out while checking the worker operating system. Check network reachability, the firewall and the worker's SSH service."),
        ("step-timeout", "The worker did not answer in time while checking Legion on the worker. Run the same command again."),
        ("os-error", "SSH failed while checking Legion on the worker."),
        ("host-key", "the host key is not trusted; check it yourself with ssh build-box, then run this again."),
        ("config", "your SSH config sets SetEnv for this host; check the host and system SSH config and remove the setting."),
        ("malformed", "the worker gave an answer this Legion does not understand."),
    ],
)
def test_remote_add_reports_safe_ssh_diagnostics(home: Path, monkeypatch: pytest.MonkeyPatch, case: str, message: str) -> None:
    calls = []
    private = MARKER.encode()

    def run(command: list[str], *, timeout: float, **_kwargs: object) -> subprocess.CompletedProcess[bytes]:
        if "-G" in command:
            config = f"setenv TOKEN={MARKER}".encode() if case == "config" else b""
            return subprocess.CompletedProcess(command, 0, config, b"")
        calls.append(command)
        if len(calls) == 1:
            if case == "connection-timeout":
                diagnostic = b"ssh: connect to host build-box port 22: Connection timed out"
                if timeout <= _ssh.CONNECT_SECONDS:
                    raise subprocess.TimeoutExpired(command, timeout)
                return subprocess.CompletedProcess(command, 255, private, diagnostic + b"\n" + private)
            return subprocess.CompletedProcess(command, 0, b"legion-os Linux\ngit version 2.43.0\n", b"")
        if case == "os-error":
            raise OSError(MARKER)
        if case == "step-timeout":
            assert timeout == _setup.STEP_SECONDS
            raise subprocess.TimeoutExpired(command, timeout, stderr=private)
        if case == "malformed":
            return subprocess.CompletedProcess(command, 0, private, private)
        diagnostic = {
            "public-key": b"Permission denied (publickey).",
            "alias": b"ssh: Could not resolve hostname build-box: Name or service not known",
            "host-key": b"Host key verification failed.",
        }[case]
        return subprocess.CompletedProcess(command, 255, private, diagnostic + b"\n" + private)

    monkeypatch.setattr(_ssh.shutil, "which", lambda command, **_kwargs: "fake-ssh" if command in ("ssh", "ssh.exe") else None)
    monkeypatch.setattr(_ssh.subprocess, "run", run)
    result = ssh_add(home, "claude-remote", "--yes")
    assert result.exit_code == 1
    assert result.stderr.strip() == f"worker build-box: {message}"
    assert MARKER not in result.output
    assert len(calls) == {"config": 0, "connection-timeout": 1}.get(case, 2)
    assert not _home.settings_path(home).exists()


@pytest.mark.parametrize(
    ("case", "message"),
    [
        ("timeout", "Worker preparation timed out. The worker may still be finishing. Wait a few minutes, then run the same command again."),
        (
            "drop",
            (
                "cannot connect over ssh; check Host build-box in your SSH config and that ssh build-box connects without a prompt. "
                "The worker may still be finishing. Wait a few minutes, then run the same command again."
            ),
        ),
        ("host-key", "the host key is not trusted; check it yourself with ssh build-box, then run this again."),
        ("verification-host-key", "the host key is not trusted; check it yourself with ssh build-box, then run this again."),
        ("os-error", "SSH failed while preparing the worker. The worker may still be finishing. Wait a few minutes, then run the same command again."),
        ("config-refusal", "your SSH config sets SetEnv for this host; check the host and system SSH config and remove the setting."),
        ("config-error", "ssh failed to read your SSH config."),
    ],
)
def test_deploy_reports_bootstrap_transport_failures_and_keeps_pending_enrollment(home: Path, monkeypatch: pytest.MonkeyPatch, case: str, message: str) -> None:
    remote_calls = []
    private = MARKER.encode()
    bootstrap_started = False

    def run(command: list[str], **_kwargs: object) -> subprocess.CompletedProcess[bytes]:
        if "-G" in command:
            if len(remote_calls) == 4:
                if case == "config-refusal":
                    return subprocess.CompletedProcess(command, 0, b"setenv TOKEN=" + private, b"")
                if case == "config-error":
                    raise OSError(MARKER)
            return subprocess.CompletedProcess(command, 0, b"", b"")
        remote_calls.append(command)
        if len(remote_calls) in (1, 3):
            return subprocess.CompletedProcess(command, 0, b"legion-os Linux\ngit version 2.43.0\n", b"")
        if len(remote_calls) == 5 and case == "verification-host-key":
            return subprocess.CompletedProcess(command, 255, b"", b"Host key verification failed.\n" + private)
        return subprocess.CompletedProcess(command, 127, b"", b"")

    def receive(command: list[str], _environment: dict[str, str], output: IO[bytes], *, timeout: float, progress: Callable[[bytes], None], **_kwargs: object) -> tuple[int, bytes]:
        nonlocal bootstrap_started
        bootstrap_started = True
        assert timeout == 1800
        if case == "os-error":
            raise OSError(MARKER)
        if case == "timeout":
            progress(b"legion-step uv installed\n")
            progress(private + b"\n")
            output.write(b"legion-step python ready\n" + private)
            raise subprocess.TimeoutExpired(command, timeout, stderr=private)
        if case == "verification-host-key":
            output.write(b"legion-deploy done\n")
            return 0, b""
        diagnostic = b"Host key verification failed." if case == "host-key" else b"Connection reset by peer"
        return 255, diagnostic + b"\n" + private

    monkeypatch.setattr(_ssh.shutil, "which", lambda command, **_kwargs: "fake-ssh" if command in ("ssh", "ssh.exe") else None)
    monkeypatch.setattr(_ssh.subprocess, "run", run)
    monkeypatch.setattr(_ssh, "receive_bytes", receive)
    result = deploy(home, "--yes")
    assert result.exit_code == 1, result.output
    assert result.stderr.strip() == f"worker build-box: {message}"
    assert MARKER not in result.output
    assert ("build-box: uv installed" in result.stdout) == (case == "timeout")
    assert "Python ready" not in result.stdout
    assert bootstrap_started == (not case.startswith("config-"))
    assert len(remote_calls) == (5 if case == "verification-host-key" else 4)
    [pending] = stored(home).workers or []
    assert pending.id == "build-box"
    assert pending.os is None


@pytest.mark.parametrize("verification", [account("mismatch"), Reply(2, b"worker identity does not match", None)])
def test_add_remote_does_not_save_an_unverified_account(home: Path, transport: Transport, verification: Reply) -> None:
    record(home)
    transport.reply(hello=hello(IDENTITY), account_add=Reply(0, b"added", None))
    transport.replies["account"] = [account("absent", None), account("absent", None), account("absent", None), verification]
    result = ssh_add(home, "claude-remote", "--yes")
    assert result.exit_code == 1
    assert "Retry:" in result.output
    assert stored(home).agents == []


@pytest.mark.parametrize(("alias", "selector"), [("build-box", "build-box"), ("local", "ssh:local"), ("container", "ssh:container")])
def test_add_explicit_remote_alias_uses_the_alias_for_transport(home: Path, transport: Transport, alias: str, selector: str) -> None:
    transport.alias = alias
    record(home, alias=alias)
    transport.reply(hello=hello(IDENTITY), account=account("ok"), account_add=Reply(0, b"skip: account claude-remote (already done)", None))
    result = ssh_add(home, "claude-remote", "--yes", worker=alias)
    assert result.exit_code == 0, result.output
    assert result.output.splitlines()[-1].endswith("account signin claude-remote")
    assert stored(home).agents[0].worker == selector
    before = _home.settings_path(home).read_bytes()
    repeat = ssh_add(home, "claude-remote", "--yes", worker=alias)
    assert repeat.exit_code == 0, repeat.output
    assert "skip: account claude-remote (already done)" in repeat.output
    assert _home.settings_path(home).read_bytes() == before


def test_signin_refuses_a_changed_identity_before_the_program_opens(home: Path, transport: Transport) -> None:
    record(home, account_ids=["claude-remote"])
    transport.reply(account=Reply(2, b"worker identity does not match", None))
    with pytest.raises(WorkerError, match="now reaches a different machine or login"):
        _setup.signin(home, "claude-remote")
    assert transport.verbs() == ["account"]


@pytest.mark.parametrize("code", [0, 7])
def test_remote_signin_reports_the_ssh_exit(home: Path, transport: Transport, code: int) -> None:
    selected_home = home / "another home"
    record(selected_home, account_ids=["claude-remote"])
    transport.reply(account=account("ok"))
    transport.signin_code = code

    result = CliRunner().invoke(main, ["--home", str(selected_home), "account", "signin", "claude-remote"])
    assert result.exit_code == code
    assert transport.calls == [(verb, _setup.PROTOCOL, IDENTITY, "claude-remote") for verb in ("account", "signin")]
    if code:
        assert result.stdout.strip() == f"Retry: legion --home '{selected_home}' account signin claude-remote"
    else:
        assert "Sign-in complete for account claude-remote on build-box." in result.stdout
        assert "From a Legion session, dispatch and collect a small task" in result.stdout
        assert "Retry:" not in result.stdout


@pytest.mark.parametrize("answer", [account("absent", None), account("ok", "codex"), account("mismatch", "claude")])
def test_signin_refuses_accounts_that_are_not_remote_or_not_ready(home: Path, transport: Transport, answer: Reply) -> None:
    record(home, account_ids=["claude-remote"])
    save_settings(home, stored(home).model_copy(update={"agents": [*stored(home).agents, Agent.model_validate({"id": "claude-a", "tool": "claude", "configDir": str(home / "a")})]}))
    with pytest.raises(WorkerError, match=re.escape("account claude-a runs on this machine; sign in with the tool's own login.")):
        _setup.signin(home, "claude-a")
    with pytest.raises(WorkerError, match="unknown account 'nobody'"):
        _setup.signin(home, "nobody")
    transport.reply(account=answer)
    with pytest.raises(WorkerError, match=re.escape("account claude-remote on build-box is not ready; run legion account add claude claude-remote --remote build-box.")):
        _setup.signin(home, "claude-remote")
    assert transport.verbs() == ["account"]


def test_removing_a_container_account_keeps_its_folder_without_ssh(home: Path, transport: Transport) -> None:
    folder = home / ".legion/agents/claude-box"
    folder.mkdir(parents=True)
    (folder / ".credentials.json").touch()
    box = Agent.model_validate({"id": "claude-box", "tool": "claude", "configDir": str(folder), "worker": "container"})
    save_settings(home, PersonalisationSettings.model_validate({"schemaVersion": 1, "agents": [box.model_dump(by_alias=True, exclude_none=True)], "channels": []}))
    assert _remove.remove(home, box.id) == [f"Config folder kept at {folder}."]
    assert stored(home).agents == []
    assert (folder / ".credentials.json").is_file()
    assert transport.verbs() == []


def test_removing_enrollment_distinguishes_container_from_qualified_ssh_alias(home: Path, transport: Transport) -> None:
    transport.alias = "container"
    record(home, alias="container", account_ids=["claude-remote"])
    box = Agent.model_validate({"id": "claude-box", "tool": "claude", "configDir": str(home / "box"), "worker": "container"})
    settings = stored(home)
    settings.agents.append(box)
    save_settings(home, settings)
    with pytest.raises(WorkerError, match=r"still has accounts: claude-remote;"):
        _setup.remove(home, "container")
    transport.reply(account_remove=Reply(0, b"removed", None))
    assert _remove.remove(home, "claude-remote") == ["Config folder kept on worker container."]
    assert _setup.remove(home, "container")[0].startswith("removed: worker container (nothing was changed on the worker).")
    assert stored(home).agents == [box]
    assert transport.verbs() == ["account-remove"]


def test_removing_a_remote_account_asks_the_worker_then_forgets_it(home: Path, transport: Transport) -> None:
    record(home, account_ids=["claude-remote"])
    transport.reply(account_remove=Reply(0, b"removed", None))
    assert _remove.remove(home, "claude-remote") == ["Config folder kept on worker build-box."]
    assert stored(home).agents == []
    assert transport.verbs() == ["account-remove"]
    assert _remove.remove(home, "claude-remote") == ["skip: account remove claude-remote (already done)"]
    assert transport.verbs() == ["account-remove"]


@pytest.fixture
def remote_copilot_pin(home: Path) -> Path:
    # Exercise removal of a recorded binding while Copilot placement is still gated.
    settings_path = _home.settings_path(home)
    settings_path.parent.mkdir(parents=True)
    settings_path.write_text(
        json.dumps(
            {
                "schemaVersion": 1,
                "agents": [{"id": "copilot-remote", "tool": "copilot", "worker": "build-box"}],
                "workers": [{"id": "build-box", "identity": IDENTITY, "os": "linux"}],
                "channels": [],
            }
        ),
        encoding="utf-8",
    )
    settings = _settings_io.load_unchecked(home)
    [agent] = settings.agents
    assert _pool.enroll_identity(home, agent, resolve_worker(settings, agent.worker), ("github.com", "sample-user"))
    [pin] = (home / ".legion/temp/limits/identity").iterdir()
    return pin


def test_remote_copilot_removal_stops_before_ssh_if_pin_deletion_fails(home: Path, transport: Transport, remote_copilot_pin: Path) -> None:
    transport.reply(account_remove=Reply(0, b"removed", None))
    pin = remote_copilot_pin
    record = pin.read_bytes()
    pin.unlink()
    pin.mkdir()
    args = ["--home", str(home), "account", "remove", "copilot-remote"]

    result = CliRunner().invoke(main, args)

    assert result.exit_code == 1
    assert transport.verbs() == []
    assert "cannot remove the Copilot identity pin for account copilot-remote" in result.output
    assert "run legion account remove copilot-remote again" in result.output
    assert [agent.id for agent in _settings_io.load_unchecked(home).agents] == ["copilot-remote"]

    pin.rmdir()
    pin.write_bytes(record)
    result = CliRunner().invoke(main, args)
    assert result.exit_code == 0, result.output
    assert transport.verbs() == ["account-remove"]
    assert not pin.exists()
    assert stored(home).agents == []


@pytest.mark.parametrize("remove_only_worker_os", [True, False])
def test_forgetting_remote_copilot_removes_only_a_pin_with_a_known_binding(home: Path, transport: Transport, remote_copilot_pin: Path, remove_only_worker_os: bool) -> None:
    path = _home.settings_path(home)
    settings = json.loads(path.read_text(encoding="utf-8"))
    if remove_only_worker_os:
        del settings["workers"][0]["os"]
    else:
        del settings["workers"]
    path.write_text(json.dumps(settings), encoding="utf-8")

    assert _remove.remove(home, "copilot-remote", forget=True) == ["account copilot-remote is still set up on build-box; remove it there yourself if you no longer need it."]
    assert stored(home).agents == []
    assert transport.verbs() == []
    assert remote_copilot_pin.exists() == (not remove_only_worker_os)


@pytest.mark.parametrize(
    ("reply", "message"),
    [
        (Reply(2, b"worker identity does not match", None), "now reaches a different machine or login"),
        (Reply(2, b"account is not a stock worker account in its own folder", None), "the account is not a stock worker account"),
        (Reply(127, b"", "legion not found"), "run legion remote deploy build-box"),
    ],
)
def test_remove_keeps_the_local_record_when_the_worker_refuses(home: Path, transport: Transport, reply: Reply, message: str) -> None:
    record(home, account_ids=["claude-remote"])
    transport.reply(account_remove=reply)
    with pytest.raises(_accounts.AccountError, match=message):
        _remove.remove(home, "claude-remote")
    assert [agent.id for agent in stored(home).agents] == ["claude-remote"]
    assert [worker.os for worker in stored(home).workers or []] == ["linux"]


def test_remove_holds_the_writer_lock_during_the_bounded_call(home: Path, transport: Transport, monkeypatch: pytest.MonkeyPatch) -> None:
    record(home, account_ids=["claude-remote"])
    transport.reply(account_remove=Reply(0, b"removed", None))
    lock = FileLock(str(_home.settings_path(home).resolve()) + ".lock", timeout=0)

    def run(command: list[str], **kwargs: object) -> subprocess.CompletedProcess[bytes]:
        if command[-4:] == ["account-remove", _setup.PROTOCOL, IDENTITY, "claude-remote"]:
            assert kwargs["input"] == b""
            assert kwargs["timeout"] == _setup.STEP_SECONDS
            with pytest.raises(Timeout), lock:
                pytest.fail("the settings writer lock was available during removal")
        return transport.process(command, **kwargs)

    monkeypatch.setattr(subprocess, "run", run)
    assert _remove.remove(home, "claude-remote") == ["Config folder kept on worker build-box."]
    assert transport.calls == [("account-remove", _setup.PROTOCOL, IDENTITY, "claude-remote")]
    assert stored(home).agents == []


@pytest.mark.parametrize("failure", ["cannot connect", "host key not trusted", "ssh failed"])
def test_removing_a_remote_account_on_an_unreachable_worker_keeps_the_host_record(home: Path, transport: Transport, failure: Failure) -> None:
    record(home, account_ids=["claude-remote"])
    transport.reply(account_remove=Reply(255, b"", failure))
    with pytest.raises(_accounts.AccountError, match="Account claude-remote is kept here; run this again when the worker answers, or add --forget"):
        _remove.remove(home, "claude-remote")
    assert [agent.id for agent in stored(home).agents] == ["claude-remote"]
    transport.reply(account_remove=Reply(0, b"removed", None))
    assert _remove.remove(home, "claude-remote") == ["Config folder kept on worker build-box."]
    assert stored(home).agents == []


def test_forgetting_an_account_on_a_lost_worker_drops_only_the_host_record(home: Path, transport: Transport) -> None:
    record(home, account_ids=["claude-remote"])
    transport.reply(account_remove=Reply(255, b"", "cannot connect"))
    line = "account claude-remote is still set up on build-box; remove it there yourself if you no longer need it."
    assert _remove.remove(home, "claude-remote", forget=True) == [line]
    assert stored(home).agents == []


def test_removing_a_remote_account_is_refused_while_runs_are_unsettled(home: Path, transport: Transport) -> None:
    record(home, account_ids=["claude-remote"])
    assert reserve(home, "first", account="claude-remote", launch={"worker": "build-box", "remote": "pending"})
    assert reserve(home, "second", account="claude-remote", launch={"worker": "build-box", "remote": "cleanup"})
    with pytest.raises(_accounts.AccountError) as refusal:
        _remove.remove(home, "claude-remote")
    assert str(refusal.value) == "account claude-remote has runs to settle on build-box: first, second."
    assert [agent.id for agent in stored(home).agents] == ["claude-remote"]
    assert [worker.os for worker in stored(home).workers or []] == ["linux"]
    assert transport.calls == []


def test_a_remote_account_cannot_be_renamed_or_taken_over_by_a_local_add(home: Path) -> None:
    record(home, account_ids=["claude-remote"])
    with pytest.raises(_accounts.AccountError, match=re.escape("remote accounts cannot be renamed yet; remove and add it again.")):
        _accounts.rename(home, "claude-remote", "claude-renamed")
    with pytest.raises(_accounts.AccountError, match="account 'claude-remote' already exists"):
        _accounts.add_subscription(home, "claude-remote", "claude")
    assert [(agent.id, agent.worker) for agent in stored(home).agents] == [("claude-remote", "build-box")]
