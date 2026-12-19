# The checks that must pass before a Contained member's container is started: tools, local Docker, image and closed profile.

import hashlib
import io
import json
import re
import sys
import tarfile
import tempfile
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path, PurePosixPath
from typing import IO

from filelock import FileLock, Timeout

from legion.core import _home, _run
from legion.core._plugin import PLUGIN_ROOT
from legion.core._run import RunResult, run_command
from legion.core._settings_models import ToolDescriptor
from legion.core._validate import placement_refusal
from legion.services.accounts._accounts import get_tool
from legion.services.accounts._launchers import find_command
from legion.services.dispatch import _container_base, container_environments
from legion.services.dispatch._security import SecurityError
from legion.services.dispatch._tool_version import (
    _VERSION,
    host_tool_version,
    reported_version,
    require_member_version,
)

DEFINITION = PLUGIN_ROOT / "containment"
# The Legion package itself; the image carries it beside the hooks that import it.
PACKAGE = Path(__file__).resolve().parents[2]
BUILD_SECONDS = 1800
CHECK_SECONDS = 60
GUEST_USER = "member"
# The only keys a Legion definition uses. The runner adds the keys that carry per-run paths and names them in `rendered`.
ALLOWED_KEYS = frozenset({"name", "image", "remoteUser", "containerUser", "updateRemoteUserUID", "overrideCommand", "runArgs"})
RUN_ARGS = frozenset({"--cap-drop=ALL", "--security-opt=no-new-privileges", "--runtime=runc"})
IMAGE_ID = re.compile(r"sha256:[0-9a-f]{64}")
_LABEL = "io.legion.container."
_BUILD_CONTRACT = "legion-container-v3"
# A build must not see the owner's proxy settings, which can carry credentials.
PROXY_ARGS = [f"{name}=" for word in ("HTTP", "HTTPS", "FTP", "NO", "ALL") for name in (f"{word}_PROXY", f"{word.lower()}_proxy")]


@dataclass(frozen=True)
class Container:
    docker: Path
    devcontainer: Path
    # The immutable ID checked in this preflight and used at launch.
    image: str
    endpoint: str
    engine: str
    runtime_secrets: tuple[str, ...] = ()


def profile_issues(config: object, rendered: frozenset[str] = frozenset()) -> list[str]:
    if not isinstance(config, dict):
        return ["the definition is not an object"]
    issues = [f"{key} is outside the closed profile" for key in config if key not in ALLOWED_KEYS | rendered]
    run_args = config.get("runArgs", [])
    if not isinstance(run_args, list) or any(not isinstance(argument, str) or argument not in RUN_ARGS for argument in run_args):
        issues.append("runArgs is outside the closed profile")
    return issues


# The Legion definition must also carry the values that make the profile closed, not only avoid forbidden keys.
def definition_profile_issues(config: object) -> list[str]:
    issues = profile_issues(config)
    if issues or not isinstance(config, dict):
        return issues
    issues = [f"{key} must name a non-root user ({GUEST_USER})" for key in ("remoteUser", "containerUser") if config.get(key) != GUEST_USER]
    if set(config.get("runArgs", [])) != RUN_ARGS:
        issues.append("runArgs must hold " + " and ".join(sorted(RUN_ARGS)))
    if config.get("updateRemoteUserUID") is not False:
        issues.append("updateRemoteUserUID must be false")
    if config.get("overrideCommand") is not True:
        issues.append("overrideCommand must be true")
    return issues


def definition_issues(folder: Path) -> list[str]:
    try:
        config = json.loads((folder / "devcontainer.json").read_text(encoding="utf-8"))
        base = (folder / "Dockerfile.base").read_text(encoding="utf-8")
    except (OSError, ValueError) as error:
        return [f"the Legion container definition cannot be read: {error}"]
    issues = definition_profile_issues(config)
    first = next((line for line in base.splitlines() if line and not line.startswith("#")), "")
    if not first.startswith("FROM ") or not container_environments._IMAGE_REFERENCE.fullmatch(first.removeprefix("FROM ")):
        issues.append("the packaged base must start from a digest-pinned image")
    return issues


def run(command: list[str], timeout: int = CHECK_SECONDS, *, env: dict[str, str] | None = None, cwd: Path | None = None, stdin: IO[bytes] | None = None) -> RunResult:
    try:
        result = run_command(command[0], command[1:], timeout, env, cwd) if stdin is None else run_command(command[0], command[1:], timeout, env, cwd, stdin=stdin)
    except OSError as error:
        raise SecurityError(f"{Path(command[0]).stem} {command[1]} did not finish: {error}") from None
    if result.timed_out:
        raise SecurityError(f"{Path(command[0]).stem} {command[1]} timed out")
    return result


def selected_local_endpoint(docker: Path, *, env: dict[str, str] | None = None) -> str:
    env = _container_base.docker_client_environment() if env is None else env
    endpoint = env.get("DOCKER_HOST")
    if endpoint and env.get("DOCKER_CONTEXT"):
        raise SecurityError("DOCKER_HOST and DOCKER_CONTEXT are both set; keep one so the Docker engine is unambiguous")
    if not endpoint:
        result = run([str(docker), "context", "inspect", "--format", "{{.Endpoints.docker.Host}}"], env=env)
        if result.exit_code or not result.output.strip():
            raise SecurityError("Docker could not resolve the selected context; select a working local context or set DOCKER_HOST to its local socket")
        endpoint = result.output.strip()
    if not local_endpoint(endpoint):
        raise SecurityError("Contained members need a local Docker engine; select a local Docker context or set DOCKER_HOST to its local socket")
    return endpoint


def local_endpoint(endpoint: str) -> bool:
    return endpoint.startswith(("unix:///", "npipe:////./pipe/")) and not any(char.isspace() for char in endpoint)


def docker_environment(endpoint: str) -> dict[str, str]:
    env = _container_base.docker_client_environment()
    env.pop("DOCKER_CONTEXT", None)
    env["DOCKER_HOST"] = endpoint
    return env


def docker_command(docker: Path, endpoint: str, *args: str) -> list[str]:
    return [str(docker), "--host", endpoint, *args]


def engine_id(docker: Path, endpoint: str, *, env: dict[str, str] | None = None) -> str:
    result = run(docker_command(docker, endpoint, "info", "--format", "{{.ID}}"), env=docker_environment(endpoint) if env is None else env)
    if result.exit_code or not result.output.strip():
        raise SecurityError("the Contained Docker engine is unavailable; start Docker and make sure this login can access its socket")
    return result.output.strip()


def _inspect(docker: Path, endpoint: str, image_id: str, env: dict[str, str]) -> dict[str, object] | None:
    result = run(docker_command(docker, endpoint, "image", "inspect", image_id), env=env)
    if result.exit_code:
        return None
    try:
        (image,) = json.loads(result.output)
    except ValueError:
        raise SecurityError("docker returned an unreadable image description") from None
    return image if isinstance(image, dict) else None


def _image_issues(image: dict[str, object]) -> list[str]:
    config = image.get("Config")
    if not isinstance(config, dict):
        return ["the image has no configuration"]
    issues = []
    if config.get("User") != GUEST_USER:
        issues.append("the image must run as the non-root user member")
    if config.get("WorkingDir") != "/work":
        issues.append("the image has an unexpected working directory")
    if config.get("Volumes"):
        issues.append("the image declares volumes")
    if config.get("Entrypoint"):
        issues.append("the image sets an entrypoint")
    health = config.get("Healthcheck")
    if health and (not isinstance(health, dict) or health.get("Test") != ["NONE"]):
        issues.append("the image sets a health check")
    labels = config.get("Labels") or {}
    try:
        metadata = json.loads(labels.get("devcontainer.metadata", "[]")) if isinstance(labels, dict) else None
    except (TypeError, ValueError):
        return [*issues, "the image metadata is not readable"]
    if metadata != [{"remoteUser": GUEST_USER}]:
        entries = metadata if isinstance(metadata, list) else [metadata]
        issues.extend(issue for entry in entries for issue in profile_issues(entry))
        issues.append("the image has unexpected Dev Container metadata")
    return issues


def _required(name: str) -> Path:
    found = find_command(name)
    if found is None:
        raise SecurityError(f"Contained members need {name} on PATH; ask the owner to install it")
    return found


def check_devcontainer(program: Path) -> None:
    if run([str(program), "--version"]).exit_code:
        raise SecurityError("the devcontainer command does not run; repair it and verify devcontainer --version")


def _fingerprint(*fields: str | bytes) -> str:
    digest = hashlib.sha256()
    for field in fields:
        data = field.encode("utf-8") if isinstance(field, str) else field
        digest.update(len(data).to_bytes(8, "big"))
        digest.update(data)
    return f"sha256:{digest.hexdigest()}"


def tool_dockerfile(tool: str) -> Path:
    return PLUGIN_ROOT / "skills" / f"legion-{tool}" / "Dockerfile"


def _fixed_files(definition: Path) -> dict[str, bytes]:
    files = {name: (definition / name).read_bytes() for name in ("Dockerfile", "guest.py", "check.sh")}
    files["check.sh"] = files["check.sh"].replace(b"\r\n", b"\n")
    files["plugin.json"] = (PLUGIN_ROOT / "plugin.json").read_bytes()
    files["tools.json"] = (PLUGIN_ROOT / "tools.json").read_bytes()
    for name, folder in (("skills", PLUGIN_ROOT / "skills"), ("hooks", PLUGIN_ROOT / "hooks"), ("legion", PACKAGE)):
        for path in folder.rglob("*"):
            relative = path.relative_to(folder)
            excluded = {"__pycache__", "_plugin_data"} & set(relative.parts)
            if not excluded and path.is_file() and path.suffix not in {".pyc", ".pyo"}:
                files[f"{name}/{relative.as_posix()}"] = path.read_bytes()
    return files


def _inputs_digest(files: dict[str, bytes]) -> str:
    # Packaged files use one fixed tar mode across platforms.
    return _fingerprint(_BUILD_CONTRACT, *(field for name, data in sorted(files.items()) for field in (name, data)))


def _default_base_files(definition: Path) -> dict[str, bytes]:
    return {"Dockerfile": (definition / "Dockerfile.base").read_bytes()}


def base_definition_hash(definition: Path) -> str:
    return _inputs_digest(_default_base_files(definition))


def _labels(image: dict[str, object]) -> dict[str, str]:
    config = image.get("Config")
    labels = config.get("Labels") if isinstance(config, dict) else None
    return {key.removeprefix(_LABEL): value for key, value in labels.items() if key.startswith(_LABEL) and isinstance(value, str)} if isinstance(labels, dict) else {}


def _image_ids(engine: _container_base.BaseEngine, labels: dict[str, str]) -> list[str]:
    filters = [arg for key, value in labels.items() for arg in ("--filter", f"label={_LABEL}{key}={value}")]
    listed = engine._run("image", "ls", "--all", "--no-trunc", "--format", "{{.ID}}", *filters)
    ids = listed.output.split()
    if listed.exit_code or any(not IMAGE_ID.fullmatch(id) for id in ids):
        raise SecurityError("Docker could not list Legion images.")
    return list(dict.fromkeys(ids))


def _image_handle(owner: str, image_id: str) -> str:
    return f"localhost/legion-{owner.removeprefix('sha256:')}:{image_id.removeprefix('sha256:')}"


def _bound_images(engine: _container_base.BaseEngine, labels: dict[str, str]) -> list[dict[str, object]]:
    images = []
    for id in _image_ids(engine, labels):
        image = engine.inspect(id)
        if image is not None and image["Id"] == id and labels.items() <= _labels(image).items():
            tags = image.get("RepoTags")
            if isinstance(tags, list) and _image_handle(labels["owner"], id) in tags:
                images.append(image)
    return images


def _base_labels(owner: str, engine: _container_base.BaseEngine, digest: str) -> dict[str, str]:
    return {"kind": "base", "owner": owner, "platform": engine.platform, "definition": digest}


def known_default_base(owner: str, engine: _container_base.BaseEngine, digest: str) -> str | None:
    images = _bound_images(engine, _base_labels(owner, engine, digest))
    return str(images[0]["Id"]) if images else None


@dataclass(frozen=True)
class _Selection:
    version: str | None
    base_id: str | None
    filters: dict[str, str]
    family: str

    def labels(self, base_id: str, version: str) -> dict[str, str]:
        return {
            **self.filters,
            "family": self.family,
            "base-id": base_id,
            "version": version,
            "fingerprint": _fingerprint(self.filters["selection"], base_id, version),
        }


def _selection(owner: str, engine: _container_base.BaseEngine, tool: str, fixed: dict[str, bytes], installer: bytes, definition: Path, base: str, base_id: str | None) -> _Selection:
    version = host_tool_version(tool)
    packaged = _inputs_digest({**fixed, "tool/Dockerfile": installer, "devcontainer.json": (definition / "devcontainer.json").read_bytes()})
    selection = _fingerprint(engine.platform, tool, packaged, base, version or "")
    family = _fingerprint(engine.platform, tool, base_id or "default")
    return _Selection(version, base_id, {"owner": owner, "kind": "final", "tool": tool, "platform": engine.platform, "selection": selection}, family)


def _valid_final(labels: dict[str, str]) -> bool:
    selection, base_id, version = (labels.get(key, "") for key in ("selection", "base-id", "version"))
    return bool(len(version) <= 512 and IMAGE_ID.fullmatch(selection) and IMAGE_ID.fullmatch(base_id) and re.fullmatch(_VERSION, version)) and labels.get("fingerprint") == _fingerprint(
        selection, base_id, version
    )


def _current_image(engine: _container_base.BaseEngine, selected: _Selection) -> dict[str, object] | None:
    for image in _bound_images(engine, selected.filters):
        labels = _labels(image)
        if (
            _valid_final(labels)
            and labels.get("family") == selected.family
            and (selected.base_id is None or labels["base-id"] == selected.base_id)
            and (selected.version is None or labels["version"] == selected.version)
            and not _image_issues(image)
        ):
            return image
    return None


def current_image_id(home: Path, engine: _container_base.BaseEngine, tool: str, base: str, *, base_id: str | None, record: container_environments.LockRecord | None) -> str | None:
    selected = _selection(container_environments.repository_key(home), engine, tool, _fixed_files(DEFINITION), tool_dockerfile(tool).read_bytes(), DEFINITION, base, base_id)
    image = _current_image(engine, selected)
    if image is None:
        return None
    container_environments.check_final_env(image, record, lambda _: None)
    return str(image["Id"])


def _build(engine: _container_base.BaseEngine, files: dict[str, bytes], options: list[str], failure: str) -> str:
    # The local image-store builder resolves the checked handoff tag locally with pulling disabled.
    with tempfile.TemporaryDirectory(prefix="legion-layer-") as scratch, tempfile.TemporaryFile() as context:
        root = Path(scratch)
        iidfile = root / "image-id"
        with tarfile.open(fileobj=context, mode="w") as archive:
            for name, data in sorted(files.items()):
                entry = tarfile.TarInfo(name)
                entry.size = len(data)
                entry.mode = 0o644
                archive.addfile(entry, io.BytesIO(data))
        context.seek(0)
        proxies = [arg for proxy in PROXY_ARGS for arg in ("--build-arg", proxy)]
        try:
            result = engine._run(
                "build",
                "--pull=false",
                "--platform",
                engine.platform,
                "--iidfile",
                str(iidfile),
                "--file",
                "Dockerfile",
                *proxies,
                *options,
                "-",
                timeout=BUILD_SECONDS,
                env={**engine.env, "DOCKER_BUILDKIT": "0"},
                cwd=root,
                stdin=context,
            )
            image_id = iidfile.read_text(encoding="ascii").strip() if result.exit_code == 0 else ""
        except (OSError, ValueError, SecurityError):
            raise SecurityError(failure) from None
    image = engine.inspect(image_id) if IMAGE_ID.fullmatch(image_id) else None
    if image is None or image["Id"] != image_id:
        raise SecurityError(failure)
    return image_id


def _label_options(labels: dict[str, str]) -> list[str]:
    return [arg for key, value in labels.items() for arg in ("--label", f"{_LABEL}{key}={value}")]


def _bind(engine: _container_base.BaseEngine, owner: str, image_id: str, failure: str) -> tuple[str, bool]:
    tag = _image_handle(owner, image_id)
    image = engine.inspect(image_id)
    if image is None or image["Id"] != image_id:
        raise SecurityError(failure)
    bound = engine.inspect(tag)
    created = bound is None
    if created:
        if engine._run("image", "tag", image_id, tag).exit_code:
            raise SecurityError(failure)
        bound = engine.inspect(tag)
    if bound is None or bound["Id"] != image_id:
        raise SecurityError(failure)
    return tag, created


def _remove_tool_handle(engine: _container_base.BaseEngine, tag: str, image_id: str, progress: Callable[[str], None]) -> None:
    try:
        image = engine.inspect(tag)
        if image is not None and image["Id"] == image_id and engine._run("image", "rm", "--no-prune", tag).exit_code:
            raise SecurityError("Docker refused to remove the build handle")
    except SecurityError:
        progress(f"Warning: could not remove the build handle for {image_id}.")


def _collect(engine: _container_base.BaseEngine, selected: _Selection, current: str, progress: Callable[[str], None]) -> None:
    labels = {key: value for key, value in selected.filters.items() if key != "selection"} | {"family": selected.family}
    try:
        older_ids = _image_ids(engine, labels)
    except SecurityError:
        progress("Warning: could not check for older Legion images.")
        return
    for id in older_ids:
        if id == current:
            continue
        try:
            image = engine.inspect(id)
            if image is None or image["Id"] != id or image.get("RepoTags") != [_image_handle(labels["owner"], id)] or image.get("RepoDigests"):
                continue
            evidence = _labels(image)
            if not labels.items() <= evidence.items() or not _valid_final(evidence) or _image_issues(image):
                continue
            if engine._run("image", "rm", "--no-prune", id).exit_code:
                raise SecurityError("Docker refused to remove the image")
        except SecurityError:
            progress(f"Warning: could not remove the older Legion image {id}.")


def _prepare(
    engine: _container_base.BaseEngine,
    selected: _Selection,
    descriptor: ToolDescriptor,
    base_files: dict[str, bytes],
    base_digest: str,
    installer: bytes,
    fixed: dict[str, bytes],
    name: str,
    signin: bool,
    progress: Callable[[str], None],
) -> dict[str, object]:
    tool, version, owner = descriptor.id, selected.version, selected.filters["owner"]
    subject = f"the default {tool} image" if signin else f"{name} for {tool}"
    progress(f"Preparing {subject} ({version or 'latest'})…")
    base_id = selected.base_id
    base_failure = f"Review {name} and run legion container lock {name} again." if base_id else "Could not build the default Legion base; check Docker and its network access."
    if base_id is None:
        labels = _base_labels(owner, engine, base_digest)
        base_id = known_default_base(owner, engine, base_digest) or _build(engine, base_files, _label_options(labels), base_failure)
    # Keep the base handle. Removing the only tag of a locked, untagged base can remove the base itself.
    base_tag, _ = _bind(engine, owner, base_id, base_failure)
    install_failure = f"Could not install {tool} {version} in the image." if version else f"Could not install the latest {tool} in the image."
    # The shipped recipes override this label before any intermediate step.
    options = ["--build-arg", f"BASE_IMAGE={base_tag}", "--build-arg", f"TOOL_VERSION={version or ''}", *_label_options({"kind": "tool"})]
    if version is None:
        options.append("--no-cache")
    tool_id = _build(engine, {"Dockerfile": installer}, options, install_failure)
    environment = _run.tool_environment({"HOME": "/root", "PATH": "/usr/local/bin:/usr/bin:/bin"}, descriptor, probe=PurePosixPath("/root"))
    check = engine._run(
        "run",
        "--rm",
        "--pull=never",
        "--platform",
        engine.platform,
        "--network=none",
        "--cap-drop=ALL",
        "--security-opt=no-new-privileges",
        "--entrypoint",
        "/usr/bin/env",
        tool_id,
        "-i",
        *(f"{key}={value}" for key, value in environment.items()),
        f"{_run.GUEST_BIN}/{descriptor.command}",
        *descriptor.version_check_args,
        "--version",
    )
    actual = reported_version(descriptor, check)
    if actual is None:
        require_member_version(descriptor, None, "container")
    if actual is None or (version is not None and actual != version):
        raise SecurityError(f"The image did not verify {tool} {version or 'latest'}.")
    labels = selected.labels(base_id, actual)
    fixed_failure = "Could not verify the Legion member image; check the base requirements."
    tool_tag, created = _bind(engine, owner, tool_id, fixed_failure)
    try:
        policy = descriptor.identity_environment
        config_dir = _run.GUEST_CONFIG_ROOT / policy.directory if policy and policy.directory else _run.GUEST_CONFIG_ROOT
        options = ["--build-arg", f"BASE_IMAGE={tool_tag}", "--build-arg", f"LEGION_GUEST_CONFIG_DIR={config_dir}", *_label_options(labels)]
        image_id = _build(engine, fixed, options, fixed_failure)
    finally:
        if created:
            _remove_tool_handle(engine, tool_tag, tool_id, progress)
    image = engine.inspect(image_id)
    if image is None or image["Id"] != image_id or not labels.items() <= _labels(image).items():
        raise SecurityError(f"Could not verify labels for the {tool} image.")
    if issues := _image_issues(image):
        raise SecurityError("; ".join(issues))
    return image


def preflight(
    definition: Path | None = None,
    *,
    home: Path,
    tool: str,
    name: str | None = None,
    repo: Path | None = None,
    worktree: Path | None = None,
    open_engine: Callable[[container_environments.LockRecord | None], _container_base.BaseEngine] | None = None,
    signin: bool = False,
    progress: Callable[[str], None] | None = None,
) -> Container:
    descriptor = get_tool(tool)
    if reason := placement_refusal(descriptor, "container"):
        raise SecurityError(reason)
    progress = progress or (lambda message: print(message, file=sys.stderr, flush=True))
    definition = DEFINITION if definition is None else definition
    if issues := definition_issues(definition):
        raise SecurityError("; ".join(issues))
    devcontainer = _required("devcontainer")

    def select_engine(record: container_environments.LockRecord | None) -> _container_base.BaseEngine:
        nonlocal engine
        engine = open_engine(record) if open_engine is not None else _container_base.BaseEngine()
        return engine

    engine = None
    record = None
    if name is not None:
        assert repo is not None
        record = container_environments.verify_lock(home, repo, name, worktree=worktree, open_engine=select_engine)
    else:
        select_engine(None)
    assert engine is not None
    runtime_secrets = record.runtime_secrets if record else ()
    base_id = record.base_image_id if record else None
    base_files = {} if record else _default_base_files(definition)
    base = base_id or _inputs_digest(base_files)
    installer = tool_dockerfile(tool).read_bytes()
    fixed = _fixed_files(definition)
    owner = container_environments.repository_key(home)
    selected = _selection(owner, engine, tool, fixed, installer, definition, base, base_id)
    image = _current_image(engine, selected)
    if image is None:
        guard = _home.run_folder(home) / f"container-build-{_fingerprint(engine.id).removeprefix('sha256:')}.lock"
        guard.parent.mkdir(parents=True, exist_ok=True)
        try:
            with FileLock(guard, timeout=10):
                engine.require_same_engine()
                image = _current_image(engine, selected)
                if image is None:
                    check_devcontainer(devcontainer)
                    image = _prepare(engine, selected, descriptor, base_files, base, installer, fixed, name or "default", signin, progress)
                    container_environments.check_final_env(image, record, progress)
                    engine.require_same_engine()
                    image_id = str(image["Id"])
                    _bind(engine, owner, image_id, "Could not bind the verified Legion member image on this engine.")
                    # Refuse after binding, so a repeat reuses this image, and before collecting, so a refusal never removes a usable cached image.
                    require_member_version(descriptor, _labels(image).get("version"), "container")
                    _collect(engine, selected, image_id, progress)
                    progress(f"Prepared {tool} {_labels(image)['version']} ({image['Id']}).")
                    return Container(engine.docker, devcontainer, image_id, engine.endpoint, engine.id, runtime_secrets)
        except Timeout:
            raise SecurityError("Container image preparation is busy; try again.") from None
    container_environments.check_final_env(image, record, progress)
    require_member_version(descriptor, _labels(image).get("version"), "container")
    return Container(engine.docker, devcontainer, str(image["Id"]), engine.endpoint, engine.id, runtime_secrets)
