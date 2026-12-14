import json
import os
import shutil
import subprocess
import sys
import time
from collections.abc import Iterator
from pathlib import Path
from types import SimpleNamespace

import pytest
from ssh_fake import (
    COPILOT,
    ECHO_LEGION,
    NATIVE_PROGRAM,
    PROGRAMS,
    SYSTEM,
    Workers,
    seed_worker_identity,
    windows_executable,
)

from fake_cli import plugin_root, write_shim

from legion.core import (
    _home,
    _plugin,
    _settings_io,
    _settings_models,
)
from legion.core._lifetime import administrator
from legion.services.limits import _pool
from legion.services.workers import (
    WorkerError,
    _setup,
    _ssh,
    check_config,
    connect,
    run,
)
from legion.services.workers._ssh import environment

MARKER = "synthetic-secret-value"
# Nothing in Legion's own options overrides these, so any value is refused.
REFUSED = [
    (f"setenv TOKEN={MARKER}", "SetEnv"),
    ("sendenv TOKEN", "SendEnv"),
    ("sendenv LANG LC_* TOKEN", "SendEnv"),
    ("sendenv *", "SendEnv"),
    (f"localcommand echo {MARKER}", "LocalCommand"),
]
# The fixed options override these in the effective config, so the config check accepts them.
OVERRIDDEN = [
    "forwardagent yes",
    "forwardx11 yes",
    "localforward 8080 internal.invalid:80",
    "remoteforward 8080 internal.invalid:80",
    "dynamicforward 1080",
    "controlmaster auto",
    f"controlpath /tmp/{MARKER}",
    "controlpath no",
    "permitlocalcommand yes",
    f"remotecommand echo {MARKER}",
    "updatehostkeys yes",
]


@pytest.mark.integration
@pytest.mark.parametrize("declined", [False, True])
def test_copilot_signin_enrolls_only_a_saved_login(ssh_fake: Workers, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, declined: bool) -> None:
    if administrator():
        pytest.skip("worker success requires an unelevated login")
    monkeypatch.setattr(_settings_models, "COPILOT_PROVEN_SSH_SYSTEMS", (SYSTEM,))
    monkeypatch.setattr(sys.stdin, "isatty", lambda: True)
    worker = ssh_fake.add(
        "build-box",
        legion=(
            "import os, sys\n"
            "from pathlib import Path\n"
            "from legion.core import _settings_models\n"
            "from legion.services.workers._remote import main\n"
            f"_settings_models.COPILOT_PROVEN_SSH_SYSTEMS = ({SYSTEM!r},)\n"
            "for name in ('GH_TOKEN', 'GITHUB_TOKEN', 'COPILOT_GITHUB_TOKEN'):\n"
            "    os.environ[name] = 'fixture-ambient'\n"
            "sys.exit(main(sys.argv[2:], home=Path.cwd()))\n"
        ),
    )
    identity = seed_worker_identity(worker)
    host = tmp_path / "host"
    account = "copilot-a"
    folder = worker / ".legion/agents" / account
    cache = plugin_root("copilot", folder)
    cache.mkdir(parents=True)
    shutil.copyfile(_plugin.PLUGIN_ROOT / "plugin.json", cache / "plugin.json")
    if declined:
        (folder / "decline").touch()
    script = worker.parent / "copilot.py"
    script.write_text(COPILOT, encoding="utf-8")
    write_shim(worker.parent / "bin", "copilot", script)
    for root, placement in [(host, {"worker": "build-box"}), (worker, {"configDir": f"~/.legion/agents/{account}"})]:
        settings = _home.settings_path(root)
        settings.parent.mkdir(parents=True, exist_ok=True)
        row = {"schemaVersion": 1, "channels": [], "agents": [{"id": account, "tool": "copilot", **placement}]}
        if root == host:
            row["workers"] = [{"id": "build-box", "os": SYSTEM, "identity": identity}]
        settings.write_text(json.dumps(row), encoding="utf-8")
    if declined:
        with pytest.raises(WorkerError, match=f"account {account} is signed out of Copilot"):
            _setup.signin(host, account)
    else:
        assert _setup.signin(host, account) == 0
    calls = ssh_fake.remote_calls()
    assert [call[call.index("--") + 4] for call in calls] == ["account", "signin", "probe"]
    assert [call[0] for call in calls] == ["-T", "-t", "-T"]
    assert (folder / "rpc-methods").read_text(encoding="ascii").splitlines() == ["auth.getStatus"]
    settings = _settings_io.load(host)
    [agent] = settings.agents
    binding = _settings_models.resolve_worker(settings, agent.worker)
    assert _pool.pinned_identity_matches(host, agent, binding, ("github.com", "sample-user")) is (None if declined else True)


@pytest.fixture
def ssh_fake(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[Workers]:
    fake = Workers(tmp_path)
    fake.on_path(monkeypatch)
    yield fake
    if fake.failure_log.exists():
        pytest.fail(fake.failure_log.read_text(encoding="utf-8"), pytrace=False)


@pytest.fixture
def workers(ssh_fake: Workers) -> Workers:
    ssh_fake.add("build-box")
    return ssh_fake


@pytest.mark.integration
@pytest.mark.skipif(sys.platform != "win32", reason="Windows command shell")
def test_windows_probe_checks_the_pinned_launcher_in_the_login_home(ssh_fake: Workers, monkeypatch: pytest.MonkeyPatch) -> None:
    # Allow for slow PowerShell startup under parallel test load.
    monkeypatch.setattr(_ssh, "_PROBE_SECONDS", 90)
    powershell = Path(os.environ["SYSTEMROOT"]) / "System32/WindowsPowerShell/v1.0"
    ssh_fake.add("fresh-box", legion=None, path=(powershell,))
    ssh_fake.add("ready-box", path=(powershell,))
    assert _ssh.probe("fresh-box") == _ssh.SystemProbe("windows", launcher_present=False)
    assert _ssh.probe("ready-box") == _ssh.SystemProbe("windows", launcher_present=True)


@pytest.mark.integration
@pytest.mark.skipif(sys.platform != "win32", reason="Windows OpenSSH")
def test_system_openssh_reads_empty_config_with_legion_environment(tmp_path: Path) -> None:
    ssh = Path(os.environ["SYSTEMROOT"]) / "System32/OpenSSH/ssh.exe"
    if not ssh.is_file():
        pytest.skip("Windows OpenSSH is unavailable")
    config = tmp_path / "ssh-config"
    config.touch()
    result = subprocess.run([str(ssh), "-G", "-F", str(config), "build-box.invalid"], env=environment(), capture_output=True, timeout=15, check=False)
    assert result.returncode == 0, result.stderr
    assert b"hostname build-box.invalid" in result.stdout.splitlines()


@pytest.mark.integration
@pytest.mark.skipif(sys.platform != "win32", reason="Windows ssh executable")
@pytest.mark.parametrize(
    ("args", "code", "message"),
    [(["-G", "--", "build-box"], 2, "fake ssh: -G without the fixed options"), (["-G"], 1, "ValueError: '--' is not in list")],
)
def test_windows_fake_reports_its_own_failure(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, args: list[str], code: int, message: str) -> None:
    fake = Workers(tmp_path / "ssh fixtures é")
    fake.on_path(monkeypatch)
    result = subprocess.run([str(fake.bin / "ssh.exe"), *args], env=environment(), capture_output=True, text=True, timeout=30, check=False)
    assert result.returncode == code, result.stderr
    assert message in result.stderr
    assert fake.failure_log.exists(), result.stderr
    assert message in fake.failure_log.read_text(encoding="utf-8")


@pytest.mark.parametrize(("line", "setting"), REFUSED)
def test_a_refused_config_setting_is_named_and_its_value_never_shown(workers: Workers, line: str, setting: str) -> None:
    workers.configure("build-box", line)
    with pytest.raises(WorkerError) as error:
        run("build-box", SYSTEM, "hello", "1", timeout=30)
    assert str(error.value) == f"worker build-box: your SSH config sets {setting} for this host; check the host and system SSH config and remove the setting."
    assert MARKER not in str(error.value)
    assert workers.remote_calls() == []


@pytest.mark.parametrize("line", OVERRIDDEN)
def test_a_setting_that_the_fixed_options_override_passes_the_check(workers: Workers, line: str) -> None:
    workers.configure("build-box", line)
    check_config("build-box")


@pytest.mark.parametrize("sendenv", [(), ("sendenv LANG", "sendenv LC_*"), ("sendenv LANG LC_*",)])
def test_a_default_config_passes_the_check_with_the_fixed_options(workers: Workers, sendenv: tuple[str, ...]) -> None:
    workers.configure("build-box", *sendenv)
    check_config("build-box")
    [call] = workers.calls()
    argv = call["argv"]
    assert argv[:2] == ["-G", "-T"]
    assert argv[argv.index("--") :] == ["--", "build-box"]
    assert {"ControlPath=none", "UpdateHostKeys=no", "ClearAllForwardings=yes"} <= set(argv)


@pytest.mark.parametrize("operand", ["", "a b", "a;b", "$(id)", "`id`", "a|b", "-o", "../x", ".hidden", "a\nb", "ünï", "a'b", 'a"b', "a&b", *sorted(PROGRAMS)])
def test_a_bad_operand_is_refused_before_ssh_runs(workers: Workers, operand: str) -> None:
    with pytest.raises(WorkerError):
        run("build-box", SYSTEM, "hello", operand, timeout=30)
    with pytest.raises(WorkerError):
        run("build-box", SYSTEM, operand, timeout=30)
    assert workers.calls() == []


@pytest.mark.parametrize("worker", ["Build Box", "build;box", "-box", "", "build-box ; id"])
def test_a_bad_worker_name_is_refused_before_ssh_runs(workers: Workers, worker: str) -> None:
    with pytest.raises(WorkerError):
        run(worker, SYSTEM, "hello", timeout=30)
    assert workers.calls() == []


def test_a_worker_without_a_system_is_refused_before_ssh_runs(workers: Workers) -> None:
    with pytest.raises(WorkerError) as error:
        connect("build-box", None, "hello")
    assert str(error.value) == "worker build-box was set up before deploy; run legion remote deploy build-box once."
    assert workers.calls() == []


@pytest.mark.usefixtures("workers")
def test_missing_ssh_client_is_one_plain_line(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    monkeypatch.setenv("PATH", str(tmp_path))
    with pytest.raises(WorkerError, match="ssh is not installed"):
        run("build-box", SYSTEM, "hello", timeout=30)


@pytest.mark.integration
def test_the_line_is_fixed_options_a_separator_and_plain_words(workers: Workers) -> None:
    reply = run("build-box", SYSTEM, "stage", "1", "a" * 32, "b" * 40, stdin=b"data", timeout=30)
    assert (reply.code, reply.failure) == (0, None)
    assert json.loads(reply.out) == ["_remote", "stage", "1", "a" * 32, "b" * 40]
    [argv] = workers.remote_calls()
    assert argv[0] == "-T"
    assert argv[argv.index("--") + 1 :][:3] == ["build-box", NATIVE_PROGRAM, "_remote"]
    assert {"RequestTTY=no", "StrictHostKeyChecking=yes", "BatchMode=yes"} <= set(argv)


@pytest.mark.integration
@pytest.mark.usefixtures("workers")
def test_the_interactive_call_is_the_same_line_with_a_terminal() -> None:
    call = connect("build-box", SYSTEM, "signin", "1", "claude-remote", interactive=True)
    assert call.command[1] == "-t"
    assert "RequestTTY=force" in call.command
    assert "RequestTTY=no" not in call.command
    result = subprocess.run(call.command, env=call.environment, capture_output=True, check=False)
    assert result.returncode == 0
    assert json.loads(result.stdout) == ["_remote", "signin", "1", "claude-remote"]


@pytest.mark.integration
def test_the_ssh_child_gets_no_secret_from_the_parent_or_the_config(workers: Workers, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("SYNTHETIC_TOKEN", MARKER)
    monkeypatch.setenv("AWS_MARKER_ACCESS_KEY", MARKER)
    workers.mark("stderr-build-box.txt", f"warning {MARKER}\n")
    reply = run("build-box", SYSTEM, "hello", "1", timeout=30)
    assert reply.failure is None
    calls = workers.calls()
    assert MARKER not in json.dumps(calls)
    assert MARKER not in repr(reply)
    assert "SYNTHETIC_TOKEN" not in calls[-1]["env"]


def test_the_local_environment_is_only_what_ssh_needs(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("SYNTHETIC_TOKEN", MARKER)
    monkeypatch.setenv("SSH_AUTH_SOCK", "agent-socket")
    assert {"SYNTHETIC_TOKEN"}.isdisjoint(environment())
    assert environment()["SSH_AUTH_SOCK"] == "agent-socket"
    assert set(environment()) <= {"PATH", "HOME", "USERPROFILE", "SYSTEMROOT", "PROGRAMDATA", "SSH_AUTH_SOCK"}


@pytest.mark.integration
@pytest.mark.parametrize(
    ("marker", "failure"),
    [("untrusted-build-box", "host key not trusted"), ("down-build-box", "cannot connect"), ("drop-request-hello", "cannot connect")],
)
def test_a_connection_failure_is_classified_and_its_text_dropped(workers: Workers, marker: str, failure: str) -> None:
    workers.mark(marker)
    reply = run("build-box", SYSTEM, "hello", "1", timeout=30)
    assert (reply.code, reply.out, reply.failure) == (255, b"", failure)


@pytest.mark.integration
def test_missing_legion_on_the_worker_is_classified(ssh_fake: Workers) -> None:
    ssh_fake.add("bare-box", legion=None)
    reply = run("bare-box", SYSTEM, "hello", "1", timeout=30)
    assert reply.failure == "legion not found"


@pytest.mark.integration
def test_an_exit_code_from_the_worker_is_its_own_reply(ssh_fake: Workers) -> None:
    ssh_fake.add("build-box", legion=ECHO_LEGION + "sys.exit(3)\n")
    reply = run("build-box", SYSTEM, "hello", "1", timeout=30)
    assert (reply.code, reply.failure) == (3, None)
    assert json.loads(reply.out) == ["_remote", "hello", "1"]


@pytest.mark.integration
def test_a_dropped_reply_keeps_the_side_effect_on_the_worker(ssh_fake: Workers) -> None:
    home = ssh_fake.add("build-box", legion="import sys\nfrom pathlib import Path\nPath('marker').write_text('done')\nprint('reply')\n")
    ssh_fake.mark("drop-reply-start")
    reply = run("build-box", SYSTEM, "start", "1", timeout=30)
    assert (reply.out, reply.failure) == (b"", "cannot connect")
    assert (home / "marker").read_text(encoding="utf-8") == "done"


@pytest.mark.integration
@pytest.mark.parametrize("slow_call", [3, 4], ids=["config", "command"])
def test_a_shared_ssh_deadline_bounds_the_next_call(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, slow_call: int) -> None:
    bin_dir = tmp_path / "bin"
    log = tmp_path / "calls"
    script = tmp_path / "ssh.py"
    delays = {2: 1, slow_call: 12}
    script.write_text(
        "import sys, time\n"
        "from pathlib import Path\n"
        f"with Path({str(log)!r}).open('a', encoding='utf-8') as calls:\n"
        "    print(sys.argv[-1], file=calls)\n"
        f"call = len(Path({str(log)!r}).read_text(encoding='utf-8').splitlines())\n"
        f"time.sleep({delays!r}.get(call, 0))\n",
        encoding="utf-8",
    )
    if sys.platform == "win32":
        bin_dir.mkdir()
        windows_executable(bin_dir / "ssh.exe", [sys.executable, str(script)])
    else:
        write_shim(bin_dir, "ssh", script)
    monkeypatch.setenv("PATH", str(bin_dir))
    deadline = time.monotonic() + 8
    assert run("build-box", SYSTEM, "hello", timeout=15, deadline=deadline).code == 0
    with pytest.raises(WorkerError, match="worker build-box did not answer before the SSH deadline"):
        run("build-box", SYSTEM, "account", timeout=15, deadline=deadline)
    assert log.read_text(encoding="utf-8").splitlines() == ["build-box", "hello", "build-box", "account"][:slow_call]


def test_an_exhausted_ssh_deadline_refuses_before_reading_config(workers: Workers) -> None:
    with pytest.raises(WorkerError, match="worker build-box did not answer before the SSH deadline"):
        run("build-box", SYSTEM, "account", timeout=15, deadline=time.monotonic() - 1)
    assert workers.calls() == []


@pytest.mark.parametrize("config", [True, False], ids=["config", "command"])
@pytest.mark.parametrize("shared_limit", [True, False], ids=["deadline", "call-limit"])
@pytest.mark.usefixtures("workers")
def test_ssh_timeout_reports_the_limit_selected_before_waiting(monkeypatch: pytest.MonkeyPatch, config: bool, shared_limit: bool) -> None:
    deadline = 105.0 if shared_limit else 120.0
    now = 100.0
    reads: list[float] = []

    def monotonic() -> float:
        reads.append(now)
        return now

    def wait(command: list[str], *, timeout: float, **_kwargs: object) -> subprocess.CompletedProcess[bytes]:
        nonlocal now
        checking = "-G" in command
        assert timeout == (5 if shared_limit else 15 if checking else 10)
        if checking and not config:
            return subprocess.CompletedProcess(command, 0, b"", b"")
        # When the deadline limits the wait, the process can time out just before it.
        # When the call limits the wait, reporting can still be delayed past the deadline.
        now = deadline - 0.001 if shared_limit else deadline + 0.001
        raise subprocess.TimeoutExpired(command, timeout)

    def invoke() -> _ssh.Reply | None:
        if config:
            return check_config("build-box", deadline=deadline)
        return run("build-box", SYSTEM, "hello", timeout=10, deadline=deadline)

    monkeypatch.setattr(_ssh, "time", SimpleNamespace(monotonic=monotonic))
    monkeypatch.setattr(subprocess, "run", wait)
    if shared_limit or config:
        with pytest.raises(WorkerError) as error:
            invoke()
        expected = "worker build-box did not answer before the SSH deadline." if shared_limit else "worker build-box: ssh failed to read your SSH config."
        assert str(error.value) == expected
    else:
        reply = invoke()
        assert reply is not None
        assert (reply.code, reply.out, reply.failure) == (255, b"", "ssh timeout")
    assert reads == [100.0] * (1 if config else 2)
