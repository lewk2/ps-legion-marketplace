import json
from pathlib import Path

import pytest

from cli_runner import run
from lease_fakes import register_launch, write_lease
from legion.core._launch_record import launch_path


@pytest.fixture
def launched(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> str:
    monkeypatch.setenv("LEGION_HOME", str(tmp_path))
    launch_id = register_launch(tmp_path, "codex", "codex-a")
    monkeypatch.setenv("LEGION_LAUNCH_ID", launch_id)
    return launch_id


def context_folder(home: Path, launch_id: str) -> Path:
    return home / ".legion/run" / f"{launch_id}.context"


def test_refresh_builds_this_launchs_pack_without_the_session_hook(tmp_path: Path, launched: str, capsys: pytest.CaptureFixture[str]) -> None:
    pack = context_folder(tmp_path, launched) / "pack.md"
    notes = tmp_path / ".legion/configuration/notes.md"
    notes.parent.mkdir(parents=True)
    assert not pack.exists()
    assert run(["context", "refresh", "--repo", str(tmp_path)]) == 0
    captured = capsys.readouterr()
    assert captured.out == f"legion: read {pack} now, in full. It replaces any earlier Legion context. If you were about to end your turn, end it again after reading.\n"
    assert captured.err == ""
    first = json.loads(pack.with_name("state.json").read_text(encoding="utf-8"))
    assert first["owner"] == {}
    notes.write_text("abc", encoding="utf-8")
    assert run(["context", "refresh", "--repo", str(tmp_path)]) == 0
    assert capsys.readouterr().out == captured.out
    assert "abc" in pack.read_text(encoding="utf-8")
    second = json.loads(pack.with_name("state.json").read_text(encoding="utf-8"))
    assert second["read_at"] >= first["read_at"]
    assert second["owner"] == {"global notes": "ba7816bf8f01"}


def test_refresh_defaults_to_the_current_folder(tmp_path: Path, launched: str, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]) -> None:
    monkeypatch.chdir(tmp_path)
    assert run(["context", "refresh"]) == 0
    assert str(context_folder(tmp_path, launched) / "pack.md") in capsys.readouterr().out


def test_refresh_leaves_a_peer_guardians_context_untouched(tmp_path: Path, launched: str, capsys: pytest.CaptureFixture[str]) -> None:
    peer = register_launch(tmp_path, "claude", "claude-a", guardian="peer-guardian")
    peer_folder = context_folder(tmp_path, peer)
    peer_lease = write_lease(tmp_path, launchId=peer, tool="claude", account="claude-a")
    lease_before = peer_lease.read_bytes()
    assert run(["context", "refresh", "--repo", str(tmp_path)]) == 0
    capsys.readouterr()
    assert not peer_folder.exists()
    peer_folder.mkdir()
    (peer_folder / "pack.md").write_text("peer pack", encoding="utf-8")
    assert run(["context", "refresh", "--repo", str(tmp_path)]) == 0
    assert [path.name for path in peer_folder.iterdir()] == ["pack.md"]
    assert (peer_folder / "pack.md").read_text(encoding="utf-8") == "peer pack"
    assert peer_lease.read_bytes() == lease_before
    own = (context_folder(tmp_path, launched) / "pack.md").read_text(encoding="utf-8")
    assert "Guardian launch: codex/codex-a." in own
    assert "You are Guardian fixture-guardian" in own


def test_pack_failure_exits_one_with_one_reason(tmp_path: Path, launched: str, capsys: pytest.CaptureFixture[str]) -> None:
    context_folder(tmp_path, launched).touch()
    assert run(["context", "refresh", "--repo", str(tmp_path)]) == 1
    captured = capsys.readouterr()
    assert captured.out == ""
    assert captured.err.startswith("context pack not built: ")
    assert len(captured.err.splitlines()) == 1


def test_refresh_reports_skills_older_than_the_installed_plugin(tmp_path: Path, launched: str, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]) -> None:
    root = tmp_path / "session-plugin"
    manifest = root / ".codex-plugin/plugin.json"
    manifest.parent.mkdir(parents=True)
    manifest.write_text('{"name":"legion","version":"0.1.0"}', encoding="utf-8")
    monkeypatch.setenv("PLUGIN_ROOT", str(root))
    assert run(["context", "refresh", "--repo", str(tmp_path)]) == 0
    capsys.readouterr()
    assert "This session loaded Legion skills 0.1.0" in (context_folder(tmp_path, launched) / "pack.md").read_text(encoding="utf-8")


@pytest.mark.parametrize("caller", ["generic", "member", "task-only", "no-receipt", "wrong-repository"])
def test_refresh_refuses_a_caller_without_a_guardian_launch_here(tmp_path: Path, launched: str, caller: str, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]) -> None:
    if caller == "generic":
        monkeypatch.setenv("LEGION_LAUNCH_ID", register_launch(tmp_path, "codex", "codex-a", guardian=""))
    if caller == "member":
        monkeypatch.setenv("LEGION_ROLE", "member")
    if caller == "task-only":
        monkeypatch.setenv("LEGION_TASK", "fixture.md")
    if caller == "no-receipt":
        launch_path(tmp_path, launched).unlink()
    if caller == "wrong-repository":
        other = tmp_path / "other"
        other.mkdir()
        receipt = launch_path(tmp_path, launched)
        receipt.write_text(json.dumps({**json.loads(receipt.read_bytes()), "repo": str(other)}), encoding="utf-8")
    assert run(["context", "refresh", "--repo", str(tmp_path)]) == 1
    captured = capsys.readouterr()
    assert captured.out == ""
    assert "no Guardian launch for" in captured.err
    assert not context_folder(tmp_path, launched).exists()
