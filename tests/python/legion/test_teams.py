import ctypes
import json
import os
import subprocess
import sys
from pathlib import Path
from types import ModuleType, SimpleNamespace
from typing import Any

import keyring.errors
import pytest
from cli_runner import run
from filelock import FileLock
from pydantic import ValidationError
from teams_fakes import (
    _teams,
    patch_probe,
    store_secret,
    write_teams_binding,
)

from legion.core import _home, _settings_io, _stop_event
from legion.core._launch_record import launch_path, publish_launch
from legion.core._settings_models import Channel, ChannelState, PersonalisationSettings
from legion.services.channels import _channel
from legion.services.installation import _handover, _uv_tool
from legion.services.status import ChannelStatus

if sys.platform == "win32":
    import _winapi


@pytest.fixture
def teams_home(tmp_path: Path) -> tuple[Path, Channel]:
    home = tmp_path / "home"
    _home.create_guardian(home, "keeper", "# Keeper")
    row = Channel(id="chat", kind="teams", target="fixture-key", guardian="keeper")
    with _settings_io.writer(home, require_existing=False):
        settings = PersonalisationSettings.model_validate({"schemaVersion": 1, "agents": [{"id": f"{tool}-a", "tool": tool, "configDir": f"~/{tool}"} for tool in ("codex", "claude")], "channels": []})
        settings.channels.append(row)
        _settings_io.save_locked(home, settings)
    return home, row


@pytest.mark.parametrize(
    "credential",
    [{}, {"tokenFile": ".env", "credential": "os-vault"}, {"tokenFile": "../secret"}, {"tokenFile": "unsafe\\file"}, {"tokenFile": ".."}, {"credential": "plaintext"}],
)
def test_channel_descriptor_requires_one_supported_credential_source(credential: dict[str, str]) -> None:
    with pytest.raises(ValidationError):
        ChannelState.model_validate({"variable": "STATE", "folder": "channels/example", "remove": [], "setup": "configure channel", **credential})


def test_channel_provider_commands_are_internal(capsys: pytest.CaptureFixture[str]) -> None:
    assert run(["teams", "--help"]) == 2
    assert "No such command 'teams'" in capsys.readouterr().err
    assert run(["channel", "--help"]) == 0
    help_text = capsys.readouterr().out
    for command in ("probe", "serve"):
        assert f"  {command} " not in help_text
        assert run(["channel", command]) == 2
        assert "Missing option '--kind'" in capsys.readouterr().err


def test_vault_probe_is_bounded_and_reports_only_the_stage(teams_home: tuple[Path, Channel], monkeypatch: pytest.MonkeyPatch) -> None:
    home, row = teams_home
    folder = write_teams_binding(home, row)
    monkeypatch.setenv("LEGION_TEAMS_STATE_DIR", str(folder.parent))
    calls = []

    def timeout(command: list[str], **kwargs: Any) -> subprocess.CompletedProcess:
        calls.append(command)
        assert kwargs["timeout"] == 10
        assert kwargs["stdin"] == kwargs["stdout"] == kwargs["stderr"] == subprocess.DEVNULL
        assert "LEGION_TEAMS_STATE_DIR" not in kwargs["env"]
        assert command == [sys.executable, "-m", "legion.cli", "--home", str(home), "channel", "probe", "--kind", "teams", "--channel", row.id]
        raise subprocess.TimeoutExpired(command, kwargs["timeout"], output="sensitive output")

    patch_probe(monkeypatch, timeout)
    assert _channel.check(home, "teams", ["codex-a"])[-1] == "chat       Teams vault check for client secret timed out; check the OS vault and try again"
    assert len(calls) == 1


def test_missing_dependencies_and_binding_are_reported_without_a_probe(teams_home: tuple[Path, Channel], monkeypatch: pytest.MonkeyPatch) -> None:
    home, _ = teams_home

    def probe(*_args: object, **_kwargs: object) -> None:
        pytest.fail("probe requires both installed dependencies and a binding")

    patch_probe(monkeypatch, probe)
    assert "binding for channel chat is missing" in _channel.check(home, "teams", ["codex-a"])[-1]
    monkeypatch.setitem(sys.modules, "keyring", None)
    assert "run legion setup --teams" in _channel.check(home, "teams", ["codex-a"])[-1]


def test_teams_check_reports_plugin_in_selected_claude_config(teams_home: tuple[Path, Channel], monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]) -> None:
    home, row = teams_home
    write_teams_binding(home, row)
    results = iter([_teams.CheckCode.READY, _teams.CheckCode.MISSING_SECRET, _teams.CheckCode.UNAVAILABLE_VAULT])
    patch_probe(monkeypatch, lambda command, **_kwargs: subprocess.CompletedProcess(command, next(results)))
    cache = "plugins/cache/ps-legion-marketplace/legion/1.2.3/plugin.json"
    decoy = home / ".claude" / cache
    decoy.parent.mkdir(parents=True)
    decoy.write_text('{"name":"legion","version":"1.2.3"}', encoding="utf-8")
    args = ["--home", str(home), "channel", "check", "--kind", "teams", "--account", "claude-a", "--account", "codex-a"]

    assert run(args) == 0
    assert capsys.readouterr().out.splitlines() == [
        "claude-a   Teams dependencies installed",
        "claude-a   Legion plugin not found; run legion setup",
        "codex-a    Teams dependencies installed",
        "chat       Teams binding and vault: ready",
    ]
    installed = home / "claude" / cache
    installed.parent.mkdir(parents=True)
    installed.write_bytes(decoy.read_bytes())
    for reason in ("could not find the client secret", "unlock or restore access to the OS vault"):
        assert run(args) == 0
        *accounts, binding = capsys.readouterr().out.splitlines()
        assert accounts == ["claude-a   Teams dependencies installed", "claude-a   Legion plugin found", "codex-a    Teams dependencies installed"]
        assert binding.startswith("chat       Teams ")
        assert reason in binding
    monkeypatch.setitem(sys.modules, "keyring", None)
    assert run(args) == 0
    assert capsys.readouterr().out.splitlines() == [
        "claude-a   Teams dependencies are missing; run legion setup --teams",
        "claude-a   Legion plugin found",
        "codex-a    Teams dependencies are missing; run legion setup --teams",
        "chat       Teams dependencies are missing; run legion setup --teams",
    ]


@pytest.mark.parametrize("pid_file", ["listener.pid", "bot.pid"])
def test_teams_removal_refuses_either_live_receiver_claim(teams_home: tuple[Path, Channel], monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str], pid_file: str) -> None:
    home, row = teams_home
    folder = write_teams_binding(home, row)
    claim = folder / pid_file
    claim.write_text(str(os.getpid()), encoding="ascii")

    def forbidden(*_args: object, **_kwargs: object) -> None:
        pytest.fail("channel removal touched the vault while a receiver held the claim")

    monkeypatch.setattr(_teams, "import_module", forbidden)
    assert run(["--home", str(home), "channel", "remove", "--id", row.id]) == 1
    assert "Teams receiver for channel chat is still running; stop it first" in capsys.readouterr().err
    assert claim.is_file()
    assert (folder / "binding.json").is_file()
    assert _settings_io.load(home).channels == [row]


@pytest.mark.parametrize("problem", ["bad-id", "linked", "permissions", "wrong-key", "invalid-json"])
def test_binding_refuses_unsafe_or_unverified_state(teams_home: tuple[Path, Channel], problem: str) -> None:
    home, row = teams_home
    folder = write_teams_binding(home, row)
    path = folder / "binding.json"
    if problem == "bad-id":
        row = row.model_copy(update={"id": "../outside"})
        reason = "invalid channel ID"
    elif problem == "linked":
        alternate = folder.with_name("alternate")
        folder.rename(alternate)
        if sys.platform == "win32":
            _winapi.CreateJunction(str(alternate), str(folder))
        else:
            folder.symlink_to(alternate, target_is_directory=True)
        reason = "contains a link"
    elif problem == "permissions":
        if os.name == "nt":
            pytest.skip("Windows relies on the owner profile ACL")
        path.chmod(0o644)
        reason = "readable only by its owner"
    elif problem == "wrong-key":
        row = row.model_copy(update={"target": "other-key"})
        reason = "does not match settings"
    else:
        path.write_text('{"clientSecret":"fixture-secret"}', encoding="utf-8")
        reason = "unreadable or invalid"
    with pytest.raises(_teams.TeamsError, match=reason) as error:
        _teams.read_binding(home, row)
    assert "fixture-secret" not in str(error.value)


class WindowsVault:
    def __init__(self, home: Path) -> None:
        self.home = home
        self.values: dict[tuple[str, str], str] = {}
        self.locked = False

    def get_password(self, service: str, user: str) -> str | None:
        with FileLock(_home.guardians_lock(self.home), timeout=0):
            if self.locked:
                raise keyring.errors.KeyringLocked("fixture-secret")
            return self.values.get((service, user))

    def delete_password(self, service: str, user: str) -> None:
        with FileLock(_home.guardians_lock(self.home), timeout=0):
            if self.locked:
                raise keyring.errors.KeyringLocked("fixture-secret")
            if (service, user) not in self.values:
                raise keyring.errors.PasswordDeleteError()
            del self.values[service, user]


def windows_vault(home: Path, monkeypatch: pytest.MonkeyPatch) -> WindowsVault:
    vault = WindowsVault(home)
    monkeypatch.setattr(_teams, "sys", SimpleNamespace(platform="win32", executable=sys.executable))
    module = ModuleType("keyring.backends.Windows")
    monkeypatch.setattr(module, "WinVaultKeyring", lambda: vault, raising=False)
    monkeypatch.setitem(sys.modules, module.__name__, module)
    return vault


def test_delete_secret_calls_delete_without_reading_and_accepts_absence(teams_home: tuple[Path, Channel], monkeypatch: pytest.MonkeyPatch) -> None:
    home, row = teams_home
    vault = windows_vault(home, monkeypatch)
    store_secret(home, row.id, vault.values, "fixture-secret")

    def forbidden(*_args: str) -> None:
        pytest.fail("deletion must not read the secret")

    monkeypatch.setattr(vault, "get_password", forbidden)
    _teams.delete_secret(home, row.id)
    assert not vault.values
    _teams.delete_secret(home, row.id)


@pytest.mark.parametrize("backend_raises", [False, True])
def test_darwin_keychain_disables_interaction_and_restores_it(teams_home: tuple[Path, Channel], monkeypatch: pytest.MonkeyPatch, backend_raises: bool) -> None:
    home, row = teams_home
    changes = []
    allowed = 1

    def get_allowed(previous: Any) -> int:
        ctypes.cast(previous, ctypes.POINTER(ctypes.c_ubyte))[0] = allowed
        return 0

    def set_allowed(value: ctypes.c_ubyte | int) -> int:
        nonlocal allowed
        allowed = value.value if isinstance(value, ctypes.c_ubyte) else value
        changes.append(allowed)
        return 0

    def get_password(_service: str, _user: str) -> str:
        assert allowed == 0
        if backend_raises:
            raise keyring.errors.KeyringLocked()
        return "fixture-secret"

    security = SimpleNamespace(SecKeychainGetUserInteractionAllowed=get_allowed, SecKeychainSetUserInteractionAllowed=set_allowed)
    monkeypatch.setattr(_teams, "ctypes", SimpleNamespace(CDLL=lambda _path: security, POINTER=ctypes.POINTER, c_ubyte=ctypes.c_ubyte, byref=ctypes.byref))
    module = ModuleType("keyring.backends.macOS")
    monkeypatch.setattr(module, "Keyring", lambda: SimpleNamespace(get_password=get_password), raising=False)
    monkeypatch.setitem(sys.modules, module.__name__, module)
    monkeypatch.setattr(_teams, "sys", SimpleNamespace(platform="darwin"))
    if backend_raises:
        with pytest.raises(_teams.TeamsError, match="unlock or restore access"):
            _teams.read_secret(home, row.id)
    else:
        assert _teams.read_secret(home, row.id) == "fixture-secret"
    assert changes == [0, 1]


def test_windows_vault_aliases_explicit_check_and_retriable_remove(teams_home: tuple[Path, Channel], monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]) -> None:
    home, row = teams_home
    write_teams_binding(home, row)
    alias = home.with_name("alias")
    if sys.platform == "win32":
        _winapi.CreateJunction(str(home), str(alias))
    else:
        alias.symlink_to(home, target_is_directory=True)
    vault = windows_vault(home, monkeypatch)
    monkeypatch.setenv("PYTHON_KEYRING_BACKEND", "keyrings.alt.file.PlaintextKeyring")
    words = ["--home", str(home), "channel", "probe", "--kind", "teams", "--channel", row.id]
    assert run(words) == _teams.CheckCode.MISSING_SECRET
    assert "could not find the client secret" in capsys.readouterr().err
    store_secret(home, row.id, vault.values, "fixture-secret")
    assert _teams.read_secret(alias, row.id) == "fixture-secret"
    assert run(words) == 0
    assert capsys.readouterr().out == "Teams binding and vault: ready\n"
    vault.locked = True
    assert run(words) == _teams.CheckCode.UNAVAILABLE_VAULT
    output = capsys.readouterr().err
    assert "unlock or restore access" in output
    assert "fixture-secret" not in output
    with pytest.raises(_teams.TeamsError, match="delete for client secret failed"):
        _channel.remove(home, row.id)
    assert _settings_io.load(home).channels == [row]
    vault.locked = False
    assert _channel.remove(home, row.id) == "removed: channel chat"
    assert not vault.values
    assert _teams.binding_at(home, row.id) is None
    assert run(words) == _teams.CheckCode.INVALID_BINDING
    assert "Teams binding is no longer registered" in capsys.readouterr().err
    assert _channel.remove(home, row.id) == "skip: channel remove chat (already done)"


def test_unsupported_os_refuses_keyring_fallback(teams_home: tuple[Path, Channel], monkeypatch: pytest.MonkeyPatch) -> None:
    home, row = teams_home
    monkeypatch.setattr(_teams, "sys", SimpleNamespace(platform="fixture"))
    with pytest.raises(_teams.TeamsError, match="requires a supported OS vault"):
        _teams.read_secret(home, row.id)


@pytest.mark.parametrize("locked", ["collection", "item"])
def test_secret_service_refuses_locked_items_without_unlocking(teams_home: tuple[Path, Channel], monkeypatch: pytest.MonkeyPatch, locked: str) -> None:
    home, row = teams_home
    storage_name = "secretstorage"
    calls: list[str] = []
    bus = SimpleNamespace(close=lambda: calls.append("close"))

    def forbidden() -> None:
        pytest.fail("a locked vault must never prompt or return the secret")

    item = SimpleNamespace(is_locked=lambda: locked == "item", unlock=forbidden, get_secret=forbidden)
    collection = SimpleNamespace(is_locked=lambda: locked == "collection", unlock=forbidden, connection=bus, search_items=lambda _: [item])
    storage = ModuleType(storage_name)
    monkeypatch.setattr(storage, "dbus_init", lambda: bus, raising=False)
    monkeypatch.setattr(storage, "Collection", lambda *_: collection, raising=False)
    monkeypatch.setitem(sys.modules, storage_name, storage)
    monkeypatch.setattr(_teams, "sys", SimpleNamespace(platform="linux"))
    with pytest.raises(_teams.TeamsError, match="unlock or restore access"):
        _teams.read_secret(home, row.id)
    assert calls == ["close"]


def test_passive_status_reports_the_binding_without_probing_the_vault(teams_home: tuple[Path, Channel], monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]) -> None:
    home, row = teams_home

    def forbidden(*_args: object, **_kwargs: object) -> None:
        pytest.fail("passive status must not query the vault")

    patch_probe(monkeypatch, forbidden)
    monkeypatch.setattr(_teams, "import_module", forbidden)
    args = ["--home", str(home), "status"]
    assert run([*args, "--json"]) == 0
    [channel] = json.loads(capsys.readouterr().out)["data"]["channels"]
    assert ChannelStatus.model_validate(channel).model_dump() == channel
    assert channel == {
        "tools": ["claude", "codex"],
        "id": "chat",
        "kind": "teams",
        "guardian": "keeper",
        "teams": {"binding": "unavailable", "extra": "installed", "vault": "unchecked", "receiver_running": False, "socket": "stopped"},
    }
    write_teams_binding(home, row)
    assert run(args) == 0
    assert "channels chat (teams) -> keeper (binding ready, dependencies installed, vault unchecked, receiver stopped, socket stopped)" in capsys.readouterr().out


@pytest.mark.parametrize(("tool", "pid_file"), [("claude", "bot.pid"), ("codex", "listener.pid")])
def test_teams_status_separates_live_claim_from_socket_readiness(
    teams_home: tuple[Path, Channel], monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str], tool: str, pid_file: str
) -> None:
    home, row = teams_home
    folder = write_teams_binding(home, row)
    launch_id = "a" * 32
    receipt = launch_path(home, launch_id)

    def forbidden(*_args: object, **_kwargs: object) -> None:
        pytest.fail("passive status must not open the vault or SDK")

    patch_probe(monkeypatch, forbidden)
    monkeypatch.setattr(_teams, "import_module", forbidden)
    args = ["--home", str(home), "status"]

    def check(socket: str, *, running: bool = True) -> None:
        assert run([*args, "--json"]) == 0
        [channel] = json.loads(capsys.readouterr().out)["data"]["channels"]
        assert channel["teams"] == {"binding": "ready", "extra": "installed", "vault": "unchecked", "receiver_running": running, "socket": socket}
        assert run(args) == 0
        receiver = "running" if running else "stopped"
        assert f"channels chat (teams) -> keeper (binding ready, dependencies installed, vault unchecked, receiver {receiver}, socket {socket})" in capsys.readouterr().out

    account = f"{tool}-a"
    claim = folder / pid_file
    with _stop_event.registered(home, account=(tool, account), launch_id=launch_id, guardian=row.guardian, repo=_home.repo_key(home)):
        publish_launch(receipt, tool, account, guardian=row.guardian, repo=home, channel=row.id, channel_kind="teams")
        claim.write_text(str(os.getpid()), encoding="ascii")
        check("starting")
        health = {"pid": os.getpid(), "launch": launch_id, "state": "ready", "since": "2026-01-01T00:00:00+00:00"}
        record = folder / "health.json"
        record.write_text(json.dumps(health | {"pid": 0}), encoding="utf-8")
        check("stale")
        record.write_text(json.dumps(health | {"launch": "b" * 32}), encoding="utf-8")
        check("stale")
        record.write_text(json.dumps(health), encoding="utf-8")
        check("ready")
        record.write_text(json.dumps(health | {"state": "disconnected"}), encoding="utf-8")
        check("disconnected")
        record.write_text(json.dumps(health), encoding="utf-8")
        publish_launch(receipt, tool, account, guardian="wrong-guardian", repo=home, channel=row.id, channel_kind="teams")
        check("stale")
        publish_launch(receipt, tool, account, guardian=row.guardian, repo=home, channel="")
        check("stale")
        publish_launch(receipt, tool, account, guardian=row.guardian, repo=home, channel=row.id, channel_kind="teams")
        claim.unlink()
        check("stopped", running=False)


def fake_purge(home: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("PATH", str(home / "empty-path"))
    monkeypatch.setattr(_uv_tool, "find_uv", lambda: None)

    def scheduled(_command: list[str], _cleanup: list[Path], *, purge: list[Path], **_kwargs: Any) -> None:
        for folder in purge:
            _handover.purge_folder(folder)

    monkeypatch.setattr(_handover, "start", scheduled)


def test_purge_deletes_the_registered_teams_vault_entry_and_skips_on_repeat(teams_home: tuple[Path, Channel], monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]) -> None:
    home, row = teams_home
    vault = windows_vault(home, monkeypatch)
    store_secret(home, row.id, vault.values, "fixture-secret")
    fake_purge(home, monkeypatch)
    words = ["--home", str(home), "uninstall", "--purge", "--yes"]
    assert run([*words, "--dry-run"]) == 0
    assert vault.values
    capsys.readouterr()
    vault.locked = True
    assert run(words) == 1
    assert "Teams vault delete for client secret failed" in capsys.readouterr().out
    assert _home.settings_path(home).is_file()
    vault.locked = False
    assert run(words) == 0
    assert "Removing the Teams vault entry for chat" in capsys.readouterr().out
    assert not _home.settings_path(home).exists()
    assert not vault.values
    assert run(words) == 0
    assert "skip: purge (already done)" in capsys.readouterr().out


@pytest.mark.parametrize("operation", ["remove", "purge"])
@pytest.mark.parametrize("vault_status", ["missing-extra", "unsupported-platform"])
def test_removal_without_a_supported_vault_warns_and_continues(
    teams_home: tuple[Path, Channel], monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str], operation: str, vault_status: str
) -> None:
    home, row = teams_home
    vault = windows_vault(home, monkeypatch)
    store_secret(home, row.id, vault.values, "fixture-secret")
    [(service, entry)] = vault.values
    if vault_status == "missing-extra":
        monkeypatch.setitem(sys.modules, "keyring", None)
    else:
        monkeypatch.setattr(_teams, "sys", SimpleNamespace(platform="fixture"))
    if operation == "remove":
        words = ["channel", "remove", "--id", row.id]
    else:
        fake_purge(home, monkeypatch)
        words = ["uninstall", "--purge", "--yes"]

    args = ["--home", str(home), *words]
    assert run(args) == 0
    output = capsys.readouterr()
    warnings = [line for line in (output.out + output.err).splitlines() if line.startswith("warning:")]
    assert len(warnings) == 1
    assert "may remain in the OS vault" in warnings[0]
    assert "delete" in warnings[0].lower()
    assert service in warnings[0]
    assert entry in warnings[0]
    assert "fixture-secret" not in output.out + output.err
    if operation == "remove":
        assert not _settings_io.load(home).channels
    else:
        assert not _home.settings_path(home).exists()
    assert vault.values
    assert run(args) == 0
    assert "warning:" not in "".join(capsys.readouterr())
