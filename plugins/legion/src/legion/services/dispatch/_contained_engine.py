# Check and remove only the container that carries a host-generated dispatch label.

import json
import re
from dataclasses import dataclass
from pathlib import Path, PurePosixPath
from typing import NotRequired, TypedDict

from filelock import FileLock

from legion.core import _home
from legion.services.dispatch import _contained
from legion.services.dispatch._contained import GUEST_USER
from legion.services.dispatch._container_base import docker_client_environment
from legion.services.dispatch._security import SecurityError
from legion.services.runs._entry import RunLayout, run_layout

GUEST_ACCOUNT = "/member/account"
GUEST_TOOLS = {"claude": "/usr/local/bin/claude", "codex": "/usr/local/bin/codex", "copilot": "/usr/local/bin/copilot"}
OWNER_LABEL = "org.legion.dispatch"
UP_RESULT = "up.json"
UP_SECONDS = 60
CONTAINER_ID = re.compile(r"[0-9a-f]{64}")


class RecordedLaunch(TypedDict):
    worker: NotRequired[str]
    container_owner: str
    docker: str
    devcontainer: str
    endpoint: str
    engine: str
    image: str
    commit: str
    ref: str | None
    launch_id: str
    run_token: str
    placement_directories: list[list[int]]
    attachment_directory: NotRequired[str]
    runtime_secrets: NotRequired[list[str]]


def run_folder(home: Path, launch: RecordedLaunch) -> Path:
    token = launch["container_owner"]
    if not re.fullmatch(r"[0-9a-f]{32}", token):
        raise SecurityError("the recorded Contained container owner is invalid")
    folder = _home.run_folder(home) / f"contained-{token}"
    if not _home.owner_path_safe(folder, home):
        raise SecurityError(_home.link_refusal(folder))
    return folder


def placement_directories(repo: Path, account: Path) -> list[list[int]]:
    identities = []
    for path in (repo, account):
        info = _home.resolve_directory(path).stat()
        identities.append([info.st_dev, info.st_ino])
    return identities


def guest_layout(token: str) -> RunLayout:
    return run_layout(PurePosixPath("/work/runs"), token)


@dataclass(frozen=True)
class AccountMount:
    source: Path

    def argument(self) -> str:
        source = str(self.source)
        if any(char in source for char in ',"$\r\n'):
            raise SecurityError("a Contained bind source has characters the Docker mount syntax cannot safely pass")
        return f"type=bind,source={source},target={GUEST_ACCOUNT}"

    def matches(self, actual: dict[str, object]) -> bool:
        source = actual.get("Source")
        return (
            actual.get("Type") == "bind"
            and actual.get("Destination") == GUEST_ACCOUNT
            and actual.get("RW") is True
            and actual.get("Propagation") == "rprivate"
            and isinstance(source, str)
            and Path(source).is_absolute()
            and _home.same_path(_home.resolve_directory(Path(source)), _home.resolve_directory(self.source))
        )


@dataclass(frozen=True)
class Owner:
    token: str
    docker: Path
    endpoint: str
    engine: str

    @classmethod
    def from_launch(cls, launch: RecordedLaunch) -> "Owner":
        token = launch.get("container_owner", "")
        if not re.fullmatch(r"[0-9a-f]{32}", token) or not _contained.local_endpoint(launch.get("endpoint", "")):
            raise SecurityError("the recorded Contained container owner is invalid")
        return cls(token, Path(launch["docker"]), launch["endpoint"], launch["engine"])

    def lock(self, home: Path, *, timeout: float = 0) -> FileLock:
        path = _home.run_folder(home) / f"contained-{self.token}.lock"
        if not _home.owner_path_safe(path, home):
            raise SecurityError(_home.link_refusal(path))
        return FileLock(path, timeout=timeout)

    @property
    def label(self) -> str:
        return f"{OWNER_LABEL}={self.token}"

    def environment(self) -> dict[str, str]:
        env = docker_client_environment()
        env.pop("DOCKER_CONTEXT", None)
        env["DOCKER_HOST"] = self.endpoint
        return env

    def require_engine(self) -> None:
        if _contained.engine_id(self.docker, self.endpoint, env=self.environment()) != self.engine:
            raise SecurityError("the recorded Contained Docker engine has changed")

    def docker_command(self, *args: str) -> list[str]:
        return _contained.docker_command(self.docker, self.endpoint, *args)

    def cleanup_target(self, recorded: str | None) -> str | None:
        self.require_engine()
        owned = self._list()
        if not owned:
            if recorded is not None and self._list(f"id={recorded}"):
                raise SecurityError("Docker could not confirm the Contained container identity")
            self.require_engine()
            return None
        if len(owned) != 1 or (recorded is not None and owned != [recorded]):
            raise SecurityError("Docker could not confirm the Contained container identity")
        (id,) = owned
        if self._running_owned(id) is None:
            raise SecurityError("Docker could not confirm the Contained container identity")
        self.require_engine()
        return id

    def remove(self, id: str) -> None:
        self.require_engine()
        _contained.run(self.docker_command("rm", "--force", id), env=self.environment())
        if self._list(f"id={id}") or self._list():
            raise SecurityError("Docker has not confirmed removal of the Contained container")
        self.require_engine()

    def running(self, id: str) -> bool | None:
        running = self._running_owned(id)
        if running is None and (self._list(f"id={id}") or self._list()):
            raise SecurityError("Docker could not confirm the Contained container stopped")
        self.require_engine()
        return running

    def _running_owned(self, id: str) -> bool | None:
        checked = _contained.run(self.docker_command("inspect", "--type", "container", id), env=self.environment())
        if checked.exit_code:
            return None
        try:
            (container,) = json.loads(checked.output)
            running = container["State"]["Running"]
            if container["Id"] == id and container["Config"]["Labels"][OWNER_LABEL] == self.token and type(running) is bool:
                return running
        except (KeyError, TypeError, ValueError):
            pass
        raise SecurityError("Docker could not confirm the Contained container identity")

    def _list(self, filter_by: str | None = None) -> list[str]:
        listed = _contained.run(self.docker_command("ps", "--all", "--no-trunc", "--filter", filter_by or f"label={self.label}", "--format", "{{.ID}}"), env=self.environment())
        ids = listed.output.split()
        if listed.exit_code or any(not CONTAINER_ID.fullmatch(id) for id in ids):
            raise SecurityError("Docker could not list the owned Contained containers")
        return ids


def _closed_profile(host: dict[str, object], network: dict[str, object]) -> bool:
    forbidden = ("Privileged", "Devices", "DeviceRequests", "DeviceCgroupRules", "PortBindings", "PublishAllPorts", "VolumesFrom", "Tmpfs", "GroupAdd", "Links", "ReadonlyRootfs")
    restart = host["RestartPolicy"]
    return (
        not any(host.get(name) for name in forbidden)
        and host.get("CapDrop") == ["ALL"]
        and host["CapAdd"] in (None, [])
        and isinstance(restart, dict)
        and restart.get("Name") in ("no", "")
        and host.get("Runtime") == "runc"
        and host.get("SecurityOpt") in (["no-new-privileges"], ["no-new-privileges:true"])
        and host.get("NetworkMode") in ("default", "bridge")
        and host.get("PidMode") in ("", "private")
        and host.get("IpcMode") in ("", "private")
        and host.get("UTSMode") in ("", "private")
        and host.get("UsernsMode") in ("", "private")
        and host.get("CgroupnsMode") in ("", "private")
        and isinstance(ports := network["Ports"] or {}, dict)
        and not any(ports.values())
        and isinstance(attached := network["Networks"], dict)
        and set(attached) <= {"bridge"}
    )


def verify(owner: Owner, id: str, image: str, mount: AccountMount) -> None:
    owner.require_engine()
    checked = _contained.run(owner.docker_command("inspect", "--type", "container", id), env=owner.environment())
    if checked.exit_code:
        raise SecurityError("Docker could not inspect the Contained container")
    try:
        (container,) = json.loads(checked.output)
        config = container["Config"]
        labels = config["Labels"] or {}
        actual = container["Mounts"]
        matches = (
            container["Id"] == id
            and labels.get(OWNER_LABEL) == owner.token
            and container["Image"] == image
            and config["User"] == GUEST_USER
            and container["State"]["Running"] is True
            and _closed_profile(container["HostConfig"], container["NetworkSettings"])
            and len(actual) == 1
            and mount.matches(actual[0])
        )
    except (AttributeError, KeyError, OSError, TypeError, ValueError):
        matches = False
    if not matches:
        raise SecurityError("the Contained container failed inspection of its identity, mounts or closed profile")
