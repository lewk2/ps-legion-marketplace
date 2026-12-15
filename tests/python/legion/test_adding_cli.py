import json
import runpy
import shutil
import subprocess
import sys
import time
from collections.abc import Iterator
from contextlib import contextmanager, redirect_stdout
from datetime import UTC, datetime
from io import StringIO
from pathlib import Path
from subprocess import CompletedProcess
from types import ModuleType
from typing import IO

import psutil
import pytest
import test_tools_index
from click.testing import CliRunner
from conftest import REPO
from dispatch_fakes import reserve
from fake_cli import sample_listing
from legion.core import _lifetime, _plugin, _validate
from legion.core._exchange_archive import EXCHANGE_PROTOCOL
from legion.core._home import create_guardian, run_folder, settings_path
from legion.core._pack import build_member_pack, build_pack, read_pack_sources
from legion.core._run import RunResult
from legion.core._runtime_grants import ContainerEnvironmentError, encode_runtime_grants
from legion.core._settings_models import Agent, PersonalisationSettings, resolve_worker
from legion.core._skill_limits import load_limits
from legion.hook._hook import HookInput
from legion.services.accounts import _launch
from legion.services.accounts._account_command import AccountCommand, account_command
from legion.services.accounts._accounts import get_tool
from legion.services.accounts._remove import remove
from legion.services.channels import _overseer
from legion.services.dispatch import (
    _contained,
    _journal,
    _tool_version,
    wait,
)
from legion.services.dispatch._contained_run import guest_probe_words
from legion.services.dispatch._local_run import LocalRun
from legion.services.dispatch._runner import collect_result
from legion.services.dispatch._security import SecurityError, container_folder
from legion.services.foundry import recipe
from legion.services.lifecycle import _catalog, _lifecycle, _plugins
from legion.services.limits import AccountLimits, bars_lines, check_account
from legion.services.limits._pool import enroll_identity
from legion.services.limits.limit_probes import (
    LimitRow,
    Measurement,
    _shared,
    probe,
)
from legion.services.repository import _repository
from legion.services.runs._entry import run_layout
from legion.services.runs._named_run import MemberCommand, NamedRun
from legion.services.status import status
from legion.services.workers import _container, _remote
from ssh_fake import seed_worker_identity

if sys.platform == "win32":
    import _winapi

generator = test_tools_index.generator

PLUGIN = REPO / "plugins/legion"
FIXTURES = REPO / "tests/fixtures/tools"
CLIENTS = ("claude", "codex", "copilot")
TOKEN = "a" * 32
FOURTH = "fixture"
EXECUTABLE = "sample-cli"
PLACEMENT_ACCOUNT_ID = "legion-fixture-placement-account"
FORMATS = json.loads((FIXTURES / "legion-fixture/formats.json").read_bytes())


def write_settings(home: Path, agent: Agent) -> None:
    path = settings_path(home)
    path.parent.mkdir(parents=True, exist_ok=True)
    settings = PersonalisationSettings.model_validate({"schemaVersion": 1, "agents": [agent], "channels": []})
    path.write_text(settings.model_dump_json(by_alias=True, exclude_none=True), encoding="utf-8")


@pytest.fixture
def client_environment(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    commands = ("codex", EXECUTABLE)
    for name in commands:
        (bin_dir / name).touch()
    monkeypatch.setenv("PATH", str(bin_dir))
    monkeypatch.setattr(shutil, "which", lambda name, **_options: str(bin_dir / name) if name in commands else None)


@pytest.fixture
def packaged_fixture(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, generator: ModuleType) -> Path:
    root = tmp_path / "source"
    plugin = root / "plugins/legion"
    shutil.copytree(PLUGIN, plugin, ignore=shutil.ignore_patterns("__pycache__", ".venv", "dist"))
    for name in ("install.sh", "install.ps1"):
        shutil.copyfile(REPO / name, root / name)
    (root / "tools").mkdir()
    monkeypatch.setattr(generator, "PLUGIN_ROOT", plugin)
    skill = plugin / "skills/legion-fixture"
    shutil.copytree(FIXTURES / skill.name, skill)
    result = CliRunner().invoke(generator.main)
    assert result.exit_code == 0, result.output
    return root


def tree(root: Path) -> dict[str, bytes]:
    return {path.relative_to(root).as_posix(): path.read_bytes() for path in root.rglob("*") if path.is_file() and not {"__pycache__", ".venv", "dist"}.intersection(path.relative_to(root).parts)}


def test_fixture_generation_round_trip(packaged_fixture: Path, generator: ModuleType) -> None:
    plugin = packaged_fixture / "plugins/legion"
    generated = tree(plugin)
    baseline = tree(PLUGIN)
    changed = {name for name in generated.keys() | baseline.keys() if generated.get(name) != baseline.get(name)}
    assert "tools.json" in changed
    assert all(
        name.startswith("skills/legion-fixture/") or name in {"tools.json", "hooks/hooks.json", "hooks/copilot-hooks.json"} or (name.startswith("schemas/") and name.endswith(".schema.json"))
        for name in changed
    )
    assert [entry.id for entry in _catalog.load_catalog(packaged_fixture, "release").tools] == [*CLIENTS, FOURTH]
    runner = CliRunner()
    result = runner.invoke(generator.main)
    assert result.exit_code == 0, result.output
    assert tree(plugin) == generated
    skill = (plugin / "skills/legion-fixture").resolve()
    assert skill.is_relative_to(packaged_fixture.resolve())
    shutil.rmtree(skill)
    result = runner.invoke(generator.main)
    assert result.exit_code == 0, result.output
    assert tree(plugin) == baseline


@pytest.fixture
def sample(packaged_fixture: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Agent:
    skills = packaged_fixture / "plugins/legion/skills"
    installed = PLUGIN / "skills"
    assert (skills / "legion-fixture/tool.json").is_file()
    monkeypatch.setattr(_plugin, "PLUGIN_ROOT", skills.parent)
    monkeypatch.setattr(_validate, "PLUGIN_ROOT", skills.parent)

    def fixture_path(path: Path) -> Path:
        return skills / path.relative_to(installed) if path.is_relative_to(installed) else path

    # Give the runtime's filesystem reads the real generated checkout without changing its package globals.
    is_file, glob, open_file = Path.is_file, Path.glob, Path.open
    monkeypatch.setattr(Path, "is_file", lambda path, *args, **kwargs: is_file(fixture_path(path), *args, **kwargs))
    monkeypatch.setattr(Path, "glob", lambda path, *args, **kwargs: glob(fixture_path(path), *args, **kwargs))
    monkeypatch.setattr(Path, "open", lambda path, *args, **kwargs: open_file(fixture_path(path), *args, **kwargs))
    profile = tmp_path / ".legion/agents/sample"
    profile.mkdir(parents=True)
    monkeypatch.setenv("SAMPLE_HOME", str(profile))
    return Agent.model_validate({"id": "sample", "tool": FOURTH, "configDir": str(profile)})


@pytest.mark.usefixtures("client_environment")
def test_fixture_prepares_local_member(sample: Agent, tmp_path: Path, packaged_fixture: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    layout = run_layout(tmp_path / "local", TOKEN)
    request = {"brief": str(layout.brief), "report": str(layout.report), "worktree": str(layout.repo), "run": str(layout.directory), "model": "sample-model", "resume": None}
    monkeypatch.setattr(sys, "stdin", StringIO(json.dumps(request)))
    output = StringIO()
    with redirect_stdout(output):
        runpy.run_path(str(packaged_fixture / "plugins/legion/skills/legion-fixture/plan.py"), run_name="__main__")
    plan = json.loads(output.getvalue())
    command = account_command(sample, tmp_path)
    assert command.words(plan["args"]) == [str(tmp_path / "bin" / EXECUTABLE), "work", "--brief", str(layout.brief)]
    assert command.environment({})["SAMPLE_HOME"] == sample.config_dir
    assert plan["stdin"] == "none"
    assert plan["fallback"] == f"{layout.report}.txt"


class CapabilityGapError(AssertionError):
    # A specific observed behavior scheduled to change.
    pass


class ReachedProbeError(Exception):
    # Stop at the probe process boundary.
    pass


@contextmanager
def gap(error_type: type[Exception], *messages: str) -> Iterator[None]:
    try:
        yield
    except error_type as error:
        if str(error) not in messages:
            raise
        raise CapabilityGapError(str(error)) from error


def test_catalog(sample: Agent, tmp_path: Path) -> None:
    sources = read_pack_sources(tmp_path, tmp_path, mode="Private")
    for render in (lambda: build_member_pack(sample.tool), lambda: build_pack(sources, tool=sample.tool).text):
        assert "`legion-fixture`" in render()


def test_catalog_renders_the_packaged_tool_in_limits(sample: Agent) -> None:
    report = AccountLimits(account="fixture-sample", tool=sample.tool, running=0, state="current", rows=[LimitRow(window="meter", used="30%")])
    lines = bars_lines([report])
    assert "🟩 sample   ████░ 70" in lines
    assert lines[-1].endswith("🟩 Sample Studio")


@pytest.mark.parametrize("bad_id", ["fixture", "../outside", "missing-skill"])
def test_catalog_refuses_inconsistent_plugin_copy(sample: Agent, packaged_fixture: Path, bad_id: str) -> None:
    index = packaged_fixture / "plugins/legion/tools.json"
    data = json.loads(index.read_bytes())
    data["tools"].append({"id": bad_id})
    index.write_text(json.dumps(data), encoding="utf-8")
    with pytest.raises(ValueError, match="update Legion and restart"):
        build_member_pack(sample.tool)


def test_catalog_refuses_a_linked_skill_folder(sample: Agent, packaged_fixture: Path, tmp_path: Path) -> None:
    skill = packaged_fixture / "plugins/legion/skills/legion-fixture"
    target = skill.rename(tmp_path / "outside-skill")
    try:
        if sys.platform == "win32":
            _winapi.CreateJunction(str(target), str(skill))
        else:
            skill.symlink_to(target, target_is_directory=True)
    except (OSError, NotImplementedError):
        pytest.skip("directory links are unavailable")
    try:
        with pytest.raises(ValueError, match="update Legion and restart"):
            build_member_pack(sample.tool)
    finally:
        if sys.platform == "win32":
            skill.rmdir()
        else:
            skill.unlink()


@pytest.mark.usefixtures("client_environment")
def test_status_and_reader_refuse_an_unlisted_skill(sample: Agent, packaged_fixture: Path, tmp_path: Path) -> None:
    plugin = packaged_fixture / "plugins/legion"
    descriptor = plugin / "skills/legion-fixture/tool.json"
    test_tools_index.edit_json(descriptor, "plugin.defaultConfigDir", "~/.sample")
    assert sample.tool in {entry.tool for entry in status(tmp_path, tmp_path).outlanders}
    index = plugin / "tools.json"
    data = json.loads(index.read_bytes())
    data["tools"] = [entry for entry in data["tools"] if entry["id"] != sample.tool]
    index.write_text(json.dumps(data), encoding="utf-8")
    assert sample.tool not in {entry.tool for entry in status(tmp_path, tmp_path).outlanders}
    descriptor.with_name("limits.py").write_text("raise AssertionError('unlisted reader executed')", encoding="utf-8")
    with pytest.raises(ValueError, match="update Legion and restart"):
        load_limits(sample.tool)


@pytest.mark.usefixtures("client_environment")
def test_eligibility(sample: Agent, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    def read_banner(program: str, words: list[str], *_args: object, **_options: object) -> RunResult:
        assert Path(program) == tmp_path / "bin" / EXECUTABLE
        assert words == ["--version"]
        return RunResult(exit_code=0, output="Sample Studio 1.2.3\n", error="", timed_out=False)

    monkeypatch.setattr(_tool_version, "run_command", read_banner)
    assert _tool_version.host_tool_version(sample.tool) == "1.2.3"


@pytest.mark.parametrize(
    ("leaf", "value"),
    [
        ("command", "../sample-cli"),
        ("install.check", [r"C:\sample-cli", "--version"]),
        ("versionBanner", "Sample Studio"),
        ("versionBanner", "(?P<version>Sample Studio) {version}"),
    ],
)
def test_descriptor_refuses_invalid_executables_and_banners(sample: Agent, packaged_fixture: Path, leaf: str, value: object) -> None:
    descriptor = packaged_fixture / "plugins/legion/skills/legion-fixture/tool.json"
    test_tools_index.edit_json(descriptor, leaf, value)
    with pytest.raises(ValueError, match=leaf.replace(".", r"\.")):
        _validate.load_tool_descriptor(sample.tool)


@pytest.mark.parametrize("proven", [False, True])
def test_container_admission_reads_packaged_placement(sample: Agent, packaged_fixture: Path, tmp_path: Path, proven: bool) -> None:
    if proven:
        descriptor = packaged_fixture / "plugins/legion/skills/legion-fixture/tool.json"
        test_tools_index.edit_json(descriptor, "install.container", True)
    # The definition is deliberately missing so no Docker command can run.
    error = "devcontainer" if proven else "does not run in a container"
    with pytest.raises(SecurityError, match=error):
        _contained.preflight(tmp_path / "missing", home=tmp_path, tool=sample.tool)


@pytest.mark.usefixtures("client_environment")
def test_account_add_refuses_ineligible_placements(sample: Agent, tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    for placement, reason in (("container", "does not run in a container"), ("build-box", "Sample Studio does not run on SSH workers")):
        assert _lifecycle.add_account(tmp_path, sample.tool, PLACEMENT_ACCOUNT_ID, placement, yes=False, source=None) == 1
        assert reason in capsys.readouterr().err
    assert not settings_path(tmp_path).exists()


@pytest.mark.usefixtures("client_environment", "sample")
def test_account_add_refuses_a_roster_tool_without_evidence_for_the_worker(packaged_fixture: Path, tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    descriptor = packaged_fixture / "plugins/legion/skills/legion-claude/tool.json"
    test_tools_index.edit_json(descriptor, "install.sshSystems", ["windows"])
    path = settings_path(tmp_path)
    path.parent.mkdir(parents=True)
    settings = {"schemaVersion": 1, "agents": [], "workers": [{"id": "build-box", "os": "linux", "identity": TOKEN}], "channels": []}
    path.write_text(json.dumps(settings), encoding="utf-8")

    assert _lifecycle.add_account(tmp_path, "claude", PLACEMENT_ACCOUNT_ID, "build-box", yes=False, source=None) == 1
    assert "Claude Code does not support SSH workers running linux; its skill lists: windows." in capsys.readouterr().err
    assert json.loads(path.read_bytes()) == settings


@pytest.mark.parametrize(
    ("tool", "ssh_evidence", "reason"), [("fixture", ["linux"], "does not run on SSH workers"), ("claude", ["windows"], "does not support SSH workers running linux"), ("claude", ["linux"], "")]
)
def test_settings_intersect_ssh_evidence_with_the_protocol_roster(sample: Agent, packaged_fixture: Path, tool: str, ssh_evidence: list[str], reason: str) -> None:
    descriptor = packaged_fixture / f"plugins/legion/skills/legion-{tool}/tool.json"
    test_tools_index.edit_json(descriptor, "install.sshSystems", ssh_evidence)
    if tool == FOURTH:
        test_tools_index.edit_json(descriptor, "install.container", True)
    settings = {
        "schemaVersion": 1,
        "agents": [{"id": sample.id, "tool": tool, "worker": "build-box"}],
        "workers": [{"id": "build-box", "os": "linux", "identity": TOKEN}],
        "channels": [],
    }
    issues = _validate.validate_text("personalisation", json.dumps(settings))
    assert (len(issues) == 1 and reason in issues[0]) if reason else issues == []


@pytest.mark.parametrize("tool", [FOURTH, "codex"])
@pytest.mark.usefixtures("client_environment")
def test_isolation(tool: str, sample: Agent, packaged_fixture: Path, tmp_path: Path) -> None:
    descriptor = packaged_fixture / "plugins/legion/skills/legion-fixture/tool.json"
    test_tools_index.edit_json(descriptor, "identityEnvironment.reserved", ["SAMPLE_RESERVED"])
    test_tools_index.edit_json(descriptor, "identityEnvironment.clearOnLaunch", ["SAMPLE_PARENT"])
    command = account_command(sample.model_copy(update={"tool": tool}), tmp_path)
    environment = command.environment({"SaMpLe_LoGiN_OLD": "decoy", "sample_reserved": "decoy", "sample_parent": "decoy", "KEEP": "yes"})
    assert environment["KEEP"] == "yes"
    assert not {"sample_reserved", "sample_parent"} & environment.keys()
    if tool == FOURTH:
        assert "SaMpLe_LoGiN_OLD" not in environment
        assert Path(environment["SAMPLE_LOGIN_DIR"]).is_dir()
        assert command.program.name == EXECUTABLE
    else:
        assert environment["SaMpLe_LoGiN_OLD"] == "decoy"


@pytest.mark.usefixtures("client_environment", "sample")
def test_worker_signin_uses_only_the_selected_profile(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    profile = tmp_path / ".legion/agents/sample-worker-account"
    profile.mkdir(parents=True)
    account = Agent.model_validate({"id": profile.name, "tool": "codex", "configDir": str(profile)})
    write_settings(tmp_path, account)
    identity = seed_worker_identity(tmp_path)
    monkeypatch.setattr(_lifetime, "administrator", lambda: False)
    monkeypatch.setenv("sAmPlE_lOgIn_OlD", "decoy")
    monkeypatch.setenv("cOdEx_ThReAd_Id", "decoy")
    monkeypatch.setenv("SAMPLE_KEEP", "yes")

    def sign_in(words: list[str], *, env: dict[str, str], **_options: object) -> CompletedProcess[str]:
        assert words[-2:] == ["login", "--device-auth"]
        assert env["CODEX_HOME"] == str(profile)
        assert env["SAMPLE_KEEP"] == "yes"
        assert "CODEX_THREAD_ID" not in {key.upper() for key in env}
        assert {key.upper(): value for key, value in env.items()}["SAMPLE_LOGIN_OLD"] == "decoy"
        return CompletedProcess(words, 0)

    monkeypatch.setattr(subprocess, "run", sign_in)
    assert _remote.main(["signin", str(EXCHANGE_PROTOCOL), identity, account.id], home=tmp_path) == 0


@pytest.mark.usefixtures("sample")
def test_runtime_grants_reserve_names_from_every_skill(packaged_fixture: Path) -> None:
    descriptor = packaged_fixture / "plugins/legion/skills/legion-fixture/tool.json"
    test_tools_index.edit_json(descriptor, "identityEnvironment.reserved", ["SAMPLE_RESERVED"])
    for name in ("Sample_Reserved", "Sample_Login_Dir", "Sample_Home", "Disable_Telemetry"):
        with pytest.raises(ContainerEnvironmentError, match="reserved for launch controls"):
            encode_runtime_grants({name: "fixture"})
    grants: dict[str, str] = dict.fromkeys(("SAMPLE_LOGIN_OLD", "GH_TOKEN", "GITHUB_TOKEN", "OPENAI_API_KEY", "ANTHROPIC_API_KEY"), "fixture")
    assert json.loads(encode_runtime_grants(grants)) == grants


@pytest.mark.parametrize("relative", ["profiles", "profiles/fixture", "profiles/fixture/child", "unrelated"])
@pytest.mark.usefixtures("sample")
def test_container_mount_checks_every_skills_protected_directory(packaged_fixture: Path, tmp_path: Path, relative: str) -> None:
    descriptor = packaged_fixture / "plugins/legion/skills/legion-fixture/tool.json"
    test_tools_index.edit_json(descriptor, "plugin.defaultConfigDir", "~/profiles/fixture")
    folder = tmp_path / relative
    account = Agent.model_validate({"id": "fixture-account", "tool": "codex", "worker": "container", "configDir": str(folder)})
    settings = PersonalisationSettings.model_validate({"schemaVersion": 1, "agents": [account], "channels": []})
    if relative == "unrelated":
        assert container_folder(tmp_path, account, settings) == folder
    else:
        with pytest.raises(SecurityError, match="overlaps a host tool or credential folder"):
            container_folder(tmp_path, account, settings)


@pytest.mark.usefixtures("client_environment", "sample")
def test_version_probe_uses_the_skills_defaults(packaged_fixture: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    descriptor = packaged_fixture / "plugins/legion/skills/legion-fixture/tool.json"
    test_tools_index.edit_json(descriptor, "identityEnvironment.probeDefaults", {"SAMPLE_UPDATE": "off"})
    monkeypatch.setenv("sAmPlE_lOgIn_OlD", "decoy")
    monkeypatch.setattr("tempfile.tempdir", str(tmp_path))

    def run(_program: str, _arguments: list[str], _timeout: int, env: dict[str, str], cwd: Path, **_options: object) -> RunResult:
        assert env["SAMPLE_UPDATE"] == "off"
        assert "SAMPLE_LOGIN_OLD" not in {key.upper() for key in env}
        assert Path(env["SAMPLE_HOME"]) == Path(env["SAMPLE_LOGIN_DIR"]) == Path(env["HOME"]) == cwd
        assert not list(cwd.iterdir())
        return RunResult(exit_code=0, output="Sample Studio 1.2.3", error="", timed_out=False)

    monkeypatch.setattr(_tool_version, "run_command", run)
    assert _tool_version.host_tool_version(FOURTH) == "1.2.3"


@pytest.mark.usefixtures("client_environment")
def test_limit_probe_uses_the_skills_defaults(sample: Agent, packaged_fixture: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    descriptor = packaged_fixture / "plugins/legion/skills/legion-codex/tool.json"
    test_tools_index.edit_json(descriptor, "identityEnvironment.probeDefaults", {"SAMPLE_UPDATE": "off"})
    monkeypatch.setenv("oPeNaI_aPi_KeY", "decoy")
    home = {name: str(tmp_path / name) for name in ("HOME", "USERPROFILE", "APPDATA", "LOCALAPPDATA", "XDG_CONFIG_HOME")}
    for name, value in home.items():
        monkeypatch.setenv(name, value)
    account = sample.model_copy(update={"tool": "codex"})

    def capture(_words: list[str], **options: object) -> None:
        env = options["env"]
        assert isinstance(env, dict)
        assert env["SAMPLE_UPDATE"] == "off"
        assert "OPENAI_API_KEY" not in {key.upper() for key in env}
        assert env["CODEX_HOME"] == account.config_dir
        assert {name: env[name] for name in home} == home
        raise ReachedProbeError

    monkeypatch.setattr(subprocess, "Popen", capture)
    with pytest.raises(ReachedProbeError):
        probe(account.tool, account_command(account, tmp_path), tmp_path, time.monotonic() + 20)


@pytest.mark.usefixtures("sample")
def test_quota_probe_isolates_login_environment_across_tools(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    owner_config = tmp_path / "owner-gh"
    cwd = tmp_path / "probe"
    cwd.mkdir()
    monkeypatch.setenv("GH_CONFIG_DIR", str(owner_config))
    ambient = ("Gh_ToKeN", "gItHuB_tOkEn", "CoPiLoT_AMBIENT", "cLaUdE_cOdE_uSe_BeDrOcK", "oPeNaI_AMBIENT", "sAmPlE_lOgIn_OlD")
    for name in ambient:
        monkeypatch.setenv(name, "fixture")
    command = AccountCommand(tmp_path / "unused", [], {"CLAUDE_CONFIG_DIR": str(tmp_path / "profile")}, get_tool("claude"))

    def capture(_words: list[str], **options: object) -> None:
        env = options["env"]
        assert isinstance(env, dict)
        keys = {name.upper() for name in env}
        assert not keys.intersection(name.upper() for name in ambient)
        assert env["GH_CONFIG_DIR"] == str(cwd)
        assert env["GH_PROMPT_DISABLED"] == "1"
        raise ReachedProbeError

    monkeypatch.setattr(subprocess, "Popen", capture)
    with pytest.raises(ReachedProbeError):
        probe("claude", command, cwd, time.monotonic() + 20)


def test_guest_probe_uses_the_skills_guest_defaults(sample: Agent, packaged_fixture: Path) -> None:
    descriptor = packaged_fixture / "plugins/legion/skills/legion-codex/tool.json"
    test_tools_index.edit_json(descriptor, "identityEnvironment.guestDefaults", {"SAMPLE_GUEST": "isolated"})
    words = guest_probe_words(sample.model_copy(update={"tool": "codex"}), TOKEN, time.monotonic() + 20)
    assert words.count("SAMPLE_GUEST=isolated") == 1


def test_profile(sample: Agent, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    folder = tmp_path / ".legion/agents/legion-fixture-profile-account"
    account = sample.model_copy(update={"id": folder.name, "config_dir": str(folder), "worker": "container"})
    repo = tmp_path / "repo"
    (repo / ".git").mkdir(parents=True)
    monkeypatch.chdir(repo)
    assert _container.prepare_container_profile(tmp_path, account) == folder
    ini = folder / "profile.ini"
    expected = b"[workspace]\nlogin_store=file\n"
    assert ini.read_bytes() == expected
    written = ini.stat().st_mtime_ns
    _container.prepare_container_profile(tmp_path, account)
    assert (ini.read_bytes(), ini.stat().st_mtime_ns) == (expected, written)


def test_refuses_unknown_profile_scope(sample: Agent, packaged_fixture: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    script = packaged_fixture / "plugins/legion/skills/legion-fixture/plan.py"
    script.write_text(script.read_text(encoding="utf-8").replace('PROFILE = ("worker"', 'PROFILE = ("workre"'), encoding="utf-8")
    repo = tmp_path / "repo"
    (repo / ".git").mkdir(parents=True)
    monkeypatch.chdir(repo)
    with pytest.raises(_plugin.PackagedToolsError, match="out of date"):
        _container.prepare_container_profile(tmp_path, sample.model_copy(update={"worker": "container"}))


@pytest.mark.parametrize(("presence_only", "indicator", "accepted"), [(False, "ready", False), (True, "ready", True), (True, "link", False)])
def test_identity(sample: Agent, packaged_fixture: Path, tmp_path: Path, presence_only: bool, indicator: str, accepted: bool) -> None:
    sample = sample.model_copy(update={"id": PLACEMENT_ACCOUNT_ID})
    descriptor = packaged_fixture / "plugins/legion/skills/legion-fixture/tool.json"
    test_tools_index.edit_json(descriptor, "identityEnvironment.localPresenceOnly", presence_only)
    test_tools_index.edit_json(descriptor, "loginFiles", {indicator: "connected"})
    Path(sample.config_dir).joinpath("connected").touch()
    deadlines: list[float] = []

    def quota(deadline: float) -> Measurement:
        deadlines.append(deadline)
        return Measurement(rows=[LimitRow(window="session", used="25%")], observed_at=1.0, blocks={})

    result = check_account(tmp_path, sample, guest_probe=quota)
    assert (result.state, result.reason, len(deadlines)) == (("current", None, 1) if accepted else ("unknown", "sign-in verification failed", 0))


@pytest.mark.parametrize("requires_terminal", [True, False])
def test_container_signin_uses_terminal_policy(
    sample: Agent, packaged_fixture: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str], requires_terminal: bool
) -> None:
    descriptor = packaged_fixture / "plugins/legion/skills/legion-fixture/tool.json"
    test_tools_index.edit_json(descriptor, "install.container", True)
    test_tools_index.edit_json(descriptor, "identityEnvironment.requiresTerminal", requires_terminal)
    sample = sample.model_copy(update={"id": PLACEMENT_ACCOUNT_ID, "worker": "container", "config_dir": str(tmp_path / ".legion/agents" / PLACEMENT_ACCOUNT_ID)})
    write_settings(tmp_path, sample)
    repo = tmp_path / "repo"
    (repo / ".git").mkdir(parents=True)
    monkeypatch.chdir(repo)
    monkeypatch.setattr(sys, "stdin", StringIO())
    assert _container.container_signin(tmp_path, sample.id) == 1
    assert ("your own terminal" if requires_terminal else "account folder is missing") in capsys.readouterr().err


@pytest.mark.parametrize("login", ["match", "changed", "incomplete", "signed out", "timeout", "removed"])
def test_identity_pin_gates_quota(sample: Agent, tmp_path: Path, login: str) -> None:
    sample = sample.model_copy(update={"id": PLACEMENT_ACCOUNT_ID, "worker": "container", "config_dir": str(tmp_path / ".legion/agents" / PLACEMENT_ACCOUNT_ID)})
    write_settings(tmp_path, sample)
    worker = resolve_worker(PersonalisationSettings.model_validate({"schemaVersion": 1, "agents": [sample], "channels": []}), sample.worker)
    assert enroll_identity(tmp_path, sample, worker, ("issuer", "subject"))
    if login == "removed":
        assert remove(tmp_path, sample.id)[0].startswith("Config folder kept")
        write_settings(tmp_path, sample)
    requests: list[tuple[str, float]] = []

    def identity(deadline: float) -> tuple[str, str] | None:
        requests.append(("identity", deadline))
        if login == "timeout":
            raise subprocess.TimeoutExpired(EXECUTABLE, 0)
        if login == "incomplete":
            return ("", "subject")
        return None if login == "signed out" else ("issuer", "alternate" if login == "changed" else "subject")

    def quota(deadline: float) -> Measurement:
        requests.append(("quota", deadline))
        return Measurement(rows=[LimitRow(window="session", used="25%")], observed_at=1.0, blocks={})

    result = check_account(tmp_path, sample, guest_probe=quota, guest_login=identity, worker=worker)
    if login == "match":
        assert result.state == "current"
        assert [name for name, _ in requests] == ["identity", "quota"]
        assert requests[1][1] >= requests[0][1]
    else:
        assert (result.state, result.reason) == ("unknown", "sign-in verification failed")
        assert [name for name, _ in requests] == ["identity"]


@pytest.mark.usefixtures("client_environment")
def test_limits(sample: Agent, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    command = account_command(sample, tmp_path)

    class Meter:
        def receive(self) -> dict[str, object]:
            return {"percent_used": 25}

    @contextmanager
    def open_meter(words: list[str], *_args: object, **_options: object) -> Iterator[Meter]:
        assert words == [str(tmp_path / "bin" / EXECUTABLE), "meter", "--json"]
        yield Meter()

    monkeypatch.setattr(_shared, "open_stdio", open_meter)
    reading = probe(sample.tool, command, tmp_path, time.monotonic() + 20.0)
    assert [(row.window, row.left) for row in reading.rows] == [("meter", "75%")]


@pytest.mark.usefixtures("client_environment")
@pytest.mark.parametrize(
    ("failure", "reason"),
    [(FileNotFoundError("private diagnostic"), "tool missing"), (subprocess.TimeoutExpired(EXECUTABLE, 0), "check timed out")],
)
def test_limit_probe_reports_why_it_could_not_run(sample: Agent, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, failure: Exception, reason: str) -> None:
    def interrupted(*_args: object, **_kwargs: object) -> None:
        raise failure

    monkeypatch.setattr(subprocess, "Popen", interrupted)
    reading = check_account(tmp_path, sample)
    assert (reading.state, reading.reason) == ("unknown", reason)


@pytest.mark.usefixtures("client_environment")
def test_limit_probe_strips_skill_prefixes_for_every_account(sample: Agent, tmp_path: Path) -> None:
    inherited: dict[str, str] = dict.fromkeys(("sAmPlE_pRoBe_value", "claude_code_value", "openai_value", "unrelated"), "fixture")
    for agent in (sample, sample.model_copy(update={"tool": "codex"})):
        command = account_command(agent, tmp_path)
        assert set(command.environment(inherited, probe=tmp_path)) & inherited.keys() == {"unrelated"}
    assert account_command(sample, tmp_path).environment(inherited)["sAmPlE_pRoBe_value"] == "fixture"


def supervise_with_stderr(root: Path, home: Path, monkeypatch: pytest.MonkeyPatch, member: MemberCommand, stderr_bytes: bytes, *, code: int) -> None:
    (root / "repo").mkdir(parents=True)
    (root / "brief.md").touch()
    (root / "staged").write_text("1" * 40, encoding="ascii")
    (root / "launch.json").write_text(
        json.dumps({"args": [], "stdin": False, "mode": "review", "author": ["Fixture", "fixture@example.invalid"]}),
        encoding="utf-8",
    )

    class Finished:
        def poll(self) -> int:
            return code

    @contextmanager
    def own(*_args: object, stderr: IO[bytes], **_kwargs: object) -> Iterator[Finished]:
        stderr.write(stderr_bytes)
        yield Finished()

    monkeypatch.setattr(_lifetime, "own", own)
    monkeypatch.setattr(_lifetime, "end_and_confirm", lambda _process: True)
    NamedRun(root, within=home).supervise(lambda _launch: member)


@pytest.mark.parametrize("eligible", [True, False])
def test_selected_skill_reads_terminal_failure(sample: Agent, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, eligible: bool) -> None:
    root = tmp_path / "run"
    member = MemberCommand(sample.tool, [EXECUTABLE], {}, eligible=eligible)
    supervise_with_stderr(root, tmp_path, monkeypatch, member, b"meter closed until 2099-01-02\n", code=0)
    manifest = json.loads((root / "result/result.json").read_bytes())
    assert manifest["hit"] == (datetime(2099, 1, 2, tzinfo=UTC).isoformat() if eligible else None)


def test_selected_skill_reads_model_failure_at_settlement(sample: Agent, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    stderr = tmp_path / "wt/.legion/temp/member.stderr"
    stderr.parent.mkdir(parents=True)
    assert reserve(
        tmp_path,
        account=sample.id,
        tool=sample.tool,
        model="requested-model",
        launch={"worker": "local", "run_token": TOKEN, "remote": "pending"},
        streams={str(stderr): "stderr.tail"},
    )
    process = psutil.Process()
    assert _journal.claim(tmp_path, "task-1", process.pid, process.create_time())
    member = MemberCommand(sample.tool, [EXECUTABLE], {})
    root = run_folder(tmp_path) / "local" / TOKEN
    supervise_with_stderr(root, tmp_path, monkeypatch, member, b"studio rejected model: private-diagnostic\n", code=1)
    collect_result(tmp_path, "task-1", LocalRun(tmp_path, TOKEN), runner_pid=process.pid)
    waited = wait(tmp_path, "task-1", timeout=0)
    assert waited.code == 1
    assert f"model requested-model is not available for {sample.id}; pick another model" in waited.lines[0]


@pytest.mark.xfail(strict=True, raises=CapabilityGapError, reason="PR 8: select the provider recipe from the packaged skill")
def test_provider(sample: Agent) -> None:
    with gap(KeyError, repr(FOURTH)):
        provider = recipe(sample)
    assert callable(provider.launch)


@pytest.mark.xfail(strict=True, raises=CapabilityGapError, reason="PR 9: recognize the interactive alias declared by the skill")
@pytest.mark.usefixtures("client_environment")
def test_modes(sample: Agent, tmp_path: Path) -> None:
    class ReachedChildError(Exception):
        pass

    def before_start(environment: dict[str, str]) -> None:
        assert environment.get("LEGION_LAUNCH_ID")
        raise ReachedChildError

    with gap(KeyError, repr(FOURTH)), pytest.raises(ReachedChildError):
        _launch.run_account_result(sample, ["studio"], tmp_path, before_start=before_start)


@pytest.mark.xfail(strict=True, raises=CapabilityGapError, reason="PR 10: read the skill's conversation field")
def test_conversation() -> None:
    event = HookInput.from_json(json.dumps(FORMATS["event"]))
    if event.session is None:
        raise CapabilityGapError("the startup reader only sees session_id")
    assert event.session == FORMATS["event"]["room"]


@pytest.mark.xfail(strict=True, raises=CapabilityGapError, reason="PR 11: reopen the exact opaque overseer session")
def test_resume(sample: Agent, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    home = tmp_path
    repo = tmp_path / "repo"
    project = repo / _repository.PROJECT_FILE
    project.parent.mkdir(parents=True)
    project.write_text('{"schemaVersion":1}', encoding="utf-8")
    (repo / _repository.GUARDIAN_FILE).write_text("sample\n", encoding="utf-8")
    create_guardian(home, "sample", "# Sample\n")
    write_settings(home, sample)
    session = FORMATS["event"]["room"]
    _overseer.save_last(repo, home, _overseer.LastLaunch(account=sample.id, guardian="sample", session=session))
    git = shutil.which("git")
    assert git is not None
    subprocess.run([git, "-C", str(repo), "init", "--quiet", "--template="], check=True, timeout=20)
    captured: list[_overseer.Launch] = []

    def start(_repo: Path, launch: _overseer.Launch, **_options: object) -> int:
        captured.append(launch)
        return 0

    monkeypatch.setattr(_overseer, "start_launch", start)
    assert _overseer.run(repo, home, no_channel=True) == 0
    (launch,) = captured
    assert launch.saved is not None
    if launch.saved.session == "" and launch.arguments[:1] == ["studio"]:
        raise CapabilityGapError("the overseer discards the fixture's saved session")
    assert launch.arguments[:2] == ["reopen", session]


@pytest.mark.xfail(strict=True, raises=CapabilityGapError, reason="PR 12: read a nested marketplace listing through the skill")
def test_discovery(sample: Agent, packaged_fixture: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    entry = _catalog.catalog_tool(_catalog.load_catalog(packaged_fixture, "release"), sample.tool)
    installed_folder = Path(sample.config_dir) / "extensions/legion"
    installed_folder.mkdir(parents=True)
    (installed_folder / "plugin.json").write_text('{"name":"legion","version":"1.2.3"}', encoding="utf-8")
    monkeypatch.setenv("FAKE_CLI_MARKETPLACE_CHECKOUT", str(packaged_fixture))

    def listing(program: str, args: list[str], **_options: object) -> RunResult:
        assert Path(program).name == EXECUTABLE
        output = StringIO()
        with redirect_stdout(output):
            code = sample_listing(args)
        return RunResult(exit_code=code, output=output.getvalue(), error="", timed_out=False)

    monkeypatch.setattr(_plugins, "run_command", listing)
    with gap(_plugins.PluginError, "fixture plugin listing returned invalid JSON"):
        installed = _plugins.registered_copy(entry, Path(sample.config_dir))
    assert installed == ("1.2.3", installed_folder)
