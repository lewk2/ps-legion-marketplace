import builtins
import io
import json
import os
import stat
import shutil
import subprocess
import sys
from pathlib import Path
from typing import Any

import pytest
from cli_runner import run
from fake_cli import write_shim
from launcher_fakes import only_on_path

from legion.services.channels import _channel
from legion.core import _validate
from legion.core._home import REQUIRED_FILES
from legion.core._home import create_guardian
from legion.core._home import resolve_directory
from legion.core._home import settings_path
from waiting import eventually

if sys.platform == "win32":
    import _winapi

SETUP = "restore this bot's token privately. For a new binding, run legion --pair <id> on an eligible pairing account, save the token in the named file, then run it again"
GIT = shutil.which("git")
REMOVE = ["remove", "--id", "my-telegram"]


@pytest.fixture(autouse=True)
def isolated_lookup(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("PATH", str(tmp_path / "empty-bin"))
    if sys.platform == "win32":
        monkeypatch.setenv("PATHEXT", ".COM;.EXE;.BAT;.CMD")


@pytest.fixture
def home(tmp_path: Path) -> Path:
    (tmp_path / "claude1-config").mkdir()
    create_guardian(tmp_path, "keeper", "# Keeper")
    create_guardian(tmp_path, "other", "# Other")
    path = settings_path(tmp_path)
    path.parent.mkdir(parents=True)
    agents = [
        {"id": "claude1", "tool": "claude", "configDir": str(tmp_path / "claude1-config")},
        {"id": "codex1", "tool": "codex", "configDir": "~/codex1-config"},
        {"id": "copilot1", "tool": "copilot", "configDir": "~/copilot1-config"},
        {
            "id": "claude-foundry",
            "tool": "claude",
            "configDir": "~/f-config",
            "provider": {"kind": "foundry", "endpoint": "https://example.cognitiveservices.azure.com", "default": "a", "deployments": [{"name": "a"}]},
        },
    ]
    path.write_text(json.dumps({"schemaVersion": 1, "agents": agents, "channels": []}), encoding="utf-8")
    return tmp_path


def legion(home: Path, *words: str) -> int:
    return run(["--home", str(home), "channel", *words])


def add_words(target: str = "123", guardian: str = "keeper", *, channel_id: str = "my-telegram", kind: str = "telegram") -> list[str]:
    return ["add", "--id", channel_id, "--kind", kind, "--target", target, "--guardian", guardian]


def saved_channels(home: Path) -> list[dict[str, Any]]:
    return json.loads(settings_path(home).read_text(encoding="utf-8"))["channels"]


def test_add_binds_a_guardian_and_a_repeat_skips(home: Path, capsys: pytest.CaptureFixture[str]) -> None:
    assert legion(home, *add_words()) == 0
    assert capsys.readouterr().out == "added: channel my-telegram\n"
    assert saved_channels(home) == [{"id": "my-telegram", "kind": "telegram", "target": "123", "guardian": "keeper"}]
    before = settings_path(home).read_bytes()
    assert legion(home, *add_words()) == 0
    assert capsys.readouterr().out == "skip: channel my-telegram (already done)\n"
    assert settings_path(home).read_bytes() == before


@pytest.mark.parametrize(
    ("words", "message"),
    [
        (add_words(channel_id="Bad_Id"), "id 'Bad_Id' must match ^[a-z][a-z0-9-]*$"),
        (add_words(kind="pigeon"), "unknown channel kind 'pigeon'"),
    ],
)
def test_add_refusals_print_one_line_and_change_nothing(home: Path, capsys: pytest.CaptureFixture[str], words: list[str], message: str) -> None:
    before = settings_path(home).read_bytes()
    assert legion(home, *words) == 1
    output = capsys.readouterr()
    assert (output.out, output.err) == ("", message + "\n")
    assert settings_path(home).read_bytes() == before


def test_add_allows_one_channel_per_kind(home: Path, capsys: pytest.CaptureFixture[str]) -> None:
    assert legion(home, *add_words(channel_id="first")) == 0
    before = settings_path(home).read_bytes()
    assert legion(home, *add_words(channel_id="second")) == 1
    assert capsys.readouterr().err.splitlines() == ["channel 'second': Guardian keeper already owns telegram channel 'first'; remove it first"]
    assert settings_path(home).read_bytes() == before


@pytest.mark.parametrize("linked", [False, True])
def test_add_checks_only_the_requested_guardian_profile(home: Path, capsys: pytest.CaptureFixture[str], linked: bool) -> None:
    assert legion(home, *add_words()) == 0
    owner = home / ".legion/guardians/keeper"
    if linked:
        outside = home / "outside"
        owner.rename(outside)
        if sys.platform == "win32":
            _winapi.CreateJunction(str(outside), str(owner))
        else:
            owner.symlink_to(outside, target_is_directory=True)
    else:
        (owner / "profile.md").unlink()
    assert legion(home, *add_words(guardian="other", channel_id="second")) == 0
    capsys.readouterr()
    before = settings_path(home).read_bytes()
    assert legion(home, *add_words()) == 1
    assert capsys.readouterr().err.splitlines() == ["Guardian keeper does not exist"]
    assert settings_path(home).read_bytes() == before


def test_conflicting_add_refuses_and_absent_remove_skips(home: Path, capsys: pytest.CaptureFixture[str]) -> None:
    assert legion(home, *add_words()) == 0
    capsys.readouterr()
    before = settings_path(home).read_bytes()
    for words in (add_words("999"), add_words(guardian="other")):
        assert legion(home, *words) == 1
        assert capsys.readouterr().err == "channel my-telegram exists with other values; remove it first\n"
    assert settings_path(home).read_bytes() == before
    assert legion(home, "remove", "--id", "my-telegram") == 0
    assert capsys.readouterr().out == "removed: channel my-telegram\n"
    assert saved_channels(home) == []
    before = settings_path(home).read_bytes()
    assert legion(home, "remove", "--id", "my-telegram") == 0
    assert capsys.readouterr().out == "skip: channel remove my-telegram (already done)\n"
    assert settings_path(home).read_bytes() == before


def test_remove_repairs_a_stale_binding_and_keeps_others(home: Path) -> None:
    path = settings_path(home)
    data = json.loads(path.read_text(encoding="utf-8"))
    data["channels"] = [
        {"id": "stale", "kind": "gone", "target": "1", "guardian": "keeper"},
        {"id": "valid", "kind": "telegram", "target": "2", "guardian": "other"},
    ]
    path.write_text(json.dumps(data), encoding="utf-8")
    assert _channel.remove(home, "stale") == "removed: channel stale"
    assert saved_channels(home) == [data["channels"][1]]


def wait_for_file(path: Path, child: subprocess.Popen[str]) -> None:
    def marker_written() -> bool:
        if path.is_file():
            return True
        if child.poll() is not None:
            pytest.fail(f"Child exited before creating {path.name}: {child.communicate(timeout=2)}")
        return False

    eventually(marker_written, f"child to create {path.name}")


@pytest.mark.integration
@pytest.mark.parametrize("receipt", ["published", "missing"])
def test_remove_refuses_while_the_owning_guardian_is_awake(home: Path, capsys: pytest.CaptureFixture[str], receipt: str) -> None:
    repo = home / "active-repo"
    repo.mkdir()
    ready = home / "registered"
    script = """
import sys
from pathlib import Path
from legion.core._home import repo_key
from legion.core._launch_record import launch_path, publish_launch
from legion.core._stop_event import registered

home, repo = Path(sys.argv[1]), Path(sys.argv[2])
launch_id = "a" * 32
with registered(home, account=("claude", "claude1"), launch_id=launch_id, guardian="keeper", repo=repo_key(repo)):
    if sys.argv[4] == "published":
        publish_launch(launch_path(home, launch_id), "claude", "claude1", guardian="keeper", repo=repo, channel="my-telegram")
    Path(sys.argv[3]).touch()
    sys.stdin.read(1)
"""
    with subprocess.Popen([sys.executable, "-c", script, str(home), str(repo), str(ready), receipt], stdin=subprocess.PIPE, text=True) as child:
        try:
            wait_for_file(ready, child)
            assert legion(home, *add_words()) == 0
            assert capsys.readouterr().out == "added: channel my-telegram\n"
            before = settings_path(home).read_bytes()
            assert legion(home, *REMOVE) == 1
            where = f" in {resolve_directory(repo)}" if receipt == "published" else ""
            assert capsys.readouterr().err == f"Guardian keeper is awake{where}; close that session first\n"
            assert settings_path(home).read_bytes() == before
        finally:
            child.communicate(input="x", timeout=10)
    assert legion(home, *REMOVE) == 0


@pytest.mark.integration
@pytest.mark.parametrize("edit", ["add", "remove"])
def test_edits_take_the_guardians_lock_before_the_settings_writer(home: Path, edit: str) -> None:
    if edit == "remove":
        assert legion(home, *add_words()) == 0
    lock_ready, edit_ready = home / "lock-ready", home / "edit-ready"
    holder = """
import sys
from pathlib import Path
from filelock import FileLock

with FileLock(Path(sys.argv[1])):
    Path(sys.argv[2]).touch()
    sys.stdin.read(1)
"""
    lock = home / ".legion/run/guardians.lock"
    with subprocess.Popen([sys.executable, "-c", holder, str(lock), str(lock_ready)], stdin=subprocess.PIPE, text=True) as owner:
        try:
            wait_for_file(lock_ready, owner)
            entry = """
import sys
from pathlib import Path
from legion.cli import main

Path(sys.argv[1]).touch()
main(sys.argv[2:], prog_name="legion")
"""
            words = add_words() if edit == "add" else REMOVE
            command = [sys.executable, "-c", entry, str(edit_ready), "--home", str(home), "channel", *words]
            with subprocess.Popen(command, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True) as editor:
                try:
                    wait_for_file(edit_ready, editor)
                    with pytest.raises(subprocess.TimeoutExpired):
                        editor.wait(timeout=1)
                    rename = [sys.executable, "-m", "legion.cli", "--home", str(home), "account", "rename", "copilot1", "renamed"]
                    subprocess.run(rename, capture_output=True, text=True, check=True, timeout=10)
                finally:
                    owner.communicate(input="x", timeout=10)
                    output, errors = editor.communicate(timeout=15)
                expected = "added" if edit == "add" else "removed"
                assert (editor.returncode, output, errors) == (0, f"{expected}: channel my-telegram\n", "")
        finally:
            if owner.poll() is None:
                owner.communicate(input="x", timeout=10)
    assert bool(saved_channels(home)) == (edit == "add")


@pytest.mark.integration
@pytest.mark.parametrize("winner", ["remove", "admission"])
def test_remove_and_admission_race_one_wins(home: Path, monkeypatch: pytest.MonkeyPatch, winner: str) -> None:
    assert GIT
    repo = home / "repo"
    subprocess.run([GIT, "init", "--quiet", str(repo)], check=True, timeout=10)
    for name in REQUIRED_FILES:
        path = repo / ".legion" / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text('{"schemaVersion":1}' if name.endswith(".json") else "fixture", encoding="utf-8")
    (repo / ".legion/guardian").write_text("keeper\n", encoding="utf-8")
    folder = home / ".legion/channels/telegram/my-telegram"
    folder.mkdir(parents=True)
    (folder / ".env").touch()
    entered, release = home / "entered", home / "release"
    fake = home / "fake.py"
    fake.write_text(
        f"import time\nfrom pathlib import Path\nPath({str(entered)!r}).touch()\n"
        f"deadline = time.monotonic() + 20\nwhile not Path({str(release)!r}).exists():\n"
        "    assert time.monotonic() < deadline\n    time.sleep(0.05)\n",
        encoding="utf-8",
    )
    bin_dir = home / "fake-bin"
    write_shim(bin_dir, "claude", fake)
    only_on_path(monkeypatch, bin_dir, Path(GIT).parent)
    assert legion(home, *add_words()) == 0
    manifest = _validate.PLUGIN_ROOT / "plugin.json"
    version = json.loads(manifest.read_text(encoding="utf-8"))["version"]
    (home / ".legion/version").write_text(version + "\n", encoding="utf-8")
    command = [sys.executable, "-m", "legion.cli", "--home", str(home), "pick", "--tool", "claude", "--channel", "my-telegram"]
    if winner == "remove":
        assert legion(home, *REMOVE) == 0
        result = subprocess.run(command, cwd=repo, capture_output=True, text=True, check=False, timeout=15)
        assert (result.returncode, result.stderr) == (1, "unknown channel 'my-telegram'\n")
        assert not entered.exists()
        return

    with subprocess.Popen(command, cwd=repo, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True) as launch:
        try:
            wait_for_file(entered, launch)
            result = subprocess.run(
                [sys.executable, "-m", "legion.cli", "--home", str(home), "channel", *REMOVE],
                capture_output=True,
                text=True,
                check=False,
                timeout=10,
            )
            assert result.returncode == 1
            assert result.stderr.endswith("; close that session first\n")
            assert result.stderr.startswith("Guardian keeper is awake in ")
            assert saved_channels(home)[0]["id"] == "my-telegram"
        finally:
            release.touch()
            output, errors = launch.communicate(timeout=15)
    assert launch.returncode == 0, (output, errors)
    assert legion(home, *REMOVE) == 0


@pytest.mark.parametrize("words", [["add", "--kind", "telegram"], ["remove", "my-telegram"], ["check", "--account", "claude1"]], ids=["add", "remove", "check"])
def test_ids_and_kinds_are_named_options(home: Path, words: list[str]) -> None:
    assert legion(home, *words) == 2


@pytest.mark.parametrize("words", [add_words(), ["remove", "--id", "my-telegram"], ["check", "--kind", "telegram", "--account", "claude1"]], ids=["add", "remove", "check"])
def test_verbs_without_settings_refuse(tmp_path: Path, capsys: pytest.CaptureFixture[str], words: list[str]) -> None:
    assert legion(tmp_path, *words) == 1
    assert capsys.readouterr().err == f'No legion settings yet at "{tmp_path / ".legion/configuration/personalisation.json"}". Run legion account add <tool> to add an account.\n'
    assert not settings_path(tmp_path).exists()
    assert not (tmp_path / ".legion/run").exists()


def fake_bun(folder: Path) -> Path:
    folder.mkdir()
    path = folder / ("bun.cmd" if sys.platform == "win32" else "bun")
    path.write_text("@exit /b 99\r\n" if sys.platform == "win32" else "#!/bin/sh\nexit 99\n", encoding="utf-8")
    path.chmod(path.stat().st_mode | stat.S_IXUSR)
    return path


def test_check_reports_bun_and_each_account_plugin(home: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    bun = fake_bun(home / "fake-bin")
    monkeypatch.setenv("PATH", str(bun.parent))
    assert _channel.check(home, "telegram", ["claude1", "codex1", "copilot1"]) == [
        "bun        found",
        "claude1    telegram plugin not found",
        "codex1     telegram plugin not needed",
        "copilot1   not supported (telegram supports: claude, codex)",
    ]
    (home / "claude1-config/plugins/cache/claude-plugins-official/telegram").mkdir(parents=True)
    bun.unlink()
    assert _channel.check(home, "telegram", ["codex1"]) == ["codex1     telegram plugin not needed"]
    assert _channel.check(home, "telegram", ["claude1"]) == ["bun        not found", "claude1    telegram plugin found"]


<<<<<<< HEAD
def test_teams_channel_uses_shared_vault_state_and_tool_receivers() -> None:
    teams = _channel._descriptor("teams")
    assert teams.state is not None
    assert teams.state.credential == "os-vault"
    assert teams.states == {"claude": teams.state, "codex": teams.state}
    assert teams.receiver_pid_files == {"claude": "bot.pid", "codex": "bridge.pid"}
    assert teams.tools["codex"].bridge
    assert not teams.tools["claude"].bridge
    assert teams.tools["claude"].attach == ["--channels", "plugin:legion@ps-legion-marketplace"]


def test_rejects_unsupported_bridge(tmp_path: Path) -> None:
||||||| 5bcfea52
def test_rejects_non_telegram_bridge(tmp_path: Path) -> None:
=======
def test_rejects_non_telegram_listener(tmp_path: Path) -> None:
>>>>>>> upstream/main
    path = tmp_path / "channel.json"
    path.write_text('{"schemaVersion":1,"id":"fixture"}', encoding="utf-8")
    tools = tmp_path / "references/tools"
    tools.mkdir(parents=True)
<<<<<<< HEAD
    (tools / "fourth.md").write_text('~~~json\n{"attach":[],"bridge":true,"receiverPidFile":"test.pid"}\n~~~', encoding="utf-8")
    with pytest.raises(ValueError, match="bridge is only supported for Telegram and Teams"):
||||||| 5bcfea52
    (tools / "fourth.md").write_text('~~~json\n{"attach":[],"bridge":true,"receiverPidFile":"test.pid"}\n~~~', encoding="utf-8")
    with pytest.raises(ValueError, match="bridge is only supported for Telegram"):
=======
    (tools / "fourth.md").write_text('~~~json\n{"attach":[],"listener":true,"receiverPidFile":"test.pid"}\n~~~', encoding="utf-8")
    with pytest.raises(ValueError, match="listener is only supported for Telegram"):
>>>>>>> upstream/main
        _validate.read_channel(path)


def test_check_refuses_an_unknown_account(home: Path, capsys: pytest.CaptureFixture[str]) -> None:
    assert legion(home, "check", "--kind", "telegram", "--account", "nobody") == 1
    assert capsys.readouterr().err == "unknown account 'nobody'\n"


def test_channel_check_json(home: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]) -> None:
    bun = fake_bun(home / "fake-bin")
    monkeypatch.setenv("PATH", str(bun.parent))
    words = ["check", "--kind", "telegram", "--account", "claude1", "--account", "codex1"]
    assert legion(home, *words) == 0
    lines = capsys.readouterr().out.splitlines()
    assert legion(home, *words, "--json") == 0
    captured = capsys.readouterr()
    assert json.loads(captured.out) == {"ok": True, "data": lines, "warnings": [], "error": None}
    assert captured.err == ""


def test_channel_check_json_failure(home: Path, capsys: pytest.CaptureFixture[str]) -> None:
    assert legion(home, "check", "--kind", "telegram", "--account", "nobody", "--json") == 1
    captured = capsys.readouterr()
    assert json.loads(captured.out) == {"ok": False, "data": None, "warnings": [], "error": {"code": "failed", "message": "unknown account 'nobody'"}}
    assert captured.err == ""


@pytest.mark.parametrize("words", [add_words("1", "missing\naccount"), add_words(channel_id="bad\nid")], ids=["guardian", "id"])
def test_refusal_flattens_line_breaks(home: Path, capsys: pytest.CaptureFixture[str], words: list[str]) -> None:
    assert legion(home, *words) == 1
    output = capsys.readouterr()
    assert output.out == ""
    assert len(output.err.splitlines()) == 1


def test_write_failure_prints_one_stderr_line_and_preserves_settings(home: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]) -> None:
    before = settings_path(home).read_bytes()

    def fail_replace(_source: object, _target: object) -> None:
        raise OSError("disk write failed\ntry again")

    monkeypatch.setattr(os, "replace", fail_replace)
    assert legion(home, *add_words()) == 1
    output = capsys.readouterr()
    assert (output.out, output.err) == ("", "disk write failed try again\n")
    assert settings_path(home).read_bytes() == before
    names = {path.name for path in settings_path(home).parent.iterdir()}
    assert names <= {"personalisation.json", "personalisation.json.lock"}
    if sys.platform != "win32":
        assert "personalisation.json.lock" in names
    assert not list(settings_path(home).parent.glob(".personalisation.json.*.tmp"))


# Any open of the token file fails the test; existence checks only stat it.
def guard_token_file(monkeypatch: pytest.MonkeyPatch, token: Path) -> None:
    def refuse(path: object) -> None:
        if isinstance(path, (str, os.PathLike)) and Path(path).absolute() == token:
            pytest.fail("the token file was opened")

    real_open, real_os_open = builtins.open, os.open

    def guarded_open(file: Any, *args: Any, **kwargs: Any) -> Any:
        refuse(file)
        return real_open(file, *args, **kwargs)

    def guarded_os_open(path: Any, *args: Any, **kwargs: Any) -> int:
        refuse(path)
        return real_os_open(path, *args, **kwargs)

    monkeypatch.setattr(builtins, "open", guarded_open)
    monkeypatch.setattr(io, "open", guarded_open)
    monkeypatch.setattr(os, "open", guarded_os_open)


def test_check_reports_each_bot_folder_without_opening_the_token(home: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]) -> None:
    monkeypatch.setenv("PATH", str(home / "empty"))
    assert legion(home, *add_words()) == 0
    capsys.readouterr()
    folder = home / ".legion/channels/telegram/my-telegram"
    token = folder / ".env"
    missing = f"my-telegram bot folder: missing token ({SETUP})"
    assert _channel.check(home, "telegram", ["claude1"])[-1] == missing
    folder.mkdir(parents=True)
    assert _channel.check(home, "telegram", ["claude1"])[-1] == missing
    token.write_bytes(b"fixture")
    guard_token_file(monkeypatch, token)
    assert legion(home, "check", "--kind", "telegram", "--account", "claude1") == 0
    output = capsys.readouterr().out
    assert output.splitlines()[-1] == "my-telegram bot folder: ready"
    assert "fixture" not in output


def test_check_reports_bot_folder_per_row_from_requested_account_tools(home: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]) -> None:
    plugin = home / "plugin"
    plugin.mkdir()
    shutil.copyfile(_validate.PLUGIN_ROOT / "tools.json", plugin / "tools.json")
    for name in ("tool.json", "channel.json"):
        for source in (_validate.PLUGIN_ROOT / "skills").glob(f"legion-*/{name}"):
            dest = plugin / "skills" / source.parent.name / name
            dest.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(source, dest)
            shutil.copyfile(source.with_name("SKILL.md"), dest.with_name("SKILL.md"))
    path = plugin / "skills/legion-telegram/channel.json"
    tools = shutil.copytree(_validate.PLUGIN_ROOT / "skills/legion-telegram/references/tools", path.parent / "references/tools")
    state = json.loads(path.read_text(encoding="utf-8"))["state"]
    state.update(tokenFile="configured", setup="set up the fixture")
    (tools / "codex.md").write_text("~~~json\n" + json.dumps({"attach": [], "state": state}) + "\n~~~", encoding="utf-8")
    monkeypatch.setattr(_validate, "PLUGIN_ROOT", plugin)
    settings = settings_path(home)
    data = json.loads(settings.read_text(encoding="utf-8"))
    data["channels"] = [{"id": "main", "kind": "telegram", "target": "1", "guardian": "keeper"}]
    settings.write_text(json.dumps(data), encoding="utf-8")
    folder = home / ".legion/channels/telegram/main"
    folder.mkdir(parents=True)
    token = folder / "configured"
    token.touch()
    guard_token_file(monkeypatch, token)
    words = ["check", "--kind", "telegram", "--account", "copilot1"]
    assert legion(home, *words, "--account", "codex1", "--account", "claude1") == 0
    assert capsys.readouterr().out.splitlines()[-1] == "main       bot folder: ready"
    assert legion(home, *words, "--account", "claude1", "--account", "codex1") == 0
    assert capsys.readouterr().out.splitlines()[-1] == f"main       bot folder: missing token ({SETUP})"
