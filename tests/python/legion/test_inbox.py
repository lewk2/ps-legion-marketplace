import json
import os
import shlex
import shutil
import subprocess
import sys
import time
from collections.abc import Callable, Mapping, Sequence
from datetime import UTC, datetime, timedelta
from pathlib import Path
from types import SimpleNamespace
from typing import Optional, cast
from unittest.mock import ANY, MagicMock

import pytest

from launch_fakes import register_launch
from legion.services.channels import _inbox
from legion.services.foundry import _az
from legion.services.foundry._az import AzAccessToken
from legion.core import _validate
from legion.core._home import (
    REQUIRED_FILES,
    repo_key,
    run_folder,
    settings_path,
)
from legion.services.channels._inbox import InboxMessage
from legion.core._run import RunResult, _cmd_line
from legion.core._stop_event import registered
from legion.hook._hook import mode_text

windows_only = pytest.mark.skipif(os.name != "nt", reason="account programs are .cmd files on Windows only")
RECIPIENT = "fixture-guardian"


def assign(home: Path, repo: Path, guardian: str) -> None:
    profile = home / ".legion/guardians" / guardian / "profile.md"
    profile.parent.mkdir(parents=True, exist_ok=True)
    profile.touch()
    assignment = repo / ".legion/guardian"
    assignment.parent.mkdir(parents=True, exist_ok=True)
    assignment.write_text(guardian + "\n", encoding="utf-8")


@pytest.fixture
def inbox_home(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    monkeypatch.setattr(Path, "home", lambda: tmp_path)
    monkeypatch.delenv("LEGION_HOME", raising=False)
    return tmp_path / ".legion"


@pytest.fixture
def repo(tmp_path: Path, inbox_home: Path) -> Path:
    path = tmp_path / "my project"
    path.mkdir()
    assign(inbox_home.parent, path, RECIPIENT)
    (path / ".legion/state").mkdir()
    for name in REQUIRED_FILES:
        file = path / ".legion" / name
        file.parent.mkdir(parents=True, exist_ok=True)
        file.write_text('{"schemaVersion":1}' if name.endswith(".json") else "", encoding="utf-8")
    return path


def inbox_path(inbox_home: Path, guardian: str = RECIPIENT) -> Path:
    return inbox_home / "inbox" / guardian


def test_repo_key_uses_resolved_path(repo: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.chdir(repo.parent)
    first = repo_key(repo)
    assert first == repo_key(Path("my project"))
    assert first.startswith("my-project-")
    assert all(character.isalnum() or character in "-_" for character in first)
    assert first != repo_key(repo.parent / "other" / repo.name)
    assert (first == repo_key(repo.with_name(repo.name.upper()))) == (os.name == "nt")


def test_send_publishes_complete_message_by_rename(inbox_home: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    replace = Path.replace
    publications = []

    def observe_publish(source: Path, target: Path) -> Path:
        assert source.name.startswith(".")
        assert source.parent == target.parent
        assert not target.exists()
        payload = json.loads(source.read_text(encoding="utf-8"))
        assert payload["from"] == "repo-a"
        assert payload["text"] == "hello\nworld"
        assert datetime.fromisoformat(payload["at"]).utcoffset() == timedelta(0)
        publications.append(target.name)
        return replace(source, target)

    monkeypatch.setattr(Path, "replace", observe_publish)
    monkeypatch.setattr(_inbox.time, "time_ns", MagicMock(side_effect=[1795376745812289200, 1795376745812289201]))
    ids = [_inbox.send(RECIPIENT, "repo-a", "hello\nworld", inbox_home.parent) for _ in range(2)]
    assert [f"{identifier}.json" for identifier in ids] == publications
    assert publications == sorted(publications)
    assert len(set(publications)) == 2
    assert sorted(path.name for path in (inbox_path(inbox_home) / "new").iterdir()) == publications
    assert (inbox_path(inbox_home) / "done").is_dir()


def test_read_orders_moves_and_prunes(inbox_home: Path) -> None:
    root = inbox_path(inbox_home)
    new = root / "new"
    done = root / "done"
    new.mkdir(parents=True)
    done.mkdir()
    at = "2026-11-22T12:00:00+00:00"
    for filename, text in [("002-b.json", "second"), ("001-a.json", "first")]:
        (new / filename).write_text(json.dumps({"from": "repo-a", "at": at, "text": text}), encoding="utf-8")
    (new / ".partial.json").write_text("incomplete", encoding="utf-8")
    (done / "old.json").write_text("old", encoding="utf-8")
    (done / "recent.json").write_text("recent", encoding="utf-8")
    files = root / "files"
    files.mkdir()
    (files / "old-note.txt").touch()
    (files / "001-a-note.txt").touch()
    old = (datetime.now(UTC) - timedelta(days=8)).timestamp()
    os.utime(done / "old.json", (old, old))
    messages, more = _inbox.take(root, InboxMessage, None)
    assert [(message.id, message.text, message.at) for message in messages] == [("001-a", "first", at), ("002-b", "second", at)]
    assert not more
    assert sorted(path.name for path in done.iterdir()) == ["001-a.json", "002-b.json", "recent.json"]
    assert [path.name for path in new.iterdir()] == [".partial.json"]
    assert [path.name for path in files.iterdir()] == ["001-a-note.txt"]
    assert _inbox.take(root, InboxMessage, None) == ([], False)


def test_store_refuses_a_duplicate_before_and_after_read(tmp_path: Path) -> None:
    name = "001.json"
    data = b'{"from":"Guardian sender","at":"now","text":"first"}'
    assert _inbox.store(tmp_path, name, data)
    assert not _inbox.store(tmp_path, name, b"changed")
    messages, more = _inbox.take(tmp_path, InboxMessage, 0)
    assert [(message.id, message.text) for message in messages] == [("001", "first")]
    assert not more
    assert not _inbox.store(tmp_path, name, b"changed")
    assert (tmp_path / "done" / name).read_bytes() == data
    assert list((tmp_path / "new").iterdir()) == []


def test_message_file_round_trips_through_the_model(inbox_home: Path) -> None:
    identifier = _inbox.send(RECIPIENT, "repo-a", "Привіт 👋", inbox_home.parent)
    folder = inbox_path(inbox_home)
    file = folder / "new" / f"{identifier}.json"
    data = json.loads(file.read_bytes())
    assert set(data) == {"from", "text", "at"}
    file.write_text(json.dumps({**data, "id": ["ignored"]}), encoding="utf-8")
    messages, more = _inbox.take(folder, InboxMessage, 0)
    [message] = messages
    assert not more
    assert message.id == identifier
    assert (message.sender, message.text) == ("repo-a", "Привіт 👋")


@pytest.mark.parametrize("operation", ["timestamp", "mark read", "set aside"])
def test_read_skips_a_file_it_cannot_move(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, operation: str) -> None:
    record = {"from": "Guardian sender", "at": "now", "text": "x" * 500}
    good = json.dumps(record).encode()
    stuck = b"broken" if operation == "set aside" else json.dumps({**record, "text": "x" * 1250}).encode()
    for name, data in [("001.json", good), ("002.json", stuck), ("003.json", good)]:
        assert _inbox.store(tmp_path, name, data)

    rename, utime = Path.rename, os.utime

    def rename_file(source: Path, target: Path) -> Path:
        if source.name == "002.json" and operation != "timestamp":
            raise PermissionError("held open")
        return rename(source, target)

    def timestamp(file: Path, times: tuple[float, float]) -> None:
        if file.name == "002.json":
            raise PermissionError("held open")
        utime(file, times)

    monkeypatch.setattr(Path, "rename", rename_file)
    if operation == "timestamp":
        monkeypatch.setattr(_inbox.os, "utime", timestamp)
    warnings: list[str] = []
    messages, more = _inbox.take(tmp_path, InboxMessage, 1, warn=warnings.append)
    assert [message.id for message in messages] == ["001", "003"]
    assert sorted(file.stem for file in (tmp_path / "done").iterdir()) == [message.id for message in messages]
    assert [file.name for file in (tmp_path / "new").iterdir()] == ["002.json"]
    assert len(warnings) == 1
    assert "message file 002.json" in warnings[0]
    assert not more


@pytest.mark.parametrize("stuck", ["old.json", "old-note.txt", "stat"])
def test_read_continues_when_prune_fails(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, stuck: str) -> None:
    assert _inbox.store(tmp_path, "new.json", b'{"from":"Guardian sender","at":"now","text":"hello"}')
    old = tmp_path / "done" / "old.json"
    old.touch()
    stale = (datetime.now(UTC) - timedelta(days=8)).timestamp()
    os.utime(old, (stale, stale))
    files = tmp_path / "files"
    files.mkdir()
    (files / "old-note.txt").touch()
    unlink, stat = Path.unlink, Path.stat

    def unlink_file(file: Path, missing_ok: bool = False) -> None:
        if file.name == stuck:
            raise PermissionError("held open")
        unlink(file, missing_ok=missing_ok)

    def stat_file(file: Path, *, follow_symlinks: bool = True) -> os.stat_result:
        if file == old:
            raise PermissionError("held open")
        return stat(file, follow_symlinks=follow_symlinks)

    with monkeypatch.context() as patch:
        if stuck == "stat":
            patch.setattr(Path, "stat", stat_file)
        else:
            patch.setattr(Path, "unlink", unlink_file)
        messages, more = _inbox.take(tmp_path, InboxMessage, 0)
    assert [message.id for message in messages] == ["new"]
    assert not more
    assert old.is_file()
    assert _inbox.take(tmp_path, InboxMessage, 0) == ([], False)
    assert not old.exists()


CODEX_HOME = "codex-a home"


@pytest.fixture
def fake_wrapper(inbox_home: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    record = tmp_path / "argv.json"
    fake = tmp_path / "fake-codex.py"
    fake.write_text(
        "import json, os, sys\n"
        "with open(os.environ['LEGION_TEST_ARGV'], 'a', encoding='utf-8') as file:\n"
        "    file.write(json.dumps(sys.argv[1:]))\n"
        "with open(os.environ['LEGION_TEST_ARGV'] + '.home', 'a', encoding='utf-8') as file:\n"
        "    file.write(os.environ.get('CODEX_HOME', ''))\n"
        "with open(os.environ['LEGION_TEST_ARGV'] + '.channel', 'w', encoding='utf-8') as file:\n"
        "    json.dump([os.environ.get('TELEGRAM_STATE_DIR'), any(name.upper() == 'TELEGRAM_BOT_TOKEN' for name in os.environ)], file)\n"
        "print('wrapper output', flush=True)\n"
        "print('wrapper error', file=sys.stderr, flush=True)\n"
        "sys.exit(int(os.environ['LEGION_TEST_QUEUE_EXIT']))\n",
        encoding="utf-8",
    )
    # The account's command starts Python by its full path, so the nudge needs nothing on PATH (and no pwsh).
    # On Windows the real command is a .cmd, as npm installs Codex.
    if os.name == "nt":
        command = tmp_path / "fake-codex.cmd"
        command.write_text(f'@"{sys.executable}" "{fake}" %*\r\n', encoding="utf-8", newline="")
    else:
        command = tmp_path / "fake-codex"
        command.write_text(f'#!/bin/sh\nexec {shlex.quote(sys.executable)} {shlex.quote(str(fake))} "$@"\n', encoding="utf-8")
        command.chmod(0o700)
    use_command(inbox_home.parent, command)
    monkeypatch.setenv("LEGION_TEST_ARGV", str(record))
    monkeypatch.setenv("LEGION_TEST_QUEUE_EXIT", "0")
    return record


# The launch account codex-a runs this program with its own config folder.
def use_command(home: Path, command: Path) -> None:
    codex = {"id": "codex-a", "tool": "codex", "configDir": str(home / CODEX_HOME), "command": str(command)}
    path = settings_path(home)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps({"schemaVersion": 1, "agents": [codex], "channels": []}), encoding="utf-8")


def fake_command(home: Path) -> Path:
    return home / ("fake-codex.cmd" if os.name == "nt" else "fake-codex")


def test_message_waits_for_sleeping_recipient(inbox_home: Path, repo: Path, fake_wrapper: Path) -> None:
    home = inbox_home.parent
    register_launch(home, "codex", "codex-a", repo=repo)
    warnings: list[str] = []
    identifier = _inbox.send(RECIPIENT, "Guardian sender", "hello", home, warn=warnings.append)
    assert not warnings
    assert (inbox_path(inbox_home) / "new" / f"{identifier}.json").is_file()
    assert not fake_wrapper.exists()


def test_message_waits_when_live_launch_has_no_thread_evidence(inbox_home: Path, repo: Path, fake_wrapper: Path) -> None:
    home = inbox_home.parent
    live = register_launch(home, "codex", "codex-a", repo=repo)
    warnings: list[str] = []
    with registered(home, account=("codex", "codex-a"), launch_id=live, guardian=RECIPIENT, repo=repo_key(repo)):
        identifier = _inbox.send(RECIPIENT, "Guardian sender", "hello", home, warn=warnings.append)
    assert not warnings
    assert (inbox_path(inbox_home) / "new" / f"{identifier}.json").is_file()
    assert not fake_wrapper.exists()


def start_recipient(repo: Path, session: str, *, tool: str = "codex", account: str = "codex-a") -> None:
    home = repo.parent
    launch = register_launch(home, tool, account, repo=repo)
    mode_text(repo, {"LEGION_HOME": str(home), "LEGION_LAUNCH_ID": launch}, {"hook_event_name": "SessionStart", "session_id": session})
    pid = os.getpid()
    (run_folder(home) / f"{pid}.pid").write_text("\n".join((str(pid), tool, account, launch, RECIPIENT, repo_key(repo))), encoding="utf-8")


def without_pwsh(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    empty = tmp_path / "empty path"
    empty.mkdir()
    monkeypatch.setenv("PATH", str(empty))


@pytest.mark.integration
def test_send_nudges_live_account_once(inbox_home: Path, repo: Path, fake_wrapper: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    start_recipient(repo, "fixture-thread")
    monkeypatch.setenv("TELEGRAM_STATE_DIR", str(tmp_path / "decoy"))
    monkeypatch.setenv("telegram_bot_token", "123:decoy")
    monkeypatch.setenv("__PYVENV_LAUNCHER__", sys.executable)
    calls: list[tuple[Optional[float], Optional[Mapping[str, str]]]] = []
    real_run = _inbox.run_command

    def spy(command: str, arguments: Sequence[str], timeout: Optional[float] = None, env: Optional[Mapping[str, str]] = None) -> RunResult:
        calls.append((timeout, env))
        return real_run(command, arguments, timeout=timeout, env=env)

    monkeypatch.setattr(_inbox, "run_command", spy)
    without_pwsh(tmp_path, monkeypatch)
    warnings: list[str] = []
    identifier = _inbox.send(RECIPIENT, "repo-a", "private body", repo.parent, warn=warnings.append)
    assert json.loads(fake_wrapper.read_text(encoding="utf-8-sig")) == [
        "queue",
        "--thread",
        "fixture-thread",
        "--message",
        "New Guardian message from repo-a; read it with the inbox tool.",
    ]
    assert Path(f"{fake_wrapper}.home").read_text(encoding="utf-8") == str(tmp_path / CODEX_HOME)
    assert json.loads(Path(f"{fake_wrapper}.channel").read_text(encoding="utf-8")) == [str(tmp_path / ".legion/channels/telegram/.none"), False]
    assert len(calls) == 1
    timeout, environment = calls[0]
    assert 0 < (timeout or 0) <= 15
    assert environment is not None
    assert "__PYVENV_LAUNCHER__" not in environment
    assert not warnings
    assert (inbox_path(inbox_home) / "new" / f"{identifier}.json").is_file()


SPECIAL_THREAD = 'thread %PATH% %cd% "quoted" back\\"slash & | < > ^ ! %% end\\'
SPECIAL_SENDER = 'repo %USERNAME% "it\'s" & | < > ^^ ! (x) %'
QUIET_THREAD = "thread & | < > (x) end"
QUIET_SENDER = "repo & | < > (x) it's"


def nudged(fake_wrapper: Path) -> list[str]:
    return json.loads(fake_wrapper.read_text(encoding="utf-8-sig"))


def message(sender: str) -> str:
    return f"New Guardian message from {sender}; read it with the inbox tool."


# The shell passes every character of an argument as it is.
@pytest.mark.skipif(os.name == "nt", reason="POSIX programs")
def test_nudge_thread_and_sender_arrive_literally(inbox_home: Path, repo: Path, fake_wrapper: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    assert inbox_home.is_dir()
    start_recipient(repo, SPECIAL_THREAD)
    without_pwsh(tmp_path, monkeypatch)
    warnings: list[str] = []
    _inbox.send(RECIPIENT, SPECIAL_SENDER, "private body", repo.parent, warn=warnings.append)
    assert not warnings
    assert nudged(fake_wrapper) == ["queue", "--thread", SPECIAL_THREAD, "--message", message(SPECIAL_SENDER)]


# cmd.exe expands %NAME% even inside quotes and the .cmd program's own pass expands it again, so text it could change is not sent.
@windows_only
@pytest.mark.parametrize("character", ["%", "!", "^", '"'])
def test_nudge_with_text_cmd_could_change_is_declined_on_windows(inbox_home: Path, repo: Path, fake_wrapper: Path, character: str) -> None:
    start_recipient(repo, "fixture-thread")
    warnings: list[str] = []
    identifier = _inbox.send(RECIPIENT, f"repo {character} end", "hello", repo.parent, warn=warnings.append)
    assert warnings == ["inbox message saved; Codex nudge failed."]
    assert (inbox_path(inbox_home) / "new" / f"{identifier}.json").is_file()
    assert not fake_wrapper.exists()


# Everything else cmd.exe treats as syntax stays literal through the .cmd program.
@pytest.mark.integration
@windows_only
def test_nudge_text_with_cmd_syntax_arrives_literally_through_the_cmd_program(inbox_home: Path, repo: Path, fake_wrapper: Path) -> None:
    assert inbox_home.is_dir()
    start_recipient(repo, QUIET_THREAD)
    warnings: list[str] = []
    _inbox.send(RECIPIENT, QUIET_SENDER, "hello", repo.parent, warn=warnings.append)
    assert not warnings
    assert nudged(fake_wrapper) == ["queue", "--thread", QUIET_THREAD, "--message", message(QUIET_SENDER)]


@pytest.mark.parametrize(("tool", "session"), [("claude", "fixture-thread"), ("codex", ""), ("", "")])
def test_send_without_eligible_thread_does_not_nudge(inbox_home: Path, repo: Path, fake_wrapper: Path, tool: str, session: str) -> None:
    assert inbox_home.is_dir()
    if tool:
        start_recipient(repo, session, tool=tool)
    warnings: list[str] = []
    _inbox.send(RECIPIENT, "repo-a", "hello", repo.parent, warn=warnings.append)
    assert not fake_wrapper.exists()
    assert not warnings


# A second cmd.exe pass in the account's own .cmd chain (a call) would expand %NAME% in the sender,
# so free-form text that a cmd.exe pass could change is never sent through a .cmd target.
@pytest.mark.integration
@windows_only
def test_nudge_through_a_nested_forwarder_keeps_percent_text_literal(inbox_home: Path, repo: Path, fake_wrapper: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    inner = tmp_path / "fake-codex.cmd"
    outer = tmp_path / "forward-codex.cmd"
    outer.write_text(f'@call "{inner}" %*\r\n', encoding="utf-8", newline="")
    use_command(tmp_path, outer)
    start_recipient(repo, "fixture-thread")
    monkeypatch.setenv("LEGION_TEST_SENTINEL", "fixture-expanded")
    warnings: list[str] = []
    identifier = _inbox.send(RECIPIENT, "repo %LEGION_TEST_SENTINEL% end", "hello", repo.parent, warn=warnings.append)
    assert warnings == ["inbox message saved; Codex nudge failed."]
    assert (inbox_path(inbox_home) / "new" / f"{identifier}.json").is_file()
    assert not fake_wrapper.exists()
    # Plain text has nothing for another pass to change, so the same chain still gets the nudge.
    warnings.clear()
    _inbox.send(RECIPIENT, "repo-a", "hello", repo.parent, warn=warnings.append)
    assert not warnings
    assert json.loads(fake_wrapper.read_text(encoding="utf-8-sig"))[2] == "fixture-thread"


@pytest.mark.integration
def test_failed_nudge_preserves_message_and_success(inbox_home: Path, repo: Path, fake_wrapper: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    start_recipient(repo, "fixture-thread")
    monkeypatch.setenv("LEGION_TEST_QUEUE_EXIT", "1")
    warnings: list[str] = []
    identifier = _inbox.send(RECIPIENT, "repo-a", "hello", repo.parent, warn=warnings.append)
    assert warnings == ["inbox message saved; Codex nudge failed."]
    assert fake_wrapper.is_file()
    assert (inbox_path(inbox_home) / "new" / f"{identifier}.json").is_file()


@pytest.mark.usefixtures("fake_wrapper")
def test_repository_post_nudges_without_telegram(inbox_home: Path, repo: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    start_recipient(repo, "fixture-thread")
    plugin = inbox_home / "plugin"
    shutil.copytree(_validate.PLUGIN_ROOT / "skills", plugin / "skills", ignore=shutil.ignore_patterns("legion-telegram"))
    shutil.copyfile(_validate.PLUGIN_ROOT / "tools.json", plugin / "tools.json")
    monkeypatch.setattr(_validate, "PLUGIN_ROOT", plugin)
    command = MagicMock(return_value=RunResult(exit_code=0, output="", error="", timed_out=False))
    monkeypatch.setattr(_inbox, "run_command", command)
    _inbox.send(RECIPIENT, "repo-a", "private body", inbox_home.parent)
    command.assert_called_once_with(str(fake_command(inbox_home.parent)), ["queue", "--thread", "fixture-thread", "--message", message("repo-a")], timeout=ANY, env=ANY)


@pytest.mark.usefixtures("fake_wrapper")
def test_timed_out_nudge_warns_and_keeps_the_message(inbox_home: Path, repo: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    start_recipient(repo, "fixture-thread")
    timed_out = MagicMock(return_value=RunResult(exit_code=-1, output="", error="", timed_out=True))
    monkeypatch.setattr(_inbox, "run_command", timed_out)
    warnings: list[str] = []
    identifier = _inbox.send(RECIPIENT, "repo-a", "hello", repo.parent, warn=warnings.append)
    timed_out.assert_called_once_with(str(fake_command(inbox_home.parent)), ["queue", "--thread", "fixture-thread", "--message", message("repo-a")], timeout=ANY, env=ANY)
    assert warnings == ["inbox message saved; Codex nudge failed."]
    saved = inbox_path(inbox_home) / "new" / f"{identifier}.json"
    assert json.loads(saved.read_bytes())["text"] == "hello"


@pytest.mark.integration
def test_nudge_runs_the_account_program_and_never_looks_for_powershell(repo: Path, fake_wrapper: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    start_recipient(repo, "fixture-thread")
    # A pwsh first on PATH leaves a marker if anything starts it.
    trap, marker = tmp_path / "trap", tmp_path / "pwsh-ran"
    trap.mkdir()
    if os.name == "nt":
        (trap / "pwsh.cmd").write_text(f'@echo ran> "{marker}"\r\n', encoding="utf-8", newline="")
    else:
        (trap / "pwsh").write_text(f"#!/bin/sh\necho ran > {shlex.quote(str(marker))}\n", encoding="utf-8")
        (trap / "pwsh").chmod(0o700)
    monkeypatch.setenv("PATH", str(trap))
    started: list[object] = []
    real_popen = cast(Callable[..., subprocess.Popen[bytes]], subprocess.Popen)

    def record(arguments: object, *rest: object, **options: object) -> object:
        started.append(arguments)
        return real_popen(arguments, *rest, **options)

    monkeypatch.setattr(subprocess, "Popen", record)
    warnings: list[str] = []
    _inbox.send(RECIPIENT, "repo-a", "hello", repo.parent, warn=warnings.append)
    assert not warnings
    assert len(started) == 1
    arguments = [str(fake_command(tmp_path)), "queue", "--thread", "fixture-thread", "--message", message("repo-a")]
    assert started[0] == (_cmd_line(arguments) if os.name == "nt" else arguments)
    assert fake_wrapper.is_file()
    assert not marker.exists()


def test_missing_settings_warn_without_losing_message(inbox_home: Path, repo: Path) -> None:
    start_recipient(repo, "fixture-thread")
    warnings: list[str] = []
    identifier = _inbox.send(RECIPIENT, "repo-a", "hello", repo.parent, warn=warnings.append)
    assert warnings == ["inbox message saved; Codex nudge failed."]
    assert (inbox_path(inbox_home) / "new" / f"{identifier}.json").is_file()


@pytest.mark.parametrize("account", ["../codex-a", "codex-b"])
def test_a_launch_account_that_is_not_configured_is_not_run(repo: Path, fake_wrapper: Path, account: str) -> None:
    start_recipient(repo, "fixture-thread", account=account)
    warnings: list[str] = []
    _inbox.send(RECIPIENT, "repo-a", "hello", repo.parent, warn=warnings.append)
    assert warnings == ["inbox message saved; Codex nudge failed."]
    assert not fake_wrapper.exists()


def test_read_skips_bad_files_with_one_warning_each(inbox_home: Path) -> None:
    root = inbox_path(inbox_home)
    new = root / "new"
    new.mkdir(parents=True)
    (new / "001-broken.json").write_text("{not json", encoding="utf-8")
    (new / "002-incomplete.json").write_text(json.dumps({"from": "repo-a"}), encoding="utf-8")
    (new / "003-list.json").write_text("[1]", encoding="utf-8")
    (new / "004-number.json").write_text(json.dumps({"from": "repo-a", "at": "t", "text": 1}), encoding="utf-8")
    (new / "004-unicode.json").write_bytes(rb'{"from":"repo-a","at":"t","text":"\ud800"}')
    (new / "005-good.json").write_text(json.dumps({"from": "repo-a", "at": "t", "text": "ok"}), encoding="utf-8")
<<<<<<< HEAD
    assert run(["inbox", "read", "--repo", str(repo)]) == 0
    output = capsys.readouterr()
    assert output.out == "from: repo-a\nat: t\ntext:\n    ok\n\n"
    assert output.err.splitlines() == [f"warning: skipped unreadable inbox file {name}" for name in ("001-broken.json", "002-incomplete.json", "003-list.json", "004-number.json")]
    assert list(new.iterdir()) == []
    assert len(list((root / "done").iterdir())) == 5
    assert run(["inbox", "read", "--repo", str(repo)]) == 0
    assert capsys.readouterr().out == "inbox: empty\n"


def test_send_refuses_missing_folder_and_reserved_senders(inbox_home: Path, repo: Path, tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    for arguments in (["--to", str(tmp_path / "nowhere"), "--from", "repo-a"], ["--to", str(repo), "--from", "Telegram"], ["--to", str(repo), "--from", " Teams "]):
        assert run(["inbox", "send", *arguments, "--text", "hello"]) == 2
    error = capsys.readouterr().err
    assert "is not an existing folder" in error
    assert "reserved for the Telegram bridge" in error
    assert "reserved for the Teams bridge" in error
    assert not (inbox_home / "inbox").exists()


def test_send_defaults_sender_to_current_folder_and_read_shows_it(inbox_home: Path, repo: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]) -> None:
    assert inbox_home.name == ".legion"
    other = tmp_path / "other"
    other.mkdir()
    monkeypatch.chdir(other)
    assert run(["inbox", "send", "--to", str(repo), "--text", "hello"]) == 0
    capsys.readouterr()
    assert run(["inbox", "read", "--repo", str(repo)]) == 0
    assert capsys.readouterr().out.startswith(f"from: {other.resolve()}\n")


def test_emoji_and_cyrillic_survive_a_narrow_default_encoding(inbox_home: Path, repo: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    assert inbox_home.name == ".legion"
    text = "Привіт 👋"
    assert run(["inbox", "send", "--to", str(repo), "--from", "repo-a", "--text", text]) == 0
    raw = io.BytesIO()
    pipe = io.TextIOWrapper(raw, encoding="cp1252", errors="strict")
    monkeypatch.setattr(sys, "stdout", pipe)
    assert run(["inbox", "read", "--repo", str(repo)]) == 0
    pipe.flush()
    lines = raw.getvalue().decode("utf-8").splitlines()
    assert [lines[0], lines[2], lines[3]] == ["from: repo-a", "text:", f"    {text}"]
||||||| 50bfa50d
    assert run(["inbox", "read", "--repo", str(repo)]) == 0
    output = capsys.readouterr()
    assert output.out == "from: repo-a\nat: t\ntext:\n    ok\n\n"
    assert output.err.splitlines() == [f"warning: skipped unreadable inbox file {name}" for name in ("001-broken.json", "002-incomplete.json", "003-list.json", "004-number.json")]
    assert list(new.iterdir()) == []
    assert len(list((root / "done").iterdir())) == 5
    assert run(["inbox", "read", "--repo", str(repo)]) == 0
    assert capsys.readouterr().out == "inbox: empty\n"


def test_send_refuses_missing_folder_and_telegram_sender(inbox_home: Path, repo: Path, tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    for arguments in (["--to", str(tmp_path / "nowhere"), "--from", "repo-a"], ["--to", str(repo), "--from", "Telegram"]):
        assert run(["inbox", "send", *arguments, "--text", "hello"]) == 2
    error = capsys.readouterr().err
    assert "is not an existing folder" in error
    assert "reserved for the Telegram bridge" in error
    assert not (inbox_home / "inbox").exists()


def test_send_defaults_sender_to_current_folder_and_read_shows_it(inbox_home: Path, repo: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]) -> None:
    assert inbox_home.name == ".legion"
    other = tmp_path / "other"
    other.mkdir()
    monkeypatch.chdir(other)
    assert run(["inbox", "send", "--to", str(repo), "--text", "hello"]) == 0
    capsys.readouterr()
    assert run(["inbox", "read", "--repo", str(repo)]) == 0
    assert capsys.readouterr().out.startswith(f"from: {other.resolve()}\n")


def test_emoji_and_cyrillic_survive_a_narrow_default_encoding(inbox_home: Path, repo: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    assert inbox_home.name == ".legion"
    text = "Привіт 👋"
    assert run(["inbox", "send", "--to", str(repo), "--from", "repo-a", "--text", text]) == 0
    raw = io.BytesIO()
    pipe = io.TextIOWrapper(raw, encoding="cp1252", errors="strict")
    monkeypatch.setattr(sys, "stdout", pipe)
    assert run(["inbox", "read", "--repo", str(repo)]) == 0
    pipe.flush()
    lines = raw.getvalue().decode("utf-8").splitlines()
    assert [lines[0], lines[2], lines[3]] == ["from: repo-a", "text:", f"    {text}"]
=======
    warnings: list[str] = []
    messages, more = _inbox.take(root, InboxMessage, None, warn=warnings.append)
    assert [(item.id, item.text) for item in messages] == [("005-good", "ok")]
    assert not more
    assert warnings == [f"skipped unreadable message file {name}" for name in ("001-broken.json", "002-incomplete.json", "003-list.json", "004-number.json", "004-unicode.json")]
    assert sorted(path.name for path in new.iterdir()) == [f".invalid-{warning.split()[-1]}" for warning in warnings]
    assert [path.name for path in (root / "done").iterdir()] == ["005-good.json"]
>>>>>>> upstream/main


# The account codex-a as a Foundry account whose Azure login has expired; returns the token check timeouts.
def expired_foundry_account(home: Path, monkeypatch: pytest.MonkeyPatch) -> list[Optional[float]]:
    foundry = {"kind": "foundry", "endpoint": "https://example.test", "default": "m", "deployments": [{"name": "m"}]}
    codex = {"id": "codex-a", "tool": "codex", "configDir": str(home / CODEX_HOME), "provider": foundry}
    settings_path(home).write_text(json.dumps({"schemaVersion": 1, "agents": [codex], "channels": []}), encoding="utf-8")
    command = fake_command(home)
    command.rename(home / f"codex{command.suffix}")
    monkeypatch.setenv("PATH", str(home), prepend=os.pathsep)
    timeouts: list[Optional[float]] = []

    def expired(timeout: Optional[float] = None) -> AzAccessToken:
        timeouts.append(timeout)
        raise ValueError("expired login")

    monkeypatch.setattr(_az, "token", expired)
    monkeypatch.setattr(_az.subprocess, "run", lambda *_args, **_options: pytest.fail("az login started"))
    return timeouts


# An expired Azure login makes a Foundry nudge fail with the usual warning; the sender's terminal never waits for az login.
def test_a_foundry_nudge_never_starts_an_az_login(inbox_home: Path, repo: Path, fake_wrapper: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    timeouts = expired_foundry_account(tmp_path, monkeypatch)
    start_recipient(repo, "fixture-thread")
    warnings: list[str] = []
    identifier = _inbox.send(RECIPIENT, "repo-a", "hello", repo.parent, warn=warnings.append)
    assert warnings == ["inbox message saved; Codex nudge failed."]
    assert (inbox_path(inbox_home) / "new" / f"{identifier}.json").is_file()
    assert len(timeouts) == 1
    assert 0 < (timeouts[0] or 0) <= 15
    assert not fake_wrapper.exists()


# The token check gets only the time left of the one nudge deadline, and az never starts once it has passed.
@pytest.mark.usefixtures("inbox_home", "fake_wrapper")
@pytest.mark.parametrize(("spent", "expected"), [(8.0, [7.0]), (16.0, [])])
def test_the_token_check_gets_only_the_time_left(repo: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, spent: float, expected: list[float]) -> None:
    timeouts = expired_foundry_account(tmp_path, monkeypatch)
    start_recipient(repo, "fixture-thread")
    readings = [100.0, 100.0 + spent]
    monkeypatch.setattr(_inbox, "time", SimpleNamespace(monotonic=lambda: readings.pop(0) if len(readings) > 1 else readings[0], time_ns=time.time_ns))
    warnings: list[str] = []
    _inbox.send(RECIPIENT, "repo-a", "hello", repo.parent, warn=warnings.append)
    assert warnings == ["inbox message saved; Codex nudge failed."]
    assert timeouts == expected
