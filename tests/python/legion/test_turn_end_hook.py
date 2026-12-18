# Runs the literal turn-end commands from the hook manifests on synthetic hook input, with a temp home, repository and journal.
import json
import os
import sqlite3
import subprocess
import sys
import time
from contextlib import closing
from pathlib import Path
from collections.abc import Sequence

import psutil
import pytest
from click.testing import CliRunner
from dispatch_fakes import reserve
from filelock import FileLock
from test_hook_commands import PLUGIN, posix_shells, powershells

from legion.cli import main
from legion.core._context import ContextFiles, deliver_pack
from legion.core._home import guardian_profile, guardians_lock, settings_path
from legion.core._launch_record import (
    LAUNCH_ID,
    PAIRING,
    PAIRING_KIND,
    launch_path,
    publish_launch,
    read_guardian_launch,
)
from legion.core._lease_record import Lease
from legion.core._run import RunResult
from legion.core._stop_event import raise_stop
from legion.hook._turn_end import turn_end
from legion.services.channels import _telegram
from legion.services.repository import _repository
from legion.services.status._remember import remember

LAUNCH = "a" * 32
SHARED = json.loads((PLUGIN / "hooks" / "hooks.json").read_text(encoding="utf-8"))["hooks"]["Stop"][0]["hooks"][0]
COPILOT = json.loads((PLUGIN / "hooks" / "copilot-hooks.json").read_text(encoding="utf-8"))["hooks"]["agentStop"][0]
COMMANDS = {"command": SHARED["command"], "commandWindows": SHARED["commandWindows"], "bash": COPILOT["bash"], "powershell": COPILOT["powershell"]}
STOP = {"hook_event_name": "Stop", "stop_hook_active": False}
# The shape Copilot 0.45.0 sends to agentStop: camelCase session id, no event name.
AGENT_STOP = {"sessionId": "3bfd5829-9b10-466f-bc3d-70f44674f987", "timestamp": 1797150511950, "transcriptPath": "/session/events.jsonl", "stopReason": "end_turn", "stop_hook_active": False}
# Each manifest command, the tool whose lease it serves and that tool's turn-end event.
TOOLS = {"command": ("claude", STOP), "commandWindows": ("claude", STOP), "bash": ("copilot", AGENT_STOP), "powershell": ("copilot", AGENT_STOP)}


# The hook child reads the bytecode cache this test process already wrote, so it does not recompile every import inside the hook's budget.
def warm_cache_environment(env: dict[str, str]) -> dict[str, str]:
    env = {name: value for name, value in env.items() if name != "PYTHONPYCACHEPREFIX"}
    if sys.pycache_prefix:
        env["PYTHONPYCACHEPREFIX"] = sys.pycache_prefix
    return env


def run_command(key: str, home: Path, repo: Path, event: dict[str, object], environment: dict[str, str] | None = None, *, delay: float = 0) -> subprocess.CompletedProcess[str]:
    env = {name: value for name, value in os.environ.items() if not name.startswith("LEGION_") and name != "CODEX_THREAD_ID"}
    env["PATH"] = str(Path(sys.executable).parent) + os.pathsep + env["PATH"]
    env.update({"LEGION_HOME": str(home), "LEGION_LAUNCH_ID": LAUNCH, **(environment or {})})
    env = warm_cache_environment(env)
    if key in ("commandWindows", "powershell"):
        if sys.platform != "win32":
            pytest.skip("Windows manifest command")
        args = [str(next(iter(powershells().values()))), "-NoProfile", "-Command", COMMANDS[key]]
    else:
        args = [str(next(iter(posix_shells().values()))), "-c", COMMANDS[key]]
    stdin = json.dumps({"cwd": str(repo), **event})
    with subprocess.Popen(args, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, cwd=repo, env=env) as process:
        time.sleep(delay)  # wait-ok: inject a slow host start or input read to spend the hook's budget
        stdout, stderr = process.communicate(stdin, timeout=60)
        return subprocess.CompletedProcess(args, process.returncode, stdout, stderr)


def decision(result: subprocess.CompletedProcess[str]) -> dict[str, str]:
    assert result.returncode == 0, result.stderr
    assert len(result.stdout.splitlines()) == 1, result.stdout
    return json.loads(result.stdout)


def make_repo(tmp_path: Path, lease: Lease | None = Lease("claude", "claude-a", LAUNCH), *, receipt_repo: Path | None = None, receipt: bool = True) -> tuple[Path, Path]:
    home, repo = tmp_path / "home", tmp_path / "repo"
    (repo / ".git").mkdir(parents=True)
    if receipt:
        launch = launch_path(home, LAUNCH)
        launch.parent.mkdir(parents=True)
        tool = lease.tool if lease else "claude"
        publish_launch(launch, tool, lease.account if lease else "claude-a", guardian="guardian-a", repo=receipt_repo or repo, channel="")
    return home, repo


def deliver_initial_pack(home: Path) -> None:
    receipt = read_guardian_launch(home, LAUNCH)
    assert receipt is not None
    deliver_pack(home, receipt)


def open_runs(home: Path, repo: Path) -> None:
    assert reserve(home, "build-a", repo=repo, requested_at=1)
    assert reserve(home, "build-b", repo=repo, requested_at=2)
    with closing(sqlite3.connect(home / ".legion/dispatch.sqlite3")) as db, db:
        db.execute("UPDATE dispatches SET state = 'done' WHERE id = 'build-b'")


@pytest.fixture
def pairing(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> tuple[Path, Path, Path]:
    home, repo = make_repo(tmp_path, lease=None)
    profile = guardian_profile(home, "guardian-a")
    profile.parent.mkdir(parents=True)
    profile.write_text("# Fixture\n", encoding="utf-8")
    settings = settings_path(home)
    settings.parent.mkdir(parents=True)
    settings.write_text('{"schemaVersion":1,"agents":[],"channels":[]}', encoding="utf-8")
    folder = home / ".legion/channels/telegram/bot"
    folder.mkdir(parents=True)
    monkeypatch.setenv(LAUNCH_ID, LAUNCH)
    monkeypatch.setenv(PAIRING, "bot")
    monkeypatch.setenv(PAIRING_KIND, "telegram")
    monkeypatch.setenv("TELEGRAM_STATE_DIR", str(tmp_path / "other-bot"))
    monkeypatch.setattr(_telegram, "call_bot", lambda *_args: pytest.fail("the turn-end hook contacted Telegram"))
    return home, repo, folder


def pairing_stop(home: Path, repo: Path, event: dict[str, object] | None = None) -> dict[str, str]:
    result = CliRunner().invoke(main, ["--home", str(home), "_turn-end"], input=json.dumps({"cwd": str(repo), **STOP, **(event or {})}))
    assert result.exit_code == 0, result.exception
    assert result.stderr == ""
    assert len(result.stdout.splitlines()) == 1
    return json.loads(result.stdout)


def test_telegram_turn_end_saves_the_binding_without_the_bot_token(pairing: tuple[Path, Path, Path]) -> None:
    home, repo, folder = pairing
    (folder / "access.json").write_text('{"allowFrom":["42",42],"groups":{"-100":{}},"pending":{"code":{"chatId":"77"}}}', encoding="utf-8")
    assert pairing_stop(home, repo) == {"systemMessage": "Telegram channel bot is paired. Close this session and relaunch with --channel bot."}
    assert json.loads(settings_path(home).read_text(encoding="utf-8"))["channels"] == [
        {"id": "bot", "kind": "telegram", "target": "42", "guardian": "guardian-a"},
    ]

    saved = settings_path(home).read_bytes()
    assert pairing_stop(home, repo) == {"systemMessage": "skip: channel bot (already done)"}
    assert settings_path(home).read_bytes() == saved


def test_telegram_pairing_comes_before_attention(pairing: tuple[Path, Path, Path]) -> None:
    home, repo, folder = pairing
    (folder / "access.json").write_text('{"allowFrom":["42"],"pending":{"code":{"chatId":"42"}}}', encoding="utf-8")
    open_runs(home, repo)
    assert pairing_stop(home, repo) == {"systemMessage": "Telegram channel bot is paired. Close this session and relaunch with --channel bot."}


@pytest.mark.parametrize(
    ("access", "answer"),
    [
        (None, {}),
        ('{"allowFrom":[],"pending":{"code":{"chatId":"42"}}}', {}),
        (
            '{"allowFrom":["42","77"]}',
            {"systemMessage": "More than one chat is approved for Telegram channel bot. Use /telegram:access to leave only the intended chat approved. This revokes access for the other chats."},
        ),
    ],
)
def test_telegram_turn_end_requires_one_approved_chat(pairing: tuple[Path, Path, Path], access: str | None, answer: dict[str, str]) -> None:
    home, repo, folder = pairing
    if access is not None:
        (folder / "access.json").write_text(access, encoding="utf-8")
    saved = settings_path(home).read_bytes()
    assert pairing_stop(home, repo) == answer
    assert settings_path(home).read_bytes() == saved


def test_telegram_turn_end_skips_when_guardian_already_has_a_binding(pairing: tuple[Path, Path, Path]) -> None:
    home, repo, folder = pairing
    (folder / "access.json").write_text('{"allowFrom":["42"]}', encoding="utf-8")
    settings_path(home).write_text(
        '{"schemaVersion":1,"agents":[],"channels":[{"id":"other","kind":"telegram","target":"77","guardian":"guardian-a"}]}',
        encoding="utf-8",
    )
    saved = settings_path(home).read_bytes()
    assert pairing_stop(home, repo) == {"systemMessage": "skip: channel other (already done)"}
    assert settings_path(home).read_bytes() == saved


@pytest.mark.parametrize("updated_ids", [[], ["77"], ["42", "77"]])
def test_telegram_turn_end_checks_access_again_before_saving(pairing: tuple[Path, Path, Path], monkeypatch: pytest.MonkeyPatch, updated_ids: list[str]) -> None:
    home, repo, folder = pairing
    access = folder / "access.json"
    access.write_text('{"allowFrom":["42"]}', encoding="utf-8")
    sync_file = os.fsync

    def change_access(file_descriptor: int) -> None:
        sync_file(file_descriptor)
        access.write_text(json.dumps({"allowFrom": updated_ids}), encoding="utf-8")

    # Simulate the plugin changing access after the new settings file is staged.
    monkeypatch.setattr(os, "fsync", change_access)
    saved = settings_path(home).read_bytes()
    assert pairing_stop(home, repo) == {"systemMessage": "Approved chats changed for Telegram channel bot. Try another turn to finish pairing."}
    assert settings_path(home).read_bytes() == saved


@pytest.mark.parametrize("locked_file", ["guardians", "settings"])
def test_telegram_turn_end_retries_when_binding_is_busy(pairing: tuple[Path, Path, Path], locked_file: str) -> None:
    home, repo, folder = pairing
    (folder / "access.json").write_text('{"allowFrom":["42"]}', encoding="utf-8")
    path = guardians_lock(home) if locked_file == "guardians" else str(settings_path(home).resolve()) + ".lock"
    saved = settings_path(home).read_bytes()
    with FileLock(path, timeout=0):
        assert pairing_stop(home, repo) == {"systemMessage": "Could not save the binding for Telegram channel bot. Try another turn to finish pairing."}
    assert settings_path(home).read_bytes() == saved


@pytest.mark.parametrize(("tool", "event"), [("codex", STOP), ("copilot", AGENT_STOP)])
def test_telegram_turn_end_ignores_pairing_markers_for_other_tools(pairing: tuple[Path, Path, Path], tool: str, event: dict[str, object]) -> None:
    home, repo, folder = pairing
    publish_launch(launch_path(home, LAUNCH), tool, f"{tool}-a", guardian="guardian-a", repo=repo, channel="")
    (folder / "access.json").write_text('{"allowFrom":["42"]}', encoding="utf-8")
    saved = settings_path(home).read_bytes()
    assert pairing_stop(home, repo, event) == {}
    assert settings_path(home).read_bytes() == saved


def test_telegram_turn_end_only_acts_for_the_pairing_session(pairing: tuple[Path, Path, Path], monkeypatch: pytest.MonkeyPatch) -> None:
    home, repo, folder = pairing
    (folder / "access.json").write_text('{"allowFrom":["42","77"]}', encoding="utf-8")
    assert pairing_stop(home, repo, {"stop_hook_active": True}) == {}
    assert pairing_stop(home, repo, {"hook_event_name": "SubagentStop"}) == {}
    assert pairing_stop(home, repo, {"cwd": str(home)}) == {}
    monkeypatch.setenv(PAIRING_KIND, "fixture-chat")
    assert pairing_stop(home, repo) == {}
    monkeypatch.setenv(PAIRING_KIND, "telegram")
    monkeypatch.delenv(PAIRING)
    assert pairing_stop(home, repo) == {}


@pytest.mark.integration
@pytest.mark.parametrize("key", COMMANDS)
def test_stop_blocks_with_every_run_that_needs_the_overseer(tmp_path: Path, key: str) -> None:
    tool, event = TOOLS[key]
    home, repo = make_repo(tmp_path, Lease(tool, f"{tool}-a", LAUNCH))
    deliver_initial_pack(home)
    open_runs(home, repo)
    assert decision(run_command(key, home, repo, event)) == {"decision": "block", "reason": "Wait on run build-a and collect run build-b."}


@pytest.mark.integration
@pytest.mark.parametrize("key", COMMANDS)
def test_stop_allows_when_nothing_needs_the_overseer(tmp_path: Path, key: str) -> None:
    tool, event = TOOLS[key]
    home, repo = make_repo(tmp_path, Lease(tool, f"{tool}-a", LAUNCH))
    deliver_initial_pack(home)
    assert decision(run_command(key, home, repo, event)) == {}


@pytest.mark.integration
def test_stop_allows_for_members_a_second_stop_and_other_events(tmp_path: Path) -> None:
    home, repo = make_repo(tmp_path)
    deliver_initial_pack(home)
    open_runs(home, repo)
    blocked = {"decision": "block", "reason": "Wait on run build-a and collect run build-b."}
    assert decision(run_command("command", home, repo, STOP)) == blocked
    assert decision(run_command("command", home, repo, STOP, {"LEGION_ROLE": "member"})) == {}
    assert decision(run_command("command", home, repo, STOP, {"LEGION_TASK": "task.md"})) == {}
    assert decision(run_command("command", home, repo, {**STOP, "stop_hook_active": True})) == {}
    assert decision(run_command("command", home, repo, {"hook_event_name": "Stop"})) == {}
    assert decision(run_command("command", home, repo, {**STOP, "stop_hook_active": "false"})) == {}
    assert decision(run_command("command", home, repo, {**STOP, "hook_event_name": "SubagentStop"})) == {}
    assert decision(run_command("command", home, repo, {"stop_hook_active": False})) == {}
    assert decision(run_command("command", home, repo, {**STOP, "hook_event_name": "agentStop"})) == {}
    assert decision(run_command("command", home, repo, {**STOP, "agent_id": "agent-1"})) == {}


@pytest.mark.integration
def test_stop_allows_during_global_shutdown(tmp_path: Path) -> None:
    home, repo = make_repo(tmp_path)
    open_runs(home, repo)
    raise_stop(home)
    assert decision(run_command("command", home, repo, STOP)) == {}


@pytest.mark.integration
def test_stop_needs_a_launch_receipt_for_this_repository(tmp_path: Path) -> None:
    home, repo = make_repo(tmp_path, receipt_repo=tmp_path / "elsewhere")
    open_runs(home, repo)
    assert decision(run_command("command", home, repo, STOP)) == {}
    launch_path(home, LAUNCH).unlink()
    assert decision(run_command("command", home, repo, STOP)) == {}


@pytest.mark.integration
def test_stop_allows_when_startup_and_input_spent_the_budget(tmp_path: Path) -> None:
    home, repo = make_repo(tmp_path)
    open_runs(home, repo)
    assert decision(run_command("command", home, repo, STOP, delay=3.6)) == {}


@pytest.mark.integration
def test_stop_needs_no_thread_or_holder(tmp_path: Path) -> None:
    home, repo = make_repo(tmp_path, Lease("codex", "codex-a", LAUNCH))
    open_runs(home, repo)
    receipt = read_guardian_launch(home, LAUNCH)
    assert receipt is not None
    waits = "Wait on run build-a and collect run build-b."
    # The first stop has no thread and a due pack, so the reason carries this caller's pointer.
    assert decision(run_command("command", home, repo, STOP)) == {"decision": "block", "reason": f"{waits}\n{ContextFiles(home, receipt).pointer()}"}
    assert decision(run_command("command", home, repo, {**STOP, "session_id": "thread-1"})) == {"decision": "block", "reason": waits}
    assert decision(run_command("command", home, repo, {**STOP, "session_id": "thread-2"})) == {"decision": "block", "reason": waits}
    assert decision(run_command("command", home, repo, STOP, {"LEGION_LAUNCH_ID": ""})) == {}


@pytest.mark.integration
def test_stop_allows_when_the_journal_cannot_be_read(tmp_path: Path) -> None:
    home, repo = make_repo(tmp_path)
    (home / ".legion").mkdir(parents=True, exist_ok=True)
    (home / ".legion" / "dispatch.sqlite3").write_text("not a database", encoding="utf-8")
    assert decision(run_command("command", home, repo, STOP)) == {}


@pytest.mark.integration
def test_stop_allows_for_input_that_is_not_json(tmp_path: Path) -> None:
    home, repo = make_repo(tmp_path)
    open_runs(home, repo)
    env = warm_cache_environment({**os.environ, "LEGION_HOME": str(home), "LEGION_LAUNCH_ID": LAUNCH})
    result = subprocess.run([str(Path(sys.executable).parent / "legion"), "_turn-end"], input="oops", capture_output=True, text=True, cwd=repo, env=env, timeout=60, check=False)
    assert decision(result) == {}


def test_manifests_stop_a_stalled_turn_end_command() -> None:
    assert SHARED["timeout"] == COPILOT["timeoutSec"] == 5


def start_pack_session(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, lease: Lease) -> tuple[Path, Path, Path]:
    home, repo = make_repo(tmp_path, lease)
    monkeypatch.setenv(LAUNCH_ID, LAUNCH)
    monkeypatch.delenv("CLAUDE_PLUGIN_ROOT", raising=False)
    create_time = psutil.Process.create_time
    monkeypatch.setattr(psutil.Process, "create_time", lambda process: time.time() if process.pid == os.getpid() else create_time(process))
    settings_path(home).parent.mkdir(parents=True)
    settings_path(home).write_text('{"schemaVersion":1,"agents":[],"channels":[]}', encoding="utf-8")
    settings_path(home).with_name("notes.md").write_text("# Owner notes\n", encoding="utf-8")
    deliver_initial_pack(home)
    return home, repo, launch_path(home, LAUNCH).with_suffix(".context")


@pytest.fixture
def pack_session(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> tuple[Path, Path, Path]:
    return start_pack_session(tmp_path, monkeypatch, Lease("claude", "claude-a", LAUNCH))


@pytest.fixture
def copilot_session(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> tuple[Path, Path, Path]:
    return start_pack_session(tmp_path, monkeypatch, Lease("copilot", "copilot-a", LAUNCH))


def copilot_stop(home: Path, repo: Path, **event: object) -> dict[str, str]:
    return json.loads(turn_end(json.dumps({"cwd": str(repo), **AGENT_STOP, **event}), home, os.environ))


def pack_stop(home: Path, repo: Path, **event: object) -> dict[str, str]:
    return json.loads(turn_end(json.dumps({"cwd": str(repo), **STOP, **event}), home, os.environ))


def age_pack(folder: Path) -> None:
    state = folder / "state.json"
    record = json.loads(state.read_text(encoding="utf-8"))
    record["read_at"] -= 7201
    state.write_text(json.dumps(record), encoding="utf-8")


def test_stop_reads_notes_once_and_reads_the_hub_only_for_a_refresh(pack_session: tuple[Path, Path, Path], monkeypatch: pytest.MonkeyPatch) -> None:
    home, repo, folder = pack_session
    settings = settings_path(home)
    settings.write_text(json.dumps({**json.loads(settings.read_bytes()), "knowledgeEnabled": True}), encoding="utf-8")
    hub = home / ".legion/knowledge"
    config = home / ".config/llm-wiki/config.json"
    config.parent.mkdir(parents=True)
    config.write_text(json.dumps({"hub_path": str(hub)}), encoding="utf-8")
    index = hub / "topics/example/_index.md"
    index.parent.mkdir(parents=True)
    index.write_text("# Example topic\n", encoding="utf-8")
    notes = settings.with_name("notes.md")
    state = folder / "state.json"
    initial = state.read_bytes()
    read_text = Path.read_text
    observed: list[Path] = []

    def observe_read(path: Path, encoding: str | None = None, errors: str | None = None) -> str:
        if path in (notes, index):
            observed.append(path)
        return read_text(path, encoding=encoding, errors=errors)

    monkeypatch.setattr(Path, "read_text", observe_read)
    assert pack_stop(home, repo) == {}
    assert observed == [notes]
    assert state.read_bytes() == initial

    observed.clear()
    notes.write_text("# Updated notes\n", encoding="utf-8")
    assert pack_stop(home, repo)["decision"] == "block"
    assert observed.count(notes) == observed.count(index) == 1
    pack = (folder / "pack.md").read_text(encoding="utf-8")
    assert "Owner text changed since your last read: global notes." in pack
    assert "Updated notes" in pack
    assert "Example topic" in pack


def test_due_pack_still_names_owner_changes(pack_session: tuple[Path, Path, Path]) -> None:
    home, repo, folder = pack_session
    age_pack(folder)
    settings_path(home).with_name("notes.md").write_text("# Updated notes\n", encoding="utf-8")
    profile = guardian_profile(home, "guardian-a")
    profile.parent.mkdir(parents=True)
    profile.write_text("# Updated profile\n", encoding="utf-8")
    assert pack_stop(home, repo)["decision"] == "block"
    pack = (folder / "pack.md").read_text(encoding="utf-8")
    assert "## Owner changes" in pack
    assert "global notes, profile.md" in pack
    assert pack_stop(home, repo) == {}


def test_copilot_agent_stop_gets_the_pack_pointer_with_runs(copilot_session: tuple[Path, Path, Path], monkeypatch: pytest.MonkeyPatch) -> None:
    home, repo, folder = copilot_session
    monkeypatch.setattr(psutil, "process_iter", lambda: iter(()))
    age_pack(folder)
    open_runs(home, repo)
    answer = copilot_stop(home, repo)
    assert answer["decision"] == "block"
    assert answer["reason"].startswith(f"Wait on run build-a and collect run build-b.\nlegion: read {folder / 'pack.md'}")


def test_copilot_agent_stop_gets_the_pack_pointer_without_runs(copilot_session: tuple[Path, Path, Path]) -> None:
    home, repo, folder = copilot_session
    settings_path(home).with_name("notes.md").write_text("# Updated notes\n", encoding="utf-8")
    answer = copilot_stop(home, repo)
    assert answer["decision"] == "block"
    assert answer["reason"].startswith(f"legion: read {folder / 'pack.md'}")
    assert copilot_stop(home, repo) == {}


def test_copilot_agent_stop_needs_the_end_turn_reason(copilot_session: tuple[Path, Path, Path], monkeypatch: pytest.MonkeyPatch) -> None:
    home, repo, _folder = copilot_session
    monkeypatch.setattr(psutil, "process_iter", lambda: iter(()))
    open_runs(home, repo)
    assert copilot_stop(home, repo)["decision"] == "block"
    assert copilot_stop(home, repo, stopReason="tool_use") == {}


def test_attention_and_due_share_one_stop_reason(pack_session: tuple[Path, Path, Path], monkeypatch: pytest.MonkeyPatch) -> None:
    home, repo, folder = pack_session
    # This scenario has no live wait processes.
    monkeypatch.setattr(psutil, "process_iter", lambda: iter(()))
    age_pack(folder)
    open_runs(home, repo)
    answer = pack_stop(home, repo)
    assert answer["decision"] == "block"
    assert answer["reason"].startswith(f"Wait on run build-a and collect run build-b.\nlegion: read {folder / 'pack.md'}")
    assert pack_stop(home, repo, stop_hook_active=True) == {}


def test_timeout_staging_state_keeps_pack_pending(pack_session: tuple[Path, Path, Path], monkeypatch: pytest.MonkeyPatch) -> None:
    home, repo, folder = pack_session
    age_pack(folder)
    state = folder / "state.json"
    saved = state.read_bytes()
    sync_file = os.fsync
    monotonic = time.monotonic
    writes = 0

    with monkeypatch.context() as patch:

        def spend_budget(file_descriptor: int) -> None:
            nonlocal writes
            sync_file(file_descriptor)
            writes += 1
            if writes == 2:
                patch.setattr(time, "monotonic", lambda: monotonic() + 4)

        patch.setattr(os, "fsync", spend_budget)
        assert pack_stop(home, repo) == {}
    assert state.read_bytes() == saved
    assert writes == 2
    assert pack_stop(home, repo)["decision"] == "block"


@pytest.fixture
def memory_pack_session(pack_session: tuple[Path, Path, Path], monkeypatch: pytest.MonkeyPatch) -> tuple[Path, Path, Path]:
    _, repo, _ = pack_session

    def show_root(command: str, arguments: Sequence[str]) -> RunResult:
        assert command == "git"
        assert list(arguments) == ["--literal-pathspecs", "-C", str(repo), "rev-parse", "--show-toplevel"]
        return RunResult(exit_code=0, output=f"{repo}\n", error="", timed_out=False)

    monkeypatch.setattr(_repository, "run_command", show_root)
    return pack_session


def test_remember_refreshes_pack_without_resetting_the_clock(memory_pack_session: tuple[Path, Path, Path]) -> None:
    home, repo, folder = memory_pack_session
    state = folder / "state.json"
    before = json.loads(state.read_text(encoding="utf-8"))
    assert remember(repo, home, "Keep this preference", "global").status == "saved"
    after = json.loads(state.read_text(encoding="utf-8"))
    assert "Keep this preference" in (folder / "pack.md").read_text(encoding="utf-8")
    assert after["read_at"] == before["read_at"]
    assert after["owner"] != before["owner"]
    assert pack_stop(home, repo) == {}


def test_remember_leaves_earlier_owner_edits_pending(memory_pack_session: tuple[Path, Path, Path]) -> None:
    home, repo, folder = memory_pack_session
    settings_path(home).with_name("notes.md").write_text("# Owner edited directly\n", encoding="utf-8")
    assert remember(repo, home, "Keep this preference", "global").status == "saved"
    assert pack_stop(home, repo)["decision"] == "block"
    assert "Owner text changed since your last read: global notes." in (folder / "pack.md").read_text(encoding="utf-8")


def test_remember_leaves_owner_edits_after_the_save_pending(memory_pack_session: tuple[Path, Path, Path], monkeypatch: pytest.MonkeyPatch) -> None:
    home, repo, folder = memory_pack_session
    settings_path(home).write_text('{"schemaVersion":1,"agents":[],"channels":[],"reread_hours":0}', encoding="utf-8")
    notes = settings_path(home).with_name("notes.md")
    notes.write_bytes(b"\xef\xbb\xbf# Owner notes\r\n## Working preferences and lessons\r\n- Earlier note\r\n\r\n## Overrides\r\nEarlier override\r\n")
    deliver_initial_pack(home)
    replace_file = Path.replace

    def edit_after_replace(path: Path, target: Path) -> Path:
        result = replace_file(path, target)
        if target == notes:
            with notes.open("ab") as stream:
                stream.write(b"Owner edit after save\r\n")
        return result

    with monkeypatch.context() as patch:
        patch.setattr(Path, "replace", edit_after_replace)
        assert remember(repo, home, "Keep this preference", "global").status == "saved"

    assert pack_stop(home, repo)["decision"] == "block"
    pack = (folder / "pack.md").read_text(encoding="utf-8")
    assert "Owner text changed since your last read: global overrides." in pack
    assert "Owner edit after save" in pack
    assert pack_stop(home, repo) == {}


def test_zero_interval_still_notices_changed_text(pack_session: tuple[Path, Path, Path]) -> None:
    home, repo, folder = pack_session
    settings_path(home).write_text('{"schemaVersion":1,"agents":[],"channels":[],"reread_hours":0}', encoding="utf-8")
    age_pack(folder)
    assert pack_stop(home, repo) == {}
    settings_path(home).with_name("notes.md").unlink()
    assert pack_stop(home, repo)["decision"] == "block"
    assert "Owner text changed since your last read: global notes." in (folder / "pack.md").read_text(encoding="utf-8")


@pytest.mark.parametrize(
    "corrupt",
    [
        "{",
        '{"read_at":true,"owner":{}}',
        '{"read_at":1,"owner":[]}',
        '{"read_at":1,"owner":{"global notes":"broken"}}',
        '{"read_at":1,"owner":{"unknown source":"0123456789ab"}}',
        pytest.param("[" * 3000 + "0" + "]" * 3000, id="deeply-nested-json"),
    ],
)
def test_bad_pack_state_is_rebuilt(pack_session: tuple[Path, Path, Path], corrupt: str) -> None:
    home, repo, folder = pack_session
    (folder / "state.json").write_text(corrupt, encoding="utf-8")
    assert pack_stop(home, repo)["decision"] == "block"
    assert "## Owner changes" not in (folder / "pack.md").read_text(encoding="utf-8")
    assert pack_stop(home, repo) == {}


@pytest.mark.parametrize(("version", "warn"), [("0.1.0", True), ("999.0.0", False), ("invalid", False), (None, False)])
def test_reread_warns_only_for_a_known_older_plugin(pack_session: tuple[Path, Path, Path], tmp_path: Path, monkeypatch: pytest.MonkeyPatch, version: str | None, warn: bool) -> None:
    home, repo, folder = pack_session
    root = tmp_path / "session-plugin"
    root.mkdir()
    monkeypatch.setenv("CLAUDE_PLUGIN_ROOT", str(root))
    if version is not None:
        (root / "plugin.json").write_text(json.dumps({"name": "legion", "version": version}), encoding="utf-8")
    age_pack(folder)
    assert pack_stop(home, repo)["decision"] == "block"
    assert ("This session loaded Legion skills 0.1.0" in (folder / "pack.md").read_text(encoding="utf-8")) == warn


def test_codex_rereads_and_warns_about_its_plugin(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    home, repo = make_repo(tmp_path, Lease("codex", "codex-a", LAUNCH))
    monkeypatch.setenv(LAUNCH_ID, LAUNCH)
    create_time = psutil.Process.create_time
    monkeypatch.setattr(psutil.Process, "create_time", lambda process: time.time() if process.pid == os.getpid() else create_time(process))
    root = tmp_path / "session-plugin"
    manifest = root / ".codex-plugin/plugin.json"
    manifest.parent.mkdir(parents=True)
    manifest.write_text('{"name":"legion","version":"0.1.0"}', encoding="utf-8")
    monkeypatch.setenv("PLUGIN_ROOT", str(root))
    deliver_initial_pack(home)
    folder = launch_path(home, LAUNCH).with_suffix(".context")
    age_pack(folder)
    assert pack_stop(home, repo, session_id="thread-1")["decision"] == "block"
    assert "This session loaded Legion skills 0.1.0" in (folder / "pack.md").read_text(encoding="utf-8")
