import hashlib
import json
from datetime import UTC, datetime
from pathlib import Path

import psutil
import pytest
from dispatch_fakes import reserve
from lease_fakes import write_lease

from legion.core import _home
from legion.core._launch_record import LAUNCH_ID
from legion.services.dispatch import _journal, collect, wait
from legion.services.dispatch._local_run import LocalRun
from legion.services.dispatch._runner import collect_result

TOKEN = "a" * 32
SESSION = "13131313-1313-1313-1313-131313131313"
COPILOT_ERROR = b'Execution failed: Model "stderr-only-model" is not available\n'
CODEX_ERROR = b"""ERROR: {"detail":"The 'stderr-only-model' model is not supported when using Codex with a ChatGPT account."}\n"""
MODEL_REASON = "model requested-model is not available for member-a; pick another model"


@pytest.mark.parametrize(
    ("tool", "stderr", "code", "has_report", "reason"),
    [
        ("copilot", COPILOT_ERROR, 1, False, MODEL_REASON),
        ("claude", b'[claude-code:unrecognized_model] {"model":"stderr-only-model","query_source":"sdk"}\n', 1, False, "member error output: {stderr_path}"),
        ("codex", CODEX_ERROR + b" \t\r\n\n", 1, True, MODEL_REASON),
        ("codex", CODEX_ERROR + b"ERROR: unrelated failure\n", 1, False, "member error output: {stderr_path}"),
        ("codex", b"warning: Model metadata for `stderr-only-model` not found.\n", 1, False, "member error output: {stderr_path}"),
        ("copilot", b"unrelated diagnostic\n", 7, True, ""),
        ("copilot", COPILOT_ERROR, 0, False, ""),
        ("copilot", COPILOT_ERROR + b"x" * (64 * 1024), 1, False, "member error output: {stderr_path}"),
    ],
    ids=["copilot", "claude-stderr", "codex-final-error", "codex-quoted-error", "warning", "failure-with-report", "success", "bounded-tail"],
)
def test_runner_keeps_safe_failure_reasons(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, tool: str, stderr: bytes, code: int, has_report: bool, reason: str) -> None:
    output = _reserve(tmp_path, monkeypatch, tool)
    process = psutil.Process()
    assert _journal.claim(tmp_path, "task-1", process.pid, process.create_time())
    _seal(tmp_path, stderr, code, has_report=has_report)

    first = collect_result(tmp_path, "task-1", LocalRun(tmp_path, TOKEN), runner_pid=process.pid)
    waited = wait(tmp_path, "task-1", timeout=0)
    repeated = collect(tmp_path, "task-1", codex_thread=SESSION)
    assert waited.code == int(code != 0)
    assert first.startswith("collected: dispatch task-1")
    assert repeated.startswith("skip: dispatch task-1 (already collected)")
    if reason:
        expected = reason.format(stderr_path=output)
        assert expected in first
        assert expected in waited.lines[0]
        assert expected in repeated
    else:
        assert first == "collected: dispatch task-1"
        assert repeated == "skip: dispatch task-1 (already collected)"
        assert "member error output" not in waited.lines[0]
        assert "pick another model" not in waited.lines[0]
    assert "stderr-only-model" not in "\n".join([first, *waited.lines, repeated])
    assert output.read_bytes() == stderr


def test_late_collection_keeps_the_model_failure(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    _reserve(tmp_path, monkeypatch, "copilot")
    assert _journal.claim(tmp_path, "task-1", psutil.Process().pid, 1)
    assert wait(tmp_path, "task-1", timeout=0).code == 4
    _seal(tmp_path, COPILOT_ERROR, 1, has_report=False)

    assert collect(tmp_path, "task-1", codex_thread=SESSION) == f"collected: dispatch task-1: collected later. {MODEL_REASON}"
    waited = wait(tmp_path, "task-1", timeout=0)
    assert waited.code == 1
    assert MODEL_REASON in waited.lines[0]
    assert MODEL_REASON in collect(tmp_path, "task-1", codex_thread=SESSION)


@pytest.mark.parametrize(
    ("code", "hit", "stop", "session", "wait_code"),
    [
        (0, None, False, SESSION, 0),
        (0, None, False, "14141414-1414-1414-1414-141414141414", 0),
        (3, None, False, SESSION, 1),
        (0, "unknown", False, SESSION, 1),
        (0, None, True, SESSION, 3),
    ],
    ids=["matching", "mismatched", "failed", "quota-at-exit-zero", "stop-after-seal"],
)
def test_copilot_settlement_retains_the_admitted_session_only_on_success(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, code: int, hit: str | None, stop: bool, session: str, wait_code: int) -> None:
    _reserve(tmp_path, monkeypatch, "copilot")
    process = psutil.Process()
    assert _journal.claim(tmp_path, "task-1", process.pid, process.create_time())
    _seal(tmp_path, b"diagnostic\n", code, has_report=True, session=session, hit=hit)

    collect_result(tmp_path, "task-1", LocalRun(tmp_path, TOKEN), runner_pid=process.pid, stop_requested=lambda: stop)

    waited = wait(tmp_path, "task-1", timeout=0)
    assert waited.code == wait_code
    expected = [f"session: {SESSION}"] if wait_code == 0 and session == SESSION else []
    assert [line for line in waited.lines if line.startswith("session:")] == expected


def _reserve(home: Path, monkeypatch: pytest.MonkeyPatch, tool: str) -> Path:
    stderr_path = home / "wt/.legion/temp/report.md.log.member-stderr"
    stderr_path.parent.mkdir(parents=True)
    launch_id = "b" * 32
    write_lease(home / "repo", launchId=launch_id, session=SESSION)
    monkeypatch.setenv(LAUNCH_ID, launch_id)
    monkeypatch.delenv("LEGION_ROLE", raising=False)
    assert reserve(
        home,
        tool=tool,
        account="member-a",
        model="requested-model",
        launch={"worker": "local", "run_token": TOKEN, "remote": "pending", **({"session": SESSION} if tool == "copilot" else {})},
        streams={str(stderr_path): "stderr.tail"},
    )
    return stderr_path


def _seal(home: Path, stderr: bytes, code: int, *, has_report: bool, session: str | None = None, hit: str | None = None) -> None:
    folder = _home.run_folder(home) / "local" / TOKEN / "result"
    folder.mkdir(parents=True)
    artifacts = {"stderr.tail": stderr}
    if has_report:
        artifacts["report.md"] = b"member report"
    for name, data in artifacts.items():
        (folder / name).write_bytes(data)
    manifest = {
        "exit": code,
        "stopped": False,
        "session": session,
        "hit": hit,
        "ended": datetime.now(UTC).isoformat(),
        "artifacts": {name: {"size": len(data), "sha256": hashlib.sha256(data).hexdigest()} for name, data in artifacts.items()},
    }
    (folder / "result.json").write_text(json.dumps(manifest), encoding="utf-8")
