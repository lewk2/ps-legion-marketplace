import hashlib
import json
import os
import shutil
import socket
import sys
import tempfile
from collections.abc import Buffer, Iterator
from contextvars import ContextVar
from pathlib import Path
from typing import NoReturn, Optional

import pytest

if sys.platform == "win32":
    import _winapi
    import winreg

REPO = Path(__file__).resolve().parents[2]
CLEARED_ENVIRONMENT = ("LEGION_ROLE", "LEGION_TASK", "LEGION_LAUNCH_ID", "PYTHONSTARTUP", "PYTHONUSERBASE", "CODEX_THREAD_ID")


# The real user PATH is read only here: value and value type, or None when missing.
def user_path_snapshot() -> Optional[tuple[str, int]]:
    if sys.platform != "win32":
        return None
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, "Environment") as key:
            value, kind = winreg.QueryValueEx(key, "Path")
            return str(value), kind
    except FileNotFoundError:
        return None


def refuse_registry_write(*_args: object) -> None:
    raise AssertionError(r"Test wrote the registry (HKCU\Environment\Path); use LEGION_TEST_USER_PATH_FILE")


# Every test runs with a temp home reached through a link, and the
# fake-real folder beside it must come out of the test unchanged.
class Fence:
    def __init__(self, root: Path) -> None:
        physical = root / "physical"
        (physical / "home").mkdir(parents=True)
        self.loopback_port: int | None = None
        self.root = root
        self.config_environments = config_environments()
        self.link = root / "linked"
        self.outside = root / "fake-real"
        self.outside.mkdir()
        (self.outside / "keep.txt").write_text("owner sentinel", encoding="utf-8")
        if sys.platform == "win32":
            _winapi.CreateJunction(str(physical), str(self.link))
        else:
            self.link.symlink_to(physical, target_is_directory=True)
        self.home = self.link / "home"
        self.sentinel = self.snapshot()
        self.user_path = user_path_snapshot()
        self.user_path_file = self.home / "user-path.txt"

    def snapshot(self) -> str:
        entries = sorted(path for path in self.outside.rglob("*") if path.is_file())
        return "|".join(f"{path}:{hashlib.sha256(path.read_bytes()).hexdigest()}" for path in entries)

    def check(self) -> None:
        assert self.snapshot() == self.sentinel, "Test changed the fake real folder"
        assert user_path_snapshot() == self.user_path, "Test changed the real user PATH value or registry value kind"
        record = self.home / "socket-attempts"
        assert not record.exists() or not record.read_bytes(), "Child attempted a socket connection"

    def remove(self, base: Path) -> None:
        assert self.root.resolve().is_relative_to(base.resolve()), "Unsafe fence cleanup"
        # Unlink first: recursive cleanup must never walk through the home link.
        if sys.platform == "win32":
            self.link.rmdir()
        else:
            self.link.unlink()
        shutil.rmtree(self.root)


def config_environments() -> list[str]:
    catalog = json.loads((REPO / "plugins" / "legion" / "tools.json").read_text(encoding="utf-8"))
    return [tool["configEnv"] for tool in catalog["tools"]]


# Fixture Git reads no inherited Git setting and no system config, so it cannot write an index or trace elsewhere.
def fence_git(monkeypatch: pytest.MonkeyPatch) -> None:
    for name in list(os.environ):
        if name.startswith("GIT_"):
            monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("GIT_CONFIG_NOSYSTEM", "1")


def fence_sockets(monkeypatch: pytest.MonkeyPatch, fence: Fence) -> None:
    connect = socket.socket.connect
    getaddrinfo = socket.getaddrinfo
    socketpair = socket.socketpair
    in_socketpair: ContextVar[bool] = ContextVar("in_socketpair", default=False)

    def deny(*_args: object, **_kwargs: object) -> NoReturn:
        raise OSError("test socket fence denied a connection")

    # Windows asyncio uses the stdlib's loopback socketpair for its wakeup pipe.
    def local_pair(*args: int, **kwargs: int) -> tuple[socket.socket, socket.socket]:
        token = in_socketpair.set(True)
        try:
            return socketpair(*args, **kwargs)
        finally:
            in_socketpair.reset(token)

    def local_address(host: str, port: int, *args: int, **kwargs: int) -> list:
        if fence.loopback_port is None or (host, port) != ("127.0.0.1", fence.loopback_port):
            deny()
        return getaddrinfo(host, port, *args, **kwargs)

    def guarded_connect(sock: socket.socket, address: tuple[object, ...] | str | Buffer) -> None:
        listener = fence.loopback_port is not None and address == ("127.0.0.1", fence.loopback_port)
        internal = in_socketpair.get() and isinstance(address, tuple) and address[0] in ("127.0.0.1", "::1")
        if not (listener or internal):
            deny()
        connect(sock, address)

    monkeypatch.setattr(socket, "socketpair", local_pair)
    monkeypatch.setattr(socket.socket, "connect", guarded_connect)
    monkeypatch.setattr(socket.socket, "connect_ex", deny)
    monkeypatch.setattr(socket, "getaddrinfo", local_address)


@pytest.fixture
def pwsh_path() -> Path:
    value = os.environ.get("LEGION_TEST_PWSH")
    if not value:
        # CI sets CI=true: there a missing PowerShell 7 is a failure, not a skip.
        if os.environ.get("CI"):
            pytest.fail("set LEGION_TEST_PWSH to the absolute path of pwsh, e.g. (Get-Command pwsh).Source")
        pytest.skip("PowerShell 7 not installed; CI covers it")
    path = Path(value)
    assert path.is_absolute(), f"PowerShell interpreter path is not absolute: {path}"
    assert path.is_file(), f"PowerShell interpreter is missing: {path}"
    return path


@pytest.fixture(autouse=True)
def fence(tmp_path_factory: pytest.TempPathFactory, monkeypatch: pytest.MonkeyPatch) -> Iterator[Fence]:
    base = tmp_path_factory.getbasetemp()
    fence = Fence(Path(tempfile.mkdtemp(prefix="fence-", dir=base)))
    for name in ("HOME", "USERPROFILE"):
        monkeypatch.setenv(name, str(fence.home))
    for name in ("UV_CACHE_DIR", "UV_TOOL_DIR", "UV_TOOL_BIN_DIR", "LOCALAPPDATA", "APPDATA", "XDG_CACHE_HOME", "XDG_CONFIG_HOME"):
        folder = fence.home / name
        folder.mkdir()
        monkeypatch.setenv(name, str(folder))
    fence_sockets(monkeypatch, fence)
    # Children cannot inherit Python mocks. Standard proxy settings reject requests locally,
    # including on hosts with a proxy bypass list or lowercase proxy variables.
    for name in ("HTTP_PROXY", "HTTPS_PROXY", "ALL_PROXY"):
        for spelling in (name, name.lower()):
            monkeypatch.setenv(spelling, "http://127.0.0.1:1")
    for name in ("NO_PROXY", "no_proxy"):
        monkeypatch.setenv(name, "")
    # A child interpreter would otherwise write its bytecode cache wherever the developer's setting points.
    monkeypatch.setenv("PYTHONPYCACHEPREFIX", str(fence.home / "pycache"))
    for name in fence.config_environments:
        monkeypatch.setenv(name, str(fence.home / name))
    for name in CLEARED_ENVIRONMENT:
        monkeypatch.delenv(name, raising=False)
    # Saved PATH writes land in a fence file; the process PATH is restored after the test.
    monkeypatch.setenv("LEGION_TEST_USER_PATH_FILE", str(fence.user_path_file))
    monkeypatch.setenv("PATH", os.environ.get("PATH", ""))
    if sys.platform == "win32":
        monkeypatch.setattr(winreg, "SetValueEx", refuse_registry_write)
        monkeypatch.setattr(winreg, "DeleteValue", refuse_registry_write)
    fence_git(monkeypatch)
    monkeypatch.setenv("GIT_CONFIG_GLOBAL", str(fence.home / "gitconfig"))
    # sitecustomize is loaded by child Python interpreters, including hooks started through uv.
    socket_fence = str(REPO / "tests/python/socket_fence")
    monkeypatch.setenv("PYTHONPATH", os.pathsep.join(filter(None, (socket_fence, os.environ.get("PYTHONPATH")))))
    monkeypatch.setenv("PYTHON_TEST_SOCKET_RECORD", str(fence.home / "socket-attempts"))
    try:
        yield fence
        fence.check()
    finally:
        fence.remove(base)
