# Named source snapshots, owner approvals and the interactive lock workflow.

import hashlib
import json
import os
import re
import stat
import sys
import unicodedata
from collections.abc import (
    Callable,
    Iterable,
    Iterator,
    Mapping,
)
from dataclasses import dataclass
from pathlib import Path, PureWindowsPath

from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    model_validator,
)
from pydantic.alias_generators import to_camel

from legion.core import _home, _runtime_grants, _settings_io
from legion.core._atomic_write import atomic_write_bytes
from legion.core._run import is_member
from legion.core._runtime_grants import (
    ENV_IDENTIFIER,
    ContainerEnvironmentError,
    SourceKind,
    canonical_grants,
    unique_object,
)
from legion.core._settings_models import INVALID_CONTAINER_NAME, ToolDescriptor, valid_container_name
from legion.core._skill_limits import load_limits
from legion.core._validate import load_descriptors
from legion.services.dispatch import _contained, _security
from legion.services.dispatch._container_base import BaseEngine, host_environment

RUNTIME_GRANT_LIMIT = _runtime_grants.RUNTIME_GRANT_LIMIT
decode_runtime_grants = _runtime_grants.decode_runtime_grants
encode_runtime_grants = _runtime_grants.encode_runtime_grants

_DIGEST = r"sha256:[0-9a-f]{64}"
_COMPONENT = r"[a-z0-9]+(?:(?:[._]|__|-+)[a-z0-9]+)*"
_REGISTRY = r"(?:[A-Za-z0-9]+(?:[.-][A-Za-z0-9]+)*|\[[0-9A-Fa-f:]+\])(?::[0-9]+)?"
_IMAGE_REFERENCE = re.compile(rf"((?:{_REGISTRY}/)?(?:{_COMPONENT}/)*{_COMPONENT})(?::[A-Za-z0-9_][A-Za-z0-9_.-]{{0,127}})?@{_DIGEST}")
_BAD_IMAGE = "The image file must contain one image reference pinned by sha256 digest."
_PRIVATE = "The container approval folder must be private and outside exposed folders."
_SENSITIVE_ENV = re.compile(r"(?:^|_)(?:TOKEN|PASSWORD|PASSWD|SECRET|PRIVATE_KEY|API_KEY)(?:_|$)", re.IGNORECASE)


class MissingSourceError(ContainerEnvironmentError):
    pass


def _relock(name: str) -> ContainerEnvironmentError:
    return ContainerEnvironmentError(f"Review {name} and run legion container lock {name} again.")


def _validate_name(name: str) -> None:
    if not valid_container_name(name):
        raise ContainerEnvironmentError(INVALID_CONTAINER_NAME)


def source_directory(repo: Path, name: str) -> Path:
    _validate_name(name)
    return _home.resolve_directory(repo) / ".legion" / "containers" / name


def _normalized(name: str) -> str:
    return unicodedata.normalize("NFC", name).casefold()


def _source_stat(path: Path) -> os.stat_result:
    info = path.lstat()
    if _home.is_reparse_stat(info):
        raise ValueError
    return info


def _identity(info: os.stat_result) -> tuple[int, ...]:
    return (info.st_dev, info.st_ino, info.st_mode, info.st_size, info.st_mtime_ns, info.st_nlink)


def _file_chunks(path: Path, root: Path, info: os.stat_result) -> Iterator[bytes]:
    # The opened object must be the same single-link regular file we checked in the checkout.
    if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1 or not _home.owner_path_safe(path, root):
        raise ValueError
    flags = os.O_RDONLY | getattr(os, "O_BINARY", 0) | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_NONBLOCK", 0)
    with os.fdopen(os.open(path, flags), "rb") as stream:
        expected = _identity(info)
        opened = os.fstat(stream.fileno())
        if _identity(opened) != expected or not _home.owner_path_safe(path, root):
            raise ValueError
        remaining = info.st_size
        while chunk := stream.read(min(remaining + 1, 1024 * 1024)):
            remaining -= len(chunk)
            if remaining < 0:
                raise ValueError
            yield chunk
        current = os.fstat(stream.fileno())
        # Windows path and handle stats can disagree about ctime. Compare handle ctime only to itself.
        if remaining or _identity(current) != expected or current.st_ctime_ns != opened.st_ctime_ns or not _home.owner_path_safe(path, root):
            raise ValueError
        if _identity(_source_stat(path)) != expected:
            raise ValueError


@dataclass(frozen=True)
class ContextEntry:
    path: str
    mode: int
    data: bytes | None  # None denotes a directory, including an empty one.


@dataclass(frozen=True)
class SourceSnapshot:
    kind: SourceKind
    source_hash: str
    entries: tuple[ContextEntry, ...] = ()
    image_reference: str | None = None


def _context_entries(folder: Path, root: Path) -> Iterator[tuple[str, os.stat_result]]:
    pending = [folder]
    while pending:
        directory = pending.pop()
        if not _home.owner_path_safe(directory, root):
            raise ValueError
        names: set[str] = set()
        for child in directory.iterdir():
            name = child.name
            normalized = _normalized(name)
            if normalized in names or name.endswith((".", " ")) or any(char in '<>:"\\|?*' or ord(char) < 32 for char in name) or PureWindowsPath(name).is_reserved():
                raise ValueError
            names.add(normalized)
            info = _source_stat(child)
            if stat.S_ISDIR(info.st_mode):
                pending.append(child)
            elif not stat.S_ISREG(info.st_mode):
                raise ValueError
            yield child.relative_to(folder).as_posix(), info


def _dockerfile_snapshot(folder: Path, root: Path, *, capture: bool) -> SourceSnapshot:
    digest = hashlib.sha256()

    def frame(data: bytes) -> None:
        digest.update(len(data).to_bytes(8))
        digest.update(data)

    frame(b"dockerfile")
    entries: list[ContextEntry] = []
    context = dict(_context_entries(folder, root))
    if "Dockerfile" not in context or not stat.S_ISREG(context["Dockerfile"].st_mode) or "image" in context:
        raise ValueError
    for relative, info in sorted(context.items()):
        directory = stat.S_ISDIR(info.st_mode)
        mode = stat.S_IMODE(info.st_mode)
        # Use explicit Linux context modes for files from Windows, which has no execute bit.
        if os.name == "nt":
            mode = 0o755 if directory else (0o644 if mode & stat.S_IWUSR else 0o444)
        frame(relative.encode("utf-8"))
        frame(b"directory" if directory else b"file")
        frame(mode.to_bytes(2))
        data = None
        if not directory:
            digest.update(info.st_size.to_bytes(8))
            chunks = bytearray()
            for chunk in _file_chunks(folder / relative, root, info):
                digest.update(chunk)
                if capture:
                    chunks.extend(chunk)
            if capture:
                data = bytes(chunks)
        if capture:
            entries.append(ContextEntry(relative, mode, data))
    return SourceSnapshot("dockerfile", f"sha256:{digest.hexdigest()}", tuple(entries))


def _image_snapshot(path: Path, root: Path, info: os.stat_result) -> SourceSnapshot:
    if info.st_size > 512:
        raise ContainerEnvironmentError(_BAD_IMAGE)
    raw = b"".join(_file_chunks(path, root, info))
    try:
        line = raw.decode("utf-8")
    except UnicodeDecodeError:
        raise ContainerEnvironmentError(_BAD_IMAGE) from None
    reference = line.removesuffix("\r\n") if line.endswith("\r\n") else line.removesuffix("\n")
    match = _IMAGE_REFERENCE.fullmatch(reference)
    if match is None or len(match[1]) > 255:
        raise ContainerEnvironmentError(_BAD_IMAGE)
    framed = b"".join(len(data).to_bytes(8) + data for data in (b"image", b"image", raw))
    return SourceSnapshot("image", f"sha256:{hashlib.sha256(framed).hexdigest()}", image_reference=reference)


def capture_source(repo: Path, name: str, *, capture: bool = True) -> SourceSnapshot:
    try:
        folder = source_directory(repo, name)
        root = folder.parents[2]
        for path in (folder.parent.parent, folder.parent, folder):
            try:
                mode = _source_stat(path).st_mode
            except FileNotFoundError:
                raise MissingSourceError(f"This repository has no container environment {name}.") from None
            if not stat.S_ISDIR(mode):
                raise ValueError
        selectors = [path for path in folder.iterdir() if _normalized(path.name) in ("dockerfile", "image")]
        if any(path.name not in ("Dockerfile", "image") for path in selectors):
            raise ValueError
        if len(selectors) != 1:
            raise ContainerEnvironmentError(f"Provide exactly one Dockerfile or image in .legion/containers/{name}/.")
        (selector,) = selectors
        info = _source_stat(selector)
        if not stat.S_ISREG(info.st_mode):
            raise ValueError
        if selector.name == "image":
            return _image_snapshot(selector, root, info)
        return _dockerfile_snapshot(folder, root, capture=capture)
    except ContainerEnvironmentError:
        raise
    except (OSError, ValueError, RuntimeError):
        raise ContainerEnvironmentError(f"Cannot safely read the build context for {name}; check its files and links.") from None


# Check approved names against the environment the detached runner inherits.
def runtime_grant_payload(environment_name: str, names: Iterable[str], environment: Mapping[str, str]) -> bytes | None:
    _, approved = canonical_grants((), names, source_kind="dockerfile")
    values = {}
    for name in approved:
        # Python's Windows environment uses uppercase keys. Keep the approved spelling in the Linux guest.
        key = name.upper() if os.name == "nt" else name
        if key not in environment:
            raise ContainerEnvironmentError(f"Set runtime secret {name} before running {environment_name}.")
        values[name] = environment[key]
    return encode_runtime_grants(values) if values else None


class LockRecord(BaseModel):
    model_config = ConfigDict(alias_generator=to_camel, populate_by_name=True, strict=True, frozen=True, extra="forbid", hide_input_in_errors=True)

    source_kind: SourceKind
    source_hash: str = Field(pattern=rf"^{_DIGEST}$")
    endpoint: str
    engine_id: str = Field(pattern=r"^[A-Za-z0-9._:-]+$")
    platform: str = Field(pattern=r"^linux/[a-z0-9_]+(?:/[a-z0-9]+)?$")
    base_image_id: str = Field(pattern=rf"^{_DIGEST}$")
    build_secrets: tuple[str, ...]
    runtime_secrets: tuple[str, ...]

    @model_validator(mode="after")
    def validate_evidence(self) -> "LockRecord":
        if not self.endpoint.isprintable() or not _contained.local_endpoint(self.endpoint):
            raise ValueError("Use a local Docker endpoint.")
        names = canonical_grants(self.build_secrets, self.runtime_secrets, source_kind=self.source_kind)
        if names != (self.build_secrets, self.runtime_secrets):
            raise ValueError("Use canonical grant names.")
        return self


def repository_key(repo: Path) -> str:
    resolved = _home.resolve_directory(repo)
    return hashlib.sha256(os.fsencode(os.path.normcase(str(resolved)))).hexdigest()


def _private_paths(path: Path) -> bool:
    if not _home.owner_path_safe(path, Path(path.anchor)):
        return False
    for entry, kind in ((path.parent.parent, stat.S_ISDIR), (path.parent, stat.S_ISDIR), (path, stat.S_ISREG)):
        try:
            info = entry.lstat()
        except FileNotFoundError:
            continue
        if not kind(info.st_mode) or (os.name != "nt" and (info.st_uid != os.getuid() or stat.S_IMODE(info.st_mode) & 0o077)):
            return False
        if entry == path and info.st_nlink != 1:
            return False
    return True


def lock_path(home: Path, repo: Path, name: str, *, worktree: Path | None = None) -> Path:
    _validate_name(name)
    try:
        path = _home.full_path(_home.container_locks(home) / repository_key(repo) / f"{name}.json")
        if not _private_paths(path):
            raise ValueError
        roots = (repo,) if worktree is None else (repo, worktree)
        _security.check_container_lock_location(home, *roots)
        return path
    except (OSError, ValueError, RuntimeError, _security.SecurityError, _settings_io.SettingsError):
        raise ContainerEnvironmentError(_PRIVATE) from None


def _read_lock(path: Path) -> LockRecord | None:
    try:
        data = path.read_bytes()
    except FileNotFoundError:
        return None
    raw = json.loads(data.decode("utf-8"), object_pairs_hook=unique_object)
    if not isinstance(raw, dict) or raw.keys() != {to_camel(name) for name in LockRecord.model_fields}:
        raise ValueError
    return LockRecord.model_validate_json(data)


def load_lock(home: Path, repo: Path, name: str, *, worktree: Path | None = None) -> LockRecord | None:
    path = lock_path(home, repo, name, worktree=worktree)
    try:
        return _read_lock(path)
    except (OSError, ValueError, RecursionError):
        raise _relock(name) from None


def save_lock(home: Path, repo: Path, name: str, record: LockRecord, *, worktree: Path | None = None) -> bool:
    path = lock_path(home, repo, name, worktree=worktree)
    try:
        data = (record.model_dump_json(by_alias=True, indent=2) + "\n").encode("utf-8")
        checked = LockRecord.model_validate_json(data)
        try:
            if _read_lock(path) == checked:
                return False
        except (ValueError, RecursionError):
            # A fresh approval can replace an invalid record at a safe path.
            pass
        store = path.parent.parent
        store.mkdir(parents=True, exist_ok=True, mode=0o700)
        path.parent.mkdir(exist_ok=True, mode=0o700)
        if not _private_paths(path):
            raise OSError
        atomic_write_bytes(path, data, keep_mode=False, verify=lambda: _private_paths(path))
    except (OSError, ValueError):
        raise ContainerEnvironmentError(f"Could not save the lock for {name}.") from None
    return True


def _same_source(source: SourceSnapshot | None, record: LockRecord) -> bool:
    return source is not None and (source.kind, source.source_hash) == (record.source_kind, record.source_hash)


def _same_engine(engine: BaseEngine, record: LockRecord) -> bool:
    return (engine.endpoint, engine.id, engine.platform) == (record.endpoint, record.engine_id, record.platform)


def _inspect_base(engine: BaseEngine, record: LockRecord) -> dict[str, object] | None:
    image = engine.inspect(record.base_image_id)
    return image if image is not None and image["Id"] == record.base_image_id else None


def verify_lock(
    home: Path,
    repo: Path,
    name: str,
    engine: BaseEngine | None = None,
    *,
    worktree: Path | None = None,
    open_engine: Callable[[LockRecord], BaseEngine] | None = None,
) -> LockRecord:
    _validate_name(name)
    try:
        source = capture_source(repo, name, capture=False)
        record = load_lock(home, repo, name, worktree=worktree)
    except MissingSourceError:
        raise
    except (ContainerEnvironmentError, _security.SecurityError):
        raise _relock(name) from None
    if record is None or not _same_source(source, record):
        raise _relock(name)
    if engine is None:
        engine = open_engine(record) if open_engine is not None else BaseEngine()
    image = _inspect_base(engine, record) if _same_engine(engine, record) else None
    if image is None:
        raise _relock(name)
    check_final_env(image, record, lambda _: None)
    return record


def check_final_env(image: dict[str, object], record: LockRecord | None, progress: Callable[[str], None]) -> None:
    names = (*record.build_secrets, *record.runtime_secrets) if record is not None else ()
    _check_image_env(image, {key.upper() for key in names}, "Could not verify the Legion member image; check the base requirements.", progress)


def _named_evidence(home: Path, folder: Path, name: str) -> tuple[Path, SourceSnapshot | None, LockRecord | None, str]:
    try:
        repo = _host_checkout(folder, name)
    except ContainerEnvironmentError:
        repo = _home.resolve_directory(folder)
    path = source_directory(repo, name)
    source = None
    try:
        source = capture_source(repo, name, capture=False)
        path /= "Dockerfile" if source.kind == "dockerfile" else "image"
    except ContainerEnvironmentError:
        pass
    try:
        record = load_lock(home, repo, name)
    except ContainerEnvironmentError:
        return path, source, None, "changed"
    if source is None and record is not None:
        path /= "Dockerfile" if record.source_kind == "dockerfile" else "image"
    return path, source, record, "changed" if record is not None else "not locked"


def environment_info(home: Path, folder: Path, name: str) -> list[str]:
    _validate_name(name)
    settings = _settings_io.load_or_empty(home)
    selector = "container" if name == "default" else f"container:{name}"
    accounts = sorted(agent.id for agent in settings.agents if agent.worker == selector)
    definition = _contained.DEFINITION
    state = "not locked"
    source_hash = None
    record = None
    base_id = None
    try:
        engine = BaseEngine()
    except _security.SecurityError:
        engine = None
    if name == "default":
        path = definition / "Dockerfile.base"
        source_hash = _contained.base_definition_hash(definition)
        if engine is not None:
            try:
                base_id = _contained.known_default_base(repository_key(home), engine, source_hash)
            except _security.SecurityError:
                engine = None
    else:
        path, source, record, state = _named_evidence(home, folder, name)
        source_hash = source.source_hash if source is not None else None
        if record is not None and engine is not None:
            try:
                if _inspect_base(engine, record) is not None:
                    base_id = record.base_image_id
                    if _same_source(source, record) and _same_engine(engine, record):
                        state = "locked"
                else:
                    engine.require_same_engine()
            except _security.SecurityError:
                engine = None
    image_status = "unavailable" if engine is None else "not built"
    labels = {tool.id: load_limits(tool.id, "LABEL").LABEL for tool in load_descriptors(ToolDescriptor, "tool.json") if tool.install.container}
    lines = [
        f"Source: {path}",
        *(f"{label} Dockerfile: {_contained.tool_dockerfile(tool)}" for tool, label in labels.items()),
        f"Fixed Dockerfile: {definition / 'Dockerfile'}",
        f"Current source hash: {source_hash or 'unavailable'}",
        f"Recorded source hash: {record.source_hash if record else 'none'}",
        f"Recorded base ID: {record.base_image_id if record else 'none'}",
        f"Local base ID: {base_id or image_status}",
    ]
    for tool, label in labels.items():
        result = image_status
        if engine is not None and source_hash is not None and (name == "default" or state == "locked"):
            try:
                named_id = base_id if record is not None else None
                result = _contained.current_image_id(home, engine, tool, named_id or source_hash, base_id=named_id, record=record) or "not built"
            except (OSError, ContainerEnvironmentError, _security.SecurityError):
                result = "unavailable"
        lines.append(f"{label} image: {result}")
    return [*lines, f"Accounts: {', '.join(accounts) or 'none'}", f"Container {name}: {state}."]


def _source_for_lock(repo: Path, name: str, progress: Callable[[str], None]) -> SourceSnapshot:
    try:
        return capture_source(repo, name)
    except MissingSourceError:
        pass
    folder = source_directory(repo, name)
    path = folder / "Dockerfile"
    try:
        if not _home.owner_path_safe(path, repo):
            raise OSError
        base = (_contained.DEFINITION / "Dockerfile.base").read_bytes()
        progress(f"Creating {path.relative_to(repo).as_posix()} from the packaged base:")
        progress(base.decode("utf-8").replace("\r\n", "\n").removesuffix("\n"))
        folder.mkdir(parents=True)
        with path.open("xb") as stream:
            stream.write(base)
    except (OSError, ValueError):
        raise ContainerEnvironmentError(f"Could not create the base source for {name}.") from None
    return capture_source(repo, name)


def _check_image_env(image: dict[str, object], grants: set[str], failure: str, progress: Callable[[str], None]) -> None:
    config = image.get("Config")
    if not isinstance(config, dict):
        raise ContainerEnvironmentError(failure)
    env = config.get("Env")
    if env is None:
        return
    if not isinstance(env, list) or any(not isinstance(item, str) or "=" not in item for item in env):
        raise ContainerEnvironmentError(failure)
    names = sorted({item.partition("=")[0] for item in env})
    collision = next((key for key in names if key.upper() in grants), None)
    if collision is not None:
        raise ContainerEnvironmentError(f"Image ENV {collision} conflicts with a granted secret; remove the baked ENV.")
    for key in names:
        if ENV_IDENTIFIER.fullmatch(key) and _SENSITIVE_ENV.search(key):
            progress(f"Warning: image sets potentially sensitive ENV {key}.")


def _host_checkout(folder: Path, name: str) -> Path:
    # Find the checkout containing the invocation, independent of Git environment overrides.
    outside = f"Run legion container lock {name} from the host repository."
    try:
        git = _contained._required("git")
        top = _contained.run([str(git), "rev-parse", "--show-toplevel"], env=host_environment(), cwd=folder)
        if top.exit_code or not top.output.strip():
            raise ValueError
        return _home.resolve_directory(Path(top.output.rstrip("\r\n")))
    except (OSError, RuntimeError, ValueError, _security.SecurityError):
        raise ContainerEnvironmentError(outside) from None


def lock_environment(home: Path, folder: Path, name: str, *, build_secrets: Iterable[str], runtime_secrets: Iterable[str], progress: Callable[[str], None]) -> str:
    if is_member(os.environ):
        raise ContainerEnvironmentError("A member cannot lock a container environment.")
    _validate_name(name)
    if name == "default":
        raise ContainerEnvironmentError("default is Legion's own container; choose another name.")
    if not sys.stdin.isatty():
        raise ContainerEnvironmentError(f"Run legion container lock {name} in an interactive owner terminal.")

    repo = _host_checkout(folder, name)
    path = lock_path(home, repo, name)
    try:
        previous = _read_lock(path)
    except (ValueError, RecursionError):
        # A fresh approval may replace a corrupt record at a safe location.
        previous = None
    except OSError:
        raise ContainerEnvironmentError(f"Could not read the lock for {name}.") from None
    canonical = canonical_grants(build_secrets, runtime_secrets, source_kind="dockerfile")
    progress(f"Checking Docker for {name}…")
    engine = BaseEngine()
    source = _source_for_lock(repo, name, progress)
    build, runtime = canonical_grants(*canonical, source_kind=source.kind)
    verify_failure = f"Could not verify the base for {name}."
    image = None
    if previous is not None and (previous.source_kind, previous.source_hash, previous.endpoint, previous.engine_id, previous.platform, previous.build_secrets) == (
        source.kind,
        source.source_hash,
        engine.endpoint,
        engine.id,
        engine.platform,
        build,
    ):
        try:
            image = engine.inspect(previous.base_image_id)
        except _security.SecurityError:
            raise ContainerEnvironmentError(verify_failure) from None
        if image is not None and image["Id"] != previous.base_image_id:
            image = None
        if image is not None and previous.runtime_secrets == runtime:
            return f"skip: lock {name} (already done)"

    selector = "Dockerfile" if source.kind == "dockerfile" else "image"
    progress(f"Lock {name}: .legion/containers/{name}/{selector}, {source.source_hash}")
    for phase, names, old in (
        ("Build", build, previous.build_secrets if previous else ()),
        ("Runtime", runtime, previous.runtime_secrets if previous else ()),
    ):
        removed = sorted(set(old) - set(names))
        suffix = f" (removed: {', '.join(removed)})" if removed else ""
        progress(f"{phase} secrets: {', '.join(names) or 'none'}{suffix}")

    needs_check = image is None
    if image is None:
        image = _prepare_base(engine, source, name, build, no_cache=previous is not None and previous.build_secrets != build, progress=progress)
    _check_image_env(image, {key.upper() for key in (*build, *runtime)}, verify_failure, progress)
    if needs_check:
        progress("Checking base prerequisites…")
        try:
            missing = engine.check(str(image["Id"]))
        except (OSError, _security.SecurityError):
            raise ContainerEnvironmentError(verify_failure) from None
        if missing:
            raise ContainerEnvironmentError(f"Base for {name} requires: {', '.join(missing)}.")
    engine.require_same_engine()
    record = LockRecord(
        source_kind=source.kind,
        source_hash=source.source_hash,
        endpoint=engine.endpoint,
        engine_id=engine.id,
        platform=engine.platform,
        base_image_id=str(image["Id"]),
        build_secrets=build,
        runtime_secrets=runtime,
    )
    save_lock(home, repo, name, record)
    return f"Locked {name}: source {record.source_hash}, base {record.base_image_id}."


def _prepare_base(engine: BaseEngine, source: SourceSnapshot, name: str, build: tuple[str, ...], *, no_cache: bool, progress: Callable[[str], None]) -> dict[str, object]:
    if source.image_reference is not None:
        progress(f"Resolving {source.image_reference} for {name}…")
        failure = f"Could not resolve the pinned image for {name} on this engine."
        try:
            image_id = engine.resolve(source.image_reference)
        except _security.SecurityError:
            raise ContainerEnvironmentError(failure) from None
    else:
        secrets = {}
        for key in build:
            if key not in os.environ:
                raise ContainerEnvironmentError(f"Set build secret {key} before locking {name}.")
            secrets[key] = os.environ[key]
        progress(f"Building base for {name}…")
        failure = f"Could not build the base for {name}; check its Dockerfile and build prerequisites."
        try:
            image_id = engine.build(source, secrets, no_cache=no_cache)
        except (OSError, ValueError, _security.SecurityError):
            raise ContainerEnvironmentError(failure) from None
    if not image_id:
        raise ContainerEnvironmentError(failure)
    if _contained.IMAGE_ID.fullmatch(image_id):
        try:
            image = engine.inspect(image_id)
        except _security.SecurityError:
            image = None
        if image is not None and image["Id"] == image_id:
            return image
    raise ContainerEnvironmentError(f"Could not verify the base for {name}.")
