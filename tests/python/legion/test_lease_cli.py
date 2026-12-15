import json
import os
from pathlib import Path

import pytest

from cli_runner import run
from lease_fakes import register_launch, write_lease
from legion.services.repository import _lease
from legion.services.repository._lease import lease_path


def lease_file(repo: Path) -> dict[str, object]:
    return json.loads(lease_path(repo).read_text(encoding="utf-8"))


@pytest.mark.parametrize("launch_id", [None, "a" * 32])
def test_unlaunched_session_cannot_take(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str], launch_id: str | None) -> None:
    monkeypatch.setenv("LEGION_HOME", str(tmp_path))
    if launch_id is not None:
        monkeypatch.setenv("LEGION_LAUNCH_ID", launch_id)
    assert run(["lease", "take", "--repo", str(tmp_path)]) == 1
    assert capsys.readouterr().err == "open this repository with legion\n"
    assert not lease_path(tmp_path).exists()


def test_other_launch_with_same_codex_thread_cannot_release(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]) -> None:
    monkeypatch.setenv("LEGION_HOME", str(tmp_path))
    monkeypatch.setenv("CODEX_THREAD_ID", "thread")
    repo = ["--repo", str(tmp_path)]
    launch = register_launch(tmp_path, "codex", "codex-a")
    monkeypatch.setenv("LEGION_LAUNCH_ID", launch)
    assert run(["lease", "take", *repo]) == 0
    monkeypatch.setenv("LEGION_LAUNCH_ID", register_launch(tmp_path, "codex", "codex-a"))
    assert run(["lease", "release", *repo]) == 1
    assert "another session" in capsys.readouterr().err
    assert lease_file(tmp_path)["launchId"] == launch


def test_unlisted_tool_cannot_claim_its_lease(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]) -> None:
    launch = register_launch(tmp_path, "unlisted-tool")
    monkeypatch.setenv("LEGION_HOME", str(tmp_path))
    monkeypatch.setenv("LEGION_LAUNCH_ID", launch)
    path = write_lease(tmp_path, tool="unlisted-tool", launchId=launch)
    for command in ("status", "release"):
        assert run(["lease", command, "--repo", str(tmp_path)]) == 1
        assert "unlisted-tool" in (message := capsys.readouterr().err)
        assert "run legion update" in message
    assert path.is_file()


@pytest.fixture
def launched(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("LEGION_HOME", str(tmp_path))
    monkeypatch.setenv("LEGION_LAUNCH_ID", register_launch(tmp_path, account="claude-a"))


@pytest.mark.usefixtures("launched")
def test_status_defaults_to_the_current_folder(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]) -> None:
    monkeypatch.chdir(tmp_path)
    assert run(["lease", "status"]) == 0
    assert capsys.readouterr().out == "free\n"
    _lease.take(tmp_path, tmp_path)
    assert run(["lease", "status"]) == 0
    assert capsys.readouterr().out == "yours\n"


@pytest.mark.usefixtures("launched")
def test_take_status_release_round_trip(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    repo = ["--repo", str(tmp_path)]
    launch_id = os.environ["LEGION_LAUNCH_ID"]
    pack = tmp_path / ".legion/run" / f"{launch_id}.context" / "pack.md"
    notes = tmp_path / ".legion/configuration/notes.md"
    notes.parent.mkdir(parents=True)
    assert run(["lease", "take", *repo]) == 0
    result, pointer = capsys.readouterr().out.splitlines()
    assert result == "lease taken"
    assert pointer.startswith(f"legion: read {pack} now, in full.")
    state = pack.with_name("state.json")
    first = json.loads(state.read_text(encoding="utf-8"))
    assert first["read_at"] > 0
    saved = lease_file(tmp_path)
    assert saved == {"tool": "claude", "account": "claude-a", "launchId": launch_id}
    notes.write_text("abc", encoding="utf-8")
    assert run(["lease", "take", *repo]) == 0
    assert capsys.readouterr().out.splitlines() == ["skip: lease take (already done)", pointer]
    assert lease_file(tmp_path) == saved
    assert "abc" in pack.read_text(encoding="utf-8")
    second = json.loads(state.read_text(encoding="utf-8"))
    assert second["read_at"] >= first["read_at"]
    assert first["owner"] == {}
    assert second["owner"] == {"global notes": "ba7816bf8f01"}
    assert run(["lease", "status", *repo]) == 0
    assert capsys.readouterr().out == "yours\n"
    assert run(["lease", "release", *repo]) == 0
    assert capsys.readouterr().out == "lease released\n"
    assert not lease_path(tmp_path).exists()
    assert run(["lease", "release", *repo]) == 0
    assert capsys.readouterr().out == "skip: lease release (already done)\n"
    assert run(["lease", "status", *repo]) == 0
    assert capsys.readouterr().out == "free\n"


def test_release_without_a_lock_skips_even_without_an_owner(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    assert run(["lease", "release", "--repo", str(tmp_path)]) == 0
    assert capsys.readouterr().out == "skip: lease release (already done)\n"


@pytest.mark.usefixtures("launched")
def test_pack_write_failure_preserves_the_take_result(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    launch_id = os.environ["LEGION_LAUNCH_ID"]
    (tmp_path / ".legion/run" / f"{launch_id}.context").touch()
    assert run(["lease", "take", "--repo", str(tmp_path)]) == 0
    result, warning = capsys.readouterr().out.splitlines()
    assert result == "lease taken"
    assert warning.startswith("context pack not built: ")
    assert lease_file(tmp_path)["launchId"] == launch_id


@pytest.mark.parametrize(
    "arguments",
    [
        ["lease"],
        ["lease", "borrow"],
        ["lease", "take", "--tool", "codex"],
        ["lease", "take", "--account", "codex-a"],
        ["lease", "take", "--process-id", "1"],
        ["lease", "status", "--tool", "codex"],
        ["lease", "status", "--process-id", "1"],
        ["lease", "release", "--process-id", "1"],
        ["lease", "release", "--tool", "codex"],
        ["lease", "release", "--account", "codex-a"],
    ],
)
def test_invalid_combinations_are_usage_errors(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str], arguments: list[str]) -> None:
    monkeypatch.chdir(tmp_path)
    assert run(arguments) == 2
    output = capsys.readouterr()
    assert output.out == "" or output.out.startswith("Usage:")
    assert not lease_path(tmp_path).exists()


@pytest.mark.usefixtures("launched")
def test_take_replaces_the_holder(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]) -> None:
    repo = ["--repo", str(tmp_path)]
    _lease.take(tmp_path, tmp_path)
    first = os.environ["LEGION_LAUNCH_ID"]
    second = register_launch(tmp_path, account="other")
    monkeypatch.setenv("LEGION_LAUNCH_ID", second)
    assert run(["lease", "take", *repo]) == 0
    result, pointer = capsys.readouterr().out.splitlines()
    assert result == "lease taken, replacing claude claude-a"
    assert f"{second}.context" in pointer
    assert lease_file(tmp_path)["launchId"] == second
    assert run(["lease", "status", *repo]) == 0
    assert capsys.readouterr().out == "yours\n"

    monkeypatch.setenv("LEGION_LAUNCH_ID", first)
    assert run(["lease", "status", *repo]) == 0
    assert capsys.readouterr().out == "lease belongs to another session: claude other\n"
    assert run(["lease", "release", *repo]) == 1
    output = capsys.readouterr()
    assert (output.out, output.err) == ("", "lease belongs to another session; cannot release it\n")
    assert lease_file(tmp_path)["launchId"] == second


@pytest.mark.usefixtures("launched")
def test_take_replaces_an_unreadable_lease(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    path = lease_path(tmp_path)
    path.parent.mkdir(parents=True)
    path.write_bytes(b"\x80\xff not utf-8")
    assert run(["lease", "status", "--repo", str(tmp_path)]) == 0
    assert capsys.readouterr().out == "unreadable\n"
    assert run(["lease", "take", "--repo", str(tmp_path)]) == 0
    result, pointer = capsys.readouterr().out.splitlines()
    assert result == "lease taken, replacing an unreadable lease"
    assert pointer.startswith("legion: read ")
    assert lease_file(tmp_path)["account"] == "claude-a"
