import hashlib
import json
import os
import subprocess
import sys
from io import BytesIO
from pathlib import Path
from typing import Any

import psutil
import pytest
from container_fakes import Containers
from test_contained import (
    CONTAINED_WAIT,
    GUEST_TOKEN,
    configure_guest,
    guest_input,
    pack_guest_commit,
    run_stock_helper,
    wait_for_guest_file,
)
from test_contained import containers as container_fixture
from test_contained import packaged_guest as packaged_guest_fixture
from test_dispatch import DispatchBench
from test_dispatch import dispatch as dispatch_fixture

from legion.core import _home
from legion.core._run import hidden_creation_flags
from legion.core._runtime_grants import SUPERVISOR_GRANTS
from legion.services.dispatch import (
    _exchange,
    _journal,
    collect,
)
from legion.services.dispatch._admit import member_environment
from legion.services.dispatch.container_environments import (
    ContainerEnvironmentError,
    decode_runtime_grants,
    encode_runtime_grants,
    runtime_grant_payload,
)

containers = container_fixture
dispatch = dispatch_fixture
packaged_guest = packaged_guest_fixture


def test_runtime_grant_payload_checks_the_detached_member_environment(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("SERVICE_TOKEN", "first\nλ")
    monkeypatch.setenv("EMPTY_TOKEN", "")
    monkeypatch.setenv("UNGRANTED_TOKEN", "excluded")
    brief = tmp_path / "brief.md"
    names = ["SERVICE_TOKEN", "EMPTY_TOKEN"]
    payload = runtime_grant_payload("analysis", names, member_environment(brief))
    assert payload is not None
    assert decode_runtime_grants(payload) == {
        "SERVICE_TOKEN": "first\nλ",
        "EMPTY_TOKEN": "",
    }
    monkeypatch.setenv("SERVICE_TOKEN", "雪" * 23000)
    with pytest.raises(ContainerEnvironmentError, match="64 KiB start limit"):
        runtime_grant_payload("analysis", names, member_environment(brief))
    monkeypatch.delenv("SERVICE_TOKEN")
    with pytest.raises(ContainerEnvironmentError, match="Set runtime secret SERVICE_TOKEN before running analysis"):
        runtime_grant_payload("analysis", names, member_environment(brief))
    assert runtime_grant_payload("analysis", [], member_environment(brief)) is None


def test_runtime_grant_payload_preserves_approved_name_spelling(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    name = "Service_Token"
    monkeypatch.setenv(name, "fixture-value")
    payload = runtime_grant_payload("analysis", [name], member_environment(tmp_path / "brief.md"))
    assert payload is not None
    assert decode_runtime_grants(payload) == {name: "fixture-value"}


@pytest.mark.parametrize("name", ["VIRTUAL_ENV", "__PYVENV_LAUNCHER__", "UV_PROJECT_ENVIRONMENT", "CODEX_THREAD_ID", "LEGION_INBOX", "PATH", "DISABLE_TELEMETRY", "TZ"])
def test_runtime_grant_payload_refuses_launch_controls(name: str) -> None:
    with pytest.raises(ContainerEnvironmentError, match=f"Secret name {name} is reserved for launch controls"):
        runtime_grant_payload("analysis", [name], {})


@pytest.mark.integration
def test_exchange_sends_stdin_while_draining_both_reply_streams() -> None:
    script = "import sys; sys.stderr.buffer.write(b'e' * 65536); sys.stdout.buffer.write(b'o' * 65536); sys.stdout.buffer.write(str(len(sys.stdin.buffer.read())).encode())"
    command = [sys.executable, "-I", "-c", script]
    reply = BytesIO()
    code, stderr = _exchange.receive_bytes(command, member_environment(Path("brief.md")), reply, limit=65542, timeout=10, label="fixture", stdin=b"x" * 65536)
    assert code == 0
    assert stderr == b"e" * 4096
    assert reply.getvalue() == b"o" * 65536 + b"65536"


@pytest.mark.integration
def test_packaged_guest_validates_start_and_consumes_private_supervisor_environment(packaged_guest: Path, tmp_path: Path) -> None:
    commit, objects = pack_guest_commit(tmp_path)
    root = tmp_path / GUEST_TOKEN
    assert run_stock_helper(packaged_guest, "stage-inputs", root, archive=guest_input(objects=objects), uid=0).returncode == 0
    assert run_stock_helper(packaged_guest, "checkout", root, commit).returncode == 0
    for bad in (b'{"PATH":"fixture-guest-marker"}', b'{"SERVICE_TOKEN": "fixture-guest-marker", "SERVICE_TOKEN": ""}', b"x" * 65537):
        refused = run_stock_helper(packaged_guest, "start", root, "codex", archive=bad)
        assert (refused.returncode, refused.stdout, refused.stderr) == (0, b"runtime grants refused\n", b"")
        assert not (root / "started").exists()

    grants = {"SERVICE_TOKEN": "fixture-guest-marker\nλ", "EMPTY_TOKEN": ""}
    payload = encode_runtime_grants(grants)
    driver = """import hashlib, json, os, runpy, subprocess, sys
from pathlib import Path

helper, base, token, key, expected = sys.argv[1:]
os.getuid = lambda: 1000
main = runpy.run_path(helper)['main']
popen = subprocess.Popen

def launch(words, **kwargs):
    assert words == [sys.executable, '-I', '-B', helper, 'supervise', token, 'codex']
    child_env = kwargs['env']
    assert hashlib.sha256(child_env[key].encode()).hexdigest() == expected
    assert 'SERVICE_TOKEN' not in child_env and 'EMPTY_TOKEN' not in child_env
    sys.argv = words[3:]
    os.environ[key] = child_env[key]
    subprocess.Popen = run_member
    main(Path(base))

def run_member(words, **kwargs):
    assert words == ['/usr/local/bin/codex']
    assert key not in os.environ and key not in kwargs['env']
    env = kwargs['env']
    received = {name: env[name] for name in ('SERVICE_TOKEN', 'EMPTY_TOKEN')}
    assert hashlib.sha256(json.dumps(received, ensure_ascii=False, sort_keys=True, separators=(',', ':')).encode()).hexdigest() == expected
    return popen([sys.executable, '-I', '-c', 'pass'], **kwargs)

subprocess.Popen = launch
sys.argv = [helper, 'start', token, 'codex']
main(Path(base))
"""
    result = subprocess.run(
        [sys.executable, "-I", "-c", driver, str(packaged_guest), str(tmp_path), root.name, SUPERVISOR_GRANTS, hashlib.sha256(payload).hexdigest()],
        env={key: value for key, value in os.environ.items() if key not in grants},
        input=payload,
        capture_output=True,
        timeout=20,
        check=False,
        creationflags=hidden_creation_flags(),
    )
    assert (result.returncode, result.stdout, result.stderr) == (0, b"started\n", b"")
    assert json.loads((root / "result/result.json").read_text(encoding="utf-8"))["exit"] == 0
    assert_no_marker((root,), b"fixture-guest-marker")


@pytest.fixture
def approved_names(monkeypatch: pytest.MonkeyPatch) -> list[str]:
    # Task 6 owns admission. Supply its names-only record at the reservation boundary.
    reserve = _journal.reserve
    names: list[str] = []

    def with_grants(*args: Any, **kwargs: Any) -> bool:
        kwargs["launch"]["runtime_secrets"] = list(names)
        return reserve(*args, **kwargs)

    monkeypatch.setattr(_journal, "reserve", with_grants)
    return names


def member_grants(containers: Containers) -> dict[str, str]:
    return json.loads((containers.state / "member.json").read_text(encoding="utf-8"))["grants"]


def assert_no_marker(roots: tuple[Path, ...], *markers: bytes) -> None:
    for root in roots:
        for path in root.rglob("*"):
            if path.is_file():
                data = path.read_bytes()
                assert all(marker not in data for marker in markers), path


@pytest.mark.integration
def test_detached_runtime_grants_rotate_and_stop_after_revocation(
    dispatch: DispatchBench,
    containers: Containers,
    approved_names: list[str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    configure_guest(dispatch)
    service, empty = "FIXTURE_GRANT_SERVICE", "FIXTURE_GRANT_EMPTY"
    first, rotated = "fixture-first-secret-592d\nλ", "fixture-rotated-secret-e20d\n雪"
    approved_names[:] = [service, empty]
    monkeypatch.setenv(service, first)
    monkeypatch.setenv(empty, "")
    monkeypatch.setenv("FIXTURE_GRANT_EXTRA", "fixture-ungranted-secret-0dc1")
    (containers.state / "measure-grants").touch()
    (containers.state / "lose-start-reply").touch()
    (containers.state / "no-commit").touch()

    dispatch.admit("boxed", account="claude-g")
    assert dispatch.wait("boxed", CONTAINED_WAIT).returncode == 0
    assert member_grants(containers) == {service: hashlib.sha256(first.encode()).hexdigest(), empty: hashlib.sha256(b"").hexdigest()}

    monkeypatch.setenv(service, rotated)
    approved_names[:] = [service]
    dispatch.admit("rotated", account="claude-g", resume="boxed")
    assert dispatch.wait("rotated", CONTAINED_WAIT).returncode == 0
    assert member_grants(containers) == {service: hashlib.sha256(rotated.encode()).hexdigest()}

    approved_names.clear()
    dispatch.admit("revoked", account="claude-g", resume="rotated")
    assert dispatch.wait("revoked", CONTAINED_WAIT).returncode == 0
    assert member_grants(containers) == {}
    starts = [call for call in containers.calls() if "start" in call and "/opt/legion/guest.py" in call]
    assert ["--interactive" in call for call in starts] == [True, True, False]
    assert all("--env" not in call and "-e" not in call for call in starts)
    assert_no_marker((dispatch.home, dispatch.temp, containers.state), b"fixture-first-secret-592d", b"fixture-rotated-secret-e20d", b"fixture-ungranted-secret-0dc1")


@pytest.mark.integration
def test_detached_runtime_grants_cleanup_after_runner_loss(
    dispatch: DispatchBench,
    containers: Containers,
    approved_names: list[str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    configure_guest(dispatch)
    name, value = "FIXTURE_GRANT_SERVICE", "fixture-recovery-secret-6cee"
    approved_names.append(name)
    monkeypatch.setenv(name, value)
    (containers.state / "measure-grants").touch()
    (containers.state / "no-commit").touch()
    hold = containers.state / "hold-result"
    hold.touch()
    try:
        receipt = dispatch.admit("boxed", account="claude-g")
        wait_for_guest_file(containers.state / "result-entered")
        assert member_grants(containers) == {name: hashlib.sha256(value.encode()).hexdigest()}
        assert receipt.runner_pid is not None
        runner = psutil.Process(receipt.runner_pid)
        runner.kill()
        runner.wait(10)
        assert dispatch.wait("boxed", CONTAINED_WAIT).returncode == 4
        assert_no_marker((_home.run_folder(dispatch.home), dispatch.temp, containers.state), value.encode())
    finally:
        hold.unlink(missing_ok=True)
    monkeypatch.delenv(name)
    assert collect(dispatch.home, "boxed") == "collected: dispatch boxed"
    assert not list(containers.state.glob("*.container"))
    starts = [call for call in containers.calls() if "start" in call and "/opt/legion/guest.py" in call]
    assert len(starts) == 1


@pytest.mark.integration
def test_detached_start_refuses_a_grant_missing_from_the_inherited_environment(
    dispatch: DispatchBench,
    containers: Containers,
    approved_names: list[str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    configure_guest(dispatch)
    name = "FIXTURE_GRANT_STALE"
    monkeypatch.delenv(name, raising=False)
    approved_names.append(name)
    receipt = dispatch.admit("boxed", account="claude-g")
    assert dispatch.wait("boxed", CONTAINED_WAIT).returncode == 1
    assert "Could not deliver the granted runtime secrets; the member was not started." in Path(receipt.log).read_text(encoding="utf-8")
    assert not any("start" in call and "/opt/legion/guest.py" in call for call in containers.calls())
    assert not list(containers.state.glob("*.container"))
