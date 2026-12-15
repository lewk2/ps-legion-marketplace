# The member's exit code in a sealed result when its commits cannot be packaged.
import json
import os
import sys
from pathlib import Path

import pytest
from test_dispatch import git

from legion.core._exchange_archive import MAX_REPORT_BYTES
from legion.services.runs._named_run import MemberCommand, NamedRun, _seal

UNKNOWN_COMMIT = "1" * 40


@pytest.mark.integration
def test_supervisor_seals_the_admitted_session_instead_of_the_streams(tmp_path: Path) -> None:
    root = tmp_path / "run"
    (root / "repo").mkdir(parents=True)
    (root / "brief.md").write_text("test brief", encoding="utf-8")
    (root / "staged").write_text(UNKNOWN_COMMIT, encoding="ascii")
    admitted = "11111111-1111-4111-8111-111111111111"
    quoted = "22222222-2222-4222-8222-222222222222"
    (root / "launch.json").write_text(
        json.dumps({"args": [], "stdin": False, "mode": "review", "author": ["Fixture", "fixture@example.invalid"], "session": admitted}),
        encoding="utf-8",
    )
    command = [sys.executable, "-I", "-c", f"import sys; print('session id: {quoted}'); print('session id: {quoted}', file=sys.stderr)"]
    NamedRun(root, within=tmp_path).supervise(lambda _launch: MemberCommand("copilot", command, os.environ.copy()))
    result = root / "result"
    manifest = json.loads((result / "result.json").read_text(encoding="utf-8"))
    assert manifest["exit"] == 0
    assert manifest["session"] == admitted
    assert quoted in (result / "stdout.tail").read_text(encoding="utf-8")
    assert quoted in (result / "stderr.tail").read_text(encoding="utf-8")


@pytest.mark.integration
@pytest.mark.parametrize("stopped", [False, True])
def test_agy_collect_skips_session(tmp_path: Path, stopped: bool) -> None:
    root = tmp_path / "run"
    (root / "repo").mkdir(parents=True)
    (root / "out").mkdir()
    (root / "brief.md").write_bytes(b"review")
    (root / "launch.json").write_bytes(b'{"args":[],"stdin":false,"mode":"review","author":["Fixture","fixture@example.invalid"]}')
    response = "## Review\nRésumé — session id: 22222222-2222-4222-8222-222222222222"
    output = json.dumps({"status": "SUCCESS", "response": response}, ensure_ascii=False).encode()
    script = f"import sys, pathlib; sys.stdout.buffer.write({output!r}.ljust({MAX_REPORT_BYTES})); sys.stdout.flush()"
    if stopped:
        script += "; pathlib.Path('../stop').touch()"
    command = [sys.executable, "-I", "-c", script]
    NamedRun(root, within=tmp_path).supervise(lambda _launch: MemberCommand("agy", command, os.environ.copy()))
    result = root / "result"
    manifest = json.loads((result / "result.json").read_bytes())
    assert manifest["session"] is None
    assert manifest["stopped"] is stopped
    assert not (result / "result.bundle").exists()
    assert (result / "stdout.tail").stat().st_size == MAX_REPORT_BYTES
    assert (root / "progress.log").stat().st_size == MAX_REPORT_BYTES
    if stopped:
        assert not (result / "report.md").exists()
    else:
        assert manifest["exit"] == 0
        assert (result / "report.md").read_bytes() == response.encode()


def sealed_result(tmp_path: Path, *, code: int, hit: str | None = None, stopped: bool = False) -> dict[str, object]:
    # The member's branch exists but the admitted commit is not in its history, so packaging fails.
    repo = tmp_path / "repo"
    repo.mkdir()
    git(repo, "init", "-q")
    git(repo, "-c", "user.name=a", "-c", "user.email=a@example.com", "commit", "-q", "--allow-empty", "-m", "member")
    git(repo, "branch", "-f", "legion-result")
    _seal(tmp_path, code=code, hit=hit, stopped=stopped, admitted=UNKNOWN_COMMIT)
    assert (tmp_path / "result" / "stderr.tail").read_text(encoding="utf-8") == "could not package the result commits\n"
    return json.loads((tmp_path / "result" / "result.json").read_text(encoding="utf-8"))


@pytest.mark.parametrize(
    ("code", "hit", "stopped", "expected"),
    [(0, None, False, 1), (3, None, False, 3), (0, "2030-01-01T00:00:00+00:00", False, 0), (0, None, True, 0)],
    ids=["success becomes failure", "member failure kept", "usage limit kept", "stopped kept"],
)
def test_failed_packaging_fails_only_an_otherwise_successful_build(tmp_path: Path, code: int, hit: str | None, stopped: bool, expected: int) -> None:
    manifest = sealed_result(tmp_path, code=code, hit=hit, stopped=stopped)
    assert manifest["exit"] == expected
    assert manifest["hit"] == hit
