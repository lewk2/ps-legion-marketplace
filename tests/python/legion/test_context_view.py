import json
from pathlib import Path

import pytest
from cli_runner import run
from launch_fakes import register_launch

from legion.core._home import settings_path
from legion.core._launch_record import LAUNCH_ID, launch_path


pytest_plugins = ["status_parity"]


@pytest.mark.integration
def test_context_read_and_write_for_this_guardian(parity_home: tuple[Path, Path], monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]) -> None:
    repo, home = parity_home
    monkeypatch.setenv("LEGION_HOME", str(home))
    launch = register_launch(home, "codex", "codex-a", repo=repo)
    peer = register_launch(home, "claude", "claude-a", repo=repo, guardian="peer-guardian")
    monkeypatch.setenv(LAUNCH_ID, launch)
    notes = settings_path(home).with_name("notes.md")
    notes.write_text("Owner example café.\n" * 150, encoding="utf-8")

    def answer(args: list[str], code: int = 0) -> dict:
        actual = run(args)
        result = json.loads(capsys.readouterr().out)
        assert actual == code, result
        return result

    whole = answer(["mcp", "context"])["data"]
    assert "Guardian launch: codex/codex-a." in whole
    assert "Owner example café." in whole
    read = ["--home", str(home), "mcp", "context", "-p", "max_tokens", "1000"]
    first = answer(read)["data"]

    def continuation(number: int) -> list[str]:
        return [*read, "-p", "page", str(number), "-p", "tag", first["tag"]]

    monkeypatch.setenv(LAUNCH_ID, peer)
    assert "peer-guardian" in answer(["mcp", "context"])["data"]
    assert "read again from page 1" in answer(continuation(2), 1)["error"]["message"]
    monkeypatch.delenv(LAUNCH_ID)
    assert "no Guardian launch" in answer(continuation(2), 1)["error"]["message"]
    assert "no Guardian launch" in answer(["mcp", "context"], 1)["error"]["message"]
    monkeypatch.setenv(LAUNCH_ID, launch)

    write = ["mcp", "context_write", "-p", "action", "add", "-p", "text", "Use short replies", "-p", "scope", "global"]
    assert answer(write)["data"] == {"status": "saved", "scope": "global", "path": str(notes)}
    assert answer(["--home", str(home), *write, "-p", "repo", str(repo)])["data"]["status"] == "skipped"
    assert notes.read_text(encoding="utf-8").count("Use short replies") == 1
    assert "Use short replies" in answer(["mcp", "context"])["data"]
    assert whole == first["text"] + "".join(answer(continuation(i))["data"]["text"] for i in range(2, first["pages"] + 1))
    with monkeypatch.context() as outside:
        outside.chdir(home)
        assert "no Guardian launch" in answer(continuation(2), 1)["error"]["message"]
    launch_path(home, launch).unlink()
    assert "no Guardian launch" in answer(continuation(2), 1)["error"]["message"]
    assert "no Guardian launch" in answer(write, 1)["error"]["message"]
    assert not list((home / ".legion/run").glob("*.context/pack.md"))
