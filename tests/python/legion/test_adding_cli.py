import json
import re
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

import anyio
import psutil
import pytest
import test_repository
import test_tools_index
from click.testing import CliRunner
from conftest import REPO
from dispatch_fakes import reserve
from fake_cli import sample_listing
from lease_fakes import register_launch, write_lease
from mcp.shared.memory import create_connected_server_and_client_session
from legion.cli import main
from legion.core import (
    _lifetime,
    _plugin,
    _settings_io,
    _validate,
)
from legion.core._exchange_archive import EXCHANGE_PROTOCOL
from legion.core._home import create_guardian, run_folder, settings_path
from legion.core._lease_record import read_lease
from legion.core._pack import build_member_pack, build_pack, read_pack_sources
from legion.core._run import RunResult
from legion.core._runtime_grants import ContainerEnvironmentError, encode_runtime_grants
from legion.core._settings_models import Agent, PersonalisationSettings, resolve_worker
from legion.core._skill_limits import load_limits
from legion.hook._hook import ORCHESTRATED, mode_text
from legion.hook._turn_end import turn_end
from legion.mcp.server import build
from legion.services.accounts import _accounts, _launch
from legion.services.accounts._account_command import AccountCommand, account_command
from legion.services.accounts._accounts import get_tool
from legion.services.accounts._remove import remove
from legion.services.channels import _overseer
from legion.services.dispatch import (
    DispatchError,
    Request,
    _contained,
    _journal,
    _tool_version,
    start,
    wait,
)
from legion.services.dispatch._admit import fingerprint
from legion.services.dispatch._contained_run import guest_probe_words
from legion.services.dispatch._local_run import LocalRun
from legion.services.dispatch._runner import collect_result
from legion.services.dispatch._security import SecurityError, container_folder
from legion.services.foundry import _discovery
from legion.services.foundry._az import AzAccessToken
from legion.services.installation import _update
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
code_repo_template = test_repository.code_repo_template
rules_repo = test_repository.repo

PLUGIN = REPO / "plugins/legion"
FIXTURES = REPO / "tests/fixtures/tools"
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
    assert {"tools.json", "hooks/sample-hooks.json"} <= changed
    assert all(name.startswith("skills/legion-fixture/") or name in {"tools.json", "hooks/sample-hooks.json"} or (name.startswith("schemas/") and name.endswith(".schema.json")) for name in changed)
    assert [entry.id for entry in _catalog.load_catalog(packaged_fixture, "release").tools] == sorted([*_plugin.packaged_skills(PLUGIN), FOURTH])
    runner = CliRunner()
    result = runner.invoke(generator.main)
    assert result.exit_code == 0, result.output
    assert tree(plugin) == generated
    skill = (plugin / "skills/legion-fixture").resolve()
    assert skill.is_relative_to(packaged_fixture.resolve())
    shutil.rmtree(skill)
    stale = runner.invoke(generator.main, ["--check"])
    assert stale.exit_code == 1
    assert (plugin / "hooks/sample-hooks.json").is_file()
    result = runner.invoke(generator.main)
    assert result.exit_code == 0, result.output
    assert tree(plugin) == baseline


def test_guide() -> None:
    guide = REPO / "docs/adding-a-cli.md"
    assert guide.is_file(), "Publish the Adding a CLI guide"
    contents = guide.read_text(encoding="utf-8")
    assert contents.startswith("# Adding a CLI\n")

    links = re.findall(r"\]\(([^)]+)\)", contents)
    assert links
    for target in links:
        relative, _, fragment = target.partition("#")
        path = guide.parent / relative
        assert path.exists(), f"Broken guide link: {target}"
        if fragment:
            headings = re.findall(r"^#+ (.+)$", path.read_text(encoding="utf-8"), re.MULTILINE)
            assert fragment in {heading.lower().replace(" ", "-") for heading in headings}, f"Broken guide anchor: {target}"
    for name in ("DESIGN.md", "docs/reference.md", "AI.md"):
        page = REPO / name
        links = re.findall(r"\]\(([^)]+)\)", page.read_text(encoding="utf-8"))
        assert any((page.parent / target).resolve() == guide for target in links), f"Missing guide link in {name}"

    schema = json.loads((PLUGIN / "schemas/tool.schema.json").read_bytes())
    field_rows = re.findall(r"^\| ((?:`[\w.]+`(?:, )?)+) \|", contents, re.MULTILINE)
    fields = {field for row in field_rows for field in re.findall(r"`([\w.]+)`", row)}
    assert set(schema["required"]) <= fields

    def has_field(node: dict, parts: list[str]) -> bool:
        if not parts:
            return True
        if "$ref" in node:
            return has_field(schema["$defs"][node["$ref"].split("/")[-1]], parts)
        for keyword in ("anyOf", "oneOf"):
            if keyword in node:
                return any(has_field(branch, parts) for branch in node[keyword])
        field, *rest = parts
        if field in node.get("propertyNames", {}).get("enum", []):
            return has_field(node["additionalProperties"], rest)
        return field in node.get("properties", {}) and has_field(node["properties"][field], rest)

    for field in sorted(fields):
        assert has_field(schema, field.split(".")), f"Unknown descriptor field in the guide: {field}"


@pytest.mark.parametrize(
    ("sample_text", "agents_text", "expected"),
    [
        ("!include AGENTS.md\n", "Owner rules", "AGENTS.md"),
        ("Owner rules", "@STUDIO.md\n", "STUDIO.md"),
        ("!include AGENTS.md\n", "@STUDIO.md\n", None),
        ("See !include AGENTS.md for details.\n", "Owner rules", "AGENTS.md"),
        ("- !include AGENTS.md\n", "Owner rules", "AGENTS.md"),
        ("!include AGENTS.md.bak\n", "Owner rules", None),
        ("```\n!include AGENTS.md\n```", "Owner rules", None),
        ("@AGENTS.md\n", "Owner rules", None),
    ],
)
@pytest.mark.usefixtures("sample")
def test_rules_choice_from_descriptors(rules_repo: Path, sample_text: str, agents_text: str, expected: str | None) -> None:
    repo = rules_repo
    (repo / "STUDIO.md").write_text(sample_text, encoding="utf-8")
    (repo / "AGENTS.md").write_text(agents_text, encoding="utf-8")
    test_repository.git(repo, "add", ".")
    test_repository.git(repo, "commit", "--quiet", "-m", "Rules choice")
    requested = None
    if expected is None:
        with pytest.raises(_repository.RepositoryError, match=r"choose --rules-file: AGENTS\.md, STUDIO\.md"):
            _repository.setup(repo, "shared", None, None)
        assert not (repo / ".legion").exists()
        requested = expected = "STUDIO.md"
    _repository.setup(repo, "shared", None, requested)
    assert f"- Rules file: `{expected}`" in (repo / ".legion/configuration/workflow.md").read_text(encoding="utf-8")
    assert "## legion orchestration" in (repo / expected).read_text(encoding="utf-8")


@pytest.mark.usefixtures("sample")
def test_rules_choice_reads_changed_filename_and_prefix(packaged_fixture: Path, rules_repo: Path) -> None:
    descriptor = packaged_fixture / "plugins/legion/skills/legion-fixture/tool.json"
    test_tools_index.edit_json(descriptor, "hooks.rulesFile", "WORKBENCH.md")
    test_tools_index.edit_json(descriptor, "hooks.importPrefix", "include: ")
    (rules_repo / "WORKBENCH.md").write_text("include: AGENTS.md\n", encoding="utf-8")
    (rules_repo / "STUDIO.md").write_text("Old rules\n", encoding="utf-8")
    _repository.setup(rules_repo, "shared", None, None)
    assert "## legion orchestration" in (rules_repo / "AGENTS.md").read_text(encoding="utf-8")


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


class ReachedProbeError(Exception):
    # Stop at the probe process boundary.
    pass


def test_catalog(sample: Agent, tmp_path: Path) -> None:
    sources = read_pack_sources(tmp_path, tmp_path, mode="Private")
    for render in (lambda: build_member_pack(sample.tool), lambda: build_pack(sources, tool=sample.tool).text):
        assert "`legion-fixture`" in render()


def test_catalog_renders_the_packaged_tool_in_limits(sample: Agent) -> None:
    report = AccountLimits(account="fixture-sample", tool=sample.tool, running=0, state="current", rows=[LimitRow(window="meter", used="30%")])
    lines = bars_lines([report])
    assert "🟩 sample   ████░ 70" in lines
    assert "🟩 Sample Studio" in lines[-1].split(" · ")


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
    with pytest.raises(ValueError, match=r"fixture.*run legion update"):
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


@pytest.mark.parametrize("preferred", ["studio", "workbench"])
@pytest.mark.usefixtures("client_environment", "sample")
def test_provider(packaged_fixture: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, preferred: str) -> None:
    descriptor = packaged_fixture / "plugins/legion/skills/legion-fixture/tool.json"
    test_tools_index.edit_json(descriptor, "foundry.aliases", ["studio", "workbench"])
    test_tools_index.edit_json(descriptor, "foundry.preferredToken", preferred)
    deployments = [_discovery.DiscoveredDeployment(name=f"sample-{alias}-1", model=f"sample/{alias}") for alias in ("studio", "workbench")]
    monkeypatch.setattr(_discovery, "discover", lambda *_args: _discovery.FoundryDiscovery(source="management", error="", deployments=deployments))
    endpoint = "https://example-resource.cognitiveservices.azure.com"
    account = "fixture-provider-account"
    _accounts.add_foundry(tmp_path, account, FOURTH, endpoint, [], None, None, True, False)
    [agent] = _settings_io.load(tmp_path).agents
    assert agent.provider is not None
    assert agent.provider.default == f"sample-{preferred}-1"
    command = account_command(agent, tmp_path, token_check=lambda: AzAccessToken.model_validate({"accessToken": "fixture"}))
    assert command.environment({})["SAMPLE_DEPLOYMENT"] == f"sample-{preferred}-1"


@pytest.mark.usefixtures("sample")
def test_foundry_descriptor_without_recipe_is_refused(packaged_fixture: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    plan = packaged_fixture / "plugins/legion/skills/legion-fixture/plan.py"
    plan.write_text("", encoding="utf-8")
    monkeypatch.setattr(_discovery, "discover", lambda *_args: pytest.fail("Azure discovery ran"))
    result = CliRunner().invoke(
        main, ["--home", str(tmp_path), "account", "add", FOURTH, "fixture-provider-account", "--provider", "foundry", "--endpoint", "https://example-resource.cognitiveservices.azure.com", "--list"]
    )
    assert result.exit_code == 1
    assert result.output.strip() == "tool 'fixture' does not support Foundry"


@pytest.mark.parametrize(("arguments", "eligible"), [(["studio"], True), (["unknown-mode"], False), (["studio", "--batch"], False)])
@pytest.mark.usefixtures("client_environment")
def test_modes(sample: Agent, tmp_path: Path, arguments: list[str], eligible: bool) -> None:
    class ReachedChildError(Exception):
        pass

    launch_id = "a" * 32
    receipt = tmp_path / ".legion/run" / f"{launch_id}.launch"

    def before_start(environment: dict[str, str]) -> None:
        assert environment.get("LEGION_LAUNCH_ID") == (launch_id if eligible else None)
        assert receipt.is_file() == eligible
        raise ReachedChildError

    with pytest.raises(ReachedChildError):
        _launch.run_account_result(sample, arguments, tmp_path, environment={"LEGION_LAUNCH_ID": "inherited"}, launch_id=launch_id, before_start=before_start)


def test_conversation(sample: Agent, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, packaged_fixture: Path) -> None:
    repo = tmp_path / "repo"
    (repo / ".git").mkdir(parents=True)
    (repo / ".legion/state").mkdir(parents=True)
    (repo / ".legion/state/handoff.md").touch()
    launch = register_launch(tmp_path, sample.tool, sample.id, repo=repo)
    event = {"cwd": str(repo), "stop_hook_active": False, **FORMATS["event"]}
    hooks = json.loads((packaged_fixture / "plugins/legion/hooks/sample-hooks.json").read_bytes())
    assert hooks["hooks"][event["hook_event_name"]][0]["command"] == [
        "uv",
        "run",
        "--no-project",
        "--no-python-downloads",
        "--offline",
        "--python",
        ">=3.12",
        "${SAMPLE_EXTENSION_ROOT}/hooks/session_start.py",
        "--format",
        "text",
    ]
    write_lease(repo, tool=sample.tool, account=sample.id, launchId=launch, session=event["room"])
    environment = {"LEGION_HOME": str(tmp_path), "LEGION_LAUNCH_ID": launch, "SAMPLE_ROOM": event["room"]}
    assert mode_text(repo, environment, event).startswith("legion: read ")
    assert mode_text(repo, environment, {"session_id": event["room"]}).startswith(ORCHESTRATED)

    monkeypatch.setattr(psutil.Process, "create_time", lambda _: time.time())
    notes = settings_path(tmp_path).with_name("notes.md")
    notes.parent.mkdir(parents=True, exist_ok=True)
    notes.write_text("# Changed notes\n", encoding="utf-8")
    for invalid in ({"room": "different"}, {"room": None}, {"hook_event_name": "unrelated"}, {"stop_hook_active": None}):
        assert json.loads(turn_end(json.dumps(event | invalid), tmp_path, environment)) == {}
    assert json.loads(turn_end(json.dumps(event), tmp_path, environment))["decision"] == "block"


def test_lease_uses_the_skill_environment(sample: Agent, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("LEGION_HOME", str(tmp_path))
    monkeypatch.setenv("LEGION_LAUNCH_ID", register_launch(tmp_path, sample.tool, sample.id))
    monkeypatch.setenv("CODEX_THREAD_ID", "unrelated")
    take = ["lease", "take", "--repo", str(tmp_path)]
    assert CliRunner().invoke(main, take).exit_code == 1
    monkeypatch.setenv("SAMPLE_ROOM", "room:blue/17")
    assert CliRunner().invoke(main, take).exit_code == 0
    lease = read_lease(tmp_path)
    assert lease is not None
    assert lease.session == "room:blue/17"


def test_dispatch_mcp_uses_only_the_skill_request_metadata(sample: Agent, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    repo = tmp_path / "repo"
    (repo / ".git").mkdir(parents=True)
    project = repo / _repository.PROJECT_FILE
    project.parent.mkdir(parents=True)
    project.write_text('{"schemaVersion":1}', encoding="utf-8")
    write_settings(tmp_path, sample)
    launch = register_launch(tmp_path, sample.tool, sample.id, repo=repo)
    write_lease(repo, tool=sample.tool, account=sample.id, launchId=launch, session="room:blue/17")
    monkeypatch.setenv("LEGION_LAUNCH_ID", launch)
    monkeypatch.setenv("SAMPLE_ROOM", "room:blue/17")
    assert reserve(tmp_path, "existing", repo=repo)

    async def check() -> None:
        async with create_connected_server_and_client_session(build(tmp_path)) as session:
            dispatch = {
                "id": "new",
                "repo": str(repo),
                "worktree": str(repo),
                "account": sample.id,
                "mode": "build",
                "brief": str(repo / "brief.md"),
                "report": str(repo / "report.md"),
                "intent": "Check the requesting conversation.",
            }
            for meta, expected in ((None, "thread of this call is unknown"), ({"threadId": "room:blue/17"}, "thread of this call is unknown"), ({"roomKey": "other"}, "requires the overseer lease")):
                result = await session.call_tool("dispatch", {"request": dispatch}, meta=meta)
                assert result.isError
                assert expected in str(result.content)
            result = await session.call_tool("dispatch_close", {"id": "existing"}, meta={"roomKey": "room:blue/17"})
            assert result.isError
            assert "dispatch existing is still starting" in str(result.content)

    anyio.run(check)


@pytest.mark.parametrize("recorded", [True, False])
def test_resume(sample: Agent, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, recorded: bool) -> None:
    home = tmp_path
    repo = tmp_path / "repo"
    project = repo / _repository.PROJECT_FILE
    project.parent.mkdir(parents=True)
    project.write_text('{"schemaVersion":1}', encoding="utf-8")
    (repo / _repository.GUARDIAN_FILE).write_text("sample\n", encoding="utf-8")
    create_guardian(home, "sample", "# Sample\n")
    write_settings(home, sample)
    session = FORMATS["event"]["room"]
    _overseer.save_last(repo, home, _overseer.LastLaunch(account=sample.id, guardian="sample", session=session if recorded else ""))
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
    assert launch.arguments == (["reopen", session] if recorded else []) + ["studio", "continue as the overseer"]


@pytest.mark.parametrize("reason", ["opaque", "wrong-checkout", "unsettled"])
def test_member_resume_requires_a_settled_uuid_in_the_same_checkout(sample: Agent, tmp_path: Path, reason: str) -> None:
    repo = tmp_path / "repo"
    project = repo / _repository.PROJECT_FILE
    project.parent.mkdir(parents=True)
    project.write_text('{"schemaVersion":1}', encoding="utf-8")
    worktree = tmp_path / "wt"
    worktree.mkdir()
    write_settings(tmp_path, sample)
    prior_worktree = repo if reason == "wrong-checkout" else worktree
    launch = {"worker": "local", "fingerprint": fingerprint(tmp_path, sample), "remote": "pending"}
    assert _journal.reserve(
        tmp_path,
        "first",
        repo=str(repo),
        worktree=str(prior_worktree),
        worktree_key=_overseer.repo_key(prior_worktree),
        brief=str(worktree / "first.md"),
        report=str(worktree / "first-report.md"),
        stdout="",
        log="",
        fallback="",
        temp=str(worktree),
        task="First",
        intent="Record one session.",
        account=sample.id,
        tool=sample.tool,
        model=None,
        mode="build",
        caller="sample",
        launch_id="",
        expected_minutes=None,
        launch=launch,
    )
    process = psutil.Process()
    assert _journal.claim(tmp_path, "first", process.pid, process.create_time())
    session = FORMATS["event"]["room"] if reason == "opaque" else "13131313-1313-1313-1313-131313131313"
    collected = reason != "unsettled"
    assert _journal.finish(tmp_path, "first", process.pid, "done", exit_code=0, session_id=session, settlement_cleanup=collected, result_collected=collected)
    request = Request(
        id="second", repo=repo, worktree=worktree, account=sample.id, mode="build", brief=worktree / "brief.md", report=worktree / "report.md", intent="Reopen the session.", resume="first"
    )
    with pytest.raises(DispatchError, match="cannot resume first"):
        start(tmp_path, request)
    assert _journal.get(tmp_path, "second") is None


@pytest.mark.parametrize(
    ("args", "reply"),
    [
        (["plugin", "marketplace", "list"], {"catalogs": [{"name": "fixture-source"}]}),
        (["plugin", "list"], {"addons": [{"name": "legion", "version": "2.3.4"}]}),
    ],
)
def test_fake_cli_lists_from_the_tools_formats(args: list[str], reply: dict[str, object], tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]) -> None:
    script = Path(__file__).with_name("fake_cli.py")
    formats = tmp_path / "formats.json"
    formats.write_text(
        '{"listings": {"plugin marketplace list": {"catalogs": [{"name": "fixture-source"}]}, "plugin list": {"addons": [{"name": "legion", "version": "2.3.4"}]}}}',
        encoding="utf-8",
    )
    monkeypatch.setenv("FAKE_CLI_LISTING_FORMATS", str(formats))
    monkeypatch.setattr(sys, "argv", [str(script), "quill", *args])

    with pytest.raises(SystemExit) as result:
        runpy.run_path(str(script), run_name="__main__")

    assert result.value.code == 0
    assert json.loads(capsys.readouterr().out) == reply


@pytest.mark.parametrize("fault", ["", "malformed", "unknown", "wrong", "ambiguous", "ambiguous-copy", "linked"])
def test_discovery(sample: Agent, packaged_fixture: Path, monkeypatch: pytest.MonkeyPatch, fault: str) -> None:
    entry = _catalog.catalog_tool(_catalog.load_catalog(packaged_fixture, "release"), sample.tool)
    profile = Path(sample.config_dir)
    installed = profile / "extensions/versioned/legion"
    source = _plugins.Source.resolve(packaged_fixture, "release", True)
    shipped = packaged_fixture / "plugins/legion"
    (shipped / "metadata").mkdir()
    (shipped / "metadata/extension.json").write_text('{"name":"legion","version":"1.2.3"}', encoding="utf-8")
    monkeypatch.setenv("FAKE_CLI_MARKETPLACE_CHECKOUT", str(packaged_fixture))
    registered = bool(fault)

    def listing(program: str, args: list[str], **_options: object) -> RunResult:
        nonlocal registered
        assert Path(program).name == EXECUTABLE
        output = StringIO()
        if args == ["source", "add", packaged_fixture.as_posix()]:
            registered = True
        elif args == ["extension", "get", "legion"]:
            shutil.copytree(shipped, installed)
        elif args == ["extension", "drop", "legion"]:
            shutil.rmtree(installed)
        elif args == ["source", "drop", "ps-legion-marketplace"]:
            registered = False
        elif registered and (args[0] == "source" or fault == "linked" or installed.is_dir()):
            with redirect_stdout(output):
                assert sample_listing(args) == 0
            data = json.loads(output.getvalue())
            if args[0] == "source":
                (row,) = data["workspace"]["marketplaces"]
                invalid = {
                    "malformed": {},
                    "unknown": [{"name": row["name"]}],
                    "wrong": [{**row, "source": "sample/other"}],
                    "ambiguous": [row, row],
                }
                data["workspace"]["marketplaces"] = invalid.get(fault, [row])
            elif not fault:
                data["workspace"]["extensions"][0]["version"] = json.loads((installed / "metadata/extension.json").read_bytes())["version"]
            return RunResult(exit_code=0, output=json.dumps(data), error="", timed_out=False)
        else:
            key = "marketplaces" if args[0] == "source" else "extensions"
            output.write(json.dumps({"workspace": {key: []}}))
        return RunResult(exit_code=0, output=output.getvalue(), error="", timed_out=False)

    monkeypatch.setattr(_plugins, "run_command", listing)
    if fault:
        if fault == "linked":
            physical = profile / "outside"
            shutil.copytree(shipped, physical / "versioned/legion")
            installed = profile / "extensions"
            if sys.platform == "win32":
                _winapi.CreateJunction(str(physical), str(installed))
            else:
                installed.symlink_to(physical, target_is_directory=True)
        else:
            shutil.copytree(shipped, installed)
        if fault == "ambiguous-copy":
            shutil.copytree(shipped, installed.with_name("duplicate"))
        with pytest.raises(_plugins.PluginError, match={"malformed": "invalid JSON", "ambiguous": "ambiguous", "ambiguous-copy": "ambiguous"}.get(fault, "origin|link")):
            _plugins.registered_copy(entry, profile, source=_plugins.Source("BlackGad/ps-legion-marketplace", "release"))
        return

    lines: list[str] = []
    assert _plugins.install(entry, profile, source, False, lines.append) == (("1.2.3", installed), "installed legion 1.2.3")
    before = tree(installed)
    lines.clear()
    assert _plugins.install(entry, profile, source, False, lines.append) == (("1.2.3", installed), "already done")
    (line,) = lines
    assert line.startswith("skip: legion 1.2.3")
    assert tree(installed) == before

    for manifest in (shipped / "metadata/extension.json", shipped / "plugin.json"):
        manifest.write_text('{"name":"legion","version":"1.2.4"}', encoding="utf-8")
    updated = _plugins.Source.resolve(packaged_fixture, "release", True)
    assert _plugins.install(entry, profile, updated, False, lines.append, updating=True) == (("1.2.4", installed), "1.2.3 -> 1.2.4")


def test_stale_skills_use_descriptor_root_and_manifest(sample: Agent, packaged_fixture: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(_update, "PLUGIN_ROOT", packaged_fixture / "plugins/legion")
    root = tmp_path / "loaded"
    (root / "metadata").mkdir(parents=True)
    (root / "metadata/extension.json").write_text('{"name":"legion","version":"0.0.1"}', encoding="utf-8")
    assert _update.stale_skills(sample.tool, {"SAMPLE_EXTENSION_ROOT": str(root)}) == ("0.0.1", json.loads((packaged_fixture / "plugins/legion/plugin.json").read_bytes())["version"])
    assert _update.stale_skills(sample.tool, {"PLUGIN_ROOT": str(root)}) is None
