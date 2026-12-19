import json
import os
import runpy
import shutil
import stat
import subprocess
import sys
from collections.abc import Callable
from pathlib import Path
from unittest.mock import Mock

import pytest
from cli_runner import run
from container_fakes import SAFE_IMAGE, Containers
from legion.core import _plugin, _settings_io
from legion.core._settings_models import PersonalisationSettings, ToolDescriptor
from legion.services.dispatch import _contained
from legion.services.dispatch._container_base import BaseEngine, docker_client_environment
from legion.services.dispatch.container_environments import (
    ContainerEnvironmentError,
    LockRecord,
    canonical_grants,
    capture_source,
    decode_runtime_grants,
    encode_runtime_grants,
    load_lock,
    lock_path,
    repository_key,
    save_lock,
    verify_lock,
)
from legion.services.runs._named_run import Launch, RunRefusalError
from test_contained import link

NAME = "analysis"
IMAGE_ID = "sha256:" + "a" * 64
REFERENCE = f"registry.example:5000/team/base:stable@{IMAGE_ID}"
ENDPOINT = "unix:///var/run/docker.sock"
RELOCK = "Review analysis and run legion container lock analysis again."
UNSAFE = "Cannot safely read the build context for analysis; check its files and links."
PRIVATE = "The container approval folder must be private and outside exposed folders."
OwnerLock = tuple[Path, Path, Containers, Callable[..., tuple[int, str, str]]]


@pytest.mark.parametrize(
    ("tool", "variable", "override"),
    [
        ("claude", "CLAUDE_CONFIG_DIR", False),
        ("codex", "CODEX_HOME", False),
        ("codex", "FIXTURE_CODEX_HOME", True),
        ("copilot", "COPILOT_HOME", False),
        ("copilot", "FIXTURE_COPILOT_HOME", True),
    ],
)
def test_guest_member_uses_tool_descriptor(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, tool: str, variable: str, override: bool) -> None:
    plugin = _plugin.PLUGIN_ROOT
    descriptor = Path("skills") / f"legion-{tool}" / "tool.json"
    data = json.loads((plugin / descriptor).read_bytes())
    if override:
        data["configEnv"] = variable
    if tool == "copilot" and override:
        data["identityEnvironment"] = {
            "prefixes": ["COPILOT_", "GH_", "GITHUB_", "FIXTURE_AUTH_"],
            "configVariable": "FIXTURE_CONFIG_DIR",
            "directory": "fixture-empty",
            "guestDefaults": {"FIXTURE_UPDATE": "off"},
        }
    monkeypatch.setattr(sys, "path", sys.path.copy())
    member = runpy.run_path(str(plugin / "containment" / "guest.py"))["member"]
    launch = Launch(args=[], stdin=False, mode="review", author=("Member", "member@example.invalid"))
    grants = dict.fromkeys(("GH_TOKEN", "GITHUB_TOKEN", "OPENAI_API_KEY", "ANTHROPIC_API_KEY", "COPILOT_PROVIDERS_CONFIG", "fixture_auth_env", "FIXTURE_GRANT"), "fixture")
    command = member(tmp_path, ToolDescriptor.model_validate(data), launch, grants=grants)
    assert {key: value for key, value in command.env.items() if value == "/member/account"} == {variable: "/member/account"}
    if tool == "copilot" and override:
        assert "fixture_auth_env" not in command.env
        assert command.env["FIXTURE_CONFIG_DIR"] == "/opt/legion/fixture-empty"
        assert command.env["FIXTURE_UPDATE"] == "off"
    elif tool == "copilot":
        assert command.env["GH_CONFIG_DIR"] == "/opt/legion/gh-none"
    if tool == "copilot":
        assert {"GH_TOKEN", "GITHUB_TOKEN", "COPILOT_PROVIDERS_CONFIG"}.isdisjoint(command.env)
    else:
        assert {name: command.env[name] for name in grants} == grants
    assert command.env["FIXTURE_GRANT"] == grants["FIXTURE_GRANT"]


def test_guest_reopen_uses_the_tool_session_directory_and_argument(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    plugin = _plugin.PLUGIN_ROOT
    descriptor = Path("skills/legion-copilot/tool.json")
    data = json.loads((plugin / descriptor).read_bytes())
    data["memberResume"] = {"directory": "fixture-sessions", "argumentPrefix": "--fixture-reopen="}
    tool = ToolDescriptor.model_validate(data)
    monkeypatch.setattr(sys, "path", sys.path.copy())
    member = runpy.run_path(str(plugin / "containment/guest.py"))["member"]
    account = tmp_path / "account"
    monkeypatch.setitem(member.__globals__, "_ACCOUNT", str(account))
    session = "2bcddc9c-e843-4a9d-af69-006a21baf4aa"
    (account / "session-state" / session).mkdir(parents=True)
    launch = Launch(args=[f"--fixture-reopen={session}"], stdin=False, mode="review", author=("Member", "member@example.invalid"), session=session)

    with pytest.raises(RunRefusalError, match=r"Copilot session .* is missing from account container-profile"):
        member(tmp_path, tool, launch, grants={})
    (account / "fixture-sessions" / session).mkdir(parents=True)
    assert member(tmp_path, tool, launch, grants={}).command == ["/usr/local/bin/copilot", f"--fixture-reopen={session}"]


@pytest.mark.parametrize(("platform", "forwarded"), [("win32", True), ("linux", False), ("darwin", False)])
def test_docker_environment_limits_buildx_discovery_to_windows(monkeypatch: pytest.MonkeyPatch, platform: str, forwarded: bool) -> None:
    program_files = "C:/Program Files"
    monkeypatch.setenv("PROGRAMFILES", program_files)
    monkeypatch.setenv("UNRELATED_TOKEN", "synthetic")

    with monkeypatch.context() as patch:
        patch.setattr(sys, "platform", platform)
        environment = docker_client_environment()
        endpoint_environment = _contained.docker_environment(ENDPOINT)

    expected = program_files if forwarded else None
    assert environment.get("PROGRAMFILES") == expected
    assert endpoint_environment.get("PROGRAMFILES") == expected
    assert "UNRELATED_TOKEN" not in environment


def source_folder(repo: Path) -> Path:
    return repo / ".legion" / "containers" / NAME


@pytest.fixture
def owner_lock(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]) -> OwnerLock:
    checkout = tmp_path / "checkout"
    git = shutil.which("git")
    assert git is not None
    subprocess.run([git, "init", "-q", str(checkout)], check=True)
    home = tmp_path / "owner"
    docker = Containers(tmp_path / "docker")
    docker.on_path(monkeypatch)
    monkeypatch.chdir(checkout)
    monkeypatch.setattr(sys.stdin, "isatty", lambda: True)

    def lock(*options: str) -> tuple[int, str, str]:
        status = run(["--home", str(home), "container", "lock", NAME, *options])
        result = capsys.readouterr()
        return status, result.out, result.err

    return checkout, home, docker, lock


@pytest.mark.parametrize("phase", ["--build-secret", "--runtime-secret"])
@pytest.mark.parametrize("name", ["PROGRAMFILES", "ProgramFiles"])
def test_lock_refuses_programfiles_grants_before_contacting_docker(owner_lock: OwnerLock, phase: str, name: str) -> None:
    _, home, docker, lock = owner_lock
    status, _, error = lock(phase, name)

    assert status != 0
    assert f"Secret name {name} is reserved for launch controls" in error
    assert not docker.calls()
    assert not home.exists()


@pytest.mark.parametrize(
    ("restriction", "message"),
    [
        ("member", "Error: Legion members cannot run legion commands"),
        ("pipe", "Run legion container lock analysis in an interactive owner terminal."),
        ("outside", "Run legion container lock analysis from the host repository."),
        ("windows", "Docker is running Windows containers; switch Docker Desktop to Linux containers."),
        ("empty", "Provide exactly one Dockerfile or image in .legion/containers/analysis/."),
    ],
)
def test_lock_refusals_before_writes(owner_lock: OwnerLock, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, restriction: str, message: str) -> None:
    checkout, home, docker, lock = owner_lock
    if restriction == "member":
        monkeypatch.setenv("LEGION_ROLE", "member")
    elif restriction == "pipe":
        monkeypatch.setattr(sys.stdin, "isatty", lambda: False)
    elif restriction == "outside":
        # A bare repository has no checkout even when pytest's base sits inside this repository.
        outside = tmp_path / "outside.git"
        git = shutil.which("git")
        assert git is not None
        subprocess.run([git, "init", "--bare", "-q", str(outside)], check=True)
        monkeypatch.chdir(outside)
    elif restriction == "windows":
        (docker.state / "engine-os").write_text("windows", encoding="utf-8")
    else:
        source_folder(checkout).mkdir(parents=True)
    status, out, err = lock()
    assert (status, out, err.splitlines()[-1]) == (1, "", message)
    assert not home.exists()
    assert not (source_folder(checkout) / "Dockerfile").exists()
    assert not docker.builds()
    if restriction in ("member", "pipe", "outside"):
        assert not docker.calls()


def test_owner_locks_seeded_base_and_reuses_it(owner_lock: OwnerLock, monkeypatch: pytest.MonkeyPatch) -> None:
    checkout, home, docker, lock = owner_lock
    monkeypatch.setenv("PACKAGE_TOKEN", "")
    monkeypatch.setenv("UNRELATED_TOKEN", "synthetic-ungranted")
    folder = source_folder(checkout)
    (checkout / "outside").write_bytes(b"outside context")
    docker.set_image(Env=["BAKED_API_KEY=synthetic-baked", "BAKED_API_KEY=synthetic-baked"])
    status, out, err = lock("--build-secret", "PACKAGE_TOKEN", "--runtime-secret", "SERVICE_TOKEN")
    assert status == 0, err
    default = (_plugin.PLUGIN_ROOT / "containment" / "Dockerfile.base").read_bytes()
    assert (folder / "Dockerfile").read_bytes() == default
    assert sorted(path.name for path in folder.iterdir()) == ["Dockerfile"]
    assert default.decode().replace("\r\n", "\n") in err
    assert "Checking base prerequisites…" in err
    assert err.count("Warning: image sets potentially sensitive ENV BAKED_API_KEY.") == 1
    assert "synthetic-baked" not in err
    locked = load_lock(home, checkout, NAME)
    assert locked is not None
    assert locked.source_hash == capture_source(checkout, NAME).source_hash
    assert out == f"Locked analysis: source {locked.source_hash}, base {locked.base_image_id}.\n"
    assert locked.build_secrets == ("PACKAGE_TOKEN",)
    assert locked.runtime_secrets == ("SERVICE_TOKEN",)
    assert locked.base_image_id == SAFE_IMAGE["Id"]
    builds = json.loads((docker.state / "build.json").read_bytes())
    assert len(builds) == 1
    assert builds[0]["files"] == ["Dockerfile"]
    assert builds[0]["secret_names"] == ["PACKAGE_TOKEN"]
    (check,) = [call for call in docker.calls() if "run" in call]
    assert check[-3:] == [locked.base_image_id, "-s", "base"]
    assert "--mount" not in check
    assert "--entrypoint" in check
    monkeypatch.delenv("PACKAGE_TOKEN")
    assert lock("--build-secret", "PACKAGE_TOKEN", "--runtime-secret", "SERVICE_TOKEN")[:2] == (0, "skip: lock analysis (already done)\n")
    status, _, err = lock("--build-secret", "PACKAGE_TOKEN", "--runtime-secret", "OTHER_TOKEN")
    assert status == 0, err
    assert "SERVICE_TOKEN" in err
    updated = load_lock(home, checkout, NAME)
    assert updated is not None
    assert updated.runtime_secrets == ("OTHER_TOKEN",)
    assert len(docker.builds()) == 1

    status, _, err = lock()
    assert status == 0, err
    assert "--no-cache" in docker.builds()[-1]
    updated = load_lock(home, checkout, NAME)
    assert updated is not None
    assert updated.build_secrets == updated.runtime_secrets == ()


def test_owner_locks_pinned_image(owner_lock: OwnerLock) -> None:
    checkout, home, docker, lock = owner_lock
    folder = source_folder(checkout)
    folder.mkdir(parents=True)
    (folder / "image").write_text(REFERENCE + "\n", encoding="utf-8")
    assert lock("--build-secret", "PACKAGE_TOKEN")[2].splitlines()[-1] == "Build secrets require a Dockerfile source."
    assert not any("pull" in call for call in docker.calls())
    status, out, err = lock("--runtime-secret", "SERVICE_TOKEN")
    assert status == 0, err
    assert out.endswith(f"base {SAFE_IMAGE['Id']}.\n")
    assert any(call[-1] == REFERENCE and "pull" in call for call in docker.calls())
    assert not docker.builds()
    locked = load_lock(home, checkout, NAME)
    assert locked is not None
    assert locked.source_kind == "image"


@pytest.mark.parametrize(
    ("failure", "expected"),
    [
        ("missing", "Set build secret PACKAGE_TOKEN before locking analysis."),
        ("build", "Could not build the base for analysis; check its Dockerfile and build prerequisites."),
        ("collision", "Image ENV service_token conflicts with a granted secret; remove the baked ENV."),
        *[(item, f"Base for analysis requires: {item}.") for item in ("glibc Linux", "Git", "CA certificates", "POSIX shell", "GNU timeout", "useradd", "free UID 1000")],
        ("unknown", "Could not verify the base for analysis."),
    ],
)
def test_failed_relock_preserves_approval(owner_lock: OwnerLock, monkeypatch: pytest.MonkeyPatch, failure: str, expected: str) -> None:
    checkout, home, docker, lock = owner_lock
    status, _, err = lock()
    assert status == 0, err
    path = lock_path(home, checkout, NAME)
    previous = path.read_bytes()
    folder = source_folder(checkout)
    (folder / "companion").write_bytes(b"new source\n")
    monkeypatch.setenv("PACKAGE_TOKEN", "synthetic-build")
    if failure == "missing":
        monkeypatch.delenv("PACKAGE_TOKEN")
    elif failure == "build":
        (docker.state / "fail-build").write_text("synthetic-build", encoding="utf-8")
    elif failure == "collision":
        docker.set_image(Env=["service_token=synthetic-build"])
    else:
        (docker.state / "base-check").write_text(failure if failure != "unknown" else "synthetic-build", encoding="utf-8")
    status, out, err = lock("--build-secret", "PACKAGE_TOKEN", "--runtime-secret", "SERVICE_TOKEN")
    assert (status, out, err.splitlines()[-1]) == (1, "", expected)
    assert "synthetic-build" not in err
    assert path.read_bytes() == previous


@pytest.mark.parametrize("unreadable", [False, True], ids=["malformed", "read-error"])
def test_relock_only_replaces_malformed_approval(owner_lock: OwnerLock, monkeypatch: pytest.MonkeyPatch, unreadable: bool) -> None:
    checkout, home, docker, lock = owner_lock
    assert lock()[0] == 0
    path = lock_path(home, checkout, NAME)
    calls = docker.calls()
    if unreadable:
        previous = path.read_bytes()
        read_bytes = Path.read_bytes

        def read_with_failure(candidate: Path) -> bytes:
            if candidate == path:
                raise PermissionError
            return read_bytes(candidate)

        with monkeypatch.context() as patch:
            patch.setattr(Path, "read_bytes", read_with_failure)
            status, out, err = lock()
        assert (status, out, err.splitlines()[-1]) == (1, "", "Could not read the lock for analysis.")
        assert docker.calls() == calls
        assert path.read_bytes() == previous
    else:
        path.write_bytes(b"{")
        status, out, err = lock()
        assert status == 0, err
        assert out.startswith("Locked analysis:")
        assert load_lock(home, checkout, NAME) is not None
        assert len(docker.builds()) == 2


@pytest.fixture
def repo(tmp_path: Path) -> Path:
    path = tmp_path / "repo"
    folder = source_folder(path)
    folder.mkdir(parents=True)
    (folder / "Dockerfile").write_bytes(b"FROM scratch\n")
    return path


@pytest.fixture
def record(repo: Path) -> LockRecord:
    return LockRecord(
        source_kind="dockerfile",
        source_hash=capture_source(repo, NAME).source_hash,
        endpoint=ENDPOINT,
        engine_id="engine-1",
        platform="linux/amd64",
        base_image_id=IMAGE_ID,
        build_secrets=("BUILD_TOKEN",),
        runtime_secrets=("SERVICE_TOKEN",),
    )


def test_snapshot_captures_the_hashed_context(repo: Path) -> None:
    folder = source_folder(repo)
    original = capture_source(repo, NAME)
    (folder / "empty").mkdir()
    (folder / ".dockerignore").write_bytes(b"data\n")
    (folder / "Dockerfile.dockerignore").write_bytes(b"data\n")
    companion = folder / "data"
    companion.write_bytes(b"a\x00b")
    snapshot = capture_source(repo, NAME)
    assert snapshot.source_hash != original.source_hash
    assert snapshot.source_hash == capture_source(repo, NAME, capture=False).source_hash
    assert [(entry.path, entry.data) for entry in snapshot.entries] == [
        (".dockerignore", b"data\n"),
        ("Dockerfile", b"FROM scratch\n"),
        ("Dockerfile.dockerignore", b"data\n"),
        ("data", b"a\x00b"),
        ("empty", None),
    ]
    previous = snapshot.source_hash
    for path in (companion, folder / ".dockerignore", folder / "Dockerfile.dockerignore"):
        path.write_bytes(b"edited\r\n")
        updated = capture_source(repo, NAME).source_hash
        assert updated != previous
        previous = updated
    companion.unlink()
    assert capture_source(repo, NAME).source_hash != previous
    assert snapshot.entries[3].data == b"a\x00b"


@pytest.mark.skipif(os.name == "nt", reason="POSIX executable modes and FIFO")
def test_snapshot_modes_and_special_files(repo: Path) -> None:
    folder = source_folder(repo)
    initial = capture_source(repo, NAME).source_hash
    (folder / "Dockerfile").chmod(0o755)
    snapshot = capture_source(repo, NAME)
    assert snapshot.source_hash != initial
    assert snapshot.entries[0].mode == 0o755
    if sys.platform != "win32":
        os.mkfifo(folder / "fifo")
    with pytest.raises(ContainerEnvironmentError, match=UNSAFE):
        capture_source(repo, NAME)


@pytest.mark.parametrize("component", [".legion", ".legion/containers", ".legion/containers/analysis", ".legion/containers/analysis/extra"])
def test_snapshot_refuses_linked_components(repo: Path, tmp_path: Path, component: str) -> None:
    path = repo / component
    path.mkdir(exist_ok=True)
    target = tmp_path / "outside"
    path.rename(target)
    link(path, target)
    with pytest.raises(ContainerEnvironmentError, match=UNSAFE):
        capture_source(repo, NAME)


def test_snapshot_refuses_ambiguous_names(repo: Path) -> None:
    folder = source_folder(repo)
    (folder / "e\u0301").touch()
    (folder / "é").touch()
    if len(list(folder.iterdir())) != 3:
        pytest.skip("The filesystem already aliases Unicode-normalized names")
    with pytest.raises(ContainerEnvironmentError, match=UNSAFE):
        capture_source(repo, NAME)


def test_snapshot_refuses_hardlinks(repo: Path, tmp_path: Path) -> None:
    outside = tmp_path / "outside"
    outside.write_bytes(b"outside context")
    (source_folder(repo) / "companion").hardlink_to(outside)
    with pytest.raises(ContainerEnvironmentError, match=UNSAFE):
        capture_source(repo, NAME)


@pytest.mark.parametrize("ending", ["", "\n", "\r\n"])
def test_image_source_hashes_only_raw_reference(repo: Path, ending: str) -> None:
    folder = source_folder(repo)
    (folder / "Dockerfile").unlink()
    (folder / "image").write_bytes((REFERENCE + ending).encode())
    snapshot = capture_source(repo, NAME)
    assert (snapshot.kind, snapshot.image_reference, snapshot.entries) == ("image", REFERENCE, ())
    (folder / "unrelated").touch()
    assert capture_source(repo, NAME) == snapshot
    (folder / "image").write_bytes((REFERENCE + ("" if ending else "\n")).encode())
    assert capture_source(repo, NAME).source_hash != snapshot.source_hash


@pytest.mark.parametrize("text", ["busybox:latest", f" {REFERENCE}", f"{REFERENCE}\n\n", f"https://{REFERENCE}", f"user:pass@{REFERENCE}", f"{REFERENCE} --platform=linux/amd64"])
def test_bad_digest_refuses(repo: Path, text: str) -> None:
    folder = source_folder(repo)
    (folder / "Dockerfile").unlink()
    (folder / "image").write_bytes(text.encode())
    with pytest.raises(ContainerEnvironmentError, match="The image file must contain one image reference pinned by sha256 digest"):
        capture_source(repo, NAME)


def test_selector_and_missing_refusals(repo: Path) -> None:
    folder = source_folder(repo)
    (folder / "image").touch()
    for _ in range(2):
        with pytest.raises(ContainerEnvironmentError, match="Provide exactly one Dockerfile or image"):
            capture_source(repo, NAME)
        (folder / "Dockerfile").unlink(missing_ok=True)
        (folder / "image").unlink(missing_ok=True)
    folder.rmdir()
    with pytest.raises(ContainerEnvironmentError) as caught:
        capture_source(repo, NAME)
    assert str(caught.value) == "This repository has no container environment analysis."
    with pytest.raises(ContainerEnvironmentError, match="Use a lowercase container name starting with a letter"):
        capture_source(repo, "../analysis")


def test_repo_aliases_share_locks_and_clones_do_not(repo: Path, tmp_path: Path, record: LockRecord) -> None:
    alias, clone, home = (tmp_path / name for name in ("alias", "clone", "owner"))
    link(alias, repo)
    source_folder(clone).mkdir(parents=True)
    (source_folder(clone) / "Dockerfile").write_bytes(b"FROM scratch\n")
    assert repository_key(repo) == repository_key(alias) != repository_key(clone)
    assert capture_source(repo, NAME) == capture_source(alias, NAME) == capture_source(clone, NAME)
    assert save_lock(home, repo, NAME, record)
    path = lock_path(home, alias, NAME)
    assert path == home / ".legion" / "configuration" / "containers" / repository_key(repo) / "analysis.json"
    assert load_lock(home, alias, NAME) == record
    assert load_lock(home, clone, NAME) is None
    if os.name != "nt":
        assert stat.S_IMODE(path.stat().st_mode) == 0o600
        assert stat.S_IMODE(path.parent.parent.stat().st_mode) == 0o700
    original = path.read_bytes(), path.stat().st_mtime_ns
    assert set(json.loads(original[0])) == {"sourceKind", "sourceHash", "endpoint", "engineId", "platform", "baseImageId", "buildSecrets", "runtimeSecrets"}
    assert not save_lock(home, repo, NAME, record)
    assert (path.read_bytes(), path.stat().st_mtime_ns) == original


def test_failed_replace_preserves_the_lock(repo: Path, tmp_path: Path, record: LockRecord, monkeypatch: pytest.MonkeyPatch) -> None:
    home = tmp_path / "owner"
    save_lock(home, repo, NAME, record)
    path = lock_path(home, repo, NAME)
    original = path.read_bytes()

    def failed_replace(_source: Path, target: Path) -> Path:
        assert target == path
        raise PermissionError("fixture")

    monkeypatch.setattr(Path, "replace", failed_replace)
    with pytest.raises(ContainerEnvironmentError, match="Could not save the lock for analysis"):
        save_lock(home, repo, NAME, record.model_copy(update={"runtime_secrets": ()}))
    assert path.read_bytes() == original
    assert list(path.parent.iterdir()) == [path]


def test_approval_refuses_links_and_exposed_folders(repo: Path, tmp_path: Path, record: LockRecord) -> None:
    home = tmp_path / "owner"
    store = home / ".legion" / "configuration" / "containers"
    with pytest.raises(ContainerEnvironmentError, match=PRIVATE):
        save_lock(repo / "nested-home", repo, NAME, record)
    with pytest.raises(ContainerEnvironmentError, match=PRIVATE):
        save_lock(home, repo, NAME, record, worktree=home)
    settings = PersonalisationSettings.model_validate({"schemaVersion": 1, "channels": [], "agents": [{"id": "box", "tool": "codex", "worker": "container:analysis", "configDir": str(store)}]})
    _settings_io.save_locked(home, settings)
    with pytest.raises(ContainerEnvironmentError, match=PRIVATE):
        save_lock(home, repo, NAME, record)
    _settings_io.save_locked(home, PersonalisationSettings.model_validate({"schemaVersion": 1, "channels": [], "agents": []}))
    target = tmp_path / "outside"
    target.mkdir()
    link(store, target)
    with pytest.raises(ContainerEnvironmentError, match=PRIVATE):
        save_lock(home, repo, NAME, record)
    assert list(target.iterdir()) == []


def test_verify_requires_current_source_engine_platform_and_base(repo: Path, tmp_path: Path, record: LockRecord) -> None:
    home = tmp_path / "owner"

    def fixture_engine(endpoint: str, engine_id: str, platform: str, base_image_id: str | None) -> BaseEngine:
        engine = Mock(spec=BaseEngine, endpoint=endpoint, id=engine_id, platform=platform)
        engine.inspect.return_value = {"Id": base_image_id, "Config": {}} if base_image_id else None
        return engine

    def refusal(*, endpoint: str = ENDPOINT, engine_id: str = "engine-1", platform: str = "linux/amd64", base_image_id: str | None = IMAGE_ID) -> None:
        with pytest.raises(ContainerEnvironmentError) as caught:
            verify_lock(home, repo, NAME, fixture_engine(endpoint, engine_id, platform, base_image_id))
        assert str(caught.value) == RELOCK

    engine = fixture_engine(ENDPOINT, "engine-1", "linux/amd64", IMAGE_ID)
    with pytest.raises(ContainerEnvironmentError, match="Use a lowercase container name starting with a letter"):
        verify_lock(home, repo, "../bad", engine)
    refusal()
    save_lock(home, repo, NAME, record)
    assert verify_lock(home, repo, NAME, engine) == record
    refusal(endpoint="unix:///different.sock")
    refusal(engine_id="different-engine")
    refusal(platform="linux/arm64")
    refusal(base_image_id=None)
    refusal(base_image_id="sha256:" + "b" * 64)
    path = lock_path(home, repo, NAME)
    path.write_bytes(path.read_bytes().replace(IMAGE_ID.encode(), b"sha256:short"))
    refusal()
    assert save_lock(home, repo, NAME, record)
    (source_folder(repo) / "Dockerfile").write_bytes(b"FROM scratch\n# drift\n")
    refusal()
    (source_folder(repo) / "Dockerfile").unlink()
    source_folder(repo).rmdir()
    with pytest.raises(ContainerEnvironmentError) as caught:
        verify_lock(home, repo, NAME, engine)
    assert str(caught.value) == "This repository has no container environment analysis."


@pytest.mark.parametrize(
    "name",
    [
        "HOME",
        "tmp_token",
        "PATH",
        "LD_PRELOAD",
        "DYLD_INSERT_LIBRARIES",
        "PYTHONPATH",
        "Node_Options",
        "BASH_ENV",
        "ENV",
        "CODEX_HOME",
        "CODEX_THREAD_ID",
        "CLAUDE_CONFIG_DIR",
        "LEGION_TASK",
        "DOCKER_HOST",
        "BUILDKIT_HOST",
        "VIRTUAL_ENV",
        "__PYVENV_LAUNCHER__",
        "UV_PROJECT_ENVIRONMENT",
    ],
)
def test_reserved_grants(name: str) -> None:
    with pytest.raises(ContainerEnvironmentError, match=f"Secret name {name} is reserved for launch controls"):
        encode_runtime_grants({name: "synthetic value"})


def test_canonical_grants_and_runtime_encoding() -> None:
    assert canonical_grants(["Z", "A", "Z"], ["A", "B"], source_kind="dockerfile") == (("A", "Z"), ("A", "B"))
    with pytest.raises(ContainerEnvironmentError, match="Secret names differ only by case"):
        canonical_grants(["TOKEN"], ["Token"], source_kind="dockerfile")
    with pytest.raises(ContainerEnvironmentError, match="Use a portable environment variable name"):
        canonical_grants(["bad-name"], [], source_kind="dockerfile")
    with pytest.raises(ContainerEnvironmentError, match="Build secrets require a Dockerfile source"):
        canonical_grants(["TOKEN"], [], source_kind="image")
    values = {"Z": "", "NAME": "two\nlines é ☃"}
    payload = encode_runtime_grants(values)
    assert payload == '{"NAME":"two\\nlines é ☃","Z":""}'.encode()
    assert decode_runtime_grants(payload) == values
    at_limit = encode_runtime_grants({"A": "é" * 32764})
    assert len(at_limit) == 65536
    assert decode_runtime_grants(at_limit)["A"] == "é" * 32764
    with pytest.raises(ContainerEnvironmentError, match="Runtime secrets exceed the 64 KiB start limit"):
        encode_runtime_grants({"A": "é" * 32765})
    with pytest.raises(ContainerEnvironmentError, match="Runtime secrets exceed the 64 KiB start limit"):
        decode_runtime_grants(at_limit + b" ")


@pytest.mark.parametrize("payload", [b"[]", b'{"A":null}', b'{"A":"1","A":"2"}', b'{"A":"\\u0000"}', b'{"A":"\\ud800"}', b"\xff"])
def test_malformed_runtime_payload_is_rejected_without_values(payload: bytes) -> None:
    with pytest.raises(ContainerEnvironmentError, match="Could not deliver the granted runtime secrets; the member was not started"):
        decode_runtime_grants(payload)
