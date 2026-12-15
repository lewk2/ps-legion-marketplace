import json
import os
import re
import shutil
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import anyio
import pytest
from app_fakes import make_link
from cli_runner import run
from dispatch_fakes import reserve
from lease_fakes import register_launch, write_lease
from mcp.shared.memory import create_connected_server_and_client_session
from mcp.types import TextContent

from legion.core._home import repo_key, settings_path
from legion.core._launch_record import launch_path
from legion.core._pack import build_pack, read_pack_sources
from legion.mcp.server import build

pytest_plugins = ["status_parity"]


@pytest.fixture
def launched(parity_home: tuple[Path, Path], monkeypatch: pytest.MonkeyPatch) -> tuple[Path, Path]:
    repo, home = parity_home
    config = settings_path(home)
    settings = json.loads(config.read_bytes())
    # These tests use local accounts, which can override the agent command.
    settings["agents"] = [agent for agent in settings["agents"] if agent.get("worker", "local") == "local"]
    for agent in settings["agents"]:
        agent["command"] = str(home / "missing-fixture-agent")
    config.write_text(json.dumps(settings), encoding="utf-8")
    launch = register_launch(home, "codex", "codex-a", repo=repo, guardian="keeper")
    receipt = launch_path(home, launch)
    receipt.write_text(json.dumps({**json.loads(receipt.read_bytes()), "channel": "main"}), encoding="utf-8")
    monkeypatch.setenv("LEGION_LAUNCH_ID", launch)
    monkeypatch.setenv("CODEX_THREAD_ID", "holder-thread")
    monkeypatch.setenv("LEGION_HOME", str(home))
    return repo, home


def snapshot(root: Path) -> dict[Path, tuple[bytes, int] | None]:
    return {path: (path.read_bytes(), path.stat().st_mtime_ns) if path.is_file() else None for path in root.rglob("*")}


def git(repo: Path, *args: str) -> None:
    binary = shutil.which("git")
    assert binary is not None
    subprocess.run([binary, "-C", str(repo), *args], check=True, capture_output=True)


@pytest.fixture
def private_repo(launched: tuple[Path, Path]) -> Path:
    repo, _ = launched
    git(repo, "rm", "--cached", "-r", ".legion")
    git(repo / ".legion", "init", "--quiet")
    git(repo / ".legion", "add", "configuration", "scripts", "state")
    return repo


@pytest.mark.integration
@pytest.mark.parametrize(
    ("scope", "relative_path", "heading"),
    [
        ("team", ".legion/configuration/workflow.md", "Repository choices"),
        ("global", ".legion/configuration/notes.md", "Working preferences and lessons"),
        ("knowledge", ".legion/knowledge-candidates.md", None),
    ],
)
def test_remember_routes_and_reuses_first_capture(
    launched: tuple[Path, Path], scope: str, relative_path: str, heading: str | None, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    repo, home = launched
    assert run(["lease", "take"]) == 0
    capsys.readouterr()
    path = (repo if scope == "team" else home) / relative_path
    if heading:
        path.write_bytes(b"# Fixture\r\n")
    remembered = "Use українська in reports 📝"
    command = ["remember", "  " + remembered + "  ", "--json", "--scope", scope, "--repo", str(repo)]
    assert run(command) == 0
    assert json.loads(capsys.readouterr().out) == {"status": "saved", "scope": scope, "path": str(path.resolve())}
    saved = path.read_bytes()
    assert re.search(rb"(?m)^- \d{4}-\d{2}-\d{2} " + re.escape(f"— {remembered}".encode()) + rb"\r?$", saved)
    assert saved.count(remembered.encode()) == 1
    if heading:
        assert saved.startswith(f"# Fixture\r\n\r\n## {heading}\r\n".encode())
        assert saved.endswith(b"\r\n")
    assert run(command) == 0
    assert json.loads(capsys.readouterr().out)["status"] == "skipped"
    assert path.read_bytes() == saved

    successor = register_launch(home, "claude", "claude-a", repo=repo)
    monkeypatch.setenv("LEGION_LAUNCH_ID", successor)
    assert run(["lease", "take"]) == 0
    capsys.readouterr()
    assert path.read_bytes() == saved


@pytest.mark.integration
def test_remember_repo_is_personal_and_reuses_resolved_repository_key(launched: tuple[Path, Path], monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]) -> None:
    repo, home = launched
    assert run(["lease", "take"]) == 0
    capsys.readouterr()
    command = ["remember", "Personal repository choice", "--json"]
    assert run(command) == 0
    receipt = json.loads(capsys.readouterr().out)
    assert (receipt["scope"], receipt["status"]) == ("repo", "saved")
    path = Path(receipt["path"])
    assert path.parent.parent == home / ".legion/repos"
    assert path.name == "notes.md"
    saved = path.read_bytes()
    assert saved.startswith(b"## Repository choices\n")
    assert b"Personal repository choice" in saved
    assert (repo / ".legion/configuration/workflow.md").read_text(encoding="utf-8") == "fixture"

    alias = repo.parent / "alias"
    make_link(alias, repo)
    for location in (Path(), alias, repo / ".legion/configuration"):
        assert run([*command, "--repo", str(location)]) == 0
        assert json.loads(capsys.readouterr().out) == {**receipt, "status": "skipped"}
        assert path.read_bytes() == saved

    successor = register_launch(home, "claude", "claude-a", repo=repo)
    monkeypatch.setenv("LEGION_LAUNCH_ID", successor)
    assert run(["lease", "take"]) == 0
    capsys.readouterr()
    assert re.fullmatch(r"repo-[a-f0-9]{12}", path.parent.name)
    assert path.parent.name == repo_key(repo)


@pytest.mark.integration
@pytest.mark.parametrize("scope", ["global", "repo"])
def test_remember_files_personal_overrides(launched: tuple[Path, Path], scope: str, capsys: pytest.CaptureFixture[str]) -> None:
    _, home = launched
    assert run(["lease", "take"]) == 0
    capsys.readouterr()
    settings_path(home).with_name("notes.md").write_text("## Working preferences and lessons\n", encoding="utf-8")
    command = ["remember", "Use the agreed rule", "--scope", scope, "--json"]
    assert run([*command, "--override"]) == 0
    receipt = json.loads(capsys.readouterr().out)
    path = Path(receipt["path"])
    saved = path.read_bytes()
    assert re.search(r"(?m)^## Overrides\n\n- \d{4}-\d{2}-\d{2} — Use the agreed rule$", path.read_text(encoding="utf-8"))
    assert run([*command, "--override"]) == 0
    assert json.loads(capsys.readouterr().out) == {**receipt, "status": "skipped"}
    assert path.read_bytes() == saved
    assert run(command) == 0
    assert json.loads(capsys.readouterr().out)["status"] == "saved"
    assert path.read_bytes().count(b"Use the agreed rule") == 2


@pytest.mark.integration
@pytest.mark.parametrize("scope", ["team", "knowledge"])
def test_remember_refuses_override_for_nonpersonal_scopes(launched: tuple[Path, Path], scope: str, capsys: pytest.CaptureFixture[str]) -> None:
    repo, home = launched
    assert run(["lease", "take"]) == 0
    capsys.readouterr()
    assert run(["remember", "Owner choice", "--scope", scope, "--override", "--json"]) == 1
    assert "personal" in capsys.readouterr().err
    assert (repo / ".legion/configuration/workflow.md").read_text(encoding="utf-8") == "fixture"
    assert not (home / ".legion/knowledge-candidates.md").exists()


@pytest.mark.integration
@pytest.mark.parametrize(
    ("scope", "mode", "refusal"),
    [
        ("team", "Private", "Shared mode"),
        ("team", "none", "Shared mode"),
        ("repo", "none", "Repository mode is unknown; run setup or check git, then retry"),
    ],
)
def test_remember_refuses_scope_for_repository_mode(launched: tuple[Path, Path], scope: str, mode: str, refusal: str, request: pytest.FixtureRequest, capsys: pytest.CaptureFixture[str]) -> None:
    repo, home = launched
    if mode == "Private":
        request.getfixturevalue("private_repo")
    else:
        git(repo, "rm", "--cached", ".legion/configuration/workflow.md")
    assert run(["lease", "take"]) == 0
    capsys.readouterr()
    assert run(["remember", "Repository choice", "--scope", scope, "--json"]) == 1
    assert refusal in capsys.readouterr().err
    assert (repo / ".legion/configuration/workflow.md").read_text(encoding="utf-8") == "fixture"
    assert not (home / ".legion/repos").exists()


@pytest.mark.integration
@pytest.mark.parametrize(("case", "refusal"), [("role", "members"), ("task", "members"), ("stale", "(other)"), ("no-receipt", "launch receipt")])
def test_remember_refuses_without_current_authority(launched: tuple[Path, Path], case: str, refusal: str, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]) -> None:
    repo, home = launched
    assert run(["lease", "take"]) == 0
    capsys.readouterr()
    if case == "role":
        monkeypatch.setenv("LEGION_ROLE", "member")
    elif case == "task":
        monkeypatch.setenv("LEGION_TASK", "fixture.md")
    elif case == "stale":
        write_lease(repo)
    else:
        launch_path(home, os.environ["LEGION_LAUNCH_ID"]).unlink()
    assert run(["remember", "Owner choice", "--json"]) == 1
    assert refusal in capsys.readouterr().err
    assert (repo / ".legion/configuration/workflow.md").read_text(encoding="utf-8") == "fixture"


@pytest.mark.integration
def test_remember_refuses_linked_destination(launched: tuple[Path, Path], capsys: pytest.CaptureFixture[str]) -> None:
    repo, _ = launched
    assert run(["lease", "take"]) == 0
    capsys.readouterr()
    directory = repo / ".legion/configuration"
    outside = repo.parent / "outside"
    directory.rename(outside)
    make_link(directory, outside)
    before = snapshot(outside)
    assert run(["remember", "Owner choice", "--scope", "team", "--repo", str(repo), "--json"]) == 1
    assert "link" in capsys.readouterr().err
    assert snapshot(outside) == before


@pytest.mark.integration
def test_remember_repo_saves_with_linked_scratch(private_repo: Path, capsys: pytest.CaptureFixture[str]) -> None:
    repo = private_repo
    assert run(["lease", "take"]) == 0
    capsys.readouterr()
    outside = repo.parent / "outside"
    scratch = repo / ".legion/temp"
    scratch.rename(outside)
    make_link(scratch, outside)
    before = snapshot(outside)

    assert run(["remember", "Owner choice", "--repo", str(repo), "--json"]) == 0
    assert json.loads(capsys.readouterr().out)["status"] == "saved"
    assert " — Owner choice" in (repo / ".legion/configuration/workflow.md").read_text(encoding="utf-8")
    assert snapshot(outside) == before


@pytest.mark.integration
@pytest.mark.parametrize("text", ["  ", "two\nlines", "two\r\nlines", "two\u2028lines"])
@pytest.mark.usefixtures("launched")
def test_remember_requires_one_nonempty_line(text: str, capsys: pytest.CaptureFixture[str]) -> None:
    assert run(["lease", "take"]) == 0
    capsys.readouterr()
    assert run(["remember", text, "--json"]) == 1
    assert "one non-empty line" in capsys.readouterr().err


@pytest.mark.integration
@pytest.mark.usefixtures("private_repo")
def test_remember_mcp_requires_the_request_thread(launched: tuple[Path, Path], capsys: pytest.CaptureFixture[str]) -> None:
    repo, home = launched
    assert run(["lease", "take"]) == 0
    capsys.readouterr()
    workflow = repo / ".legion/configuration/workflow.md"

    async def check() -> None:
        async with create_connected_server_and_client_session(build(home)) as session:
            arguments = {"text": "--flag у звіті", "repo": str(repo), "override": True}
            for meta in (None, {"threadId": "other-thread"}):
                result = await session.call_tool("remember", arguments, meta=meta)
                assert result.isError
                assert any(isinstance(item, TextContent) and "(other)" in item.text for item in result.content)
                assert workflow.read_text(encoding="utf-8") == "fixture"
            result = await session.call_tool("remember", arguments, meta={"threadId": "holder-thread"})
            assert not result.isError
            assert result.structuredContent == {"status": "saved", "scope": "repo", "path": str(workflow.resolve())}
            result = await session.call_tool("remember", {"text": "Global preference", "scope": "global"}, meta={"threadId": "holder-thread"})
            assert not result.isError
            result = await session.call_tool("remember", {"text": "Team choice", "scope": "team"}, meta={"threadId": "holder-thread"})
            assert result.isError
            assert any(isinstance(item, TextContent) and "Shared mode" in item.text for item in result.content)

    notes = settings_path(home).with_name("notes.md")
    notes.write_text("", encoding="utf-8")
    anyio.run(check)
    text = workflow.read_text(encoding="utf-8")
    assert "## Overrides\n" in text
    assert text.endswith(" — --flag у звіті\n")
    assert notes.read_text(encoding="utf-8").startswith("## Working preferences and lessons\n")


@pytest.mark.integration
def test_remember_mcp_refuses_legion_home_pointing_to_legion_folder(launched: tuple[Path, Path], monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]) -> None:
    repo, home = launched
    assert run(["lease", "take"]) == 0
    capsys.readouterr()
    legion_folder = home / ".legion"
    monkeypatch.setenv("LEGION_HOME", str(legion_folder))

    async def check() -> None:
        async with create_connected_server_and_client_session(build()) as session:
            result = await session.call_tool("remember", {"text": "Lesson candidate", "scope": "knowledge", "repo": str(repo)}, meta={"threadId": "holder-thread"})
            assert result.isError
            assert any(isinstance(item, TextContent) and "LEGION_HOME points to the .legion folder" in item.text for item in result.content)

    anyio.run(check)
    assert not (legion_folder / ".legion").exists()


@pytest.mark.integration
@pytest.mark.usefixtures("private_repo")
def test_remember_keeps_existing_markdown_and_first_date(launched: tuple[Path, Path], capsys: pytest.CaptureFixture[str]) -> None:
    repo, _ = launched
    assert run(["lease", "take"]) == 0
    capsys.readouterr()
    workflow = repo / ".legion/configuration/workflow.md"
    initial = "\ufeff## Repository choices\r\n\r\n- 2001-01-01 — Old choice\r\n- Plain choice\r\n\r\n## Delivery\r\n- New choice\r\n\r\n## For every agent\r\n- Existing note\r\n"
    workflow.write_bytes(initial.encode())
    for choice in ("Old choice", "Plain choice"):
        assert run(["remember", choice, "--json"]) == 0
        assert json.loads(capsys.readouterr().out)["status"] == "skipped"
        assert workflow.read_bytes() == initial.encode()
    assert run(["remember", "New choice", "--json"]) == 0
    assert json.loads(capsys.readouterr().out)["status"] == "saved"
    before, after = initial.split("\r\n\r\n## Delivery")
    updated = workflow.read_bytes().decode()
    assert updated.startswith(before + "\r\n- ")
    assert updated.endswith(" — New choice\r\n\r\n## Delivery" + after)


@pytest.mark.integration
@pytest.mark.usefixtures("private_repo")
def test_remember_and_pack_recognize_real_headings_outside_code_blocks(launched: tuple[Path, Path], capsys: pytest.CaptureFixture[str]) -> None:
    repo, home = launched
    assert run(["lease", "take"]) == 0
    capsys.readouterr()
    workflow = repo / ".legion/configuration/workflow.md"
    example = "## Task\n\n```md\n## Overrides ###\n- Owner choice\n- Example choice\n```\n"
    heading = "## Overrides ###\n\n"
    nested = "### Detail\n- Nested choice\n"
    workflow.write_bytes((example + heading + nested).encode())
    assert run(["remember", "Owner choice", "--override", "--json"]) == 0
    assert json.loads(capsys.readouterr().out)["status"] == "saved"
    assert re.fullmatch(re.escape(example + heading) + r"- \d{4}-\d{2}-\d{2} — Owner choice\n\n" + re.escape(nested), workflow.read_text(encoding="utf-8"))

    pack = build_pack(read_pack_sources(home, repo, mode="Private"), tool="codex")
    assert "Owner choice" in pack.text
    assert "Nested choice" in pack.text


@pytest.mark.integration
def test_remember_refuses_to_create_candidates_inside_the_hub(launched: tuple[Path, Path], capsys: pytest.CaptureFixture[str]) -> None:
    _, home = launched
    assert run(["lease", "take"]) == 0
    capsys.readouterr()
    settings = settings_path(home)
    settings.write_text(json.dumps({**json.loads(settings.read_bytes()), "knowledgeEnabled": True}), encoding="utf-8")
    pointer = home / ".config/llm-wiki/config.json"
    pointer.parent.mkdir(parents=True)
    pointer.write_text('{"hub_path":"~/.legion"}', encoding="utf-8")
    assert run(["remember", "Lesson candidate", "--scope", "knowledge", "--json"]) == 1
    assert "outside the knowledge hub" in capsys.readouterr().err
    assert not (home / ".legion/knowledge-candidates.md").exists()


@pytest.mark.integration
def test_remember_global_serializes_writers_from_two_repositories(launched: tuple[Path, Path], capsys: pytest.CaptureFixture[str]) -> None:
    repo, home = launched
    other_repo = repo.parent / "other"
    other_repo.mkdir()
    git(other_repo, "init", "--quiet")
    first_launch = os.environ["LEGION_LAUNCH_ID"]
    other_launch = register_launch(home, "claude", "claude-a", repo=other_repo)
    assert run(["lease", "take"]) == 0
    write_lease(other_repo, launchId=other_launch, tool="claude", account="claude-a")
    capsys.readouterr()
    notes = settings_path(home).with_name("notes.md")
    notes.write_text("## Working preferences and lessons\n", encoding="utf-8")

    def save(folder: Path, launch: str, choice: str) -> subprocess.CompletedProcess[bytes]:
        return subprocess.run(
            [sys.executable, "-I", "-m", "legion.cli", "remember", choice, "--scope", "global", "--repo", str(folder), "--json"],
            env={**os.environ, "LEGION_LAUNCH_ID": launch},
            capture_output=True,
            check=False,
        )

    with ThreadPoolExecutor(2) as writers:
        first = writers.submit(save, repo, first_launch, "First choice")
        second = writers.submit(save, other_repo, other_launch, "Second choice")
        for result in (first.result(), second.result()):
            assert result.returncode == 0, result.stderr.decode()
            assert json.loads(result.stdout)["status"] == "saved"
    lines = notes.read_text(encoding="utf-8").splitlines()
    assert {line.split(" — ")[1] for line in lines if line.startswith("- ")} == {"First choice", "Second choice"}


@pytest.mark.integration
def test_lease_pointer_pack_holds_owner_text_hub_continuation_and_candidates_path(launched: tuple[Path, Path], monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]) -> None:
    repo, home = launched
    settings = settings_path(home)
    settings.write_text(json.dumps({**json.loads(settings.read_bytes()), "knowledgeEnabled": True}), encoding="utf-8")
    settings.with_name("notes.md").write_text("## Working preferences and lessons\n- Owner note: answer in short lines\n", encoding="utf-8")
    candidates = "- Candidate lesson: retry the flaky fixture once\n"
    (home / ".legion/knowledge-candidates.md").write_bytes(candidates.encode())
    handoff = repo / ".legion/state/handoff.md"
    preview = "é" * 8192
    pending = "\n- Unreconciled launch: dispatch-example\n"
    handoff.write_text(preview + pending, encoding="utf-8")
    hub = home / ".legion/knowledge"
    for number in range(41):
        topic = hub / "topics" / f"topic-{number:02d}"
        topic.mkdir(parents=True)
        (topic / "_index.md").write_text(f"# Topic {number:02d}\n", encoding="utf-8")

    assert run(["lease", "take"]) == 0
    pointer = capsys.readouterr().out
    match = re.search(r"read (.+?) now, in full", pointer)
    assert match is not None
    pack = Path(match.group(1)).read_text(encoding="utf-8")
    assert "Owner note: answer in short lines" in pack
    assert f"more in {hub / '_index.md'}" in pack
    assert f"Lesson candidates: {home / '.legion/knowledge-candidates.md'}" in pack
    assert candidates not in pack
    assert f"Handoff: {handoff}" in pack
    assert "Unreconciled launch" not in pack

    monkeypatch.chdir(repo)
    assert run(["takeover-brief", "--json"]) == 0
    brief = json.loads(capsys.readouterr().out)
    assert "knowledge_candidates" not in brief["files"]
    assert brief["files"]["handoff"] == {"path": str(handoff), "state": "ok", "text": preview, "truncated": True}
    assert Path(brief["files"]["handoff"]["path"]).read_text(encoding="utf-8") == preview + pending

    async def check() -> None:
        async with create_connected_server_and_client_session(build(home)) as session:
            result = await session.call_tool("takeover_brief", {}, meta={"threadId": "holder-thread"})
            assert result.structuredContent == brief

    anyio.run(check)


@pytest.mark.integration
@pytest.mark.parametrize("mode", ["Private", "Shared"])
def test_takeover_brief_parity_and_read_only(launched: tuple[Path, Path], mode: str, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]) -> None:
    repo, home = launched
    if mode == "Private":
        git(repo, "rm", "--cached", "-r", ".legion")
        git(repo / ".legion", "init", "--quiet")
        git(repo / ".legion", "add", "configuration", "scripts", "state")
    assert run(["lease", "take"]) == 0
    capsys.readouterr()
    (repo / ".legion/state/handoff.md").unlink()
    assert reserve(home, "pending", repo=repo)
    monkeypatch.chdir(repo / ".legion/configuration")
    before = snapshot(repo.parent)

    assert run(["takeover-brief", "--json"]) == 0
    brief = json.loads(capsys.readouterr().out)
    assert brief["repository"] == {"root": str(repo.resolve()), "mode": mode}
    assert brief["launch"] == {"guardian": "keeper", "account": "codex-a", "tool": "codex", "channel": "main"}
    assert brief["settings"] == {"state": "ok", "path": str(settings_path(home).resolve())}
    assert brief["accounts"]["items"] == [{"id": "claude-a", "tool": "claude"}, {"id": "codex-a", "tool": "codex"}]
    assert set(brief["files"]) == {"project", "scripts", "handoff"}
    assert brief["files"]["handoff"]["state"] == "missing"
    for name in ("project", "scripts"):
        assert brief["files"][name]["text"] == "fixture"
    assert brief["strategy"]["backlog"] == 0
    assert [row["id"] for row in brief["dispatches"]["items"]] == ["pending"]
    assert brief["limits"] == ["claude-a: unknown (tool missing)", "codex-a: unknown (tool missing)"]
    assert brief["inbox_pending"] is False

    async def check() -> None:
        async with create_connected_server_and_client_session(build(home)) as session:
            for arguments in ({}, {"repo": str(repo)}):
                result = await session.call_tool("takeover_brief", arguments, meta={"threadId": "holder-thread"})
                assert not result.isError
                assert result.structuredContent == brief

    anyio.run(check)
    assert run(["takeover-brief", "--json", "--repo", str(repo)]) == 0
    assert json.loads(capsys.readouterr().out) == brief
    assert snapshot(repo.parent) == before


@pytest.mark.integration
def test_takeover_brief_uses_shared_readers_for_linked_paths(launched: tuple[Path, Path], capsys: pytest.CaptureFixture[str]) -> None:
    _, home = launched
    assert run(["lease", "take"]) == 0
    capsys.readouterr()
    config = settings_path(home).parent
    settings_target = config.rename(home / "settings")
    make_link(config, settings_target)

    assert run(["--home", str(home), "status", "--json"]) == 0
    settings = json.loads(capsys.readouterr().out)["settings"]
    assert settings["state"] == "ok"
    assert run(["takeover-brief", "--json"]) == 0
    brief = json.loads(capsys.readouterr().out)
    assert brief["settings"] == settings
    assert brief["limits"] == ["claude-a: unknown (tool missing)", "codex-a: unknown (tool missing)"]


@pytest.mark.integration
@pytest.mark.parametrize("case", ["free", "unreadable", "other-launch", "other-thread", "no-thread", "role", "task", "no-receipt", "wrong-repo"])
def test_takeover_brief_refuses_private_context(launched: tuple[Path, Path], case: str, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]) -> None:
    repo, home = launched
    if case != "free":
        assert run(["lease", "take"]) == 0
        capsys.readouterr()
    if case == "unreadable":
        write_lease(repo).write_text("broken lease", encoding="utf-8")
    if case == "other-launch":
        monkeypatch.setenv("LEGION_LAUNCH_ID", register_launch(home, "codex", "codex-a", repo=repo))
    if case == "role":
        monkeypatch.setenv("LEGION_ROLE", "member")
    if case == "task":
        monkeypatch.setenv("LEGION_TASK", "fixture.md")
    if case == "no-receipt":
        launch_path(home, os.environ["LEGION_LAUNCH_ID"]).unlink()
    if case == "wrong-repo":
        receipt = launch_path(home, os.environ["LEGION_LAUNCH_ID"])
        receipt.write_text(json.dumps({**json.loads(receipt.read_bytes()), "repo": str(repo.parent)}), encoding="utf-8")
    refusal = {"free": "(free)", "unreadable": "(unreadable)", "role": "members", "task": "members", "no-receipt": "launch receipt", "wrong-repo": "launch receipt"}.get(case, "(other)")

    async def check() -> None:
        meta = None if case == "no-thread" else {"threadId": "other-thread" if case == "other-thread" else "holder-thread"}
        async with create_connected_server_and_client_session(build(home)) as session:
            result = await session.call_tool("takeover_brief", {"repo": str(repo)}, meta=meta)
            assert result.isError
            assert result.structuredContent is None
            assert any(isinstance(item, TextContent) and refusal in item.text for item in result.content)

    # Leave the holder thread in the server environment to exercise the missing-metadata refusal.
    anyio.run(check)
    if case == "other-thread":
        monkeypatch.setenv("CODEX_THREAD_ID", "other-thread")
    if case == "no-thread":
        monkeypatch.delenv("CODEX_THREAD_ID")
    assert run(["takeover-brief", "--json"]) == 1
    result = capsys.readouterr()
    assert result.out == ""
    assert refusal in result.err


@pytest.mark.integration
def test_takeover_brief_continuations_and_pending_inbox(launched: tuple[Path, Path], monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]) -> None:
    repo, home = launched
    root = str(repo.resolve())
    assert run(["lease", "take"]) == 0
    capsys.readouterr()
    for row in range(60):
        assert reserve(home, f"dispatch-{row:02}", repo=repo)
    new = home / ".legion/inbox" / repo_key(Path(root)) / "new"
    new.mkdir(parents=True)
    (new / "001.json").write_text('{"from":"another","text":"hello","at":"now"}', encoding="utf-8")
    (new / "002.json").write_text("malformed", encoding="utf-8")
    (new / ".ignored.json").touch()
    (new / "folder.json").mkdir()
    (new / "writing.tmp").touch()
    monkeypatch.chdir(repo / ".legion/configuration")
    before = snapshot(new.parent)
    for _ in range(2):
        assert run(["takeover-brief", "--json"]) == 0
        brief = json.loads(capsys.readouterr().out)
        assert brief["repository"]["root"] == root
        assert brief["inbox_pending"] is True
        assert brief["dispatches"]["partial"] is True
        assert brief["dispatches"]["full_read"] == "legion status --json"
        assert len(brief["dispatches"]["items"]) < 60
    assert snapshot(new.parent) == before
    assert run(["--home", str(home), "status", "--json"]) == 0
    assert len(json.loads(capsys.readouterr().out)["dispatches"]) == 60
    assert run(["--home", str(home), "inbox", "read", "--repo", root]) == 0
    inbox = capsys.readouterr()
    assert "hello" in inbox.out
    assert "skipped unreadable inbox file 002.json" in inbox.err
    assert run(["takeover-brief", "--json"]) == 0
    assert json.loads(capsys.readouterr().out)["inbox_pending"] is False


@pytest.mark.integration
def test_takeover_brief_handles_invalid_settings(launched: tuple[Path, Path], capsys: pytest.CaptureFixture[str]) -> None:
    _, home = launched
    assert run(["lease", "take"]) == 0
    capsys.readouterr()
    file = settings_path(home)
    file.write_text('{"invalid":"private setting value"}', encoding="utf-8")
    assert run(["takeover-brief", "--json"]) == 0
    output = capsys.readouterr().out
    brief = json.loads(output)
    assert "private setting value" not in output
    assert brief["settings"]["state"] == "invalid"
    assert brief["accounts"]["items"] == []
    assert brief["limits"] == []
