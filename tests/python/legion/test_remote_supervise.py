import hashlib
import io
import json
import os
import shlex
import shutil
import subprocess
import sys
import tarfile
from collections.abc import Iterator
from contextlib import suppress
from pathlib import Path

import psutil
import pytest
from detach_job import kill_on_close_job
from ssh_fake import seed_worker_identity, windows_executable
from test_remote_side import (
    ACCOUNT,
    PROTOCOL,
    TOKEN,
    archive,
    remote,
)

from legion.core import _lifetime
from legion.services.installation import _user_path
from waiting import eventually

MEMBER = """
import json, os, shutil, subprocess, sys, time
from pathlib import Path
root = Path(os.environ['LEGION_TASK']).parent
out = root / 'out'
assert Path.cwd() == root / 'repo'
assert os.environ['LEGION_PRIVATE_CHECKOUT'] == '1'
assert os.environ['LEGION_ROLE'] == 'member'
assert os.environ['TZ'] == 'UTC'
assert 'TEST_HOST_SECRET' not in os.environ
assert Path(os.environ['CODEX_HOME']).name == 'worker-account'
assert Path(os.environ['LEGION_INBOX'], 'file.txt').read_text() == 'attachment'
own_bin = Path(os.environ['HOME']) / '.local/bin'
assert Path(os.environ['PATH'].split(os.pathsep)[0]) == own_bin
assert Path(shutil.which('legion')).parent == own_bin
assert Path(shutil.which('claude')).parent == own_bin
assert shutil.which('git')
if sys.platform == 'win32':
    expected = json.loads((Path(os.environ['HOME']) / 'member-env.json').read_text())
    assert {name: os.environ.get(name) for name in expected} == expected
with (root / 'member.pid').open('x') as marker:
    marker.write(str(os.getpid()))
print('session id: 12345678-1234-1234-1234-123456789abc', flush=True)
sys.stdout.buffer.write(b'x' * (64 * 1024 + 20) + b'\\xfffinished output\\n')
sys.stdout.buffer.flush()
print('live stderr', file=sys.stderr, flush=True)
if sys.argv[1] == 'wait':
    while not (root / 'release').exists():
        time.sleep(0.05)
(out / 'report.md').write_text(sys.stdin.read(), encoding='utf-8')
(out / 'report.md.last.md').write_text('fallback', encoding='utf-8')
if sys.argv[1] != 'unchanged':
    subprocess.run(['git', '-c', 'core.hooksPath=/dev/null', 'commit', '--allow-empty', '-qm', 'result'], check=True)
if sys.argv[1] in ('quota', 'noise'):
    print("ERROR: You've hit your usage limit.", file=sys.stderr, flush=True)
if sys.argv[1] == 'noise':
    sys.stderr.buffer.write(b'n' * (8 * 1024 * 1024 + 1))
sys.exit(3 if sys.argv[1] == 'fail' else 0)
"""


@pytest.fixture
def worker(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[tuple[Path, str, Path]]:
    monkeypatch.setattr(_lifetime, "administrator", lambda: False)
    git = shutil.which("git")
    assert git is not None
    path = [str(Path(git).parent)]
    if sys.platform == "win32":
        path.append(str(Path(os.environ["SYSTEMROOT"]) / "System32"))
        monkeypatch.setattr(_user_path, "persistent_folders", lambda: [folder for folder in _user_path.user_path().split(";") if folder])
    monkeypatch.setenv("PATH", os.pathsep.join(path))
    identity = seed_worker_identity(tmp_path)
    settings = tmp_path / ".legion/configuration/personalisation.json"
    settings.parent.mkdir(parents=True)
    settings.write_text(json.dumps({"schemaVersion": 1, "agents": [{"id": ACCOUNT, "tool": "codex", "configDir": f"~/.legion/agents/{ACCOUNT}"}], "channels": []}), encoding="utf-8")
    (tmp_path / ".legion/agents" / ACCOUNT).mkdir(parents=True)
    own_bin = tmp_path / ".local/bin"
    own_bin.mkdir(parents=True)
    suffix = ".exe" if sys.platform == "win32" else ""
    for name in ("legion", "claude"):
        (own_bin / f"{name}{suffix}").touch(mode=0o700)
    monkeypatch.setattr(sys, "argv", [str(own_bin / f"legion{suffix}")])
    binary = own_bin
    script = tmp_path / "member.py"
    script.write_text(MEMBER, encoding="utf-8")
    if sys.platform == "win32":
        binary = tmp_path / "vendor"
        binary.mkdir()
        path_file = tmp_path / "user-path"
        path_file.write_text(str(binary), encoding="utf-8")
        monkeypatch.setenv("LEGION_TEST_USER_PATH_FILE", str(path_file))
        windows_executable(binary / "codex.exe", [sys.executable, str(script)])
        expected = {name: str(tmp_path / name.lower()) for name in ("APPDATA", "LOCALAPPDATA")}
        for path in expected.values():
            Path(path).mkdir()
        expected.update(PATHEXT=".COM;.EXE;.BAT;.CMD", COMSPEC=str(Path(os.environ["SYSTEMROOT"]) / "System32" / "cmd.exe"))
        for name, value in expected.items():
            monkeypatch.setenv(name, value)
        temp = {name: os.environ.get(name) for name in ("TEMP", "TMP")}
        (tmp_path / "member-env.json").write_text(json.dumps({**expected, **temp}), encoding="utf-8")
    else:
        executable = binary / "codex"
        executable.write_text(f'#!/bin/sh\nexec {shlex.join([sys.executable, str(script)])} "$@"\n', encoding="utf-8")
        executable.chmod(0o700)
    monkeypatch.setenv("TEST_HOST_SECRET", "test-secret-marker")
    root = tmp_path / ".legion/run/remote" / TOKEN
    yield tmp_path, identity, root
    # End the fixture run if an assertion interrupts it while the fake tool is waiting.
    if (root / "member.pid").exists():
        remote(tmp_path, "stop", identity, TOKEN)
        with suppress(psutil.NoSuchProcess, ValueError):
            process = psutil.Process(int((root / "member.pid").read_text(encoding="ascii")))
            if process.is_running() and str(script) in process.cmdline():
                process.kill()


def stage(worker: tuple[Path, str, Path], mode: str, action: str) -> None:
    home, identity, _ = worker
    repo = home / "source"
    repo.mkdir()
    git = ["git", "-C", str(repo), "-c", "user.name=Fixture", "-c", "user.email=fixture@example.invalid"]
    subprocess.run([*git, "init", "-q"], check=True)
    subprocess.run([*git, "commit", "--allow-empty", "-qm", "admitted"], check=True)
    commit = subprocess.check_output([*git, "rev-parse", "HEAD"]).decode("ascii").strip()
    objects = subprocess.check_output([*git, "rev-list", "--objects", "-n", "1", commit])
    pack = subprocess.run([*git, "pack-objects", "--stdout"], input=objects, capture_output=True, check=True).stdout
    launch = json.dumps({"args": [action], "stdin": action != "unchanged", "mode": mode, "author": ["Member", "member@example.invalid"]}).encode()
    payload = archive(("brief.md", b"brief"), ("input.pack", pack), ("launch.json", launch), ("inbox/file.txt", b"attachment"))
    result = remote(home, "stage", identity, TOKEN, commit, stdin=payload)
    assert (result.exit_code, result.stdout.strip()) == (0, "staged"), result.output


def sealed(home: Path, identity: str) -> tuple[dict[str, object], dict[str, bytes]]:
    eventually(lambda: remote(home, "state", identity, TOKEN).stdout.strip() == "finished", "worker to finish")
    reply = remote(home, "result", identity, TOKEN)
    assert reply.exit_code == 0, reply.output_bytes
    assert remote(home, "result", identity, TOKEN).stdout_bytes == reply.stdout_bytes
    with tarfile.open(fileobj=io.BytesIO(reply.stdout_bytes)) as result:
        entries = {}
        for member in result:
            source = result.extractfile(member)
            assert source is not None
            entries[member.name] = source.read()
    manifest = json.loads(entries.pop("result.json"))
    assert set(manifest) == {"exit", "stopped", "session", "hit", "ended", "artifacts"}
    assert manifest["artifacts"] == {name: {"size": len(data), "sha256": hashlib.sha256(data).hexdigest()} for name, data in entries.items()}
    return manifest, entries


@pytest.mark.integration
@pytest.mark.parametrize(
    ("mode", "action", "code", "bundle"),
    [("build", "pass", 0, True), ("review", "pass", 0, False), ("build", "fail", 3, True), ("build", "quota", 0, True), ("build", "noise", 0, True), ("build", "unchanged", 0, False)],
)
def test_worker_seals_repeatable_results(worker: tuple[Path, str, Path], mode: str, action: str, code: int, bundle: bool) -> None:
    home, identity, _ = worker
    stage(worker, mode, action)
    result = remote(home, "start", identity, TOKEN, ACCOUNT)
    assert (result.exit_code, result.stdout.strip()) == (0, "started"), result.output
    manifest, entries = sealed(home, identity)
    assert (manifest["exit"], manifest["stopped"], manifest["session"]) == (code, False, "12345678-1234-1234-1234-123456789abc")
    assert (manifest["hit"] == "unknown") == (action == "quota")
    assert ("result.bundle" in entries) == bundle
    assert entries["report.md"] == (b"" if action == "unchanged" else b"brief")
    assert entries["report.md.last.md"] == b"fallback"
    assert entries["stdout.tail"].endswith(b"\xfffinished output\n")
    if action == "noise":
        assert entries["stderr.tail"] == b"n" * (8 * 1024 * 1024)
    else:
        assert b"live stderr" in entries["stderr.tail"]


@pytest.mark.integration
def test_worker_starts_once_reports_progress_and_stops(worker: tuple[Path, str, Path]) -> None:
    home, identity, _ = worker
    stage(worker, "build", "wait")
    assert remote(home, "start", identity, TOKEN, ACCOUNT).stdout.strip() == "started"
    repeated = remote(home, "start", identity, TOKEN, ACCOUNT)
    assert (repeated.exit_code, repeated.stdout.strip()) == (2, "already started")

    def progress() -> str:
        reply = remote(home, "progress", identity, TOKEN)
        content = reply.stdout_bytes.decode()
        return content if "live stderr" in content and "finished output" in content else ""

    live = eventually(progress, "worker's live stdout and stderr")
    assert live.count("x") < 64 * 1024
    assert "\ufffdfinished output" in live
    header, _, body = live.partition("\n")
    assert int(header.split()[1]) > 0
    assert len(body.encode()) == 64 * 1024 + 2  # UTF-8 replacement expands the one invalid byte.
    assert remote(home, "state", identity, TOKEN).stdout.strip() == "running 1"
    eventually(lambda: remote(home, "state", identity, TOKEN).stdout.strip() == "running 2", "worker's second heartbeat", timeout=70)
    assert remote(home, "stop", identity, TOKEN).stdout.strip() == "sealed"
    manifest, entries = sealed(home, identity)
    assert manifest["stopped"] is True
    assert "result.bundle" not in entries
    assert progress() == live


@pytest.mark.integration
def test_worker_state_requires_a_live_supervisor_before_the_first_beat(worker: tuple[Path, str, Path]) -> None:
    home, identity, root = worker
    stage(worker, "build", "wait")
    with subprocess.Popen([sys.executable, "-c", "import time; time.sleep(30)"]) as supervisor:
        (root / "started").touch()
        process = psutil.Process(supervisor.pid)
        (root / "supervisor").write_text(json.dumps([process.pid, process.create_time()]), encoding="ascii")
        assert remote(home, "state", identity, TOKEN).stdout.strip() == "running 0"
        discarded = remote(home, "discard", identity, TOKEN)
        process.kill()
        supervisor.wait(timeout=5)
    # Release Popen's handle so Windows can retire the process ID.
    del supervisor
    assert (discarded.exit_code, discarded.stdout.strip()) == (2, "the member is still running; stop it first")
    eventually(lambda: not process.is_running(), "worker supervisor PID to retire", timeout=5)
    assert remote(home, "state", identity, TOKEN).stdout.strip() == "unknown"
    assert remote(home, "stop", identity, TOKEN).stdout.strip() == "unknown"
    assert remote(home, "result", identity, TOKEN).exit_code == 2


@pytest.mark.integration
def test_worker_does_not_seal_if_the_supervisor_dies_during_the_run(worker: tuple[Path, str, Path]) -> None:
    home, identity, root = worker
    stage(worker, "build", "wait")
    assert remote(home, "start", identity, TOKEN, ACCOUNT).stdout.strip() == "started"
    eventually(lambda: (root / "member.pid").exists() and remote(home, "state", identity, TOKEN).stdout.strip() == "running 1", "member PID and first heartbeat")
    pid, created = json.loads((root / "supervisor").read_bytes())
    supervisor = psutil.Process(pid)
    assert supervisor.create_time() == created
    supervisor.kill()
    # This supervisor is not a child of the test. The kill request can return before the worker observes its exit.
    eventually(lambda: remote(home, "state", identity, TOKEN).stdout.strip() == "unknown", "worker supervisor exit to become visible", timeout=5)
    assert remote(home, "stop", identity, TOKEN).stdout.strip() == "unknown"
    assert remote(home, "result", identity, TOKEN).exit_code == 2
    assert not (root / "result.partial").exists()


@pytest.mark.integration
def test_worker_leaves_unknown_when_shutdown_is_not_confirmed(worker: tuple[Path, str, Path]) -> None:
    home, identity, root = worker
    stage(worker, "build", "pass")
    (root / "started").touch()
    # Keep process ownership inside a dedicated supervisor, including the Linux subreaper.
    script = """
import ctypes
import os
import runpy
import sys
from unittest.mock import patch

if sys.platform == 'win32':
    native_dll = ctypes.WinDLL

    def without_job_accounting(name, *args, **kwargs):
        library = native_dll(name, *args, **kwargs)
        if name == 'kernel32':
            library.QueryInformationJobObject = lambda *args: 0
        return library

    unavailable = patch.object(ctypes, 'WinDLL', without_job_accounting)
elif sys.platform == 'darwin':
    unavailable = patch.object(os, 'killpg', side_effect=OSError('process group status unavailable'))
else:
    native_waitpid = os.waitpid

    def without_descendant_status(pid, options):
        if pid == -1:
            raise OSError('descendant status unavailable')
        return native_waitpid(pid, options)

    unavailable = patch.object(os, 'waitpid', without_descendant_status)

with unavailable:
    runpy.run_module('legion.services.workers._remote', run_name='__main__')
"""
    # This test enters the supervisor directly, so supply the PATH the SSH entry normally passes.
    inherited = os.environ | {"PATH": os.pathsep.join([str(home / ".local/bin"), str(home / "vendor"), os.environ["PATH"]])}
    subprocess.run([sys.executable, "-I", "-c", script, str(home), TOKEN, ACCOUNT], env=inherited, check=True, timeout=30)
    assert (root / "out/report.md").read_bytes() == b"brief"
    assert (root / "unknown").read_text(encoding="utf-8").strip() == "writer shutdown could not be confirmed"
    assert not (root / "result").exists()
    assert not (root / "result.partial").exists()
    assert remote(home, "state", identity, TOKEN).stdout.strip() == "unknown"
    assert remote(home, "result", identity, TOKEN).exit_code == 2


@pytest.mark.integration
@pytest.mark.skipif(sys.platform != "win32", reason="Windows job breakaway")
def test_worker_seals_windows_breakaway_refusal(worker: tuple[Path, str, Path]) -> None:
    home, identity, _ = worker
    stage(worker, "build", "pass")
    script = """
import os
from legion.cli import main
from legion.core import _lifetime

_lifetime.administrator = lambda: False
print(os.getpid(), flush=True)
input()
main()
"""
    command = [sys.executable, "-I", "-c", script, "--home", str(home), "_remote", "start", PROTOCOL, identity, TOKEN, ACCOUNT]
    with subprocess.Popen(command, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE) as launcher:
        assert launcher.stdout is not None
        # On Windows the virtual-environment launcher can have a different PID.
        pid = int(launcher.stdout.readline())
        with kill_on_close_job(pid, breakaway=False):
            output, errors = launcher.communicate(b"\n", timeout=30)
            assert launcher.returncode == 2, errors
            assert output.strip() == b"Windows did not let the member outlive the SSH session (job breakaway denied)"
    manifest, entries = sealed(home, identity)
    assert manifest["exit"] == 1
    assert manifest["stopped"] is False
    assert entries["stderr.tail"] == b"Windows did not let the member outlive the SSH session (job breakaway denied)\n"
