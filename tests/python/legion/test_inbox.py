import io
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

from cli_runner import run
from lease_fakes import register_launch, write_lease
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


def test_send_to_guardian_writes_its_inbox(inbox_home: Path, repo: Path, capsys: pytest.CaptureFixture[str]) -> None:
    assign(inbox_home.parent, repo, "peer")
    assert run(["inbox", "send", "--guardian", "peer", "--text", "hello"]) == 0
    output = capsys.readouterr()
    message_path = inbox_path(inbox_home, "peer") / "new" / output.out.strip()
    assert json.loads(message_path.read_bytes())["text"] == "hello"
    assert not inbox_path(inbox_home).exists()


def test_send_to_repo_reaches_assigned_guardian(inbox_home: Path, repo: Path, capsys: pytest.CaptureFixture[str]) -> None:
    assert run(["inbox", "send", "--to", str(repo), "--text", "hello"]) == 0
    output = capsys.readouterr()
    assert (inbox_path(inbox_home) / "new" / output.out.strip()).is_file()
    assert not inbox_path(inbox_home, repo_key(repo)).exists()


@pytest.mark.parametrize(
    ("address", "error"),
    [
        (["--to", "."], "--to . has no assigned Guardian"),
        (["--guardian", "unknown"], "unknown Guardian unknown"),
        (["--guardian", "../outside"], "unknown Guardian ../outside"),
        (["--guardian", "fixture-guardian", "--to", "."], "exactly one of --guardian or --to"),
        ([], "exactly one of --guardian or --to"),
    ],
)
def test_send_refusals(inbox_home: Path, repo: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str], address: list[str], error: str) -> None:
    monkeypatch.chdir(repo)
    if address == ["--to", "."]:
        (inbox_home / "guardians" / RECIPIENT / "profile.md").unlink()
    assert run(["inbox", "send", *address, "--text", "hello"]) == 2
    assert error in capsys.readouterr().err
    assert not (inbox_home / "inbox").exists()


def test_send_from_guardian_session_uses_receipt_sender(inbox_home: Path, repo: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]) -> None:
    monkeypatch.setenv("LEGION_LAUNCH_ID", register_launch(inbox_home.parent, repo=repo, guardian="codex-a"))
    assert run(["inbox", "send", "--to", str(repo), "--from", "repo-a", "--text", "hello"]) == 0
    capsys.readouterr()
    assert run(["inbox", "read", "--repo", str(repo)]) == 0
    assert capsys.readouterr().out.startswith("from: Guardian codex-a\n")


def test_repo_key_uses_resolved_path(repo: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.chdir(repo.parent)
    first = repo_key(repo)
    assert first == repo_key(Path("my project"))
    assert first.startswith("my-project-")
    assert all(character.isalnum() or character in "-_" for character in first)
    assert first != repo_key(repo.parent / "other" / repo.name)
    assert (first == repo_key(repo.with_name(repo.name.upper()))) == (os.name == "nt")


def test_send_publishes_complete_message_by_rename(inbox_home: Path, repo: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]) -> None:
    rename = Path.rename
    publications = []

    def observe_rename(source: Path, target: Path) -> Path:
        assert source.name.startswith(".")
        assert source.parent == target.parent
        assert not target.exists()
        payload = json.loads(source.read_text(encoding="utf-8"))
        assert payload["from"] == "repo-a"
        assert payload["text"] == "hello\nworld"
        assert datetime.fromisoformat(payload["at"]).utcoffset() == timedelta(0)
        publications.append(target.name)
        return rename(source, target)

    monkeypatch.setattr(Path, "rename", observe_rename)
    monkeypatch.setattr(_inbox.time, "time_ns", MagicMock(side_effect=[1795376745812289200, 1795376745812289201]))
    for _ in range(2):
        assert run(["inbox", "send", "--to", str(repo), "--from", "repo-a", "--text", "hello\nworld"]) == 0
    assert capsys.readouterr().out.splitlines() == publications
    assert publications == sorted(publications)
    assert len(set(publications)) == 2
    assert sorted(path.name for path in (inbox_path(inbox_home) / "new").iterdir()) == publications
    assert (inbox_path(inbox_home) / "done").is_dir()


def fill_inbox(inbox_home: Path, guardian: str, text: str) -> Path:
    new = inbox_path(inbox_home, guardian) / "new"
    new.mkdir(parents=True)
    (new / "001.json").write_text(json.dumps({"from": "repo-a", "at": "2026-11-22T12:00:00+00:00", "text": text}), encoding="utf-8")
    return new


def age_done_file(new: Path) -> Path:
    done = new.parent / "done"
    done.mkdir()
    old = done / "old.json"
    old.write_text("old", encoding="utf-8")
    stale = (datetime.now(UTC) - timedelta(days=8)).timestamp()
    os.utime(old, (stale, stale))
    return old


def test_read_orders_moves_and_prunes(inbox_home: Path, repo: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]) -> None:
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
    old = (datetime.now(UTC) - timedelta(days=8)).timestamp()
    os.utime(done / "old.json", (old, old))
    monkeypatch.setenv("LEGION_LAUNCH_ID", register_launch(inbox_home.parent, repo=repo))
    monkeypatch.chdir(repo)
    assert run(["inbox", "read"]) == 0
    assert capsys.readouterr().out == f"from: repo-a\nat: {at}\ntext:\n    first\n\nfrom: repo-a\nat: {at}\ntext:\n    second\n\n"
    assert sorted(path.name for path in done.iterdir()) == ["001-a.json", "002-b.json", "recent.json"]
    assert [path.name for path in new.iterdir()] == [".partial.json"]
    assert run(["inbox", "read", "--repo", str(repo)]) == 0
    assert capsys.readouterr().out == "inbox: empty\n"


def test_read_uses_callers_guardian_without_lease(inbox_home: Path, repo: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]) -> None:
    own_new = fill_inbox(inbox_home, "caller", "for a")
    peer_new = fill_inbox(inbox_home, RECIPIENT, "for b")
    monkeypatch.setenv("LEGION_LAUNCH_ID", register_launch(inbox_home.parent, repo=repo, guardian="caller"))
    monkeypatch.chdir(tmp_path)
    assert run(["inbox", "read"]) == 0
    assert "for a" in capsys.readouterr().out
    assert list(own_new.glob("*.json")) == []
    assert (peer_new / "001.json").is_file()


def test_repo_override_reads_assigned_guardians_inbox(inbox_home: Path, repo: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]) -> None:
    session_home = inbox_home.parent / "session home"
    assign(session_home, repo, "assigned")
    assigned_new = fill_inbox(session_home / ".legion", "assigned", "for b")
    own_new = fill_inbox(session_home / ".legion", "caller", "for a")
    monkeypatch.setenv("LEGION_HOME", str(session_home))
    monkeypatch.setenv("LEGION_LAUNCH_ID", register_launch(session_home, repo=repo, guardian="caller"))
    assert run(["inbox", "read", "--repo", str(repo)]) == 0
    assert "for b" in capsys.readouterr().out
    assert list(assigned_new.glob("*.json")) == []
    assert (own_new / "001.json").is_file()


@pytest.mark.parametrize("situation", ["no launch", "member", "account launch"])
def test_read_without_receipt_needs_repo(inbox_home: Path, repo: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str], situation: str) -> None:
    inboxes = [fill_inbox(inbox_home, guardian, "kept") for guardian in (RECIPIENT, "peer")]
    stale_files = [age_done_file(new) for new in inboxes]
    if situation != "no launch":
        guardian = RECIPIENT if situation == "member" else ""
        monkeypatch.setenv("LEGION_LAUNCH_ID", register_launch(inbox_home.parent, repo=repo, guardian=guardian))
    if situation == "member":
        monkeypatch.setenv("LEGION_ROLE", "member")
    monkeypatch.chdir(repo)
    assert run(["inbox", "read"]) == 1
    assert "inbox read needs a Guardian session." in capsys.readouterr().err
    assert all(len(list(new.glob("*.json"))) == 1 for new in inboxes)
    assert all(stale.exists() for stale in stale_files)


def test_message_file_round_trips_through_the_model(inbox_home: Path, repo: Path, capsys: pytest.CaptureFixture[str]) -> None:
    assert run(["inbox", "send", "--to", str(repo), "--from", "repo-a", "--text", "Привіт 👋"]) == 0
    text = (inbox_path(inbox_home) / "new" / capsys.readouterr().out.strip()).read_text(encoding="utf-8")
    message = InboxMessage.model_validate_json(text)
    assert (message.sender, message.text) == ("repo-a", "Привіт 👋")
    assert list(json.loads(text)) == ["from", "text", "at"]
    assert InboxMessage.model_validate_json(message.model_dump_json(by_alias=True)) == message


def test_read_empty_inbox(inbox_home: Path, repo: Path, capsys: pytest.CaptureFixture[str]) -> None:
    assert run(["inbox", "read", "--repo", str(repo)]) == 0
    assert capsys.readouterr().out == "inbox: empty\n"
    assert not (inbox_home / "inbox").exists()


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


@pytest.mark.parametrize("explicit", [False, True])
@pytest.mark.parametrize("by_guardian", [False, True])
def test_send_uses_one_session_home(inbox_home: Path, repo: Path, fake_wrapper: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str], explicit: bool, by_guardian: bool) -> None:
    home = inbox_home.parent / "selected"
    assign(home, repo, "recipient")
    use_command(home, fake_command(inbox_home.parent))
    monkeypatch.setenv("LEGION_HOME", str(inbox_home.parent if explicit else home))
    monkeypatch.setenv("LEGION_LAUNCH_ID", register_launch(home, repo=repo, guardian="sender"))
    launch = register_launch(home, "codex", "codex-a", repo=repo, guardian="recipient")
    mode_text(repo, {"LEGION_HOME": str(home), "LEGION_LAUNCH_ID": launch}, {"hook_event_name": "SessionStart", "session_id": "selected-thread"})
    options = ["--home", str(home)] if explicit else []
    address = ["--guardian", "recipient"] if by_guardian else ["--to", str(repo)]
    with registered(home, account=("codex", "codex-a"), launch_id=launch, guardian="recipient", repo=repo_key(repo)):
        assert run([*options, "inbox", "send", *address, "--text", "hello"]) == 0
    output = capsys.readouterr()
    saved = inbox_path(home / ".legion", "recipient") / "new" / output.out.strip()
    assert json.loads(saved.read_bytes())["from"] == "Guardian sender"
    assert output.err == ""
    assert not (inbox_home / "inbox").exists()
    assert nudged(fake_wrapper)[2:] == ["selected-thread", "--message", message("Guardian sender")]
    assert Path(f"{fake_wrapper}.home").read_text(encoding="utf-8") == str(home / CODEX_HOME)


def test_message_waits_for_sleeping_recipient(inbox_home: Path, repo: Path, fake_wrapper: Path, capsys: pytest.CaptureFixture[str]) -> None:
    sleeping = register_launch(inbox_home.parent, "codex", "codex-a", repo=repo)
    write_lease(repo, account="codex-a", launchId=sleeping, session="old-thread")
    assert run(["inbox", "send", "--to", str(repo), "--text", "hello"]) == 0
    output = capsys.readouterr()
    assert output.err == ""
    assert (inbox_path(inbox_home) / "new" / output.out.strip()).is_file()
    assert not fake_wrapper.exists()


def test_message_waits_when_live_launch_has_no_thread_evidence(inbox_home: Path, repo: Path, fake_wrapper: Path, capsys: pytest.CaptureFixture[str]) -> None:
    home = inbox_home.parent
    live = register_launch(home, "codex", "codex-a", repo=repo)
    write_lease(repo, account="codex-a", launchId=live, session="lease-thread")
    with registered(home, account=("codex", "codex-a"), launch_id=live, guardian=RECIPIENT, repo=repo_key(repo)):
        assert run(["inbox", "send", "--to", str(repo), "--text", "hello"]) == 0
    output = capsys.readouterr()
    assert output.err == ""
    assert (inbox_path(inbox_home) / "new" / output.out.strip()).is_file()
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
def test_send_nudges_live_account_once(inbox_home: Path, repo: Path, fake_wrapper: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]) -> None:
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
    assert run(["inbox", "send", "--to", str(repo), "--from", "repo-a", "--text", "private body"]) == 0
    assert json.loads(fake_wrapper.read_text(encoding="utf-8-sig")) == [
        "queue",
        "--thread",
        "fixture-thread",
        "--message",
        "New legion inbox message from repo-a; read it as the legion-overseer inbox reference describes (inbox.md).",
    ]
    assert Path(f"{fake_wrapper}.home").read_text(encoding="utf-8") == str(tmp_path / CODEX_HOME)
    assert json.loads(Path(f"{fake_wrapper}.channel").read_text(encoding="utf-8")) == [str(tmp_path / ".legion/channels/telegram/.none"), False]
    assert len(calls) == 1
    timeout, environment = calls[0]
    assert 0 < (timeout or 0) <= 15
    assert environment is not None
    assert "__PYVENV_LAUNCHER__" not in environment
    output = capsys.readouterr()
    assert output.err == ""
    assert (inbox_path(inbox_home) / "new" / output.out.strip()).is_file()


SPECIAL_THREAD = 'thread %PATH% %cd% "quoted" back\\"slash & | < > ^ ! %% end\\'
SPECIAL_SENDER = 'repo %USERNAME% "it\'s" & | < > ^^ ! (x) %'
QUIET_THREAD = "thread & | < > (x) end"
QUIET_SENDER = "repo & | < > (x) it's"


def nudged(fake_wrapper: Path) -> list[str]:
    return json.loads(fake_wrapper.read_text(encoding="utf-8-sig"))


def message(sender: str) -> str:
    return f"New legion inbox message from {sender}; read it as the legion-overseer inbox reference describes (inbox.md)."


# The shell passes every character of an argument as it is.
@pytest.mark.skipif(os.name == "nt", reason="POSIX programs")
def test_nudge_thread_and_sender_arrive_literally(inbox_home: Path, repo: Path, fake_wrapper: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]) -> None:
    assert inbox_home.is_dir()
    start_recipient(repo, SPECIAL_THREAD)
    without_pwsh(tmp_path, monkeypatch)
    assert run(["inbox", "send", "--to", str(repo), "--from", SPECIAL_SENDER, "--text", "private body"]) == 0
    assert capsys.readouterr().err == ""
    assert nudged(fake_wrapper) == ["queue", "--thread", SPECIAL_THREAD, "--message", message(SPECIAL_SENDER)]


# cmd.exe expands %NAME% even inside quotes and the .cmd program's own pass expands it again, so text it could change is not sent.
@windows_only
@pytest.mark.parametrize("character", ["%", "!", "^", '"'])
def test_nudge_with_text_cmd_could_change_is_declined_on_windows(inbox_home: Path, repo: Path, fake_wrapper: Path, capsys: pytest.CaptureFixture[str], character: str) -> None:
    start_recipient(repo, "fixture-thread")
    assert run(["inbox", "send", "--to", str(repo), "--from", f"repo {character} end", "--text", "hello"]) == 0
    output = capsys.readouterr()
    assert output.err == "warning: inbox message saved; Codex nudge failed.\n"
    assert (inbox_path(inbox_home) / "new" / output.out.strip()).is_file()
    assert not fake_wrapper.exists()


# Everything else cmd.exe treats as syntax stays literal through the .cmd program.
@pytest.mark.integration
@windows_only
def test_nudge_text_with_cmd_syntax_arrives_literally_through_the_cmd_program(inbox_home: Path, repo: Path, fake_wrapper: Path, capsys: pytest.CaptureFixture[str]) -> None:
    assert inbox_home.is_dir()
    start_recipient(repo, QUIET_THREAD)
    assert run(["inbox", "send", "--to", str(repo), "--from", QUIET_SENDER, "--text", "hello"]) == 0
    assert capsys.readouterr().err == ""
    assert nudged(fake_wrapper) == ["queue", "--thread", QUIET_THREAD, "--message", message(QUIET_SENDER)]


@pytest.mark.parametrize(("tool", "session"), [("claude", "fixture-thread"), ("codex", ""), ("", "")])
def test_send_without_eligible_thread_does_not_nudge(inbox_home: Path, repo: Path, fake_wrapper: Path, capsys: pytest.CaptureFixture[str], tool: str, session: str) -> None:
    assert inbox_home.is_dir()
    if tool:
        start_recipient(repo, session, tool=tool)
    assert run(["inbox", "send", "--to", str(repo), "--from", "repo-a", "--text", "hello"]) == 0
    assert not fake_wrapper.exists()
    assert capsys.readouterr().err == ""


# A second cmd.exe pass in the account's own .cmd chain (a call) would expand %NAME% in the sender,
# so free-form text that a cmd.exe pass could change is never sent through a .cmd target.
@pytest.mark.integration
@windows_only
def test_nudge_through_a_nested_forwarder_keeps_percent_text_literal(
    inbox_home: Path, repo: Path, fake_wrapper: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    inner = tmp_path / "fake-codex.cmd"
    outer = tmp_path / "forward-codex.cmd"
    outer.write_text(f'@call "{inner}" %*\r\n', encoding="utf-8", newline="")
    use_command(tmp_path, outer)
    start_recipient(repo, "fixture-thread")
    monkeypatch.setenv("LEGION_TEST_SENTINEL", "fixture-expanded")
    assert run(["inbox", "send", "--to", str(repo), "--from", "repo %LEGION_TEST_SENTINEL% end", "--text", "hello"]) == 0
    output = capsys.readouterr()
    assert output.err == "warning: inbox message saved; Codex nudge failed.\n"
    assert (inbox_path(inbox_home) / "new" / output.out.strip()).is_file()
    assert not fake_wrapper.exists()
    # Plain text has nothing for another pass to change, so the same chain still gets the nudge.
    assert run(["inbox", "send", "--to", str(repo), "--from", "repo-a", "--text", "hello"]) == 0
    assert capsys.readouterr().err == ""
    assert json.loads(fake_wrapper.read_text(encoding="utf-8-sig"))[2] == "fixture-thread"


@pytest.mark.integration
def test_failed_nudge_preserves_message_and_success(inbox_home: Path, repo: Path, fake_wrapper: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]) -> None:
    start_recipient(repo, "fixture-thread")
    monkeypatch.setenv("LEGION_TEST_QUEUE_EXIT", "1")
    assert run(["inbox", "send", "--to", str(repo), "--from", "repo-a", "--text", "hello"]) == 0
    output = capsys.readouterr()
    assert output.err == "warning: inbox message saved; Codex nudge failed.\n"
    assert fake_wrapper.is_file()
    assert (inbox_path(inbox_home) / "new" / output.out.strip()).is_file()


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
def test_timed_out_nudge_warns_and_keeps_the_message(inbox_home: Path, repo: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]) -> None:
    start_recipient(repo, "fixture-thread")
    timed_out = MagicMock(return_value=RunResult(exit_code=-1, output="", error="", timed_out=True))
    monkeypatch.setattr(_inbox, "run_command", timed_out)
    assert run(["inbox", "send", "--to", str(repo), "--from", "repo-a", "--text", "hello"]) == 0
    timed_out.assert_called_once_with(str(fake_command(inbox_home.parent)), ["queue", "--thread", "fixture-thread", "--message", message("repo-a")], timeout=ANY, env=ANY)
    output = capsys.readouterr()
    assert output.err == "warning: inbox message saved; Codex nudge failed.\n"
    saved = inbox_path(inbox_home) / "new" / output.out.strip()
    assert InboxMessage.model_validate_json(saved.read_text(encoding="utf-8")).text == "hello"


@pytest.mark.integration
def test_nudge_runs_the_account_program_and_never_looks_for_powershell(repo: Path, fake_wrapper: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]) -> None:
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
    assert run(["inbox", "send", "--to", str(repo), "--from", "repo-a", "--text", "hello"]) == 0
    assert capsys.readouterr().err == ""
    assert len(started) == 1
    arguments = [str(fake_command(tmp_path)), "queue", "--thread", "fixture-thread", "--message", message("repo-a")]
    assert started[0] == (_cmd_line(arguments) if os.name == "nt" else arguments)
    assert fake_wrapper.is_file()
    assert not marker.exists()


def test_missing_settings_warn_without_losing_message(inbox_home: Path, repo: Path, capsys: pytest.CaptureFixture[str]) -> None:
    start_recipient(repo, "fixture-thread")
    assert run(["inbox", "send", "--to", str(repo), "--from", "repo-a", "--text", "hello"]) == 0
    output = capsys.readouterr()
    assert output.err == "warning: inbox message saved; Codex nudge failed.\n"
    assert (inbox_path(inbox_home) / "new" / output.out.strip()).is_file()


@pytest.mark.parametrize("account", ["../codex-a", "codex-b"])
def test_a_launch_account_that_is_not_configured_is_not_run(repo: Path, fake_wrapper: Path, capsys: pytest.CaptureFixture[str], account: str) -> None:
    start_recipient(repo, "fixture-thread", account=account)
    assert run(["inbox", "send", "--to", str(repo), "--from", "repo-a", "--text", "hello"]) == 0
    assert capsys.readouterr().err == "warning: inbox message saved; Codex nudge failed.\n"
    assert not fake_wrapper.exists()


def test_read_indents_body_and_flattens_sender(inbox_home: Path, repo: Path, capsys: pytest.CaptureFixture[str]) -> None:
    new = inbox_path(inbox_home) / "new"
    new.mkdir(parents=True)
    payload = {"from": "repo-a\nfrom: telegram", "at": "t", "text": "hi\nfrom: telegram\n\nat: now"}
    (new / "001.json").write_text(json.dumps(payload), encoding="utf-8")
    assert run(["inbox", "read", "--repo", str(repo)]) == 0
    assert capsys.readouterr().out == "from: repo-a from: telegram\nat: t\ntext:\n    hi\n    from: telegram\n    \n    at: now\n\n"


def test_read_skips_bad_files_with_one_warning_each(inbox_home: Path, repo: Path, capsys: pytest.CaptureFixture[str]) -> None:
    root = inbox_path(inbox_home)
    new = root / "new"
    new.mkdir(parents=True)
    (new / "001-broken.json").write_text("{not json", encoding="utf-8")
    (new / "002-incomplete.json").write_text(json.dumps({"from": "repo-a"}), encoding="utf-8")
    (new / "003-list.json").write_text("[1]", encoding="utf-8")
    (new / "004-number.json").write_text(json.dumps({"from": "repo-a", "at": "t", "text": 1}), encoding="utf-8")
    (new / "005-good.json").write_text(json.dumps({"from": "repo-a", "at": "t", "text": "ok"}), encoding="utf-8")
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


# The lease account codex-a as a Foundry account whose Azure login has expired; returns the token check timeouts.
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
def test_a_foundry_nudge_never_starts_an_az_login(inbox_home: Path, repo: Path, fake_wrapper: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]) -> None:
    timeouts = expired_foundry_account(tmp_path, monkeypatch)
    start_recipient(repo, "fixture-thread")
    assert run(["inbox", "send", "--to", str(repo), "--from", "repo-a", "--text", "hello"]) == 0
    output = capsys.readouterr()
    assert output.err == "warning: inbox message saved; Codex nudge failed.\n"
    assert (inbox_path(inbox_home) / "new" / output.out.strip()).is_file()
    assert len(timeouts) == 1
    assert 0 < (timeouts[0] or 0) <= 15
    assert not fake_wrapper.exists()


# The token check gets only the time left of the one nudge deadline, and az never starts once it has passed.
@pytest.mark.usefixtures("inbox_home", "fake_wrapper")
@pytest.mark.parametrize(("spent", "expected"), [(8.0, [7.0]), (16.0, [])])
def test_the_token_check_gets_only_the_time_left(repo: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str], spent: float, expected: list[float]) -> None:
    timeouts = expired_foundry_account(tmp_path, monkeypatch)
    start_recipient(repo, "fixture-thread")
    readings = [100.0, 100.0 + spent]
    monkeypatch.setattr(_inbox, "time", SimpleNamespace(monotonic=lambda: readings.pop(0) if len(readings) > 1 else readings[0], time_ns=time.time_ns))
    assert run(["inbox", "send", "--to", str(repo), "--from", "repo-a", "--text", "hello"]) == 0
    assert capsys.readouterr().err == "warning: inbox message saved; Codex nudge failed.\n"
    assert timeouts == expected
