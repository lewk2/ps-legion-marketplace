import json
import sys
import tempfile
from pathlib import Path
from subprocess import CompletedProcess
from types import SimpleNamespace

import pytest
from container_fakes import Containers, _script
from launcher_fakes import only_on_path
from test_lifecycle import Lifecycle
from test_lifecycle import lifecycle as lifecycle_fixture

from legion.core import _settings_io
from legion.core._run import RunResult
from legion.core._settings_models import Agent, PersonalisationSettings, resolve_worker
from legion.services.dispatch import _contained
from legion.services.dispatch._security import SecurityError
from legion.services.limits._pool import enroll_identity, pinned_identity_matches
from legion.services.workers import _container

if sys.platform == "win32":
    import _winapi

lifecycle = lifecycle_fixture


@pytest.fixture(autouse=True)
def outside_repository(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    # A real working directory outside the checkout that contains the fenced test data.
    monkeypatch.chdir(tmp_path.anchor)


def account(home: Path, tool: str = "codex", folder: Path | None = None) -> Agent:
    return Agent.model_validate({"id": f"{tool}-box", "tool": tool, "worker": "container", "configDir": str(folder or home / ".legion/agents" / f"{tool}-box")})


def bind(home: Path, agent: Agent) -> None:
    with _settings_io.writer(home, require_existing=False):
        settings = PersonalisationSettings.model_validate({"schemaVersion": 1, "agents": [agent], "channels": []})
        _settings_io.save_locked(home, settings)


def result(output: str = "", code: int = 0) -> RunResult:
    return RunResult(exit_code=code, output=output, error="", timed_out=False)


@pytest.mark.parametrize("initial", [None, b"", b'model = "example"\ncli_auth_credentials_store = "file"\n'])
def test_prepares_codex_file_store(tmp_path: Path, initial: bytes | None) -> None:
    agent = account(tmp_path)
    config = Path(agent.config_dir) / "config.toml"
    if initial is not None:
        config.parent.mkdir(parents=True)
        config.write_bytes(initial)
    _container.prepare_container_profile(tmp_path, agent)
    expected = initial or b'cli_auth_credentials_store = "file"\n'
    assert config.read_bytes() == expected
    written = config.stat().st_mtime_ns
    _container.prepare_container_profile(tmp_path, agent)
    assert (config.read_bytes(), config.stat().st_mtime_ns) == (expected, written)


def test_signin_leaves_nonempty_config_for_owner(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    agent = account(tmp_path)
    bind(tmp_path, agent)
    config = Path(agent.config_dir) / "config.toml"
    config.parent.mkdir(parents=True)
    contents = b"[features]\r\nexample = true\r\n"
    config.write_bytes(contents)
    with pytest.raises(SecurityError, match="top level"):
        _container.prepare_container_profile(tmp_path, agent)
    assert _container.container_signin(tmp_path, agent.id) == 1
    error = capsys.readouterr().err
    assert 'cli_auth_credentials_store = "file"' in error
    assert f"account signin {agent.id}" in error
    assert config.read_bytes() == contents


def test_unreadable_codex_config_names_required_format(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    agent = account(tmp_path)
    config = Path(agent.config_dir) / "config.toml"
    config.parent.mkdir(parents=True)
    config.touch()
    read_bytes = Path.read_bytes

    def read(path: Path) -> bytes:
        if path == config:
            raise PermissionError
        return read_bytes(path)

    monkeypatch.setattr(Path, "read_bytes", read)
    with pytest.raises(SecurityError, match=r"Use a readable, writable Codex config\.toml with valid UTF-8 TOML"):
        _container.prepare_container_profile(tmp_path, agent)


def test_signin_with_a_missing_named_profile_keeps_the_environment_in_the_retry(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    agent = account(tmp_path).model_copy(update={"worker": "container:analysis"})
    bind(tmp_path, agent)

    assert _container.container_signin(tmp_path, agent.id) == 1

    error = capsys.readouterr().err
    assert f"legion account add codex {agent.id} --container analysis" in error
    assert f"account signin {agent.id}" in error


@pytest.mark.integration
@pytest.mark.parametrize("accepted", [True, False])
def test_copilot_signin_enrolls_only_when_a_fresh_container_recalls_the_login(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str], accepted: bool) -> None:
    docker = Containers(tmp_path / "docker")
    docker.on_path(monkeypatch)
    agent = account(tmp_path, "copilot")
    bind(tmp_path, agent)
    Path(agent.config_dir).mkdir(parents=True)
    binding = resolve_worker(_settings_io.load(tmp_path), agent.worker)
    if not accepted:
        assert enroll_identity(tmp_path, agent, binding, ("github.com", "sample-user"))
    monkeypatch.setattr(sys.stdin, "isatty", lambda: True)
    for name in ("GH_TOKEN", "GITHUB_TOKEN", "COPILOT_GITHUB_TOKEN"):
        monkeypatch.setenv(name, "fixture")
    login = {"isAuthenticated": True, "authType": "oauth", "login": "sample-user"} if accepted else {"isAuthenticated": False}
    (docker.state / "probe.json").write_text(json.dumps({"auth.getStatus": {"result": login}}), encoding="utf-8")

    assert _container.container_signin(tmp_path, agent.id) == (0 if accepted else 1)
    output = capsys.readouterr()
    signin, probe = [call for call in docker.calls() if "--tty" in call or "probe" in call]
    assert signin[-3:] == ["/usr/local/bin/copilot", "login", "--device-code"]
    assert "--tty" not in probe
    assert probe[3] == "run"
    for command in (signin, probe):
        assert command.count("--mount") == 1
        assert "COPILOT_HOME=/member/account" in command
        assert "GH_CONFIG_DIR=/opt/legion/gh-none" in command
        assert not any(word.startswith(("GH_TOKEN", "GITHUB_TOKEN", "COPILOT_GITHUB_TOKEN")) for word in command)
    assert pinned_identity_matches(tmp_path, agent, binding, ("github.com", "sample-user")) is (True if accepted else None)
    if not accepted:
        assert "signed out of Copilot" in output.err


@pytest.mark.parametrize("contents", ['cli_auth_credentials_store = "keyring"\n', "credential_setting_must_not_be_printed = \n"])
def test_refuses_unsafe_codex_config(tmp_path: Path, contents: str) -> None:
    agent = account(tmp_path)
    folder = Path(agent.config_dir)
    folder.mkdir(parents=True)
    config = folder / "config.toml"
    config.write_text(contents, encoding="utf-8")
    with pytest.raises(SecurityError, match=r"config\.toml") as error:
        _container.prepare_container_profile(tmp_path, agent)
    assert "credential_setting_must_not_be_printed" not in str(error.value)
    assert config.read_text(encoding="utf-8") == contents


def test_refuses_checking_out_an_account_in_the_current_repository(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    repo = tmp_path / "repo"
    (repo / ".git").mkdir(parents=True)
    monkeypatch.chdir(repo)
    agent = account(tmp_path, folder=repo / "profile")
    with pytest.raises(SecurityError, match="overlaps the repository"):
        _container.prepare_container_profile(tmp_path, agent)
    assert not Path(agent.config_dir).exists()


def test_allows_an_account_folder_under_a_home_that_only_holds_legion_state(monkeypatch: pytest.MonkeyPatch) -> None:
    # Outside the checkout: the test folders live inside a Git repository.
    with tempfile.TemporaryDirectory() as name:
        home = Path(name).resolve()
        (home / ".legion" / "state").mkdir(parents=True)
        monkeypatch.chdir(home)
        agent = account(home)
        assert _container.container_profile_folder(home, agent) == Path(agent.config_dir).resolve()
        monkeypatch.chdir(home.anchor)


@pytest.mark.parametrize("tool", ["codex", "claude"])
@pytest.mark.parametrize("login", ["present", "missing", "failed", "interrupted", "remapped"])
@pytest.mark.integration
def test_signin_checks_the_login_metadata_and_reports_a_retry(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str], tool: str, login: str) -> None:
    docker = Containers(tmp_path / "docker")
    docker.on_path(monkeypatch)
    if login == "remapped":
        monkeypatch.setattr(_container, "current_platform", lambda: "linux")
        (docker.state / "engine-remapped").touch()
    agent = account(tmp_path, tool)
    bind(tmp_path, agent)
    folder = Path(agent.config_dir)
    folder.mkdir(parents=True)
    calls: list[list[str]] = []

    def fake_terminal(args: list[str], **options: object) -> object:
        calls.append(args)
        assert options["check"] is False
        if login == "present":
            (folder / ("auth.json" if tool == "codex" else ".credentials.json")).touch()
        if login == "interrupted":
            raise KeyboardInterrupt
        return CompletedProcess(args, 7 if login == "failed" else 0)

    monkeypatch.setattr(_container, "subprocess", SimpleNamespace(run=fake_terminal))
    monkeypatch.setattr(_container, "_native_command", lambda executable, arguments: [executable, *arguments])
    assert _container.container_signin(tmp_path, agent.id) == (0 if login == "present" else 1)
    output = capsys.readouterr()
    if login == "remapped":
        assert not calls
        assert "Select Docker Desktop or a local Docker engine without user namespace remapping" in output.err
        return
    (command,) = calls
    assert command.count("--mount") == 1
    assert command[command.index("--mount") + 1] == f"type=bind,source={folder},target=/member/account,bind-recursive=disabled"
    assert command[command.index("--user") + 1] == "member"
    assert all(flag in command for flag in ["--interactive", "--tty", "--rm", "--pull=never"])
    assert any(word.startswith("sha256:") and len(word) == 71 for word in command)
    expected = ["/usr/local/bin/codex", "login", "--device-auth"] if tool == "codex" else ["/usr/local/bin/claude"]
    assert command[-len(expected) :] == expected
    if login == "present":
        assert "Login file present" in output.out
    else:
        assert "legion --home " in output.err
        assert str(tmp_path) in output.err
        assert f"account signin {agent.id}" in output.err


@pytest.mark.parametrize(
    ("host", "managers", "distribution", "candidate", "expected"),
    [
        ("windows", ["winget"], "", "", ["winget", "install", "--id", "Docker.DockerDesktop", "--exact"]),
        ("macos", ["brew"], "", "", ["brew", "install", "--cask", "docker-desktop"]),
        ("linux", ["apt-get", "apt-cache"], "ubuntu", "1", ["sudo", "apt-get", "install", "docker.io"]),
        ("linux", ["apt-get", "apt-cache"], "ubuntu", "(none)", None),
        ("linux", ["apt-get", "apt-cache"], "debian", "1", None),
        ("windows", [], "", "", None),
        ("macos", [], "", "", None),
        ("linux", [], "ubuntu", "", None),
    ],
)
def test_platform_install_hints_require_the_owner_and_the_matching_manager(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, host: str, managers: list[str], distribution: str, candidate: str, expected: list[str] | None
) -> None:
    monkeypatch.setattr(_container, "current_platform", lambda: host)
    monkeypatch.setattr(_container.platform, "freedesktop_os_release", lambda: {"ID": distribution})
    monkeypatch.setattr(_container, "find_command", lambda name: tmp_path / name if name in managers else None)

    def fake_probe(program: str, args: list[str], *_rest: object) -> RunResult:
        assert Path(program).name == "apt-cache"
        assert args == ["policy", "docker.io"]
        return result(f"  Candidate: {candidate}\n")

    monkeypatch.setattr(_container, "run_command", fake_probe)
    steps = _container.container_prerequisites()
    docker, devcontainer = steps
    assert docker.tool == "docker"
    assert docker.command == expected
    assert docker.owner_only
    assert devcontainer.command is None
    assert devcontainer.owner_only
    assert "Node.js" in devcontainer.hint
    with pytest.raises(SecurityError) as error:
        _container.apply_prerequisites(steps)
    assert str(error.value) == docker.hint


@pytest.fixture
def tools_on_path(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> set[str]:
    commands = {"docker", "npm"}
    monkeypatch.setenv("DOCKER_HOST", "unix:///fixture.sock")
    monkeypatch.delenv("DOCKER_CONTEXT", raising=False)
    monkeypatch.setattr(_container, "find_command", lambda name: tmp_path / name if name in commands else None)
    return commands


@pytest.mark.parametrize("status", ["installed", "failed", "still missing"])
def test_apply_runs_the_approved_installer_and_checks_the_result(tools_on_path: set[str], monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str], status: str) -> None:
    docker_calls: list[list[str]] = []

    def fake_check(_program: str, args: list[str], *_rest: object) -> RunResult:
        docker_calls.append(args)
        return result("fixture-engine")

    def fake_install(program: str, args: list[str], *_rest: object) -> RunResult:
        assert Path(program).name == "npm"
        assert args == ["install", "-g", "@devcontainers/cli"]
        if status == "installed":
            tools_on_path.add("devcontainer")
        return RunResult(exit_code=7 if status == "failed" else 0, output="", error="fixture detail that must stay private", timed_out=False)

    monkeypatch.setattr(_contained, "run_command", fake_check)
    monkeypatch.setattr(_container, "run_command", fake_install)
    steps = _container.container_prerequisites()
    assert [step.command for step in steps] == [["npm", "install", "-g", "@devcontainers/cli"]]
    assert len(docker_calls) == 1
    if status == "installed":
        _container.apply_prerequisites(steps)
        assert docker_calls[-2:] == [["--host", "unix:///fixture.sock", "info", "--format", "{{.ID}}"], ["--version"]]
        _container.apply_prerequisites(steps)
        assert "skip: devcontainer (already done)" in capsys.readouterr().out
    else:
        reason = "Could not install" if status == "failed" else "devcontainer is still missing"
        with pytest.raises(SecurityError, match=reason) as error:
            _container.apply_prerequisites(steps)
        assert "fixture detail" not in str(error.value)


@pytest.mark.parametrize("problem", ["remote", "ambiguous", "stopped", "bad-cli", "changed"])
def test_existing_tools_are_never_offered_for_reinstall(tools_on_path: set[str], monkeypatch: pytest.MonkeyPatch, problem: str) -> None:
    tools_on_path.add("devcontainer")

    def fake_check(_program: str, args: list[str], *_rest: object) -> RunResult:
        if args == ["--version"]:
            return result(code=int(problem == "bad-cli"))
        return result("fixture-engine", code=int(problem == "stopped"))

    monkeypatch.setattr(_contained, "run_command", fake_check)
    if problem == "changed":
        assert _container.container_prerequisites() == []
        tools_on_path.remove("devcontainer")
        with pytest.raises(SecurityError, match="preview add again"):
            _container.apply_prerequisites([])
        return
    if problem == "remote":
        monkeypatch.setenv("DOCKER_HOST", "ssh://worker.invalid")
    elif problem == "ambiguous":
        monkeypatch.setenv("DOCKER_CONTEXT", "other")
    messages = {"remote": "select a local Docker context", "ambiguous": "unambiguous", "stopped": "start Docker", "bad-cli": "repair it"}
    with pytest.raises(SecurityError, match=messages[problem]):
        _container.container_prerequisites()


def test_profile_refuses_another_accounts_folder(tmp_path: Path) -> None:
    recorded = account(tmp_path, "claude")
    bind(tmp_path, recorded)
    agent = account(tmp_path, folder=Path(recorded.config_dir))
    with pytest.raises(SecurityError, match="shares its folder with account"):
        _container.prepare_container_profile(tmp_path, agent)


@pytest.mark.parametrize("target", ["config.toml", "auth.json"])
def test_refuses_links_before_preparing_or_mounting(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str], target: str) -> None:
    agent = account(tmp_path)
    folder = Path(agent.config_dir)
    folder.mkdir(parents=True)
    source = tmp_path / "outside"
    source.mkdir()
    try:
        (folder / target).symlink_to(source, target_is_directory=True)
    except OSError:
        if sys.platform != "win32":
            raise
        _winapi.CreateJunction(str(source), str(folder / target))
    if target == "config.toml":
        with pytest.raises(SecurityError, match=r"config\.toml is linked\. Replace the link with a regular file\."):
            _container.prepare_container_profile(tmp_path, agent)

    def no_docker(_name: str) -> Path:
        pytest.fail("sign-in looked for Docker despite the unsafe profile")

    bind(tmp_path, agent)
    monkeypatch.setattr(_contained, "find_command", no_docker)
    assert _container.container_signin(tmp_path, agent.id) == 1
    assert "linked" in capsys.readouterr().err


@pytest.mark.integration
def test_approved_npm_process_puts_devcontainer_on_path(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    binaries = tmp_path / "bin"
    binaries.mkdir()
    script = tmp_path / "prerequisite.py"
    script.write_text(
        """import json
import os
import shutil
import sys
from pathlib import Path
from subprocess import CompletedProcess
from types import SimpleNamespace

tool, *args = sys.argv[1:]
root = Path(os.environ["FAKE_STATE"])
if tool == "npm":
    (root / "install.json").write_text(json.dumps(args), encoding="utf-8")
    program = next((root / "bin").glob("docker*"))
    shutil.copy2(program, program.with_stem("devcontainer"))
elif args == ["--version"]:
    print("fixture-version")
else:
    assert args == ["--host", "unix:///fixture.sock", "info", "--format", "{{.ID}}"]
    print("fixture-engine")
""",
        encoding="utf-8",
    )
    for name in ["docker", "npm"]:
        _script(binaries, name, script, tmp_path)
    only_on_path(monkeypatch, binaries)
    monkeypatch.setenv("DOCKER_HOST", "unix:///fixture.sock")
    monkeypatch.delenv("DOCKER_CONTEXT", raising=False)

    steps = _container.container_prerequisites()
    assert not (tmp_path / "install.json").exists()
    _container.apply_prerequisites(steps)
    assert json.loads((tmp_path / "install.json").read_text(encoding="utf-8")) == ["install", "-g", "@devcontainers/cli"]
    assert _container.container_prerequisites() == []


@pytest.mark.integration
@pytest.mark.parametrize("malformed_env", [False, True])
def test_stock_signin_process_uses_one_mount_and_leaves_a_login_file(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str], malformed_env: bool) -> None:
    docker = Containers(tmp_path / "docker")
    docker.on_path(monkeypatch)
    agent = account(tmp_path).model_copy(update={"worker": "container:analysis"})
    folder = _container.prepare_container_profile(tmp_path, agent)
    bind(tmp_path, agent)
    if malformed_env:
        docker.set_image(Env=["without-equals"])
        assert _container.container_signin(tmp_path, agent.id) == 1
        assert "Could not verify the Legion member image; check the base requirements." in capsys.readouterr().err
        assert not any("--tty" in call for call in docker.calls())
        return
    assert _container.container_signin(tmp_path, agent.id) == 0
    (command,) = [call for call in docker.calls() if "--tty" in call]
    assert command.count("--mount") == 1
    assert command[command.index("--mount") + 1] == f"type=bind,source={folder},target=/member/account,bind-recursive=disabled"
    assert command[command.index("--user") + 1] == "member"
    assert all(flag in command for flag in ["--rm", "--interactive", "--tty", "CODEX_HOME=/member/account"])
    assert (folder / "auth.json").is_file()
    assert len(docker.builds()) == 3


@pytest.mark.integration
def test_update_with_a_container_account_makes_no_docker_calls(lifecycle: Lifecycle, tmp_path: Path) -> None:
    lifecycle.enable("codex")
    lifecycle.install()
    docker = Containers(tmp_path / "docker")
    (docker.state / "offline").touch()
    _script(lifecycle.bin_dir, "docker", Path(__file__).with_name("docker_fake.py"), docker.state)
    bind(lifecycle.home, account(lifecycle.home))
    lifecycle.publish_update()
    result = lifecycle.invoke("update", "--source", str(lifecycle.source), "--yes")
    assert result.output.splitlines()[-1] == "Legion updated."
    assert not docker.calls()


def test_refuses_an_account_folder_in_a_checkout_below_legion_state(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    # The nearest marker above the working folder is Legion state; the Git checkout is further up.
    repo = tmp_path / "repo"
    (repo / ".git").mkdir(parents=True)
    below = repo / "work"
    (below / ".legion" / "state").mkdir(parents=True)
    inner = below / "src"
    inner.mkdir()
    monkeypatch.chdir(inner)
    agent = account(tmp_path, folder=repo / "profile")
    with pytest.raises(SecurityError, match="overlaps the repository"):
        _container.prepare_container_profile(tmp_path, agent)
