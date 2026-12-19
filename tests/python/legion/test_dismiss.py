import io
import json
import shutil
import subprocess
import sys
import time
from contextlib import ExitStack
from pathlib import Path
from typing import Literal

import pytest
from click.testing import CliRunner, Result
from cli_runner import run
from filelock import FileLock
from launch_fakes import authorize, register_launch
import test_repository

from legion.cli import main
from legion.core import _home, _stop_event
from legion.core._run import run_command
from legion.services.repository._guard import guard
from legion.services.strategy import StrategyError
from legion.services.strategy._activity import session

PLAN_LAST = "  Remove .legion/"
DONE = "Dismissed: legion is released from this repository."
SKIP = "skip: legion in this repository (already dismissed)\n"

code_repo_template = test_repository.code_repo_template


def git(repo: Path, *args: str) -> str:
    result = run_command("git", ["--literal-pathspecs", "-C", str(repo), *args])
    assert result.exit_code == 0, result.error
    return result.output.strip()


@pytest.fixture
def repo(tmp_path: Path, code_repo_template: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    path = tmp_path / "code repo"
    shutil.copytree(code_repo_template, path)
    monkeypatch.chdir(path)
    monkeypatch.setenv("LEGION_HOME", str(tmp_path))
    return path


def legion(*arguments: str, text: str = "") -> Result:
    return CliRunner().invoke(main, list(arguments), input=text)


def set_up(mode: Literal["private", "shared"]) -> None:
    assert legion("repository", "setup", "--mode", mode).exit_code == 0


def exclude_text(repo: Path) -> str:
    return (repo / ".git/info/exclude").read_text(encoding="utf-8")


@pytest.mark.integration
@pytest.mark.parametrize("mode", ["private", "shared"])
def test_dismiss_restores_the_repository(repo: Path, mode: Literal["private", "shared"]) -> None:
    exclude_before = exclude_text(repo)
    set_up(mode)
    result = legion("dismiss", "--yes")
    lines = result.output.splitlines()
    assert result.exit_code == 0
    assert lines[-1] == DONE
    assert lines.index("Dismiss plan:") < lines.index(PLAN_LAST) < lines.index("Results:")
    assert ("Warning: this repository's legion history in .legion/ is deleted with it." in lines) == (mode == "private")
    assert not (repo / ".legion").exists()
    assert exclude_text(repo) == exclude_before
    assert (repo / ".gitignore").read_text(encoding="utf-8") == "existing/\n"
    assert (repo / "AGENTS.md").read_text(encoding="utf-8") == "owner rules\n"
    assert git(repo, "worktree", "list").count("\n") == 0


@pytest.mark.integration
def test_shared_changes_stay_uncommitted(repo: Path) -> None:
    set_up("shared")
    head = git(repo, "rev-parse", "HEAD")
    assert legion("dismiss", "--yes").exit_code == 0
    assert git(repo, "rev-parse", "HEAD") == head
    assert git(repo, "status", "--porcelain")


@pytest.mark.integration
@pytest.mark.parametrize(("answer", "removed"), [("y\n", True), ("n\n", False), ("", False)])
def test_question_and_closed_input(repo: Path, answer: str, removed: bool) -> None:
    set_up("private")
    result = legion("dismiss", text=answer)
    assert result.exit_code == 0
    assert result.output.count("Apply? [y/N]") == 1
    assert (not (repo / ".legion").exists()) == removed
    assert (DONE in result.output) == removed


@pytest.mark.integration
@pytest.mark.parametrize("answer", ["y\n", "n\n"], ids=["confirmed", "cancelled"])
def test_dismiss_clears_pending_only_when_confirmed(repo: Path, answer: str, monkeypatch: pytest.MonkeyPatch) -> None:
    set_up("private")
    path = repo / ".git/legion/head.json"
    path.parent.mkdir(exist_ok=True)
    last = "hp5ydxf1da"
    pending = {"tag": last, "by": "codex-a", "what": "backlog: add", "files": ["backlog/a.md"]}
    path.write_text(json.dumps({"last": last, "pending": pending}), encoding="utf-8")
    assert legion("dismiss", text=answer).exit_code == 0
    assert json.loads(path.read_bytes()) == {"last": last, "pending": None if answer == "y\n" else pending}
    if answer == "y\n":
        set_up("private")
        monkeypatch.setattr(time, "time_ns", lambda: 0)
        with session(repo, repo.parent, operation="read"):
            pass
        assert json.loads(path.read_bytes())["last"] > last


@pytest.mark.integration
def test_failed_removal_keeps_the_interrupted_write(repo: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    set_up("private")
    path = repo / ".git/legion/head.json"
    path.parent.mkdir(exist_ok=True)
    pending = {"tag": "hp5ydxf1da", "by": "codex-a", "what": "backlog: add", "files": ["backlog/a.md"]}
    path.write_text(json.dumps({"last": "hp5ydxf1da", "pending": pending}), encoding="utf-8")

    def locked(_path: object, **_options: object) -> None:
        raise PermissionError("in use")

    with monkeypatch.context() as patch:
        patch.setattr(shutil, "rmtree", locked)
        result = legion("dismiss", text="y\n")
    assert result.exit_code == 1
    assert "failed: in use" in result.output
    assert json.loads(path.read_bytes())["pending"] == pending
    authorize(repo, monkeypatch)
    with pytest.raises(StrategyError, match="an earlier write was interrupted"), session(repo, repo.parent, operation="write"):
        pass


@pytest.mark.integration
@pytest.mark.usefixtures("repo")
def test_repeat_skips() -> None:
    set_up("shared")
    assert legion("dismiss", "--yes").exit_code == 0
    result = legion("dismiss", "--yes")
    assert (result.exit_code, result.output) == (0, SKIP)


@pytest.mark.integration
@pytest.mark.usefixtures("repo")
def test_repository_without_legion_skips() -> None:
    result = legion("dismiss", "--yes")
    assert (result.exit_code, result.output) == (0, SKIP)


@pytest.mark.integration
def test_owner_content_is_kept(repo: Path) -> None:
    git(repo, "config", "core.autocrlf", "false")
    (repo / "AGENTS.md").write_bytes(b"owner rules\r\n")
    git(repo, "add", "--renormalize", ".")
    git(repo, "commit", "--quiet", "--allow-empty", "-m", "crlf")
    set_up("shared")
    rules = repo / "AGENTS.md"
    rules.write_bytes(rules.read_bytes() + b"owner tail\r\n")
    assert legion("dismiss", "--yes").exit_code == 0
    assert rules.read_bytes() == b"owner rules\r\nowner tail\r\n"


@pytest.mark.integration
def test_dismiss_keeps_existing_ignore_line_and_cleans_the_selected_rules(repo: Path) -> None:
    ignore = repo / ".gitignore"
    ignore.write_text("existing/\n.legion/temp/\n", encoding="utf-8")
    custom = repo / "TEAM.md"
    custom.write_text("team rules\n", encoding="utf-8")
    git(repo, "add", ".")
    git(repo, "commit", "-qm", "Owner rules")
    assert legion("repository", "setup", "--mode", "shared", "--rules-file", custom.name).exit_code == 0
    assert "legion orchestration" in custom.read_text(encoding="utf-8")
    assert legion("repository", "setup", "--mode", "shared", "--rules-file", custom.name).exit_code == 0
    result = legion("dismiss", "--yes")
    assert result.exit_code == 0
    assert ignore.read_text(encoding="utf-8") == "existing/\n.legion/temp/\n"
    assert "left in place: .legion/temp/" in result.output.split("Results:")[1]
    assert custom.read_text(encoding="utf-8") == "team rules\n"


@pytest.mark.integration
@pytest.mark.parametrize("name", ["AGENTS.md", "CLAUDE.md", "TEAM.md"])
def test_dismiss_shared_setup_without_edits_record(repo: Path, name: str) -> None:
    configuration = repo / ".legion/configuration"
    configuration.mkdir(parents=True)
    if name == "TEAM.md":
        (configuration / "workflow.md").write_text(f"## Repository choices\n\n- Rules file: `{name}`\n", encoding="utf-8")
    rules = repo / name
    rules.write_bytes(
        b"owner rules\r\n\r\n"
        b"## legion orchestration\r\n\r\n"
        b"- This repo uses the legion plugin. Modes: a session is a legion member only when `LEGION_ROLE=member` is set; "
        b"it acts as the overseer only when the owner asks to continue; otherwise it works ad hoc.\r\n"
        b"- Tasks go to the legion accounts named in the owner's legion personalisation, not to same-tool subagents.\r\n"
        b"- Plans go to the plan path, and specs to the Design choice, recorded in `.legion/configuration/workflow.md`.\r\n"
        b"- Fixed repo steps are scripts in `.legion/scripts/`, listed in `.legion/scripts/index.md`; use them instead of composing commands.\r\n"
        b"\n## Owner section\n\nowner tail\n"
    )
    ignore = repo / ".gitignore"
    ignore.write_text("existing/\n.legion/temp/\n.legion/docs/\n", encoding="utf-8")

    result = legion("dismiss", "--yes")

    assert result.exit_code == 0, result.output
    assert not (repo / ".legion").exists()
    assert rules.read_bytes() == b"owner rules\r\n\n## Owner section\n\nowner tail\n"
    assert ignore.read_text(encoding="utf-8") == "existing/\n.legion/temp/\n.legion/docs/\n"
    results = result.output.split("Results:")[1]
    assert ".gitignore" in results
    assert "left in place: .legion/temp/, .legion/docs/" in results
    assert legion("dismiss", "--yes").output == SKIP


@pytest.mark.integration
def test_dismiss_private_setup_without_edits_record(repo: Path) -> None:
    inner = repo / ".legion"
    inner.mkdir()
    git(inner, "init", "--quiet")
    exclude = repo / ".git/info/exclude"
    original = exclude.read_bytes() + b".legion/\n"
    exclude.write_bytes(original)

    result = legion("dismiss", "--yes")

    assert result.exit_code == 0, result.output
    assert not inner.exists()
    assert exclude.read_bytes() == original
    results = result.output.split("Results:")[1]
    assert "Git exclude file" in results
    assert "left in place: .legion/" in results


@pytest.mark.integration
@pytest.mark.parametrize("caller", ["owner", "guardian"])
def test_dismiss_refuses_awake_peer(repo: Path, caller: str, monkeypatch: pytest.MonkeyPatch) -> None:
    set_up("private")
    home = repo.parent
    if caller == "guardian":
        monkeypatch.setenv("LEGION_LAUNCH_ID", register_launch(home, repo=repo, guardian="caller"))
    with _stop_event.registered(home, account=("codex", "codex-a"), launch_id="a" * 32, guardian="peer", repo=_home.repo_key(repo)):
        result = legion("dismiss", text="y\n")
    assert result.exit_code == 1, result.output
    assert "close peer first, then run dismiss again" in result.output
    assert "Apply?" not in result.output
    assert (repo / ".legion").exists()


@pytest.mark.integration
def test_dismiss_rechecks_after_confirmation(repo: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]) -> None:
    set_up("private")
    home = repo.parent
    before = exclude_text(repo)
    with ExitStack() as peer:

        class ConfirmWithPeer(io.StringIO):
            def readline(self, size: int = -1, /) -> str:
                with FileLock(_home.guardians_lock(home), timeout=0), guard(repo, timeout=0):
                    peer.enter_context(_stop_event.registered(home, account=("codex", "codex-a"), launch_id="a" * 32, guardian="late-peer", repo=_home.repo_key(repo)))
                return super().readline(size)

        monkeypatch.setattr(sys, "stdin", ConfirmWithPeer("y\n"))
        assert run(["dismiss"]) == 1
    assert "close late-peer first, then run dismiss again" in capsys.readouterr().err
    assert (repo / ".legion").exists()
    assert exclude_text(repo) == before


@pytest.mark.integration
@pytest.mark.parametrize("registered_repo", ["current", "different"])
def test_dismiss_only_counts_other_launches_in_this_repo(repo: Path, registered_repo: str, monkeypatch: pytest.MonkeyPatch) -> None:
    set_up("private")
    home = repo.parent
    registered_path = repo if registered_repo == "current" else home / "other repo"
    launch_id = register_launch(home, repo=registered_path)
    if registered_repo == "current":
        monkeypatch.setenv("LEGION_LAUNCH_ID", launch_id)
    with _stop_event.registered(home, account=("claude", "owner"), launch_id=launch_id, guardian="fixture-guardian", repo=_home.repo_key(registered_path)):
        result = legion("dismiss", "--yes")
    assert result.exit_code == 0, result.output
    assert not (repo / ".legion").exists()


@pytest.mark.integration
def test_dismiss_ignores_dead_registration(repo: Path) -> None:
    set_up("private")
    home = repo.parent
    with subprocess.Popen([sys.executable, "-c", "pass"]) as child:
        assert child.wait(timeout=10) == 0
    folder = _home.run_folder(home)
    folder.mkdir(parents=True)
    (folder / f"{child.pid}.pid").write_text(f"{child.pid}\ncodex\ncodex-a\n{'a' * 32}\nasleep\n{_home.repo_key(repo)}", encoding="utf-8")
    result = legion("dismiss", "--yes")
    assert result.exit_code == 0, result.output
    assert not (repo / ".legion").exists()


@pytest.mark.integration
@pytest.mark.parametrize("marker", ["generic", "member", "task", "invalid", "empty"])
def test_dismiss_refuses_non_guardian_markers(repo: Path, marker: str, monkeypatch: pytest.MonkeyPatch) -> None:
    set_up("private")
    home = repo.parent
    launch_id = register_launch(home, repo=repo, guardian="" if marker == "generic" else "caller")
    monkeypatch.setenv("LEGION_LAUNCH_ID", {"invalid": "invalid", "empty": ""}.get(marker, launch_id))
    if marker == "member":
        monkeypatch.setenv("LEGION_ROLE", "member")
    if marker == "task":
        monkeypatch.setenv("LEGION_TASK", "fixture-task")
    result = legion("dismiss", "--yes")
    assert result.exit_code == 1, result.output
    assert ("Legion members cannot run" if marker in ("member", "task") else "no Guardian launch") in result.output
    assert (repo / ".legion").exists()


@pytest.mark.integration
def test_lane_worktrees_are_removed(repo: Path) -> None:
    set_up("private")
    lane = repo / ".legion/temp/t1"
    git(repo, "worktree", "add", "--quiet", "-b", "lane-t1", str(lane))
    result = legion("dismiss", "--yes")
    assert result.exit_code == 0
    assert not (repo / ".legion").exists()
    assert "[lane-t1]" not in git(repo, "worktree", "list")
