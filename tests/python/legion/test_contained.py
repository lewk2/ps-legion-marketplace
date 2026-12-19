import hashlib
import io
import json
import os
import re
import shutil
import sqlite3
import stat
import subprocess
import sys
import tarfile
import time
from collections.abc import Iterator
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime, timedelta
from pathlib import Path

import psutil
import pytest
from click.testing import CliRunner
from container_fakes import FAKE_DOCKER, Containers, _script
from conftest import REPO
from dispatch_fakes import hold_attachment_open, reserve
from launcher_fakes import only_on_path
from ssh_fake import Workers
from test_dispatch import (
    BRIEF_TEXT,
    MEMBER_START_TIMEOUT,
    SESSION,
    DispatchBench,
    codex_metadata,
    git,
)
from test_dispatch import dispatch as dispatch_fixture
from test_lifecycle import Lifecycle
from test_lifecycle import lifecycle as lifecycle_fixture
from test_limits import copilot_quota, copilot_replies

from legion.cli import main
from legion.core import _home, _settings_io, _stop_event
from legion.core._exchange_archive import EXCHANGE_PROTOCOL, INPUT_LAUNCH, INPUT_PACK
from legion.core._pack import build_member_pack
from legion.core._run import hidden_creation_flags
from legion.core._plugin import PLUGIN_ROOT
from legion.services.accounts._launch import run_account_result
from legion.services.accounts._launchers import LauncherError
from legion.services.installation._uv_tool import plugin_version
from legion.core._settings_models import Agent, resolve_worker
from settings_fakes import settings_for
from legion.services.dispatch import (
    DispatchError,
    _attachments,
    _contained,
    _target_git,
    _contained_up,
    _exchange,
    _journal,
    _security,
    close_dispatch as close_run,
    collect as collect_run,
    progress as read_progress,
)
from legion.services.dispatch._security import SecurityError
from legion.services.dispatch._container_base import BaseEngine
from legion.services.dispatch._contained_run import ContainedRun
from legion.services.dispatch._exchange import CollectError
from legion.services.dispatch import container_environments
from legion.services.installation import _uv_tool
from legion.services.limits import limit_reached_line
from legion.services.limits._pool import enroll_identity
from legion.services.workers import _container
from waiting import eventually

if sys.platform == "win32":
    import _winapi

pytestmark = pytest.mark.integration

# The dispatch bench fixture of test_dispatch.py, under the name the tests ask for.
dispatch = dispatch_fixture
lifecycle = lifecycle_fixture
LOGIN = {"claude": ".credentials.json", "codex": "auth.json"}
GUEST_TOKEN = "a" * 32
# Startup runs Git and two detached Python processes before the Docker checks.
CONTAINED_WAIT = "120"


def writer_running(pid: int, written: float) -> bool:
    try:
        return psutil.Process(pid).create_time() <= written
    except psutil.NoSuchProcess:
        return False


def wait_for_guest_file(path: Path) -> None:
    eventually(path.is_file, f"Docker fixture to create {path.name}", timeout=MEMBER_START_TIMEOUT)


# A symlink, or a junction where Windows does not allow symlinks.
def link(path: Path, target: Path) -> None:
    try:
        path.symlink_to(target, target_is_directory=True)
    except OSError:
        if sys.platform != "win32":
            raise
        _winapi.CreateJunction(str(target), str(path))


def write_project(repo: Path, text: str) -> None:
    path = repo / ".legion" / "configuration" / "project.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")


def guest(home: Path, account: str = "claude-g", tool: str = "claude", **options: object) -> Agent:
    folder = home / ".legion" / "agents" / account
    folder.mkdir(parents=True, exist_ok=True)
    (folder / LOGIN.get(tool, "login")).write_text("{}", encoding="utf-8")
    return Agent.model_validate({"id": account, "tool": tool, "configDir": str(folder), "worker": "container", **options})


@pytest.fixture
def containers(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[Containers]:
    fakes = Containers(tmp_path / "fakes")
    fakes.on_path(monkeypatch)
    yield fakes
    home = tmp_path / "home"
    eventually(lambda: not any(pid != os.getpid() for pid in _stop_event.running(home)), "contained workers to unregister")


# --- Project reader ----------------------------------------------------------------------------------------------


def test_missing_project_file_keeps_the_default_schema_version(tmp_path: Path) -> None:
    assert _security.project_settings(tmp_path).schema_version == 1


@pytest.mark.parametrize("text", ['{"schemaVersion": 1, "securityLevel": "standard"}', "{not json", '{"schemaVersion": 2}'])
def test_invalid_project_file_is_refused(tmp_path: Path, text: str) -> None:
    write_project(tmp_path, text)
    with pytest.raises(SecurityError, match=r"project\.json is not valid"):
        _security.project_settings(tmp_path)


def test_linked_project_folder_is_refused(tmp_path: Path) -> None:
    repo, elsewhere = tmp_path / "repo", tmp_path / "elsewhere"
    write_project(elsewhere, '{"schemaVersion": 1}')
    (repo / ".legion").mkdir(parents=True)
    link(repo / ".legion" / "configuration", elsewhere / ".legion" / "configuration")
    with pytest.raises(SecurityError, match="contains a link"):
        _security.project_settings(repo)


# --- Guest accounts ---------------------------------------------------------------------------------------------


def test_designated_account_returns_its_resolved_folder(tmp_path: Path) -> None:
    agent = guest(tmp_path)
    assert _home.same_path(_security.guest_folder(tmp_path, agent, settings_for(agent)), _home.resolve_directory(Path(agent.config_dir)))


def test_codex_account_needs_its_auth_file(tmp_path: Path) -> None:
    agent = guest(tmp_path, "codex-g", "codex")
    assert _security.guest_folder(tmp_path, agent, settings_for(agent))


def test_only_a_container_account_can_supply_a_mount(tmp_path: Path) -> None:
    agent = guest(tmp_path).model_copy(update={"worker": None})
    with pytest.raises(SecurityError, match="not a container account"):
        _security.container_folder(tmp_path, agent, settings_for(agent))


def test_account_without_a_file_backed_login_is_refused(tmp_path: Path) -> None:
    agent = guest(tmp_path)
    folder = Path(agent.config_dir)
    (folder / ".credentials.json").unlink()
    assert _security.container_folder(tmp_path, agent, settings_for(agent)) == folder.resolve()
    with pytest.raises(SecurityError, match="file-backed login"):
        _security.guest_folder(tmp_path, agent, settings_for(agent))


def test_account_folder_may_not_be_the_host_tool_folder(tmp_path: Path) -> None:
    host = tmp_path / ".claude"
    host.mkdir()
    (host / ".credentials.json").write_text("{}", encoding="utf-8")
    agent = Agent.model_validate({"id": "claude-g", "tool": "claude", "configDir": str(host), "worker": "container"})
    with pytest.raises(SecurityError, match="host"):
        _security.guest_folder(tmp_path, agent, settings_for(agent))


@pytest.mark.parametrize("folder", ["", ".legion", ".legion/state", ".legion/configuration", ".ssh", ".aws/profile"])
def test_account_folder_may_not_hold_or_sit_in_owner_data(tmp_path: Path, folder: str) -> None:
    path = tmp_path / folder
    path.mkdir(parents=True, exist_ok=True)
    (path / ".credentials.json").write_text("{}", encoding="utf-8")
    agent = Agent.model_validate({"id": "claude-g", "tool": "claude", "configDir": str(path), "worker": "container"})
    with pytest.raises(SecurityError, match="owner"):
        _security.guest_folder(tmp_path, agent, settings_for(agent))


def test_account_folder_may_not_hold_the_home_above_it(tmp_path: Path) -> None:
    parent = tmp_path.parent
    (parent / ".credentials.json").write_text("{}", encoding="utf-8")
    agent = Agent.model_validate({"id": "claude-g", "tool": "claude", "configDir": str(parent), "worker": "container"})
    try:
        with pytest.raises(SecurityError, match="owner"):
            _security.guest_folder(tmp_path, agent, settings_for(agent))
    finally:
        (parent / ".credentials.json").unlink()


@pytest.mark.parametrize("other", ["same", "inside", "above"])
def test_account_folder_may_not_overlap_another_account(tmp_path: Path, other: str) -> None:
    agent = guest(tmp_path)
    folder = Path(agent.config_dir)
    path = {"same": folder, "inside": folder / "nested", "above": folder.parent}[other]
    neighbour = Agent.model_validate({"id": "codex-a", "tool": "codex", "configDir": str(path)})
    with pytest.raises(SecurityError, match="codex-a"):
        _security.guest_folder(tmp_path, agent, settings_for(agent, neighbour))


def test_account_folder_may_not_be_linked(tmp_path: Path) -> None:
    real = tmp_path / "real"
    real.mkdir()
    (real / ".credentials.json").write_text("{}", encoding="utf-8")
    agents = tmp_path / ".legion" / "agents"
    agents.mkdir(parents=True)
    link(agents / "claude-g", real)
    agent = Agent.model_validate({"id": "claude-g", "tool": "claude", "configDir": str(agents / "claude-g"), "worker": "container"})
    with pytest.raises(SecurityError, match="contains a link"):
        _security.guest_folder(tmp_path, agent, settings_for(agent))


def test_alias_of_another_accounts_folder_is_an_overlap(tmp_path: Path) -> None:
    agent = guest(tmp_path)
    alias = tmp_path / "alias"
    link(alias, Path(agent.config_dir))
    neighbour = Agent.model_validate({"id": "claude-b", "tool": "claude", "configDir": str(alias)})
    with pytest.raises(SecurityError, match="claude-b"):
        _security.guest_folder(tmp_path, agent, settings_for(agent, neighbour))


# --- Preflight --------------------------------------------------------------------------------------------------


def test_preflight_builds_and_reports_the_built_image_id_and_endpoint(containers: Containers, tmp_path: Path) -> None:
    home = tmp_path / "home"
    first = _contained.preflight(home=home, tool="codex")
    assert first.image.startswith("sha256:")
    assert first.endpoint == "unix:///var/run/docker.sock"
    assert len(containers.builds()) == 3
    assert all("--iidfile" in build for build in containers.builds())
    # The image is checked by the ID the build returned, never by the tag.
    inspected = [call for call in containers.calls() if "inspect" in call and "image" in call]
    assert any(call[-1] == first.image for call in inspected)
    retag = _contained.docker_command(first.docker, first.endpoint, "image", "tag", first.image, "foreign:retagged")
    assert _contained.run(retag).exit_code == 0
    assert _contained.preflight(home=home, tool="codex").image == first.image
    assert len(containers.builds()) == 3


def test_every_docker_call_uses_the_verified_endpoint(containers: Containers) -> None:
    _contained.preflight(home=containers.state.parent, tool="codex")
    docker_calls = [call for call in containers.calls() if call[0] == "docker" and "context" not in call]
    assert docker_calls
    assert all(call[1:3] == ["--host", "unix:///var/run/docker.sock"] for call in docker_calls)


def test_preflight_never_calls_up(containers: Containers) -> None:
    _contained.preflight(home=containers.state.parent, tool="codex")
    assert not [call for call in containers.calls() if call[0] == "devcontainer" and call[1] == "up"]
    (probe,) = [call for call in containers.calls() if call[3:4] == ["run"]]
    assert probe[-2:] == ["/usr/local/bin/codex", "--version"]


@pytest.mark.parametrize("name", ["docker", "devcontainer"])
def test_preflight_names_the_missing_tool(containers: Containers, name: str) -> None:
    containers.remove(name)
    with pytest.raises(SecurityError, match=name):
        _contained.preflight(home=containers.state.parent, tool="codex")
    assert not containers.builds()


@pytest.mark.parametrize(
    "endpoint",
    ["tcp://203.0.113.5:2375", "ssh://owner@host.invalid", "https://host.invalid", "npipe:////host.invalid/pipe/docker", "npipe://remote-host/pipe/docker_engine", "unix://relative.sock"],
)
def test_preflight_refuses_a_remote_docker_endpoint(containers: Containers, endpoint: str) -> None:
    containers.set_endpoint(endpoint)
    with pytest.raises(SecurityError, match="local"):
        _contained.preflight(home=containers.state.parent, tool="codex")
    assert not containers.builds()


def test_preflight_refuses_a_remote_docker_host_variable(monkeypatch: pytest.MonkeyPatch, containers: Containers) -> None:
    monkeypatch.setenv("DOCKER_HOST", "tcp://203.0.113.5:2375")
    with pytest.raises(SecurityError, match="local"):
        _contained.preflight(home=containers.state.parent, tool="codex")


def test_preflight_refuses_two_docker_selections_at_once(monkeypatch: pytest.MonkeyPatch, containers: Containers) -> None:
    monkeypatch.setenv("DOCKER_HOST", "unix:///var/run/docker.sock")
    monkeypatch.setenv("DOCKER_CONTEXT", "remote")
    with pytest.raises(SecurityError, match="unambiguous"):
        _contained.preflight(home=containers.state.parent, tool="codex")


@pytest.mark.parametrize("endpoint", ["unix:///var/run/docker.sock", "npipe:////./pipe/docker_engine"])
def test_preflight_accepts_local_endpoints(containers: Containers, endpoint: str) -> None:
    containers.set_endpoint(endpoint)
    assert _contained.preflight(home=containers.state.parent, tool="codex").image


def test_failed_build_is_a_refusal(containers: Containers) -> None:
    containers.fail_build()
    with pytest.raises(SecurityError, match="build"):
        _contained.preflight(home=containers.state.parent, tool="codex")


@pytest.mark.parametrize(
    ("config", "reason"),
    [
        ({"User": ""}, "non-root"),
        ({"User": "root"}, "non-root"),
        ({"User": "0:0"}, "non-root"),
        ({"User": "other"}, "member"),
        ({"WorkingDir": "/unexpected"}, "working directory"),
        ({"Healthcheck": {"Test": ["CMD-SHELL", "id"]}}, "health check"),
        ({"Volumes": {"/data": {}}}, "volumes"),
        ({"Entrypoint": ["/bin/sh"]}, "entrypoint"),
        ({"Labels": {"devcontainer.metadata": json.dumps([{"privileged": True}])}}, "privileged"),
        ({"Labels": {"devcontainer.metadata": json.dumps([{"postStartCommand": "id"}])}}, "postStartCommand"),
        ({"Labels": {"devcontainer.metadata": "not json"}}, "metadata"),
    ],
)
def test_image_that_is_not_closed_is_refused(containers: Containers, config: dict[str, object], reason: str) -> None:
    containers.set_image(**config)
    with pytest.raises(SecurityError, match=reason):
        _contained.preflight(home=containers.state.parent, tool="codex")


def copy_definition(tmp_path: Path) -> Path:
    folder = tmp_path / "definition"
    shutil.copytree(_contained.DEFINITION, folder)
    return folder


def test_packaged_definition_has_a_digest_pinned_base_and_a_closed_profile() -> None:
    assert _contained.definition_issues(_contained.DEFINITION) == []


@pytest.mark.parametrize(
    ("key", "value", "reason"),
    [
        ("privileged", True, "privileged"),
        ("initializeCommand", "id", "initializeCommand"),
        ("postCreateCommand", "id", "postCreateCommand"),
        ("mounts", ["source=/,target=/host,type=bind"], "mounts"),
        ("forwardPorts", [80], "forwardPorts"),
        ("features", {"x": {}}, "features"),
        ("dockerComposeFile", "c.yml", "dockerComposeFile"),
        ("capAdd", ["SYS_ADMIN"], "capAdd"),
        ("runArgs", ["--privileged"], "runArgs"),
        ("runArgs", ["--network=host"], "runArgs"),
        ("runArgs", ["--device=/dev/fuse"], "runArgs"),
    ],
)
def test_definition_outside_the_closed_profile_is_refused(tmp_path: Path, key: str, value: object, reason: str) -> None:
    folder = copy_definition(tmp_path)
    path = folder / "devcontainer.json"
    config = json.loads(path.read_text(encoding="utf-8"))
    config[key] = value
    path.write_text(json.dumps(config), encoding="utf-8")
    assert any(reason in issue for issue in _contained.definition_issues(folder))


@pytest.mark.parametrize(
    ("change", "reason"),
    [
        ({"runArgs": []}, "runArgs must hold"),
        ({"runArgs": ["--cap-drop=ALL"]}, "runArgs must hold"),
        ({"runArgs": None}, "runArgs must hold"),
        ({"containerUser": "root"}, "containerUser must name a non-root user"),
        ({"remoteUser": "0"}, "remoteUser must name a non-root user"),
        ({"remoteUser": None}, "remoteUser must name a non-root user"),
        ({"remoteUser": "someone-else"}, "remoteUser must name a non-root user (member)"),
        ({"updateRemoteUserUID": True}, "updateRemoteUserUID must be false"),
        ({"overrideCommand": False}, "overrideCommand must be true"),
    ],
)
def test_definition_missing_a_required_value_is_refused(tmp_path: Path, change: dict[str, object], reason: str) -> None:
    folder = copy_definition(tmp_path)
    path = folder / "devcontainer.json"
    config = {**json.loads(path.read_text(encoding="utf-8")), **change}
    path.write_text(json.dumps({key: value for key, value in config.items() if value is not None}), encoding="utf-8")
    assert any(reason in issue for issue in _contained.definition_issues(folder))


def test_packaged_base_digest_is_not_a_placeholder() -> None:
    assert "sha256:" + "0" * 64 not in (_contained.DEFINITION / "Dockerfile.base").read_text(encoding="utf-8")


@pytest.mark.parametrize("tool", ["claude", "codex", "copilot"])
def test_tool_recipe_overrides_the_base_label_before_creating_intermediate_images(tool: str) -> None:
    recipe = _contained.tool_dockerfile(tool).read_text(encoding="utf-8")
    first_instruction = recipe.split("\nFROM base\n", 1)[1].splitlines()[0]
    assert first_instruction == "LABEL io.legion.container.kind=tool"


def test_copilot_recipe_checks_the_tarball_against_the_release_checksums_without_node() -> None:
    recipe = _contained.tool_dockerfile("copilot").read_text(encoding="utf-8")
    assert "SHA256SUMS.txt" in recipe
    assert "sha256sum -c" in recipe
    assert not {"node", "npm"} & set(re.findall(r"[a-z]+", recipe.lower()))


def test_copilot_image_carries_the_built_version(tmp_path: Path, containers: Containers) -> None:
    image = _contained.preflight(home=tmp_path / "home", tool="copilot")
    labels = json.loads(fake_image_path(containers, image.image).read_bytes())["Config"]["Labels"]
    assert labels["io.legion.container.version"] == "1.2.3"
    assert labels["io.legion.container.tool"] == "copilot"


def test_copilot_image_older_than_the_supported_version_is_refused(tmp_path: Path, containers: Containers) -> None:
    home = tmp_path / "home"
    probe = tmp_path / "version.py"
    probe.write_text('print("GitHub Copilot CLI 1.0.124.")\n', encoding="utf-8")
    _script(containers.bin, "copilot", probe, containers.state)
    refusal = r"Copilot CLI 1\.0\.124 is older than 1\.0\.125; update it and dispatch again"
    with pytest.raises(SecurityError, match=refusal):
        _contained.preflight(home=home, tool="copilot")
    builds = len(containers.builds())
    with pytest.raises(SecurityError, match=refusal):
        _contained.preflight(home=home, tool="copilot")
    assert len(containers.builds()) == builds


def test_refused_copilot_build_keeps_the_usable_cached_image(tmp_path: Path, containers: Containers) -> None:
    home = tmp_path / "home"
    probe = tmp_path / "version.py"
    probe.write_text('from pathlib import Path\nimport os\nprint("GitHub Copilot CLI " + (Path(os.environ["FAKE_STATE"]) / "host-version").read_text() + ".")\n', encoding="utf-8")
    _script(containers.bin, "copilot", probe, containers.state)
    version_file = containers.state / "host-version"
    version_file.write_text("1.0.130", encoding="utf-8")
    cached = _contained.preflight(home=home, tool="copilot")
    version_file.write_text("1.0.124", encoding="utf-8")
    with pytest.raises(SecurityError, match=r"older than 1\.0\.125"):
        _contained.preflight(home=home, tool="copilot")
    assert fake_image_path(containers, cached.image).is_file()
    version_file.write_text("1.0.130", encoding="utf-8")
    assert _contained.preflight(home=home, tool="copilot").image == cached.image


def test_unreadable_copilot_banner_in_the_image_is_the_unreadable_version_refusal(tmp_path: Path, containers: Containers) -> None:
    (containers.state / "version-mismatch").write_text("garbage", encoding="utf-8")
    with pytest.raises(SecurityError, match=r"^cannot read the Copilot CLI version on container; check the installation and dispatch again$"):
        _contained.preflight(home=tmp_path / "home", tool="copilot")


def test_cached_copilot_image_without_its_version_label_is_rebuilt(tmp_path: Path, containers: Containers) -> None:
    home = tmp_path / "home"
    first = _contained.preflight(home=home, tool="copilot")
    path = fake_image_path(containers, first.image)
    metadata = json.loads(path.read_bytes())
    del metadata["Config"]["Labels"]["io.legion.container.version"]
    path.write_text(json.dumps(metadata), encoding="utf-8")
    builds = len(containers.builds())
    second = _contained.preflight(home=home, tool="copilot")
    assert second.image != first.image
    assert len(containers.builds()) > builds


def test_image_carries_the_hooks_and_the_code_they_import() -> None:
    dockerfile = (_contained.DEFINITION / "Dockerfile").read_text(encoding="utf-8")
    for destination in ("/opt/legion/plugin/hooks", "/opt/legion/plugin/plugin.json", "/opt/legion/plugin/tools.json", "/opt/legion/plugin/src/legion"):
        assert f" {destination}\n" in dockerfile + "\n"
    # The hook entry resolves the package beside it exactly as the image lays it out.
    assert "src" in (PLUGIN_ROOT / "hooks" / "session_start.py").read_text(encoding="utf-8")
    assert (_contained.PACKAGE / "hook" / "__init__.py").is_file()
    assert (PLUGIN_ROOT / "hooks" / "hooks.json").is_file()


def test_rendered_keys_are_allowed_only_when_the_runner_names_them() -> None:
    config = {"workspaceMount": "x", "mounts": []}
    assert _contained.profile_issues(config)
    assert not _contained.profile_issues(config, rendered=frozenset({"workspaceMount", "mounts"}))


def test_base_image_without_a_digest_is_refused(tmp_path: Path) -> None:
    folder = copy_definition(tmp_path)
    dockerfile = folder / "Dockerfile.base"
    lines = [line.split("@sha256:")[0] if line.startswith("FROM ") else line for line in dockerfile.read_text(encoding="utf-8").splitlines()]
    dockerfile.write_text("\n".join(lines) + "\n", encoding="utf-8")
    assert any("digest" in issue for issue in _contained.definition_issues(folder))


def test_tampered_definition_stops_preflight_before_any_docker_call(tmp_path: Path, containers: Containers) -> None:
    folder = copy_definition(tmp_path)
    (folder / "devcontainer.json").write_text('{"privileged": true}', encoding="utf-8")
    with pytest.raises(SecurityError, match="privileged"):
        _contained.preflight(folder, home=tmp_path / "home", tool="codex")
    assert containers.calls() == []


@pytest.mark.usefixtures("containers")
def test_changed_definition_builds_a_new_image(tmp_path: Path) -> None:
    first = _contained.preflight(home=tmp_path / "home", tool="codex")
    folder = copy_definition(tmp_path)
    dockerfile = folder / "Dockerfile"
    dockerfile.write_text(dockerfile.read_text(encoding="utf-8") + "\nENV EXTRA=1\n", encoding="utf-8")
    assert _contained.preflight(folder, home=tmp_path / "home", tool="codex").image != first.image


def fake_image_path(docker: Containers, image: str) -> Path:
    return docker.state / "images" / image.replace(":", "-")


def build_fake_descendant(engine: BaseEngine, tmp_path: Path, parent: str, *, tag: str | None = None) -> str:
    dockerfile = tmp_path / "descendant.Dockerfile"
    dockerfile.write_text(f"FROM {parent}\nRUN touch /descendant-marker\n", encoding="utf-8")
    iidfile = tmp_path / "descendant-id"
    options = ["--tag", tag] if tag else []
    result = engine._run(
        "build",
        "--pull=false",
        "--platform",
        engine.platform,
        "--iidfile",
        str(iidfile),
        "--file",
        str(dockerfile),
        *options,
        str(tmp_path),
        env={**engine.env, "DOCKER_BUILDKIT": "0"},
    )
    assert result.exit_code == 0, result.error
    return iidfile.read_text(encoding="ascii")


@pytest.mark.parametrize("warm", [True, False], ids=["warm-lookup", "collection"])
def test_unbound_descendants_of_managed_final_are_ignored(tmp_path: Path, containers: Containers, warm: bool) -> None:
    home = tmp_path / "home"
    old = _contained.preflight(home=home, tool="codex")
    engine = BaseEngine()
    if warm:
        build_fake_descendant(engine, tmp_path, old.image, tag="foreign:descendant")
        assert _contained.preflight(home=home, tool="codex").image == old.image
        return
    dangling = build_fake_descendant(engine, tmp_path, old.image)
    definition = copy_definition(tmp_path)
    (definition / "guest.py").write_text("# revised guest\n", encoding="utf-8")
    assert _contained.preflight(definition, home=home, tool="codex").image != old.image
    assert fake_image_path(containers, dangling).is_file()
    assert not any(call[3:5] == ["image", "rm"] and call[-1] == dangling for call in containers.calls())


def test_default_base_lookup_skips_descendants_with_inherited_labels(tmp_path: Path, containers: Containers) -> None:
    home = tmp_path / "home"
    final = _contained.preflight(home=home, tool="codex")
    metadata = json.loads(fake_image_path(containers, final.image).read_bytes())
    base = metadata["Config"]["Labels"]["io.legion.container.base-id"]
    build_fake_descendant(BaseEngine(), tmp_path, base, tag="foreign:derived-base")

    another_tool = _contained.preflight(home=home, tool="claude")

    metadata = json.loads(fake_image_path(containers, another_tool.image).read_bytes())
    assert metadata["Config"]["Labels"]["io.legion.container.base-id"] == base
    assert len(containers.builds()) == 6


def test_default_base_rebuilds_a_binding_from_before_verified_selection(tmp_path: Path, containers: Containers) -> None:
    home = tmp_path / "home"
    final = _contained.preflight(home=home, tool="codex")
    metadata = json.loads(fake_image_path(containers, final.image).read_bytes())
    base = metadata["Config"]["Labels"]["io.legion.container.base-id"]
    base_path = fake_image_path(containers, base)
    old_base = json.loads(base_path.read_bytes())
    old_definition = hashlib.sha256()
    for field in (b"legion-container-v2", b"Dockerfile", (_contained.DEFINITION / "Dockerfile.base").read_bytes()):
        old_definition.update(len(field).to_bytes(8, "big"))
        old_definition.update(field)
    old_base["Config"]["Labels"]["io.legion.container.definition"] = f"sha256:{old_definition.hexdigest()}"
    base_path.write_text(json.dumps(old_base), encoding="utf-8")

    another_tool = _contained.preflight(home=home, tool="claude")

    metadata = json.loads(fake_image_path(containers, another_tool.image).read_bytes())
    assert metadata["Config"]["Labels"]["io.legion.container.base-id"] != base
    assert base_path.is_file()
    assert len(containers.builds()) == 6


def test_version_updates_collect_only_eligible_older_images(tmp_path: Path, containers: Containers) -> None:
    home = tmp_path / "home"
    version_file = containers.state / "host-version"
    probe = tmp_path / "version.py"
    probe.write_text('import os\nfrom pathlib import Path\nprint("codex-cli " + (Path(os.environ["FAKE_STATE"]) / "host-version").read_text())\n', encoding="utf-8")
    _script(containers.bin, "codex", probe, containers.state)
    version_file.write_text("1.2.3-beta.2", encoding="utf-8")
    old = _contained.preflight(home=home, tool="codex")
    claude = _contained.preflight(home=home, tool="claude")
    assert len(containers.builds()) == 5
    assert any("TOOL_VERSION=1.2.3-beta.2" in call for call in containers.builds())
    old_path = fake_image_path(containers, old.image)
    old_metadata = json.loads(old_path.read_bytes())
    base = old_metadata["Config"]["Labels"]["io.legion.container.base-id"]
    owner = old_metadata["Config"]["Labels"]["io.legion.container.owner"]
    tag_prefix = f"localhost/legion-{owner.removeprefix('sha256:')}:"
    old_tag = tag_prefix + old.image.removeprefix("sha256:")
    assert old_metadata["RepoTags"] == [old_tag]
    engine = BaseEngine()
    protected = []
    for number, running in enumerate((True, False), start=1):
        id = f"sha256:{number:064x}"
        protected.append(id)
        fake_image_path(containers, id).write_text(json.dumps(old_metadata | {"Id": id, "RepoTags": []}), encoding="utf-8")
        assert engine._run("image", "tag", id, tag_prefix + id.removeprefix("sha256:")).exit_code == 0
        (containers.state / f"existing-{number}.container").write_text(json.dumps({"Image": id, "State": {"Running": running}}), encoding="utf-8")
    skipped = []
    for number in (3, 4, 5):
        id = f"sha256:{number:064x}"
        skipped.append(id)
        tags = [tag_prefix + id.removeprefix("sha256:")] if number in (3, 4) else []
        if number == 3:
            tags.append("foreign:keep")
        digests = ["foreign@" + id] if number == 4 else []
        fake_image_path(containers, id).write_text(json.dumps(old_metadata | {"Id": id, "RepoTags": tags, "RepoDigests": digests}), encoding="utf-8")
    version_file.write_text("2.3.4", encoding="utf-8")
    mismatch = containers.state / "version-mismatch"
    mismatch.write_text("2.3.3", encoding="utf-8")
    with pytest.raises(SecurityError, match=r"The image did not verify codex 2\.3\.4"):
        _contained.preflight(home=home, tool="codex")
    assert old_path.is_file()
    mismatch.unlink()
    progress: list[str] = []
    current = _contained.preflight(home=home, tool="codex", progress=progress.append)
    assert current.image != old.image
    assert not old_path.exists()
    assert engine.inspect(old_tag) is None
    assert all(fake_image_path(containers, id).is_file() for id in (base, claude.image, *protected, *skipped))
    assert all(engine.inspect(tag_prefix + id.removeprefix("sha256:")) for id in protected)
    removals = [call for call in containers.calls() if call[3:5] == ["image", "rm"] and call[-1].startswith("sha256:")]
    assert {call[-1] for call in removals} == {old.image, *protected}
    assert all(call[5:-1] == ["--no-prune"] for call in removals)
    assert all(f"Warning: could not remove the older Legion image {id}." in progress for id in protected)
    assert progress[-1] == f"Prepared codex 2.3.4 ({current.image})."


def test_selection_follows_platform_and_rebuilds_missing_derivative(tmp_path: Path, containers: Containers) -> None:
    home = tmp_path / "home"
    amd = _contained.preflight(home=home, tool="codex")
    (containers.state / "engine-arch").write_text("aarch64", encoding="utf-8")
    arm = _contained.preflight(home=home, tool="codex")
    assert arm.image != amd.image
    assert fake_image_path(containers, amd.image).is_file()
    fake_image_path(containers, arm.image).unlink()
    assert _contained.preflight(home=home, tool="codex").image != arm.image
    assert len(containers.builds()) == 8


def test_named_base_is_shared_and_survives_collection(tmp_path: Path, containers: Containers, monkeypatch: pytest.MonkeyPatch) -> None:
    home, repo = tmp_path / "owner", tmp_path / "checkout"
    git(tmp_path, "init", "-q", str(repo))
    monkeypatch.setattr(sys.stdin, "isatty", lambda: True)
    container_environments.lock_environment(home, repo, "analysis", build_secrets=(), runtime_secrets=(), progress=lambda _: None)
    approval = container_environments.load_lock(home, repo, "analysis")
    assert approval is not None
    before = container_environments.lock_path(home, repo, "analysis").read_bytes()
    codex = _contained.preflight(home=home, tool="codex", repo=repo, name="analysis")
    claude = _contained.preflight(home=home, tool="claude", repo=repo, name="analysis")
    revised = copy_definition(tmp_path)
    (revised / "guest.py").write_text("# revised guest\n", encoding="utf-8")
    newer = _contained.preflight(revised, home=home, tool="codex", repo=repo, name="analysis")
    assert newer.image != codex.image
    assert not fake_image_path(containers, codex.image).exists()
    assert fake_image_path(containers, claude.image).exists()
    base = fake_image_path(containers, approval.base_image_id)
    assert base.is_file()
    assert container_environments.lock_path(home, repo, "analysis").read_bytes() == before
    assert len(containers.builds()) == 7
    base.unlink()
    with pytest.raises(container_environments.ContainerEnvironmentError, match="run legion container lock analysis again"):
        _contained.preflight(home=home, tool="codex", repo=repo, name="analysis")
    assert len(containers.builds()) == 7


# --- Admission --------------------------------------------------------------------------------------------------


def configure_guest(bench: DispatchBench, *, tool: str = "claude", worker: str = "container") -> Agent:
    git(bench.repo, "config", "user.name", "Fixture")
    git(bench.repo, "config", "user.email", "fixture@example.invalid")
    settings = _home.settings_path(bench.home)
    data = json.loads(settings.read_text(encoding="utf-8"))
    agent = guest(bench.home, f"{tool}-g", tool, worker=worker)
    data["agents"].append(agent.model_dump(by_alias=True, exclude_none=True))
    settings.write_text(json.dumps(data), encoding="utf-8")
    return agent


def journal_rows(bench: DispatchBench) -> list[tuple[str, dict[str, object]]]:
    with sqlite3.connect(_home.dispatch_journal(bench.home)) as db:
        return [(id, json.loads(launch)) for id, launch in db.execute("SELECT id, launch FROM dispatches ORDER BY requested_at")]


def lock_analysis(dispatch: DispatchBench, monkeypatch: pytest.MonkeyPatch, *runtime_secrets: str, repo: Path | None = None) -> None:
    monkeypatch.setattr(sys.stdin, "isatty", lambda: True)
    repo = dispatch.repo if repo is None else repo
    source = container_environments.source_directory(repo, "analysis")
    source.mkdir(parents=True, exist_ok=True)
    (source / "Dockerfile").write_bytes((_contained.DEFINITION / "Dockerfile.base").read_bytes() + b"\nCOPY input.txt /opt/input.txt\n")
    (source / "input.txt").write_bytes(b"approved contents")
    container_environments.lock_environment(dispatch.home, repo, "analysis", build_secrets=(), runtime_secrets=runtime_secrets, progress=lambda _: None)


def change_guest_selector(dispatch: DispatchBench, account: str, selector: str) -> None:
    path = _home.settings_path(dispatch.home)
    settings = json.loads(path.read_bytes())
    next(agent for agent in settings["agents"] if agent["id"] == account)["worker"] = selector
    path.write_text(json.dumps(settings), encoding="utf-8")


@pytest.mark.parametrize("problem", ["absent", "unlocked", "copy", "engine", "base", "grant", "size"])
def test_named_admission_refuses_without_build_or_reservation(dispatch: DispatchBench, containers: Containers, monkeypatch: pytest.MonkeyPatch, problem: str) -> None:
    account = configure_guest(dispatch, worker="container:analysis")
    relock = "Review analysis and run legion container lock analysis again."
    message = relock
    if problem == "absent":
        another = dispatch.repo.parent / "another"
        git(dispatch.repo.parent, "init", "-q", str(another))
        lock_analysis(dispatch, monkeypatch, repo=another)
        message = "This repository has no container environment analysis."
    else:
        names = ("TASK_TOKEN",) if problem in {"grant", "size"} else ()
        lock_analysis(dispatch, monkeypatch, *names)
        if problem == "unlocked":
            container_environments.lock_path(dispatch.home, dispatch.repo, "analysis").unlink()
        elif problem == "copy":
            (container_environments.source_directory(dispatch.repo, "analysis") / "input.txt").write_bytes(b"changed")
        elif problem == "engine":
            (containers.state / "engine-replaced").touch()
        elif problem == "base":
            record = container_environments.load_lock(dispatch.home, dispatch.repo, "analysis")
            assert record is not None
            fake_image_path(containers, record.base_image_id).unlink()
        elif problem == "grant":
            monkeypatch.delenv("TASK_TOKEN", raising=False)
            message = "Set runtime secret TASK_TOKEN before running analysis."
        elif problem == "size":
            monkeypatch.setenv("TASK_TOKEN", "\u0800" * 22_000)
            message = "Runtime secrets exceed the 64 KiB start limit."
    calls, builds = containers.calls(), containers.builds()
    with pytest.raises(DispatchError) as error:
        dispatch.admit("named", account=account.id)
    assert str(error.value) == message
    assert containers.builds() == builds
    assert not _home.dispatch_journal(dispatch.home).exists()
    if problem in {"absent", "unlocked", "copy", "grant", "size"}:
        assert containers.calls() == calls


@pytest.mark.parametrize("problem", ["account changed", "image lost", "retagged", "retagged legacy row"])
def test_named_runner_keeps_its_admitted_binding(dispatch: DispatchBench, containers: Containers, monkeypatch: pytest.MonkeyPatch, problem: str) -> None:
    account = configure_guest(dispatch, worker="container:analysis")
    lock_analysis(dispatch, monkeypatch)
    dispatch.start("boxed", server=dispatch.fake_server("spawner", f"started {os.getpid()}"), account=account.id)
    recorded = dict(journal_rows(dispatch))["boxed"]
    assert recorded["worker"] == "container:analysis"
    assert "tag" not in recorded
    remove = CliRunner().invoke(main, ["--home", str(dispatch.home), "account", "remove", account.id])
    assert remove.exit_code == 1
    assert f"account {account.id} has container runs to settle: boxed." in remove.output
    if problem == "account changed":
        change_guest_selector(dispatch, account.id, "container:replacement")
        reason = f"account {account.id} changed since dispatch; dispatch again"
    elif problem == "image lost":
        fake_image_path(containers, str(recorded["image"])).unlink()
        reason = "The admitted container image is unavailable. Start a fresh dispatch."
    else:
        lock = container_environments.load_lock(dispatch.home, dispatch.repo, "analysis")
        assert lock is not None
        image = fake_image_path(containers, str(recorded["image"]))
        (handle,) = json.loads(image.read_bytes())["RepoTags"]
        command = _contained.docker_command(Path(str(recorded["docker"])), str(recorded["endpoint"]), "image", "tag", lock.base_image_id, handle)
        assert _contained.run(command).exit_code == 0
        assert handle not in json.loads(image.read_bytes())["RepoTags"]
        assert handle in json.loads(fake_image_path(containers, lock.base_image_id).read_bytes())["RepoTags"]
        if problem == "retagged legacy row":
            with sqlite3.connect(_home.dispatch_journal(dispatch.home)) as db:
                db.execute("UPDATE dispatches SET launch = json_set(launch, '$.tag', ?) WHERE id = ?", ("legion-member:legacy", "boxed"))
        reason = None
    subprocess.run(dispatch.cli("_dispatch-run", "boxed"), capture_output=True, check=False, timeout=120)
    result = dispatch.wait("boxed", CONTAINED_WAIT)
    assert len(containers.builds()) == 3
    assert not list(containers.state.glob("*.container"))
    if reason is None:
        assert result.returncode == 0, result.stdout
        assert (dispatch.temp / "boxed.md").is_file()
    else:
        assert result.returncode == 1, result.stdout
        assert reason in result.stdout
        assert not any("up" in call or "pull" in call or "exec" in call for call in containers.calls())


def test_named_runner_rechecks_selector_after_staging(dispatch: DispatchBench, containers: Containers, monkeypatch: pytest.MonkeyPatch) -> None:
    account = configure_guest(dispatch, worker="container:analysis")
    grant = "FIXTURE_GRANT_TASK"
    lock_analysis(dispatch, monkeypatch, grant)
    monkeypatch.setenv(grant, "fixture")
    hold = containers.state / "hold-stage"
    hold.touch()
    try:
        dispatch.admit("boxed", account=account.id)
        wait_for_guest_file(containers.state / "stage-entered")
        change_guest_selector(dispatch, account.id, "container:replacement")
    finally:
        hold.unlink(missing_ok=True)
    result = dispatch.wait("boxed", CONTAINED_WAIT)
    assert result.returncode == 1, result.stdout
    assert f"account {account.id} changed since dispatch; dispatch again" in result.stdout
    assert not (containers.state / "member.json").exists()
    assert not list(containers.state.glob("*.container"))


def test_named_startup_cannot_replace_an_image_lost_after_inspection(dispatch: DispatchBench, containers: Containers, monkeypatch: pytest.MonkeyPatch) -> None:
    account = configure_guest(dispatch, worker="container:analysis")
    lock_analysis(dispatch, monkeypatch)
    hold = containers.state / "hold-before-create"
    hold.touch()
    try:
        dispatch.admit("boxed", account=account.id)
        wait_for_guest_file(containers.state / "up-entered")
        admitted = dict(journal_rows(dispatch))["boxed"]["image"]
        fake_image_path(containers, str(admitted)).unlink()
    finally:
        hold.unlink(missing_ok=True)
    result = dispatch.wait("boxed", CONTAINED_WAIT)
    assert result.returncode == 1, result.stdout
    assert "did not return a successful startup" in result.stdout
    assert len(containers.builds()) == 3
    assert not any("exec" in call or "pull" in call for call in containers.calls())
    assert not list(containers.state.glob("*.container"))


def test_dispatch_reuses_signin_image_across_processes(dispatch: DispatchBench, containers: Containers, monkeypatch: pytest.MonkeyPatch) -> None:
    first = configure_guest(dispatch, tool="codex")
    second = guest(dispatch.home, "codex-second", "codex")
    settings = _home.settings_path(dispatch.home)
    data = json.loads(settings.read_bytes())
    data["agents"].append(second.model_dump(by_alias=True, exclude_none=True))
    settings.write_text(json.dumps(data), encoding="utf-8")
    with monkeypatch.context() as signin_dir:
        signin_dir.chdir(dispatch.repo.anchor)
        assert _container.container_signin(dispatch.home, first.id) == 0
    (signin,) = [call for call in containers.calls() if "--tty" in call]
    assert "CODEX_HOME=/member/account" in signin
    image = next(word for word in signin if word.startswith("sha256:"))
    retired_source = dispatch.repo / "Dockerfile.legion"
    retired_source.write_text("unapproved", encoding="utf-8")
    retired_lock = settings.parent / "toolchains" / "old.json"
    retired_lock.parent.mkdir()
    retired_lock.write_text("unreadable as JSON", encoding="utf-8")
    (containers.state / "fail-build").touch()
    dispatch.start("boxed", account=second.id)
    assert dispatch.wait("boxed", CONTAINED_WAIT).returncode == 0
    assert dict(journal_rows(dispatch))["boxed"]["image"] == image
    assert retired_source.read_text(encoding="utf-8") == "unapproved"
    assert list(retired_lock.parent.iterdir()) == [retired_lock]
    assert retired_lock.read_text(encoding="utf-8") == "unreadable as JSON"
    assert len(containers.builds()) == 3
    assert sum(call[-1:] == ["--version"] and "run" in call for call in containers.calls()) == 1


def test_standard_dispatch_makes_no_docker_call_and_records_standard(dispatch: DispatchBench, containers: Containers, monkeypatch: pytest.MonkeyPatch) -> None:
    containers.on_path(monkeypatch)
    dispatch.start("plain")
    assert dispatch.wait("plain").returncode == 0
    assert containers.calls() == []
    assert journal_rows(dispatch)[0][1]["worker"] == "local"


def test_one_repository_admits_local_container_and_qualified_ssh_accounts(dispatch: DispatchBench, containers: Containers, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    agent = configure_guest(dispatch)
    path = _home.settings_path(dispatch.home)
    data = json.loads(path.read_text(encoding="utf-8"))
    identity = "a" * 32
    data["workers"] = [{"id": "container", "identity": identity, "os": "linux"}]
    data["agents"].append({"id": "codex-remote", "tool": "codex", "worker": "ssh:container"})
    path.write_text(json.dumps(data), encoding="utf-8")
    write_project(dispatch.repo, '{"schemaVersion": 1}')

    dispatch.start("local")
    assert dispatch.wait("local").returncode == 0
    assert containers.calls() == []

    receipt = dispatch.start("boxed", account="claude-g")
    assert receipt["tool"] == "claude"
    assert receipt["guest_check_pending"] is True
    launch = dict(journal_rows(dispatch))["boxed"]
    assert launch["worker"] == "container"
    assert str(launch["image"]).startswith("sha256:")
    assert len(containers.builds()) == 3
    base, tool, fixed = json.loads((containers.state / "build.json").read_bytes())
    assert "FROM ubuntu:" in base["dockerfile"]
    assert base["files"] == tool["files"] == ["Dockerfile"]
    assert " /tool/claude" in tool["dockerfile"]
    assert "COPY guest.py check.sh" in fixed["dockerfile"]
    assert all(not layer["secret_names"] for layer in (base, tool, fixed))
    assert Path(agent.config_dir).is_dir()
    assert dispatch.wait("boxed", CONTAINED_WAIT).returncode == 0

    workers = Workers(tmp_path)
    hello = {
        "protocol": EXCHANGE_PROTOCOL,
        "os": "linux",
        "root": "/worker/run",
        "identity": identity,
        "version": plugin_version(PLUGIN_ROOT),
        "programs": {"claude": False, "codex": True, "copilot": False, "git": True},
    }
    account = {"state": "ok", "tool": "codex"}
    # Admission succeeds. Refuse the later stage so this case needs no second worker-process fixture.
    worker_script = f"""import json, sys
verb = sys.argv[2]
if verb == "probe":
    raise SystemExit(1)
if verb == "stage":
    sys.stdin.buffer.read()
    raise SystemExit(1)
if verb == "discard":
    print("absent")
else:
    print(json.dumps({hello!r} if verb == "hello" else {account!r}))
"""
    workers.add("container", legion=worker_script)
    monkeypatch.setenv("PATH", os.pathsep.join([str(workers.bin), os.environ["PATH"]]))
    before = containers.calls()
    dispatch.start("remote", account="codex-remote", worktree=second_worktree(dispatch))
    records = dict(journal_rows(dispatch))
    assert records["local"]["worker"] == "local"
    assert records["remote"]["worker"] == "ssh:container"
    assert records["remote"]["identity"] == identity
    assert dispatch.wait("remote").returncode == 1
    remote = data["agents"][-1]
    remote.update(worker="container", configDir=str(dispatch.home / "elsewhere"))
    path.write_text(json.dumps(data), encoding="utf-8")
    collect_run(dispatch.home, "remote")
    assert "remote" not in dict(journal_rows(dispatch))["remote"]
    assert containers.calls() == before


@pytest.mark.parametrize(("limit_id", "model"), [("codex", None), ("chosen-model", "chosen-model")])
def test_contained_checks_the_verified_guest_before_its_member_command(dispatch: DispatchBench, containers: Containers, limit_id: str, model: str | None) -> None:
    agent = configure_guest(dispatch, tool="codex")
    reset = datetime.now(UTC) + timedelta(hours=1)
    codex_metadata(containers.state / "probe.json", 100, reset, limit_id=limit_id)
    receipt = dispatch.start("boxed", account=agent.id, model=model)
    assert receipt["guest_check_pending"] is True
    assert "limits" not in receipt
    result = dispatch.wait("boxed", CONTAINED_WAIT)
    line = limit_reached_line(agent.id, reset)
    assert result.returncode == 1, result.stdout
    assert line in result.stdout
    assert not (dispatch.temp / "boxed.md").exists()
    assert not (containers.state / "member.json").exists()
    assert not (dispatch.home.parent / "probe/calls").exists()
    with sqlite3.connect(_home.dispatch_journal(dispatch.home)) as db:
        assert db.execute("SELECT state, exit_code, session_id, reason FROM dispatches WHERE id = 'boxed'").fetchone() == ("failed", None, None, line)
    calls = containers.calls()
    verify = next(i for i, call in enumerate(calls) if call[3:4] == ["inspect"])
    probe = next(i for i, call in enumerate(calls) if "probe" in call)
    assert verify < probe
    assert calls[probe][3:9] == ["exec", "--interactive", "--user", "member", "--workdir", "/"]
    assert calls[probe][10:12] == ["/usr/bin/env", "-i"]
    assert "CODEX_HOME=/member/account" in calls[probe]
    assert "/usr/local/bin/codex" in calls[probe]
    assert not any("bundle" in call for call in calls)
    assert not list(containers.state.glob("*.container"))
    assert not list(dispatch.temp.glob("contained-*"))
    assert dispatch.start("boxed", account=agent.id, model=model)["guest_check_pending"] is True
    assert not any("stage" in call for call in calls)
    # A reading taken before the member starts blocks only that run: the next dispatch probes the guest again.
    probes = sum("probe" in call for call in containers.calls())
    dispatch.start("again", account=agent.id, model=model)
    assert line in dispatch.wait("again", CONTAINED_WAIT).stdout
    assert sum("probe" in call for call in containers.calls()) == probes + 1


@pytest.mark.parametrize(("pinned", "reason"), [(None, "has no verified Copilot sign-in"), ("other-user", "as a different identity")])
def test_contained_copilot_refuses_an_unverified_identity_before_quota_or_staging(dispatch: DispatchBench, containers: Containers, pinned: str | None, reason: str) -> None:
    agent = configure_guest(dispatch, tool="copilot")
    if pinned:
        binding = resolve_worker(_settings_io.load(dispatch.home), agent.worker)
        assert enroll_identity(dispatch.home, agent, binding, ("github.com", pinned))
    (containers.state / "probe.json").write_text(json.dumps(copilot_replies([])), encoding="utf-8")

    dispatch.start("boxed", account=agent.id)
    result = dispatch.wait("boxed", CONTAINED_WAIT)

    assert result.returncode == 1
    assert reason in result.stdout
    assert f"legion account signin {agent.id}" in result.stdout
    requests = (containers.state / "copilot.requests.jsonl").read_text(encoding="utf-8").splitlines()
    assert [json.loads(line)["method"] for line in requests] == ["auth.getStatus"]
    assert not any("stage-inputs" in call for call in containers.calls())
    assert not list(containers.state.glob("*.container"))


def test_explicit_guest_limits_are_unavailable_with_or_without_a_container_run(dispatch: DispatchBench, containers: Containers, monkeypatch: pytest.MonkeyPatch) -> None:
    agent = configure_guest(dispatch, tool="codex", worker="container:analysis")
    lock_analysis(dispatch, monkeypatch)
    assert_guest_check_unavailable(dispatch, containers, agent.id)
    hold = containers.state / "hold-member"
    hold.touch()
    try:
        dispatch.start("boxed", account=agent.id)
        wait_for_guest_file(containers.state / "member-entered")
        assert_guest_check_unavailable(dispatch, containers, agent.id)
    finally:
        hold.unlink(missing_ok=True)
    assert dispatch.wait("boxed", CONTAINED_WAIT).returncode == 0
    assert not list(containers.state.glob("*.container"))
    assert_guest_check_unavailable(dispatch, containers, agent.id)


def assert_guest_check_unavailable(dispatch: DispatchBench, containers: Containers, account: str) -> None:
    calls = containers.calls()
    result = CliRunner().invoke(main, ["--home", str(dispatch.home), "limits", "--id", account, "--json"])
    assert result.exit_code == 0, result.output
    (reading,) = json.loads(result.output)["data"]
    assert reading["reason"] == "container check unavailable"
    assert containers.calls() == calls
    assert not (dispatch.home.parent / "probe/calls").exists()


def test_contained_dispatch_checks_the_container_before_running_the_guest(dispatch: DispatchBench, containers: Containers) -> None:
    configure_guest(dispatch)
    (containers.state / "lose-stop-reply").touch()
    dispatch.start("boxed", account="claude-g")
    result = dispatch.wait("boxed", CONTAINED_WAIT)
    assert result.returncode == 0, result.stdout
    calls = containers.calls()
    endpoint = "unix:///var/run/docker.sock"
    assert all(call[1:3] == ["--host", endpoint] for call in calls if call[0] == "docker" and call[1] != "context")
    operations = [call[3] if call[0] == "docker" and call[1] == "--host" else call[1] for call in calls]
    assert operations.index("up") < operations.index("inspect") < operations.index("exec")
    verbs = [call[call.index("/opt/legion/guest.py") + 1] for call in calls if "/opt/legion/guest.py" in call]
    assert verbs.index("probe") < verbs.index("stage-inputs") < verbs.index("checkout") < verbs.index("start")
    assert verbs.count("start") == 1
    assert operations.count("stop") == 1
    assert operations.index("stop") < operations.index("cp") < operations.index("rm")
    assert "inspect" in operations[operations.index("stop") + 1 : operations.index("cp")]
    assert "start" not in operations
    assert "discard" not in verbs
    member = json.loads((containers.state / "member.json").read_text(encoding="utf-8"))
    assert (containers.state / "up-endpoint").read_text(encoding="utf-8") == endpoint
    assert not (dispatch.temp / "starts").exists()
    assert git(dispatch.worktree, "log", "-1", "--format=%s") == "guest result"
    assert git(dispatch.repo, "log", "-1", "--format=%s") == "initial"
    report = (dispatch.temp / "boxed.md").read_text(encoding="utf-8")
    assert report == "guest report\n"
    assert "guest fallback" in (dispatch.temp / "boxed.md.stdout.md").read_text(encoding="utf-8")
    assert f"session: {SESSION}" in result.stdout
    assert member["stdin"] == member["brief"]
    assert member["brief"].startswith(build_member_pack("claude"))
    assert member["brief"].endswith(BRIEF_TEXT)
    assert str(dispatch.worktree) not in " ".join(member["argv"])
    assert dispatch.start("boxed", account="claude-g")["skip"]
    assert sum(call[:2] == ["devcontainer", "up"] for call in containers.calls()) == 1
    assert not list(containers.state.glob("*.container"))
    assert {mount["Destination"]: mount["RW"] for mount in member["mounts"]} == {"/member/account": True}
    assert list(dispatch.temp.glob("contained-*")) == []


def test_contained_build_with_no_commit_collects_report_without_import(dispatch: DispatchBench, containers: Containers) -> None:
    configure_guest(dispatch)
    (containers.state / "no-commit").touch()
    dispatch.start("boxed", account="claude-g")
    result = dispatch.wait("boxed", CONTAINED_WAIT)
    assert result.returncode == 0, result.stdout
    assert (dispatch.temp / "boxed.md").is_file()
    assert git(dispatch.worktree, "log", "-1", "--format=%s") == "initial"
    assert not any("bundle" in call for call in containers.calls())


@pytest.mark.parametrize(("level", "changed"), [("standard", False), ("standard", True), ("contained", False)])
@pytest.mark.usefixtures("containers")
def test_attachment_copy_allows_competing_admission(
    dispatch: DispatchBench,
    tmp_path: Path,
    level: str,
    changed: bool,
) -> None:
    account = configure_guest(dispatch).id if level == "contained" else "claude-a"
    source = tmp_path / "input.txt"
    source.write_bytes(b"original")
    winner_source = source
    if changed:
        winner_source = tmp_path / "different.txt"
        winner_source.touch()
    with ThreadPoolExecutor(max_workers=1) as executor:
        with hold_attachment_open(source) as copying:
            pending = executor.submit(dispatch.admit, "same", account=account, attachments=[source])
            assert copying.wait(20)
            # A new reservation on this repository needs both admission locks.
            winner = dispatch.admit("same", account=account, attachments=[winner_source])
            assert not winner.skip
        if changed:
            with pytest.raises(DispatchError, match="exists with other inputs"):
                pending.result(timeout=30)
        else:
            assert pending.result(timeout=30).skip
    (snapshot,) = dispatch.snapshots()
    assert [path.name for path in (snapshot / "inbox").iterdir()] == [winner_source.name]
    assert dispatch.wait("same", CONTAINED_WAIT).returncode == 0
    assert close_run(dispatch.home, "same").splitlines()[0] == "closed: dispatch same"
    assert not dispatch.snapshots()


def test_contained_build_delivers_attachment_snapshot(
    dispatch: DispatchBench,
    containers: Containers,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    configure_guest(dispatch)
    binary, note = tmp_path / "original.bin", tmp_path / "private note.txt"
    binary.write_bytes(b"\x00\xff")
    note.write_bytes(b"private attachment sentinel")
    monkeypatch.setattr(_attachments, "WARNING_BYTES", 4)
    before_start, during_stage = (containers.state / name for name in ("hold-before-create", "hold-stage"))
    before_start.touch()
    during_stage.touch()
    try:
        receipt = dispatch.admit("boxed", account="claude-g", attachments=[binary, note])
        assert receipt.warning == "Warning: attachments exceed 4 bytes in total."
        wait_for_guest_file(containers.state / "up-entered")
        binary.write_bytes(b"changed")
        note.unlink()
        before_start.unlink()
        wait_for_guest_file(containers.state / "stage-entered")
        assert not list(dispatch.temp.rglob("input.tar"))
        log = Path(receipt.log)
        eventually(lambda: "Still sending attachments to the Contained member..." in log.read_text(encoding="utf-8"), "attachment progress in the log")
    finally:
        before_start.unlink(missing_ok=True)
        during_stage.unlink(missing_ok=True)
    result = dispatch.wait("boxed", CONTAINED_WAIT)
    assert result.returncode == 0, result.stdout
    member = json.loads((containers.state / "member.json").read_text(encoding="utf-8"))
    guest_root = member["workdir"].removesuffix("/repo")
    assert member["inbox"] == f"{guest_root}/inbox"
    assert member["inbox_files"] == {binary.name: "00ff", note.name: b"private attachment sentinel".hex()}
    assert {mount["Destination"]: mount["RW"] for mount in member["mounts"]} == {"/member/account": True}
    entries = json.loads((containers.state / "stage.json").read_text(encoding="utf-8"))
    inbox_entries = [entry for entry in entries if entry["name"].startswith("inbox/")]
    assert sorted((entry["name"], entry["size"]) for entry in inbox_entries) == [("inbox/original.bin", 2), ("inbox/private note.txt", 27)]
    for entry in inbox_entries:
        assert (entry["mode"], entry["uid"], entry["gid"], entry["uname"], entry["gname"], entry["pax_headers"]) == (0o444, 0, 0, "", "", {})
    calls = containers.calls()
    for action, user in (("stage-inputs", "root"), ("checkout", "member"), ("start", "member")):
        assert any("/opt/legion/guest.py" in call and action in call and call[call.index("--user") + 1] == user for call in calls)
    output = "\n".join(" ".join(call) for call in calls) + log.read_text(encoding="utf-8") + receipt.model_dump_json()
    assert all(private not in output for private in (str(binary), str(note), binary.name, note.name, "private attachment sentinel"))
    assert git(dispatch.worktree, "log", "-1", "--format=%s") == "guest result"
    assert git(dispatch.worktree, "status", "--porcelain") == ""
    assert (dispatch.temp / "boxed.md").read_text(encoding="utf-8") == "guest report\n"
    assert dispatch.admit("boxed", account="claude-g", attachments=[note, binary]).warning == receipt.warning
    (snapshot,) = dispatch.snapshots()
    assert list(snapshot.iterdir()) == [snapshot / "inbox"]
    assert close_run(dispatch.home, "boxed").splitlines()[0] == "closed: dispatch boxed"
    assert not snapshot.exists()


def test_contained_attachment_transfer_failure_is_sanitized_and_discards_the_archive(
    dispatch: DispatchBench,
    containers: Containers,
    tmp_path: Path,
) -> None:
    configure_guest(dispatch)
    source = tmp_path / "private-source.txt"
    source.write_text("private attachment sentinel", encoding="utf-8")
    (containers.state / "fail-stage").write_text(f"{source}: private attachment sentinel", encoding="utf-8")
    fail_remove = containers.state / "fail-remove"
    fail_remove.touch()
    receipt = dispatch.admit("boxed", account="claude-g", attachments=[source])
    result = dispatch.wait("boxed", CONTAINED_WAIT)
    assert result.returncode == 1, result.stdout
    assert "Could not send attachments to the Contained member." in result.stdout
    output = result.stdout + Path(receipt.log).read_text(encoding="utf-8")
    assert all(private not in output for private in (str(source), source.name, "private attachment sentinel"))
    assert not (containers.state / "member.json").exists()
    result = collect_run(dispatch.home, "boxed")
    assert result.state == "unreachable"
    assert "Docker has not confirmed Contained cleanup" in result.message
    assert len(list(containers.state.glob("*.container"))) == 1
    fail_remove.unlink()
    collect_run(dispatch.home, "boxed")
    assert not list(containers.state.glob("*.container"))
    assert not list(dispatch.temp.rglob("input.tar"))
    (snapshot,) = dispatch.snapshots()
    assert list(snapshot.iterdir()) == [snapshot / "inbox"]
    assert close_run(dispatch.home, "boxed").splitlines()[0] == "closed: dispatch boxed"
    assert not snapshot.exists()


def guest_input(*members: tuple[tarfile.TarInfo, bytes], objects: bytes = b"pack", launch: bytes | None = None) -> bytes:
    output = io.BytesIO()
    if launch is None:
        launch = b'{"args":[],"stdin":false,"mode":"review","author":["Member","member@example.invalid"]}'
    with tarfile.open(fileobj=output, mode="w") as archive:
        for entry, data in ((tarfile.TarInfo("brief.md"), b"brief"), (tarfile.TarInfo(INPUT_PACK), objects), (tarfile.TarInfo(INPUT_LAUNCH), launch), *members):
            entry.size = len(data)
            archive.addfile(entry, io.BytesIO(data))
    return output.getvalue()


def run_stock_helper(
    packaged_guest: Path,
    action: str,
    root: Path,
    *args: str,
    archive: bytes = b"",
    prefix: tuple[str, ...] = (),
    uid: int = 1000,
) -> subprocess.CompletedProcess[bytes]:
    # Substitute the image's run base and the UID reported by Docker on this test host.
    driver = """import json, os, runpy, subprocess, sys
from pathlib import Path

helper, base, uid, action, *args = sys.argv[1:]
base = Path(base)
os.getuid = lambda: int(uid)
main = runpy.run_path(helper)["main"]
if action == "start":
    def capture_supervisor(words, **kwargs):
        assert words[:4] == [sys.executable, "-I", "-B", helper]
        with (base / "supervisors").open("a", encoding="ascii") as out:
            out.write(" ".join(words[4:]) + "\\n")
    subprocess.Popen = capture_supervisor
elif action == "supervise":
    popen = subprocess.Popen
    if args[1] == "copilot":
        main.__globals__["_ACCOUNT"] = str(base / "account")
    def run_fixture(words, **kwargs):
        if args[1] == "copilot":
            launch = json.loads((base / args[0] / "launch.json").read_text())
            assert words == ["/usr/local/bin/copilot", f"--resume={launch['session']}"]
            assert kwargs["env"]["COPILOT_HOME"] == str(base / "account")
        else:
            assert words == ["/usr/local/bin/codex"]
            assert kwargs["env"]["CODEX_HOME"] == "/member/account"
        kwargs["env"] = os.environ.copy()
        script = "from pathlib import Path; Path('../out/report.md').write_text('fixture report', encoding='utf-8')"
        return popen([sys.executable, "-I", "-B", "-c", script], **kwargs)
    subprocess.Popen = run_fixture

sys.argv = [helper, action, *args]
main(base)
"""
    return subprocess.run(
        [*prefix, sys.executable, "-I", "-B", "-c", driver, str(packaged_guest), str(root.parent), str(uid), action, *(() if action == "check" else (root.name,)), *args],
        input=archive,
        capture_output=True,
        timeout=20,
        creationflags=hidden_creation_flags(),
        check=False,
    )


@pytest.mark.parametrize(
    ("name", "kind", "previous"),
    [
        ("inbox/../outside.txt", tarfile.REGTYPE, None),
        ("/inbox/outside.txt", tarfile.REGTYPE, None),
        ("inbox/subfolder/private.txt", tarfile.REGTYPE, None),
        ("inbox/CON.txt", tarfile.REGTYPE, None),
        ("inbox/private.txt", tarfile.SYMTYPE, None),
        ("inbox/private.txt", tarfile.LNKTYPE, None),
        ("inbox/private.txt", tarfile.FIFOTYPE, None),
        ("inbox/private.txt", tarfile.DIRTYPE, None),
        ("inbox/private.txt", tarfile.REGTYPE, "inbox/private.txt"),
        ("inbox/PRIVATE.txt", tarfile.REGTYPE, "inbox/private.txt"),
    ],
)
def test_stock_guest_refuses_invalid_attachment_archive(
    packaged_guest: Path,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    name: str,
    kind: bytes,
    previous: str | None,
) -> None:
    only_on_path(monkeypatch, tmp_path)
    entry = tarfile.TarInfo(name)
    entry.type = kind
    if kind in (tarfile.SYMTYPE, tarfile.LNKTYPE):
        entry.linkname = "private link target"
    members = [] if previous is None else [(tarfile.TarInfo(previous), b"prior bytes")]
    members.append((entry, b"private attachment sentinel" if kind == tarfile.REGTYPE else b""))
    root = tmp_path / GUEST_TOKEN
    result = run_stock_helper(packaged_guest, "stage-inputs", root, archive=guest_input(*members), uid=0)
    assert result.returncode != 0
    assert not result.stdout
    assert result.stderr.decode().splitlines()[-1].endswith(": could not stage the run")
    assert not (root / "repo").exists()
    assert not (root / "outside.txt").exists()


@pytest.mark.skipif(sys.platform == "win32", reason="the guest directory and file modes are POSIX")
def test_stock_guest_marks_inputs_read_only(packaged_guest: Path, tmp_path: Path) -> None:
    root = tmp_path / GUEST_TOKEN
    result = run_stock_helper(packaged_guest, "stage-inputs", root, archive=guest_input((tarfile.TarInfo("inbox/input.bin"), b"input")), uid=0)
    assert result.returncode == 0, result.stderr
    assert stat.S_IMODE(root.stat().st_mode) == 0o1777
    inbox = root / "inbox"
    assert stat.S_IMODE(inbox.stat().st_mode) == 0o555
    entries = list(inbox.iterdir())
    assert len(entries) == 1
    assert (inbox / "input.bin").read_bytes() == b"input"
    assert all(stat.S_IMODE(entry.stat().st_mode) == 0o444 and entry.stat().st_uid == root.stat().st_uid for entry in [root / "brief.md", root / INPUT_PACK, *entries])
    assert (root / INPUT_LAUNCH).stat().st_mode & 0o222 == 0
    inbox.chmod(0o700)
    shutil.rmtree(root)
    assert run_stock_helper(packaged_guest, "stage-inputs", root, archive=guest_input(), uid=0).returncode == 0
    assert not (root / "inbox").exists()
    shutil.rmtree(root)


@pytest.mark.skipif(sys.platform != "linux", reason="the stock member helper uses Linux process ownership")
def test_stock_guest_builds_as_member_with_root_owned_inputs(packaged_guest: Path, tmp_path: Path) -> None:
    sudo = shutil.which("sudo")
    member_uid = tmp_path.stat().st_uid
    if member_uid == 0 or sudo is None or subprocess.run([sudo, "-n", "true"], check=False, capture_output=True, timeout=5, creationflags=hidden_creation_flags()).returncode:
        pytest.skip("requires an unprivileged test user with passwordless sudo for the root-side helper")
    commit, objects = pack_guest_commit(tmp_path)
    root = tmp_path / GUEST_TOKEN
    privileged = (sudo, "-n")
    archive = guest_input((tarfile.TarInfo("inbox/input.bin"), b"input"), objects=objects)
    staged = run_stock_helper(packaged_guest, "stage-inputs", root, archive=archive, prefix=privileged, uid=0)
    assert staged.returncode == 0, staged.stderr
    try:
        for path in (root / "brief.md", root / INPUT_PACK, root / "inbox", root / "inbox/input.bin"):
            assert path.stat().st_uid == 0
            assert not os.access(path, os.W_OK)
        with pytest.raises(PermissionError):
            (root / INPUT_PACK).unlink()
        checkout = run_stock_helper(packaged_guest, "checkout", root, commit, uid=1000)
        assert checkout.returncode == 0, checkout.stderr
        (root / "out/report.md").write_text("report", encoding="utf-8")
        assert (root / "repo").stat().st_uid == (root / "out").stat().st_uid == member_uid
    finally:
        subprocess.run([*privileged, "rm", "-rf", str(root)], check=True, timeout=10, creationflags=hidden_creation_flags())


def pack_guest_commit(tmp_path: Path) -> tuple[str, bytes]:
    host = tmp_path / "host"
    host.mkdir()
    git(host, "init", "-q", "-b", "main")
    (host / "tracked.txt").write_text("code\n", encoding="utf-8")
    git(host, "add", ".")
    git(host, "-c", "user.name=Fixture", "-c", "user.email=fixture@example.invalid", "commit", "-qm", "admitted")
    target = _target_git.capture(host)
    objects = tmp_path / INPUT_PACK
    _exchange.pack_objects(target, objects)
    return target.commit, objects.read_bytes()


def test_packaged_guest_stages_checks_out_and_starts_once(packaged_guest: Path, tmp_path: Path) -> None:
    check = run_stock_helper(packaged_guest, "check", tmp_path / GUEST_TOKEN)
    assert (check.returncode, check.stdout, check.stderr) == (0, b"", b"")
    commit, objects = pack_guest_commit(tmp_path)
    root = tmp_path / GUEST_TOKEN
    archive = guest_input(objects=objects)
    staged = run_stock_helper(packaged_guest, "stage-inputs", root, archive=archive, uid=0)
    assert staged.returncode == 0, staged.stderr
    assert not (root / "repo").exists()
    repeated = run_stock_helper(packaged_guest, "stage-inputs", root, archive=archive, uid=0)
    assert repeated.returncode != 0
    assert b"run folder already exists" in repeated.stderr
    checkout = run_stock_helper(packaged_guest, "checkout", root, commit)
    assert checkout.returncode == 0, checkout.stderr
    assert git(root / "repo", "config", "--local", "user.email") == "member@example.invalid"
    assert git(root / "repo", "rev-list", "HEAD") == commit
    assert (root / "repo/tracked.txt").read_text() == "code\n"
    assert (root / "out").is_dir()
    for action, tool in (("start", "gemini"), ("start", "fixture"), ("check", "fixture")):
        result = run_stock_helper(packaged_guest, action, root, tool)
        assert result.returncode != 0
        assert b"unsupported Contained tool" in result.stderr
        assert not (root / "started").exists()
    started = run_stock_helper(packaged_guest, "start", root, "codex")
    assert (started.returncode, started.stdout) == (0, b"started\n"), started.stderr
    repeated = run_stock_helper(packaged_guest, "start", root, "codex")
    assert repeated.returncode != 0
    assert b"already started" in repeated.stderr
    assert (tmp_path / "supervisors").read_text().splitlines() == [f"supervise {GUEST_TOKEN} codex"]
    supervised = run_stock_helper(packaged_guest, "supervise", root, "codex")
    assert supervised.returncode == 0, supervised.stderr
    assert (root / "result/report.md").read_bytes() == b"fixture report"
    assert (root / "result/result.json").is_file()


@pytest.mark.parametrize("present", [False, True])
def test_packaged_copilot_guest_requires_the_exact_session_folder(packaged_guest: Path, tmp_path: Path, present: bool) -> None:
    commit, objects = pack_guest_commit(tmp_path)
    root = tmp_path / GUEST_TOKEN
    account = tmp_path / "account"
    account.mkdir()
    if present:
        (account / "session-state" / SESSION).mkdir(parents=True)
    launch = json.dumps({"args": [f"--resume={SESSION}"], "stdin": False, "mode": "review", "author": ["Member", "member@example.invalid"], "session": SESSION})
    assert run_stock_helper(packaged_guest, "stage-inputs", root, archive=guest_input(objects=objects, launch=launch.encode()), uid=0).returncode == 0
    assert run_stock_helper(packaged_guest, "checkout", root, commit).returncode == 0

    result = run_stock_helper(packaged_guest, "supervise", root, "copilot")

    assert result.returncode == 0, result.stderr
    sealed = json.loads((root / "result/result.json").read_text(encoding="utf-8"))
    if present:
        assert (root / "result/report.md").read_bytes() == b"fixture report"
        assert sealed["session"] == SESSION
    else:
        assert sealed["exit"] == 1
        assert (root / "result" / _exchange.RESULT_STDERR).read_text(encoding="utf-8").strip() == (f"Copilot session {SESSION} is missing from account container-profile; start a fresh dispatch")


@pytest.mark.parametrize(
    ("action", "uid", "args"),
    [
        ("stage-inputs", 1000, ()),
        ("checkout", 0, ("b" * 40,)),
        ("start", 0, ("codex",)),
        ("supervise", 1001, ("codex",)),
        ("check", 0, ()),
        ("stage-inputs", 1000, (GUEST_TOKEN,)),
    ],
)
def test_packaged_guest_refuses_the_wrong_uid(packaged_guest: Path, tmp_path: Path, action: str, uid: int, args: tuple[str, ...]) -> None:
    root = tmp_path / GUEST_TOKEN
    result = run_stock_helper(packaged_guest, action, root, *args, uid=uid)
    assert result.returncode != 0
    assert b"wrong UID for Contained run command" in result.stderr
    assert not root.exists()


@pytest.mark.parametrize(
    ("action", "args", "linked_base"),
    [
        ("stage-inputs", (), True),
        ("checkout", ("b" * 40,), False),
        ("start", ("codex",), True),
        ("supervise", ("codex",), False),
        ("state", (), True),
    ],
)
def test_packaged_guest_refuses_linked_run_paths(packaged_guest: Path, tmp_path: Path, action: str, args: tuple[str, ...], linked_base: bool) -> None:
    outside = tmp_path / "outside"
    outside.mkdir()
    base = tmp_path / "runs"
    root = base / GUEST_TOKEN
    if linked_base:
        link(base, outside)
    else:
        base.mkdir()
        link(root, outside)
    result = run_stock_helper(packaged_guest, action, root, *args, uid=0 if action == "stage-inputs" else 1000)
    assert result.returncode != 0
    assert b"run path contains a link" in result.stderr
    assert not list(outside.iterdir())


def test_stock_guest_accepts_large_and_many_attachments(packaged_guest: Path, tmp_path: Path) -> None:
    root = tmp_path / GUEST_TOKEN
    size = 9 * 1024**2
    members = [(tarfile.TarInfo("inbox/large.bin"), bytes(size))]
    members += [(tarfile.TarInfo(f"inbox/empty-{number}.txt"), b"") for number in range(33)]
    result = run_stock_helper(packaged_guest, "stage-inputs", root, archive=guest_input(*members), uid=0)
    assert result.returncode == 0, result.stderr
    inbox = root / "inbox"
    entries = list(inbox.iterdir())
    try:
        assert len(entries) == len(members)
        assert (inbox / "large.bin").stat().st_size == size
    finally:
        inbox.chmod(0o700)
        if sys.platform == "win32":
            for entry in [root / "brief.md", root / INPUT_LAUNCH, root / INPUT_PACK, *entries]:
                entry.chmod(0o700)
        shutil.rmtree(root)


def test_contained_second_build_creates_a_fresh_container(dispatch: DispatchBench, containers: Containers, tmp_path: Path) -> None:
    agent = configure_guest(dispatch)
    (containers.state / "mark-private").touch()
    attachment = tmp_path / "attachment.txt"
    attachment.write_bytes(b"attachment")
    admitted_first = git(dispatch.worktree, "rev-parse", "HEAD")
    dispatch.start("first", account="claude-g", attachments=[str(attachment)])
    first = dispatch.wait("first", CONTAINED_WAIT)
    assert first.returncode == 0, first.stdout
    first_calls = len(containers.calls())
    first_member = json.loads((containers.state / "member.json").read_text(encoding="utf-8"))
    assert not list(containers.state.glob("*.container"))
    account_marker = Path(agent.config_dir) / "account-marker"
    account_marker.write_text("retained", encoding="utf-8")
    admitted_second = git(dispatch.worktree, "rev-parse", "HEAD")

    dispatch.start("second", account="claude-g")
    second = dispatch.wait("second", CONTAINED_WAIT)
    assert second.returncode == 0, second.stdout
    calls = containers.calls()[first_calls:]
    assert sum(call[:2] == ["devcontainer", "up"] for call in calls) == 1
    operations = [call[3] if call[:2] == ["docker", "--host"] else call[1] for call in calls]
    assert "start" not in operations
    assert operations.count("stop") == operations.count("rm") == 1
    assert operations.index("up") < operations.index("inspect") < operations.index("exec") < operations.index("stop") < operations.index("cp") < operations.index("rm")
    assert len(containers.builds()) == 3
    second_member = json.loads((containers.state / "member.json").read_text(encoding="utf-8"))
    assert admitted_first != admitted_second
    assert first_member["commits"] == [admitted_first]
    assert second_member["commits"] == [admitted_second]
    assert second_member["writable_inputs"] == first_member["writable_inputs"] == []
    assert first_member["inbox_files"] == {attachment.name: b"attachment".hex()}
    assert not second_member["inbox_exists"]
    assert second_member["container"] != first_member["container"]
    assert second_member["workdir"] == first_member["workdir"]
    assert account_marker.read_text(encoding="utf-8") == "retained"
    assert not any("discard" in call for call in calls)
    assert sum("/opt/legion/guest.py" in call and "start" in call for call in calls) == 1
    assert not list(containers.state.glob("*.container"))
    assert git(dispatch.worktree, "log", "-2", "--format=%s") == "guest result\nguest result"
    assert (dispatch.temp / "second.md").read_text(encoding="utf-8") == "guest report\n"


def test_contained_retries_removal_of_only_the_recorded_container(dispatch: DispatchBench, containers: Containers) -> None:
    configure_guest(dispatch)
    fail = containers.state / "fail-remove"
    fail.touch()
    dispatch.start("boxed", account="claude-g")
    result = dispatch.wait("boxed", CONTAINED_WAIT)
    assert result.returncode == 0, result.stdout
    launch = dict(journal_rows(dispatch))["boxed"]
    assert launch["remote"] == "cleanup"
    assert launch["container_pending"]
    (original,) = containers.state.glob("*.container")
    assert original.stem == launch["container_id"]
    assert git(dispatch.worktree, "log", "-1", "--format=%s") == "guest result"
    fail.unlink()

    record = json.loads(original.read_text(encoding="utf-8"))
    foreign = containers.state / ("e" * 64 + ".container")
    foreign.write_text(json.dumps(record | {"Id": foreign.stem}), encoding="utf-8")
    before = len(containers.calls())
    result = collect_run(dispatch.home, "boxed")
    assert result.state == "unreachable"
    assert "Docker has not confirmed Contained cleanup" in result.message
    assert dict(journal_rows(dispatch))["boxed"]["container_pending"]
    assert not any(call[3:4] == ["rm"] for call in containers.calls()[before:])
    foreign.unlink()

    assert collect_run(dispatch.home, "boxed").model_dump() == {"state": "settled", "message": "skip: dispatch boxed (already collected)"}
    assert not original.exists()
    assert "container_pending" not in dict(journal_rows(dispatch))["boxed"]
    assert not any(call[3:4] in (["cp"], ["stop"]) for call in containers.calls()[before:])
    assert close_run(dispatch.home, "boxed").splitlines()[0] == "closed: dispatch boxed"


def second_worktree(bench: DispatchBench) -> Path:
    worktree = bench.worktree.parent / "second"
    git(bench.repo, "worktree", "add", "-qb", "second", str(worktree))
    temp = worktree / ".legion" / "temp"
    temp.mkdir(parents=True)
    (temp / "brief-é.md").write_text(BRIEF_TEXT, encoding="utf-8")
    return worktree


def test_fake_container_tools_record_all_concurrent_calls(containers: Containers) -> None:
    calls = [(name, f"call-{index}") for index in range(32) for name in ("docker", "devcontainer")]

    def invoke(call: tuple[str, str]) -> None:
        name, marker = call
        args = ["context", "inspect", marker] if name == "docker" else ["--version", marker]
        subprocess.run([sys.executable, str(FAKE_DOCKER), name, *args], env={**os.environ, "FAKE_STATE": str(containers.state)}, check=True, capture_output=True, timeout=30)

    with ThreadPoolExecutor(max_workers=8) as executor:
        list(executor.map(invoke, calls))

    assert sorted((call[0], call[-1]) for call in containers.calls()) == sorted(calls)


def test_contained_parallel_builds_share_a_codex_account_in_separate_containers(dispatch: DispatchBench, containers: Containers) -> None:
    agent = configure_guest(dispatch, tool="codex")
    (containers.state / "separate-sessions").touch()
    worktree = second_worktree(dispatch)
    hold = containers.state / "hold-member"
    hold.touch()
    try:
        dispatch.start("first", account=agent.id)
        wait_for_guest_file(containers.state / "member-entered")
        dispatch.refuse("same-target", "unsettled dispatch first", account=agent.id)
        (containers.state / "member-entered").unlink()
        dispatch.start("second", worktree=worktree, account=agent.id)
        wait_for_guest_file(containers.state / "member-entered")
        mounts = [json.loads(path.read_text(encoding="utf-8"))["Mounts"] for path in containers.state.glob("*.container")]
        assert len(mounts) == 2
        assert all([(item["Destination"], item["Source"]) for item in mount] == [("/member/account", agent.config_dir)] for mount in mounts)
    finally:
        hold.unlink(missing_ok=True)
    assert dispatch.wait("first", CONTAINED_WAIT).returncode == 0
    assert dispatch.wait("second", CONTAINED_WAIT).returncode == 0
    assert not list(containers.state.glob("*.container"))
    assert sum(call[:2] == ["devcontainer", "up"] for call in containers.calls()) == 2
    account = Path(agent.config_dir)
    assert (account / "auth.json").read_text(encoding="utf-8") == "{}"
    assert len(list((account / "sessions").glob("rollout-*.jsonl"))) == 2
    assert len(containers.builds()) == 3


def test_contained_refuses_unsafe_image_and_does_not_trust_its_tag(dispatch: DispatchBench, containers: Containers) -> None:
    agent = configure_guest(dispatch)
    containers.set_image(Volumes={"/data": {}})
    dispatch.refuse("unsafe", "the image declares volumes", account=agent.id)
    assert not _home.dispatch_journal(dispatch.home).exists()
    assert not any(call[:2] == ["devcontainer", "up"] for call in containers.calls())
    containers.set_image()
    dispatch.start("safe", account=agent.id)
    assert dispatch.wait("safe", CONTAINED_WAIT).returncode == 0
    assert len(containers.builds()) == 5


def test_contained_changed_legion_layer_rebuilds_the_image(dispatch: DispatchBench, containers: Containers, tmp_path: Path) -> None:
    agent = configure_guest(dispatch)
    dispatch.start("first", account=agent.id)
    assert dispatch.wait("first", CONTAINED_WAIT).returncode == 0

    # Start the next MCP admission with the package and resources of a changed Legion build.
    source = tmp_path / "changed-legion"
    package = source / "legion"
    shutil.copytree(_contained.PACKAGE, package, ignore=shutil.ignore_patterns("__pycache__", "_plugin_data"))
    data = package / "_plugin_data"
    data.mkdir()
    for name in ("containment", "skills", "hooks"):
        shutil.copytree(PLUGIN_ROOT / name, data / name, ignore=shutil.ignore_patterns("__pycache__"))
    for name in ("plugin.json", "tools.json", "helpers.json"):
        shutil.copyfile(PLUGIN_ROOT / name, data / name)
    layer = data / "containment" / "Dockerfile"
    layer.write_bytes(layer.read_bytes() + b"\nENV LAYER_REVISION=2\n")
    run_mcp = "import runpy, sys; sys.path.insert(0, sys.argv.pop(1)); runpy.run_module('legion.cli', run_name='__main__')"
    server = [sys.executable, "-c", run_mcp, str(source), "--home", str(dispatch.home), "mcp"]
    dispatch.start("second", account=agent.id, server=server)
    assert dispatch.wait("second", CONTAINED_WAIT).returncode == 0
    launches = dict(journal_rows(dispatch))
    assert launches["first"]["image"] != launches["second"]["image"]
    assert len(containers.builds()) == 5


def test_contained_second_review_collects_only_report_from_a_fresh_container(dispatch: DispatchBench, containers: Containers) -> None:
    configure_guest(dispatch)
    git(dispatch.worktree, "switch", "--detach")
    commit = git(dispatch.worktree, "rev-parse", "HEAD")
    options = {"mode": "review", "commit": commit, "account": "claude-g"}
    (containers.state / "review-writes").touch()
    dispatch.start("first", **options)
    first = dispatch.wait("first", CONTAINED_WAIT)
    assert first.returncode == 0, first.stdout
    first_calls = len(containers.calls())
    first_member = json.loads((containers.state / "member.json").read_text(encoding="utf-8"))

    assert git(dispatch.worktree, "rev-parse", "HEAD") == commit
    assert git(dispatch.worktree, "status", "--porcelain") == ""
    git(dispatch.worktree, "commit", "--allow-empty", "-qm", "second review target")
    next_commit = git(dispatch.worktree, "rev-parse", "HEAD")
    dispatch.start("second", **(options | {"commit": next_commit}))
    second = dispatch.wait("second", CONTAINED_WAIT)
    assert second.returncode == 0, second.stdout
    calls = containers.calls()[first_calls:]
    assert sum(call[:2] == ["devcontainer", "up"] for call in calls) == 1
    assert len(containers.builds()) == 3
    operations = [call[3] if call[:2] == ["docker", "--host"] else call[1] for call in calls]
    assert "start" not in operations
    assert operations.count("stop") == operations.count("rm") == 1
    assert operations.index("up") < operations.index("inspect") < operations.index("exec") < operations.index("stop") < operations.index("cp") < operations.index("rm")
    second_member = json.loads((containers.state / "member.json").read_text(encoding="utf-8"))
    assert second_member["container"] != first_member["container"]
    assert second_member["workdir"] == first_member["workdir"]
    assert first_member["commit"] == commit
    assert second_member["commit"] == next_commit
    assert second_member["dirty_paths"] == []
    assert not any("result.bundle" in word for call in containers.calls() for word in call)
    assert git(dispatch.worktree, "rev-parse", "HEAD") == next_commit
    assert git(dispatch.worktree, "status", "--porcelain") == ""
    assert not (dispatch.worktree / "review-commit.txt").exists()
    assert not (dispatch.worktree / "review-untracked.txt").exists()
    assert not (dispatch.temp / "extra.txt").exists()
    for run in ("first", "second"):
        assert (dispatch.temp / f"{run}.md").read_text(encoding="utf-8") == "guest report\n"


def test_contained_codex_review_uses_guest_paths_and_can_resume(
    dispatch: DispatchBench,
    containers: Containers,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    configure_guest(dispatch, tool="codex", worker="container:analysis")
    grant = "FIXTURE_GRANT_TASK"
    lock_analysis(dispatch, monkeypatch, grant)
    monkeypatch.setenv(grant, "first\nvalue")
    (containers.state / "measure-grants").touch()
    lock = container_environments.lock_path(dispatch.home, dispatch.repo, "analysis")
    approved = lock.read_bytes()
    git(dispatch.worktree, "switch", "--detach")
    commit = git(dispatch.worktree, "rev-parse", "HEAD")
    options = {"mode": "review", "commit": commit, "account": "codex-g"}
    source, prior_only = tmp_path / "review.txt", tmp_path / "prior.txt"
    source.write_bytes(b"first turn")
    prior_only.touch()
    dispatch.admit("review", attachments=[source, prior_only], **options)
    result = dispatch.wait("review", CONTAINED_WAIT)
    assert result.returncode == 0, result.stdout
    assert "checkout: unchanged" in result.stdout
    assert (dispatch.temp / "review.md.last.md").read_text(encoding="utf-8") == "guest fallback\n"
    member = json.loads((containers.state / "member.json").read_text(encoding="utf-8"))
    assert member["grants"] == {grant: hashlib.sha256(b"first\nvalue").hexdigest()}
    recorded = dict(journal_rows(dispatch))["review"]
    assert recorded["worker"] == "container:analysis"
    assert recorded["engine"] == "fixture-engine"
    assert recorded["runtime_secrets"] == [grant]
    assert "first\\nvalue" not in json.dumps(recorded)
    calls = containers.calls()
    monkeypatch.delenv(grant)
    assert dispatch.admit("review", attachments=[source, prior_only], **options).skip
    assert containers.calls() == calls
    root = member["workdir"].removesuffix("/repo")
    assert member["argv"][-6:] == ["--dangerously-bypass-approvals-and-sandbox", "-C", f"{root}/repo", "-o", f"{root}/out/report.md.last.md", "-"]
    assert member["inbox"] == f"{root}/inbox"
    assert member["inbox_files"] == {"review.txt": b"first turn".hex(), "prior.txt": ""}
    container = member["container"]
    assert {mount["Destination"]: mount["RW"] for mount in member["mounts"]} == {"/member/account": True}
    assert not (dispatch.home / ".legion/temp/limits").exists()
    source.write_bytes(b"next turn")
    second_brief = dispatch.temp / "second-brief.md"
    second_brief.write_bytes(b"Read review.txt in LEGION_INBOX.")
    monkeypatch.setenv(grant, "rotated")
    revised = copy_definition(tmp_path)
    (revised / "guest.py").write_text("# revised guest\n", encoding="utf-8")
    monkeypatch.setattr(_contained, "DEFINITION", revised)
    # A fresh resume keeps the selected placement and proves today's host lock.
    monkeypatch.setenv("DOCKER_HOST", "tcp://unrelated.example.invalid:2375")
    dispatch.admit("again", brief=second_brief, resume="review", attachments=[source], **options)
    result = dispatch.wait("again", CONTAINED_WAIT)
    assert result.returncode == 0, result.stdout
    member = json.loads((containers.state / "member.json").read_text(encoding="utf-8"))
    assert member["grants"] == {grant: hashlib.sha256(b"rotated").hexdigest()}
    assert dict(journal_rows(dispatch))["again"]["image"] != recorded["image"]
    assert lock.read_bytes() == approved
    assert len(containers.builds()) == 5
    resumed_root = member["workdir"].removesuffix("/repo")
    assert resumed_root == root
    assert member["argv"][-7:] == ["exec", "resume", "--dangerously-bypass-approvals-and-sandbox", "-o", f"{resumed_root}/out/report.md.last.md", SESSION, "-"]
    assert member["inbox"] == f"{resumed_root}/inbox"
    assert member["inbox_files"] == {"review.txt": b"next turn".hex()}
    assert member["container"] != container
    container = member["container"]
    assert member["stdin"] == member["brief"]
    assert member["brief"].endswith(second_brief.read_text(encoding="utf-8"))
    monkeypatch.setenv("LEGION_INBOX", member["inbox"])
    third_brief = dispatch.temp / "third-brief.md"
    third_brief.write_bytes(b"This turn uses the checkout only.")
    assert dispatch.admit("empty", brief=third_brief, resume="again", **options).warning is None
    result = dispatch.wait("empty", CONTAINED_WAIT)
    assert result.returncode == 0, result.stdout
    member = json.loads((containers.state / "member.json").read_text(encoding="utf-8"))
    assert member["container"] != container
    assert member["inbox"] is None
    assert not member["inbox_exists"]
    entries = json.loads((containers.state / "stage.json").read_text(encoding="utf-8"))
    assert [entry["name"] for entry in entries] == ["brief.md", INPUT_PACK, INPUT_LAUNCH]
    assert sum(call[:2] == ["devcontainer", "up"] for call in containers.calls()) == 3
    assert git(dispatch.worktree, "rev-parse", "HEAD") == commit
    calls = containers.calls()
    change_guest_selector(dispatch, "codex-g", "container:replacement")
    with pytest.raises(DispatchError) as refused:
        dispatch.admit("changed", resume="empty", **options)
    assert str(refused.value) == "cannot resume empty; use a settled dispatch with a session on the same account, worker and worktree"
    assert containers.calls() == calls
    for id in ("review", "again", "empty"):
        close_run(dispatch.home, id)
    assert not dispatch.snapshots()


@pytest.mark.parametrize(
    ("field", "value"),
    [
        ("Mounts.0.Source", "/wrong"),
        ("Mounts.0.RW", False),
        ("Mounts.0.Type", "volume"),
        ("Mounts.0.Destination", "/host"),
        ("Image", "sha256:" + "0" * 64),
        ("Config.User", "root"),
        ("HostConfig.CapAdd", ["SYS_ADMIN"]),
        ("HostConfig.CapAdd", ["DAC_OVERRIDE"]),
        ("HostConfig.RestartPolicy.Name", "always"),
        ("HostConfig.NetworkMode", "host"),
        ("HostConfig.Runtime", "nvidia"),
        ("NetworkSettings.Ports", {"22/tcp": [{"HostPort": "2222"}]}),
    ],
)
def test_contained_inspection_mismatch_removes_the_owned_container_without_exec(dispatch: DispatchBench, containers: Containers, field: str, value: object) -> None:
    configure_guest(dispatch)
    (containers.state / "inspect-overrides.json").write_text(json.dumps({field: value}), encoding="utf-8")
    dispatch.start("boxed", account="claude-g")
    result = dispatch.wait("boxed", CONTAINED_WAIT)
    assert result.returncode == 1, result.stdout
    assert "failed inspection" in result.stdout
    assert not any(call[0] == "docker" and call[3:4] == ["exec"] for call in containers.calls())
    assert list(containers.state.glob("*.container")) == []


@pytest.mark.parametrize("missing_tool", ["claude", "codex"])
def test_contained_checks_only_the_selected_guest_tool(dispatch: DispatchBench, containers: Containers, missing_tool: str) -> None:
    configure_guest(dispatch)
    (containers.state / "missing-guest-tool").write_text(missing_tool, encoding="utf-8")
    dispatch.start("boxed", account="claude-g")
    result = dispatch.wait("boxed", CONTAINED_WAIT)
    if missing_tool == "claude":
        assert result.returncode == 1, result.stdout
        assert "cannot run claude" in result.stdout
        assert not (containers.state / "member-entered").exists()
    else:
        assert result.returncode == 0, result.stdout
    assert list(containers.state.glob("*.container")) == []


@pytest.mark.parametrize("tool", ["claude", "codex"])
def test_contained_does_not_record_an_invalid_guest_session(dispatch: DispatchBench, containers: Containers, tool: str) -> None:
    agent = configure_guest(dispatch, tool=tool)
    (containers.state / "invalid-session").write_text(f"{SESSION}-invalid", encoding="utf-8")
    dispatch.start("boxed", account=agent.id)
    assert dispatch.wait("boxed", CONTAINED_WAIT).returncode == 0
    row = _journal.get(dispatch.home, "boxed")
    assert row is not None
    assert row["session_id"] is None
    dispatch.refuse("again", "cannot resume", account=agent.id, resume="boxed")


def test_contained_records_the_first_codex_session(dispatch: DispatchBench, containers: Containers) -> None:
    agent = configure_guest(dispatch, tool="codex")
    (containers.state / "later-session").write_text("14141414-1414-1414-1414-141414141414", encoding="utf-8")
    dispatch.start("boxed", account=agent.id)
    assert dispatch.wait("boxed", CONTAINED_WAIT).returncode == 0
    row = _journal.get(dispatch.home, "boxed")
    assert row is not None
    assert row["session_id"] == SESSION


@pytest.mark.parametrize("mode", ["build", "review"])
def test_contained_preserves_tool_failure_and_does_not_import(dispatch: DispatchBench, containers: Containers, mode: str) -> None:
    configure_guest(dispatch)
    options = {"account": "claude-g", "mode": mode}
    if mode == "review":
        git(dispatch.worktree, "switch", "--detach")
        options["commit"] = git(dispatch.worktree, "rev-parse", "HEAD")
    (containers.state / "fail-member").touch()
    dispatch.start("boxed", **options)
    result = dispatch.wait("boxed", CONTAINED_WAIT)
    assert result.returncode == 1, result.stdout
    assert "exit 7" in result.stdout
    assert f"session: {SESSION}" in result.stdout
    assert (dispatch.temp / "boxed.md").is_file()
    assert not any("git" in call for call in containers.calls())
    assert git(dispatch.worktree, "log", "-1", "--format=%s") == "initial"
    assert sum(call[3:4] == ["stop"] for call in containers.calls()) == 1
    assert not list(containers.state.glob("*.container"))
    (containers.state / "fail-member").unlink()
    dispatch.start("again", **options)
    assert dispatch.wait("again", CONTAINED_WAIT).returncode == 0
    assert sum(call[:2] == ["devcontainer", "up"] for call in containers.calls()) == 2
    assert not list(containers.state.glob("*.container"))


def test_contained_stop_failure_prevents_host_collection(dispatch: DispatchBench, containers: Containers) -> None:
    configure_guest(dispatch)
    (containers.state / "fail-stop").touch()
    dispatch.start("boxed", account="claude-g")
    result = dispatch.wait("boxed", CONTAINED_WAIT)
    assert result.returncode == 4, result.stdout
    assert "could not stop" in result.stdout
    assert "legion mcp dispatch -p action collect -p id boxed" in result.stdout
    assert not (dispatch.temp / "boxed.md").exists()
    assert git(dispatch.worktree, "log", "-1", "--format=%s") == "initial"
    assert len(list(containers.state.glob("*.container"))) == 1
    (containers.state / "fail-stop").unlink()
    assert collect_run(dispatch.home, "boxed").message == "collected: dispatch boxed"
    assert (dispatch.temp / "boxed.md").read_text(encoding="utf-8") == "guest report\n"


@pytest.mark.parametrize("pause", ["result", "stop", "after-stop", "absent"])
def test_contained_collect_recovers_after_host_runner_dies(dispatch: DispatchBench, containers: Containers, monkeypatch: pytest.MonkeyPatch, pause: str) -> None:
    account = configure_guest(dispatch, worker="container:analysis" if pause == "result" else "container")
    if pause == "result":
        lock_analysis(dispatch, monkeypatch)
    copying = pause in {"result", "absent"}
    hold = containers.state / ("hold-result" if copying else f"hold-{pause}")
    hold.touch()
    try:
        dispatch.start("boxed", account="claude-g")
        mark = "result-entered" if copying else "stop-completed" if pause == "after-stop" else "stop-entered"
        wait_for_guest_file(containers.state / mark)
        row = _journal.get(dispatch.home, "boxed")
        assert row is not None
        token = json.loads(row["launch"])["container_owner"]
        spool = _home.run_folder(dispatch.home) / f"contained-{token}" / "result.tar"
        assert not spool.exists()
        assert not (dispatch.temp / "boxed.md").exists()
        assert sum(call[3:4] == ["cp"] for call in containers.calls()) == int(copying)
        runner = psutil.Process(row["runner_pid"])
        runner.kill()
        runner.wait(10)
        if pause == "result":
            change_guest_selector(dispatch, account.id, "container:replacement")
            container_environments.lock_path(dispatch.home, dispatch.repo, "analysis").unlink()
        assert dispatch.wait("boxed", CONTAINED_WAIT).returncode == 4
        assert "still has a result to settle" in dispatch.close_dispatch("boxed")["content"][0]["text"]
        (container,) = containers.state.glob("*.container")
        if pause == "absent":
            container.unlink()
    finally:
        hold.unlink(missing_ok=True)
    if pause == "stop":
        wait_for_guest_file(containers.state / "stop-completed")
    if pause == "absent":
        result = collect_run(dispatch.home, "boxed")
        assert result.state == "unreachable"
        assert "the Contained run has no verified container" in result.message
        assert not (dispatch.temp / "boxed.md").exists()
        assert not spool.exists()
        assert collect_run(dispatch.home, "boxed", abandon=True).message == "abandoned: dispatch boxed; Docker cleanup done"
        return
    assert collect_run(dispatch.home, "boxed").message == "collected: dispatch boxed"
    assert (dispatch.temp / "boxed.md").read_text(encoding="utf-8") == "guest report\n"
    row = _journal.get(dispatch.home, "boxed")
    assert row is not None
    assert row["session_id"] is None
    assert sum(call[3:4] == ["cp"] for call in containers.calls()) == (2 if pause == "result" else 1)
    assert sum(call[3:4] == ["stop"] for call in containers.calls()) == 1
    assert not spool.exists()


def test_contained_forged_seal_waits_for_docker_even_with_a_detached_writer(dispatch: DispatchBench, containers: Containers) -> None:
    configure_guest(dispatch)
    (containers.state / "forge-seal").touch()
    hold = containers.state / "hold-stop"
    hold.touch()
    try:
        dispatch.start("boxed", account="claude-g")
        wait_for_guest_file(containers.state / "stop-entered")
        (writer,) = containers.state.glob("*.writer")
        pid = int(writer.read_text(encoding="ascii"))
        assert psutil.pid_exists(pid)
        assert not (dispatch.temp / "boxed.md").exists()
        assert not any(call[3:4] == ["cp"] or "result" in call for call in containers.calls())
    finally:
        hold.unlink(missing_ok=True)
    result = dispatch.wait("boxed", CONTAINED_WAIT)
    assert result.returncode == 0, result.stdout
    eventually(lambda: not psutil.pid_exists(pid), f"contained writer {pid} to exit", timeout=5)
    assert (dispatch.temp / "boxed.md").read_text(encoding="utf-8") == "forged report\n"
    assert git(dispatch.worktree, "log", "-1", "--format=%s") == "initial"


def test_contained_supervisor_ends_descendants_before_docker_collection(dispatch: DispatchBench, containers: Containers) -> None:
    configure_guest(dispatch)
    (containers.state / "detached-writer").touch()
    hold = containers.state / "hold-stop"
    hold.touch()
    try:
        dispatch.start("boxed", account="claude-g")
        wait_for_guest_file(containers.state / "stop-entered")
        (writer,) = containers.state.glob("*.writer")
        pid = int(writer.read_text(encoding="ascii"))
        # Docker cannot terminate the writer or collect while stop is held.
        # Windows reuses a freed pid within moments, so only a process that started before the pid file was written is the writer.
        written = writer.stat().st_mtime
        eventually(lambda: not writer_running(pid, written), f"supervised writer {pid} to exit before Docker collection", timeout=5)
    finally:
        hold.unlink(missing_ok=True)
    assert dispatch.wait("boxed", CONTAINED_WAIT).returncode == 0


def test_contained_engine_loss_preserves_result_and_recovery(dispatch: DispatchBench, containers: Containers) -> None:
    configure_guest(dispatch)
    (containers.state / "fail-stop").touch()
    dispatch.start("boxed", account="claude-g")
    assert dispatch.wait("boxed", CONTAINED_WAIT).returncode == 4
    offline = containers.state / "offline"
    offline.touch()
    try:
        unreachable = collect_run(dispatch.home, "boxed")
        assert unreachable.state == "unreachable"
        assert "engine is unavailable" in unreachable.message
        assert not (dispatch.temp / "boxed.md").exists()
    finally:
        offline.unlink()
    replacement = containers.state / "engine-replaced"
    replacement.touch()
    try:
        result = collect_run(dispatch.home, "boxed")
        assert result.state == "unreachable"
        assert "engine has changed" in result.message
        assert not any(call[3:4] == ["cp"] for call in containers.calls())
    finally:
        replacement.unlink()
        (containers.state / "fail-stop").unlink()
    assert collect_run(dispatch.home, "boxed").message == "collected: dispatch boxed"
    assert sum(call[3:4] == ["cp"] for call in containers.calls()) == 1


def test_contained_stop_wins_over_a_successful_seal(dispatch: DispatchBench, containers: Containers) -> None:
    configure_guest(dispatch)
    member = containers.state / "hold-member"
    docker_stop = containers.state / "hold-stop"
    member.touch()
    docker_stop.touch()
    try:
        dispatch.start("boxed", account="claude-g")
        wait_for_guest_file(containers.state / "member-entered")
        assert "guest fallback" in read_progress(dispatch.home, "boxed")
        member.unlink()
        wait_for_guest_file(containers.state / "stop-entered")
        _stop_event.raise_stop(dispatch.home)
        docker_stop.unlink()
        result = dispatch.wait("boxed", CONTAINED_WAIT)
        assert result.returncode == 3, result.stdout
        assert "stopped for an update" in result.stdout
        assert git(dispatch.worktree, "log", "-1", "--format=%s") == "initial"
        assert (dispatch.temp / "boxed.md").read_text(encoding="utf-8") == "guest report\n"
        assert "guest fallback" in (dispatch.temp / "boxed.md.log.member-stdout").read_text(encoding="utf-8")
    finally:
        member.unlink(missing_ok=True)
        docker_stop.unlink(missing_ok=True)
        _stop_event.clear_stop(dispatch.home)


def test_contained_terminal_limit_prevents_import_on_zero_exit(dispatch: DispatchBench, containers: Containers) -> None:
    agent = configure_guest(dispatch)
    reset = datetime.now(UTC).replace(microsecond=0) + timedelta(hours=1)
    event = {"type": "result", "is_error": True, "result": f"Claude AI usage limit reached|{int(reset.timestamp())}"}
    (containers.state / "emit-out").write_text(json.dumps(event) + "\n", encoding="utf-8")
    dispatch.start("boxed", account=agent.id)
    result = dispatch.wait("boxed", CONTAINED_WAIT)
    assert result.returncode == 1, result.stdout
    assert limit_reached_line(agent.id, reset) in result.stdout
    assert git(dispatch.worktree, "log", "-1", "--format=%s") == "initial"
    assert (dispatch.temp / "boxed.md").is_file()
    (containers.state / "emit-out").unlink()
    assert dispatch.start("again", account=agent.id)["guest_check_pending"]
    assert dispatch.wait("again", CONTAINED_WAIT).returncode == 0


def test_contained_omits_hardlinked_guest_report(dispatch: DispatchBench, containers: Containers) -> None:
    configure_guest(dispatch)
    (containers.state / "hardlink-report").touch()
    dispatch.start("boxed", account="claude-g")
    result = dispatch.wait("boxed", CONTAINED_WAIT)
    assert result.returncode == 0, result.stdout
    assert not (dispatch.temp / "boxed.md").exists()
    assert "guest fallback" in (dispatch.temp / "boxed.md.stdout.md").read_text(encoding="utf-8")


def _sibling(containers: Containers) -> Path:
    id = "a" * 64
    path = containers.state / f"{id}.container"
    path.write_text(json.dumps({"Id": id, "Config": {"Labels": {"org.legion.dispatch": "b" * 32}}}), encoding="utf-8")
    return path


def test_contained_startup_times_out_and_releases_its_cleanup_lock(tmp_path: Path, containers: Containers, monkeypatch: pytest.MonkeyPatch) -> None:
    home = tmp_path / "home"
    checked = _contained.preflight(home=containers.state.parent, tool="codex")
    token = "d" * 32
    root = _home.run_folder(home) / f"contained-{token}"
    root.mkdir(parents=True)
    launch: dict[str, object] = {
        "container_owner": token,
        "run_token": token,
        "docker": str(checked.docker),
        "devcontainer": str(checked.devcontainer),
        "endpoint": checked.endpoint,
        "engine": checked.engine,
        "image": checked.image,
        "launch_id": "",
    }
    assert reserve(home, "boxed", launch=launch)
    pid = os.getpid()
    assert _journal.claim(home, "boxed", pid, psutil.Process(pid).create_time())
    (containers.state / "hang-up").touch()
    monkeypatch.setattr(_contained_up, "UP_SECONDS", 2)
    _contained_up.up(home, "boxed")
    assert "up timed out" in (root / "up.json").read_text(encoding="utf-8")
    assert list(containers.state.glob("*.container"))
    assert _journal.pending_containers(home)
    assert _journal.finish(home, "boxed", pid, "failed", exit_code=None)
    _journal.reconcile(home)
    assert not _journal.pending_containers(home)
    assert not list(containers.state.glob("*.container"))


def test_contained_refuses_a_siblings_id_and_removes_only_its_own_container(dispatch: DispatchBench, containers: Containers) -> None:
    configure_guest(dispatch)
    sibling = _sibling(containers)
    (containers.state / "up-return-id").write_text(sibling.stem, encoding="utf-8")
    dispatch.start("boxed", account="claude-g")
    assert dispatch.wait("boxed", CONTAINED_WAIT).returncode == 1
    assert not any(call[0] == "docker" and call[3:4] == ["exec"] for call in containers.calls())
    assert list(containers.state.glob("*.container")) == [sibling]


@pytest.mark.parametrize("phase", ["before-create", "after-create"])
def test_contained_runner_loss_during_up_keeps_the_cleanup_obligation(dispatch: DispatchBench, containers: Containers, monkeypatch: pytest.MonkeyPatch, phase: str) -> None:
    configure_guest(dispatch)
    sibling = _sibling(containers)
    hold = containers.state / f"hold-{phase}"
    hold.touch()
    try:
        dispatch.start("boxed", account="claude-g")
        wait_for_guest_file(containers.state / ("up-entered" if phase == "before-create" else "up-created"))
        row = _journal.get(dispatch.home, "boxed")
        assert row is not None
        runner = psutil.Process(row["runner_pid"])
        runner.kill()
        runner.wait(10)
        assert dispatch.wait("boxed", CONTAINED_WAIT).returncode == 4
        close = dispatch.close_dispatch("boxed")
        assert "still has a result to settle" in close["content"][0]["text"]
        with monkeypatch.context() as owner:
            owner.delenv("LEGION_ROLE", raising=False)
            owner.delenv("LEGION_TASK", raising=False)
            clear = CliRunner().invoke(main, ["--home", str(dispatch.home), "forget-container", "boxed", "--engine-gone"])
        assert clear.exit_code != 0
        assert "startup or cleanup is still in progress" in clear.output
        assert len(list(containers.state.glob("*.container"))) == (1 if phase == "before-create" else 2)
        next_worktree = second_worktree(dispatch)
        before = containers.calls()
        dispatch.start("standard", worktree=next_worktree)
        assert dispatch.wait("standard", CONTAINED_WAIT).returncode == 0
        assert containers.calls() == before
    finally:
        hold.unlink(missing_ok=True)
    wait_for_guest_file(containers.state / "up-created")
    eventually(lambda: list(_home.run_folder(dispatch.home).glob("*/up.json")), "contained startup receipt")
    assert collect_run(dispatch.home, "boxed", abandon=True).state == "abandoned"

    def reconciled() -> bool:
        _journal.reconcile(dispatch.home)
        return not _journal.pending_containers(dispatch.home)

    eventually(reconciled, "contained cleanup to reconcile")
    assert not dispatch.close_dispatch("boxed")["isError"]
    assert list(containers.state.glob("*.container")) == [sibling]
    assert not any(call[0] == "docker" and call[3:4] == ["exec"] for call in containers.calls())


@pytest.mark.parametrize("engine_gone", [False, True])
def test_contained_update_stops_the_guest_and_requires_daemon_confirmation(dispatch: DispatchBench, containers: Containers, monkeypatch: pytest.MonkeyPatch, engine_gone: bool) -> None:
    configure_guest(dispatch)
    sibling = _sibling(containers)
    hold = containers.state / "hold-member"
    offline = containers.state / "offline"
    hold.touch()
    cli = ["--home", str(dispatch.home), "forget-container", "boxed"]
    monkeypatch.delenv("LEGION_ROLE", raising=False)
    monkeypatch.delenv("LEGION_TASK", raising=False)
    try:
        dispatch.start("boxed", account="claude-g")
        wait_for_guest_file(containers.state / "member-entered")
        if engine_gone:
            active = CliRunner().invoke(main, [*cli, "--engine-gone"])
            assert active.exit_code != 0
            assert "runner has stopped" in active.output
        offline.touch()
        monkeypatch.setattr(_stop_event, "WAIT_SECONDS", 2)
        with pytest.raises(_uv_tool.UvToolError, match=r"container cleanup is pending.*startup.*forget-container"):
            _uv_tool.stop_running(dispatch.home, updating=True)
        assert len(list(containers.state.glob("*.container"))) == 2
        assert _journal.pending_containers(dispatch.home)
        offline.unlink()
        if engine_gone:
            (containers.state / "engine-replaced").touch()
            next(path for path in containers.state.glob("*.container") if path != sibling).unlink()
            close = dispatch.close_dispatch("boxed")
            assert close["isError"]
            assert "run legion mcp dispatch -p action collect -p id boxed" in close["content"][0]["text"]
            calls = containers.calls()
            unconfirmed = CliRunner().invoke(main, cli)
            assert unconfirmed.exit_code != 0
            assert "Missing option '--engine-gone'" in unconfirmed.output
            with monkeypatch.context() as member:
                member.setenv("LEGION_ROLE", "member")
                refused = CliRunner().invoke(main, [*cli, "--engine-gone"])
            assert refused.exit_code != 0
            assert "Legion members cannot run legion commands" in refused.output
            assert _journal.pending_containers(dispatch.home)
            cleared = CliRunner().invoke(main, [*cli, "--engine-gone"])
            assert cleared.exit_code == 0, cleared.output
            assert "cleared: container cleanup for dispatch boxed" in cleared.output
            assert "already cleared" in CliRunner().invoke(main, [*cli, "--engine-gone"]).output
            assert containers.calls() == calls
        assert dispatch.wait("boxed", CONTAINED_WAIT).returncode == 3
        if engine_gone:
            assert collect_run(dispatch.home, "boxed", abandon=True).state == "abandoned"
        else:
            with pytest.raises(CollectError, match="has a result ready"):
                collect_run(dispatch.home, "boxed", abandon=True)
            assert collect_run(dispatch.home, "boxed").message == "collected: dispatch boxed"
            assert dispatch.wait("boxed", CONTAINED_WAIT).returncode == 3
            assert git(dispatch.worktree, "log", "-1", "--format=%s") == "initial"
        _uv_tool.stop_running(dispatch.home, updating=True)
        assert not _journal.pending_containers(dispatch.home)
        assert list(containers.state.glob("*.container")) == [sibling]
        assert not dispatch.close_dispatch("boxed")["isError"]
    finally:
        _stop_event.clear_stop(dispatch.home)
        hold.unlink(missing_ok=True)
        offline.unlink(missing_ok=True)


def test_contained_dispatch_refuses_when_docker_is_missing_before_reserving(dispatch: DispatchBench, containers: Containers) -> None:
    configure_guest(dispatch)
    containers.remove("docker")
    dispatch.refuse("boxed", "docker", account="claude-g")
    assert not _home.dispatch_journal(dispatch.home).exists()


def test_invalid_project_file_refuses_admission(dispatch: DispatchBench, containers: Containers) -> None:
    write_project(dispatch.repo, '{"schemaVersion": 1, "securityLevel": "sentinel"}')
    dispatch.refuse("plain", "project.json is not valid")
    assert containers.calls() == []


def test_dispatch_without_a_recorded_worker_refuses_repeat_and_resume(dispatch: DispatchBench) -> None:
    dispatch.start("old")
    assert dispatch.wait("old").returncode == 0
    with sqlite3.connect(_home.dispatch_journal(dispatch.home)) as db:
        db.execute("UPDATE dispatches SET launch = json_remove(launch, '$.worker'), session_id = ?", (SESSION,))
    message = "dispatch old has no recorded worker. Start a fresh dispatch with a new id."
    with pytest.raises(DispatchError) as repeated:
        dispatch.admit("old")
    assert str(repeated.value) == message
    with pytest.raises(DispatchError) as resumed:
        dispatch.admit("next", resume="old")
    assert str(resumed.value) == message


def test_rejected_and_repeated_requests_build_nothing(containers: Containers, dispatch: DispatchBench, monkeypatch: pytest.MonkeyPatch) -> None:
    configure_guest(dispatch)
    with monkeypatch.context() as caller:
        caller.delenv("LEGION_LAUNCH_ID")
        dispatch.refuse("no-receipt", "no Guardian launch for", account="claude-g")
    assert containers.builds() == []
    dispatch.start("boxed", account="claude-g")
    assert len(containers.builds()) == 3
    assert dispatch.start("boxed", account="claude-g")["skip"]
    assert len(containers.builds()) == 3
    assert dispatch.wait("boxed", CONTAINED_WAIT).returncode == 0


def test_invalid_project_file_stops_a_repeat_too(dispatch: DispatchBench) -> None:
    dispatch.start("plain")
    write_project(dispatch.repo, '{"schemaVersion": 1, "securityLevel": "sentinel"}')
    dispatch.refuse("plain", "project.json is not valid")


@pytest.mark.usefixtures("containers")
def test_contained_allows_separate_targets_after_an_account_rename(dispatch: DispatchBench) -> None:
    agent = configure_guest(dispatch)
    bound = [agent.tool, None, os.path.normcase(str(_home.resolve_directory(Path(agent.config_dir))))]
    assert reserve(dispatch.home, "held", account="old-name", repo=dispatch.repo, launch={"fingerprint": bound})
    worktree = second_worktree(dispatch)
    dispatch.start("second", worktree=worktree, account="claude-g")
    assert dispatch.wait("second", CONTAINED_WAIT).returncode == 0


def test_guest_folder_may_not_overlap_the_repository_or_worktree(dispatch: DispatchBench, containers: Containers) -> None:
    for number, folder in enumerate((dispatch.repo / "account", dispatch.worktree / "account", dispatch.repo)):
        settings = _home.settings_path(dispatch.home)
        data = json.loads(settings.read_text(encoding="utf-8"))
        folder.mkdir(parents=True, exist_ok=True)
        (folder / ".credentials.json").write_text("{}", encoding="utf-8")
        data["agents"] = [row for row in data["agents"] if row["id"] != "claude-g"] + [{"id": "claude-g", "tool": "claude", "configDir": str(folder), "worker": "container"}]
        settings.write_text(json.dumps(data), encoding="utf-8")
        dispatch.refuse(f"over-{number}", "overlaps the repository or worktree", account="claude-g")
    assert containers.builds() == []


def test_guest_folder_below_a_linked_parent_outside_the_home_is_refused(tmp_path: Path) -> None:
    real, outside = tmp_path / "real", tmp_path / "outside"
    (real / "acct").mkdir(parents=True)
    (real / "acct" / ".credentials.json").write_text("{}", encoding="utf-8")
    outside.mkdir()
    link(outside / "linked", real)
    home = tmp_path / "home"
    home.mkdir()
    agent = Agent.model_validate({"id": "claude-g", "tool": "claude", "configDir": str(outside / "linked" / "acct"), "worker": "container"})
    with pytest.raises(SecurityError, match="contains a link"):
        _security.guest_folder(home, agent, settings_for(agent))


def test_guest_folder_below_a_linked_home_is_refused(tmp_path: Path) -> None:
    real, redirected = tmp_path / "real", tmp_path / "redirected"
    real.mkdir()
    link(redirected, real)
    agent = guest(redirected)
    with pytest.raises(SecurityError, match="contains a link"):
        _security.guest_folder(redirected, agent, settings_for(agent))


def test_setup_and_install_never_run_the_host_cli_on_a_guest_folder(lifecycle: Lifecycle) -> None:
    lifecycle.enable("claude")
    lifecycle.add("claude")
    guest_folder = lifecycle.home / ".legion" / "agents" / "claude-g"
    guest_folder.mkdir(parents=True)
    data = json.loads(lifecycle.settings.read_text(encoding="utf-8"))
    data["agents"].append({"id": "claude-g", "tool": "claude", "configDir": str(guest_folder), "worker": "container"})
    lifecycle.settings.write_text(json.dumps(data), encoding="utf-8")
    lifecycle.invoke("setup")
    lifecycle.install()
    assert sorted(path.name for path in guest_folder.iterdir()) == []
    assert (lifecycle.account("claude") / "fake-cli.log").exists()


def test_explicit_setup_refuses_a_guest_account(lifecycle: Lifecycle) -> None:
    lifecycle.enable("claude")
    lifecycle.add("claude")
    folder = lifecycle.home / ".legion" / "agents" / "claude-g"
    data = json.loads(lifecycle.settings.read_text(encoding="utf-8"))
    data["agents"].append({"id": "claude-g", "tool": "claude", "configDir": str(folder), "guest": True})
    settings = json.dumps(data)
    lifecycle.settings.write_text(settings, encoding="utf-8")
    result = lifecycle.invoke("account", "add", "claude", "claude-g", "--source", str(lifecycle.source), "--yes", code=1)
    assert "Account claude-g uses the removed guest setting." in result.output
    assert "legion account add claude claude-g --container default. Keep its folder." in result.output
    assert lifecycle.settings.read_text(encoding="utf-8") == settings
    assert not folder.exists()


def test_host_launch_of_a_guest_account_is_refused(dispatch: DispatchBench) -> None:
    configure_guest(dispatch)
    with pytest.raises(LauncherError, match="runs in a local container"):
        run_account_result("claude-g", [], dispatch.home)


@pytest.fixture(scope="module")
def packaged_guest(tmp_path_factory: pytest.TempPathFactory) -> Path:
    image = tmp_path_factory.mktemp("guest-image")
    files = _contained._fixed_files(PLUGIN_ROOT / "containment")
    for bundled_tool in ("claude", "codex", "copilot"):
        assert f"skills/legion-{bundled_tool}/limits.py" in files
    assert "skills/legion-claude/stream.py" in files
    for name, content in files.items():
        if name == "guest.py":
            path = image / name
        elif name.startswith("legion/"):
            path = image / "plugin/src" / name
        elif name == "tools.json" or (name.startswith("skills/") and name.endswith(("/SKILL.md", "/limits.py", "/plan.py", "/stream.py", "/tool.json"))):
            path = image / "plugin" / name
        else:
            continue
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(content)
    fixture = image / "plugin/skills/legion-fixture"
    shutil.copytree(REPO / "tests/fixtures/tools/legion-fixture", fixture)
    catalog = image / "plugin/tools.json"
    data = json.loads(catalog.read_bytes())
    data["tools"].append({"id": "fixture"})
    catalog.write_text(json.dumps(data), encoding="utf-8")
    return image / "guest.py"


def test_contained_copilot_probe_reads_login_and_quota(tmp_path: Path, containers: Containers) -> None:
    home = tmp_path / "home"
    checked = _contained.preflight(home=home, tool="copilot")
    container = "a" * 64
    agent = Agent.model_validate({"id": "copilot-g", "tool": "copilot", "configDir": str(tmp_path / "account")})
    launch: dict[str, object] = {
        "container_owner": GUEST_TOKEN,
        "run_token": GUEST_TOKEN,
        "docker": str(checked.docker),
        "endpoint": checked.endpoint,
        "engine": checked.engine,
    }
    assert reserve(home, "boxed", account=agent.id, tool=agent.tool, launch=launch)
    assert _journal.claim(home, "boxed", os.getpid(), psutil.Process().create_time())
    assert _journal.record_container(home, "boxed", container)
    quota = copilot_quota("weekly", budgetMetadata={"entitlement": 40, "remainingPercentage": 75})
    (containers.state / "probe.json").write_text(json.dumps(copilot_replies([quota])), encoding="utf-8")

    reading = ContainedRun(home, "boxed").probe(agent, tmp_path, time.monotonic() + 10)

    assert reading.identity == ["github.com", "sample-user"]
    assert [(row.window, row.used) for row in reading.rows] == [("weekly", "25%"), ("paid", "unknown")]
    (call,) = [call for call in containers.calls() if "probe" in call]
    assert "COPILOT_HOME=/member/account" in call
    assert "CODEX_HOME=/member/account" not in call
    requests = (containers.state / "copilot.requests.jsonl").read_text(encoding="utf-8").splitlines()
    assert [json.loads(line)["method"] for line in requests] == ["auth.getStatus", "session.create", "session.quota.refresh", "session.delete"]


@pytest.mark.parametrize(("tool", "seconds"), [("claude", 8), ("codex", 8), ("copilot", 8), ("copilot", -1)])
def test_contained_guest_runs_its_packaged_reader(packaged_guest: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, tool: str, seconds: int) -> None:
    account = tmp_path / "account"
    account.mkdir()
    (account / ".credentials.json").write_text('{"claudeAiOauth":{"accessToken":"guest-fixture","expiresAt":1}}', encoding="utf-8")
    monkeypatch.setenv("CLAUDE_CONFIG_DIR", str(account))
    driver = """import json, os, runpy, sys, subprocess
import time as clock
from pathlib import Path
from time import time

# The image installs psutil and pydantic with their dependencies.
allowed_packages = {"legion", "psutil", "pydantic", "pydantic_core", "annotated_types", "typing_extensions", "typing_inspection"}

class GuestImports:
    def find_spec(self, fullname, path=None, target=None):
        package = fullname.partition(".")[0]
        # Python's platform build data is named per platform (for example _sysconfigdata__linux_x86_64-linux-gnu), so sys.stdlib_module_names omits it.
        if package not in sys.stdlib_module_names and package not in allowed_packages and not package.startswith("_sysconfigdata_"):
            raise ModuleNotFoundError(f"No module named {fullname!r} in the Contained image", name=fullname)

sys.meta_path.insert(0, GuestImports())

def check_argv(event, args):
    if event in ("subprocess.Popen", "os.exec"):
        assert "guest-fixture" not in repr(args[1])

sys.addaudithook(check_argv)
def run(words, **kwargs):
    if words[0] == "/usr/bin/security":
        return subprocess.CompletedProcess(words, 44)
    assert words == ["/usr/local/bin/claude", "-p", "/usage", "--output-format", "json", "--no-session-persistence", "--strict-mcp-config"]
    assert kwargs["stdin"] == kwargs["stdout"] == kwargs["stderr"] == subprocess.DEVNULL
    assert kwargs["timeout"] > 5
    (Path(os.environ["CLAUDE_CONFIG_DIR"]) / "renewal-attempted").touch()
    return subprocess.CompletedProcess(words, 0)

subprocess.run = run

def exec_probe(program, words):
    assert program == "/usr/bin/timeout"
    assert words[:2] == ["timeout", "--signal=KILL"]
    assert 5 < float(words[2].removesuffix("s")) <= 8
    if words[3] == sys.executable:
        assert words[4] == "-I"
        assert abs(float(words[6]) - (clock.monotonic() + float(words[2].removesuffix("s")) - 0.2)) < 0.00001
        sys.argv = words[5:]
        runpy.run_path(words[5], run_name="__main__")
    else:
        print(json.dumps(words[3:]))

os.execv = exec_probe
os.getuid = lambda: 1000
clock.monotonic = lambda: 10.0

sys.argv = [sys.argv[1], "probe", "a" * 32, str(time() + int(sys.argv[3])), "/usr/local/bin/" + sys.argv[2]]
runpy.run_path(sys.argv[0], run_name="__main__")
"""
    result = subprocess.run([sys.executable, "-I", "-B", "-c", driver, str(packaged_guest), tool, str(seconds)], capture_output=True, timeout=10, creationflags=hidden_creation_flags(), check=False)
    if seconds < 0:
        assert (result.returncode, result.stdout, result.stderr) == (124, b"", b"")
        return
    assert result.returncode == 0, result.stderr
    reply = json.loads(result.stdout)
    if tool == "claude":
        assert reply == {"error": "account login expired"}
        assert (account / "renewal-attempted").is_file()
    elif tool == "codex":
        assert reply == ["/usr/local/bin/codex", "app-server", "--listen", "stdio://"]
    else:
        assert reply == ["/usr/local/bin/copilot", "--headless", "--no-auto-update", "--stdio"]
    assert result.stderr == b""
