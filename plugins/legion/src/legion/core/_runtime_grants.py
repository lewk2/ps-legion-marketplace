# Validate container secret names and the bounded start payload on both sides.

import json
import re
from collections.abc import Iterable, Mapping
from typing import Literal

from legion.core._validate import identity_controls

SourceKind = Literal["dockerfile", "image"]
ENV_IDENTIFIER = re.compile(r"[A-Za-z_][A-Za-z0-9_]*")
# Also reserve the controls removed by launch_environment and member_environment.
_RESERVED = frozenset(
    {
        "HOME",
        "USER",
        "LOGNAME",
        "PATH",
        "PATHEXT",
        "PROGRAMFILES",
        "SHELL",
        "PWD",
        "OLDPWD",
        "CDPATH",
        "IFS",
        "ENV",
        "BASH_ENV",
        "BASHOPTS",
        "SHELLOPTS",
        "ZDOTDIR",
        "USERPROFILE",
        "APPDATA",
        "LOCALAPPDATA",
        "SYSTEMROOT",
        "WINDIR",
        "COMSPEC",
        "TEMP",
        "VIRTUAL_ENV",
        "__PYVENV_LAUNCHER__",
        "NODE_OPTIONS",
        "NODE_PATH",
        "NPM_CONFIG_USERCONFIG",
        "SSL_CERT_FILE",
        "SSL_CERT_DIR",
        "HTTP_PROXY",
        "HTTPS_PROXY",
        "FTP_PROXY",
        "ALL_PROXY",
        "NO_PROXY",
        "BUN_OPTIONS",
        "TZ",
    }
)
_RESERVED_PREFIXES = (
    "LEGION_",
    "TMP",
    "LD_",
    "DYLD_",
    "PYTHON",
    "DOCKER_",
    "BUILDKIT_",
    "BUILDX_",
    "BASH_FUNC_",
    "XDG_",
    "UV_",
    "GIT_CONFIG_",
)
RUNTIME_GRANT_LIMIT = 64 * 1024
_OVERSIZED = "Runtime secrets exceed the 64 KiB start limit."
RUNTIME_GRANT_REFUSAL = "Could not deliver the granted runtime secrets; the member was not started."
SUPERVISOR_GRANTS = "LEGION_RUNTIME_GRANTS"
START_GRANTS_REFUSED = b"runtime grants refused\n"


class ContainerEnvironmentError(ValueError):
    pass


def canonical_grants(build: Iterable[str], runtime: Iterable[str], *, source_kind: SourceKind) -> tuple[tuple[str, ...], tuple[str, ...]]:
    reserved, prefixes = identity_controls(grants=True)
    reserved_prefixes = _RESERVED_PREFIXES + prefixes
    seen: dict[str, str] = {}
    phases: list[tuple[str, ...]] = []
    for phase in (build, runtime):
        names: set[str] = set()
        for name in phase:
            if not isinstance(name, str) or not ENV_IDENTIFIER.fullmatch(name):
                raise ContainerEnvironmentError("Use a portable environment variable name for each secret.")
            upper = name.upper()
            if upper in reserved or upper in _RESERVED or upper.startswith(reserved_prefixes):
                raise ContainerEnvironmentError(f"Secret name {name} is reserved for launch controls.")
            if seen.setdefault(upper, name) != name:
                raise ContainerEnvironmentError("Secret names differ only by case.")
            names.add(name)
        phases.append(tuple(sorted(names)))
    build_names, runtime_names = phases
    if build_names and source_kind != "dockerfile":
        raise ContainerEnvironmentError("Build secrets require a Dockerfile source.")
    return build_names, runtime_names


def unique_object(pairs: list[tuple[str, object]]) -> dict[str, object]:
    result: dict[str, object] = {}
    for key, value in pairs:
        if key in result:
            raise ValueError
        result[key] = value
    return result


def encode_runtime_grants(values: Mapping[str, str]) -> bytes:
    _, names = canonical_grants((), values, source_kind="dockerfile")
    if any(not isinstance(value, str) or "\0" in value for value in values.values()):
        raise ContainerEnvironmentError(RUNTIME_GRANT_REFUSAL)
    if sum(len(name) + len(values[name]) for name in names) > RUNTIME_GRANT_LIMIT:
        raise ContainerEnvironmentError(_OVERSIZED)
    try:
        encoded = json.dumps({name: values[name] for name in names}, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
    except UnicodeError:
        raise ContainerEnvironmentError(RUNTIME_GRANT_REFUSAL) from None
    if len(encoded) > RUNTIME_GRANT_LIMIT:
        raise ContainerEnvironmentError(_OVERSIZED)
    return encoded


def decode_runtime_grants(payload: bytes) -> dict[str, str]:
    if len(payload) > RUNTIME_GRANT_LIMIT:
        raise ContainerEnvironmentError(_OVERSIZED)
    try:
        raw = json.loads(payload.decode("utf-8"), object_pairs_hook=unique_object)
    except (ValueError, RecursionError):
        raise ContainerEnvironmentError(RUNTIME_GRANT_REFUSAL) from None
    if not isinstance(raw, dict):
        raise ContainerEnvironmentError(RUNTIME_GRANT_REFUSAL)
    values: dict[str, str] = {}
    for name, value in raw.items():
        if not isinstance(value, str):
            raise ContainerEnvironmentError(RUNTIME_GRANT_REFUSAL)
        values[name] = value
    encode_runtime_grants(values)
    return values
