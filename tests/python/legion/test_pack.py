import re
import sys
from hashlib import sha256
from pathlib import Path

import pytest

from legion.core._home import repository_notes_path
from legion.core._pack import (
    ContextPack,
    build_member_pack,
    build_pack,
    read_pack_sources,
)

if sys.platform == "win32":
    import _winapi


@pytest.fixture
def sources(tmp_path: Path) -> tuple[Path, Path, Path, Path, Path]:
    home = tmp_path / "home"
    repo = tmp_path / "repo"
    notes = home / ".legion/configuration/notes.md"
    workflow = repo / ".legion/configuration/workflow.md"
    profile = home / ".legion/guardians/example/profile.md"
    for path in (notes, workflow, profile):
        path.parent.mkdir(parents=True, exist_ok=True)
    return home, repo, notes, workflow, profile


def test_private_pack_precedence(sources: tuple[Path, Path, Path, Path, Path]) -> None:
    home, repo, notes, workflow, profile = sources
    workflow.write_text("## Overrides\nRepo override\n## Repository choices\nRepo choice\n- Rules file: `AGENTS.md`\n", encoding="utf-8")
    notes.write_text("## Overrides\nGlobal override\n## Preferences\nGlobal preference\n", encoding="utf-8")
    profile.write_text("Profile tone\n", encoding="utf-8")
    (repo / "AGENTS.md").write_text("Read me separately\n", encoding="utf-8")
    handoff = repo / ".legion/state/handoff.md"
    handoff.parent.mkdir()
    handoff.write_text("Current activity\n", encoding="utf-8")

    prior_owner = {
        label: sha256(content.encode()).hexdigest()[:12]
        for label, content in {
            "global notes": "Old preference\n",
            "global overrides": "Global override\n",
            "repository overrides": "Repo override\n",
            "repository notes": "## Repository choices\nRepo choice\n- Rules file: `AGENTS.md`\n",
            "profile.md": "Profile tone\n",
        }.items()
    }
    pack = build_pack(read_pack_sources(home, repo, mode="Private", guardian="example"), tool="codex", prior_owner=prior_owner, session="Lease held", knowledge="Hub topics")

    ordered = [
        "Fixed boundaries no override can lift:",
        "The owner's own words",
        "## Owner changes",
        "Owner text changed since your last read: global notes.",
        "## Overrides",
        "Repo override",
        "Global override",
        "## Safety defaults",
        "## Owner notes",
        "Repo choice",
        "Global preference",
        "## Guardian profile",
        "Profile tone",
        "## Repository rules",
        "Read `AGENTS.md` if your tool did not load it.",
        "## State",
        f"Handoff: {handoff}",
        "Lease held",
        "Hub topics",
        "knowledge-candidates.md",
        "## Skills",
    ]
    positions = [pack.text.index(item) for item in ordered]
    assert positions == sorted(positions)
    assert "Read me separately" not in pack.text
    assert "Current activity" not in pack.text
    boundary = pack.text.splitlines()[1]
    assert all(word in boundary for word in ("secrets", "credentials", "owner-only approvals", "member never starts agents or messages the owner"))


@pytest.mark.parametrize("override_body", ["", "Team override\n- Rules file: `ignored.md`\n### Nested\nNested override\n"])
def test_shared_workflow_overrides_are_ignored_and_reported(sources: tuple[Path, Path, Path, Path, Path], override_body: str) -> None:
    home, repo, notes, workflow, _ = sources
    personal = repository_notes_path(home, repo)
    personal.parent.mkdir(parents=True)
    personal.write_text("## Overrides\nPersonal override\n## For every agent\nPersonal rule\n## Preferences\nPersonal only\n", encoding="utf-8")
    notes.write_text("## Overrides\nGlobal override\n## For every agent\nGlobal rule\n## Preferences\nGlobal only\n", encoding="utf-8")
    workflow.write_text(f"## Repository choices\nTeam choice\n## Overrides ##\n{override_body}## Task\nTeam rule\n- Rules file: `AGENTS.md`\n", encoding="utf-8")

    pack = build_pack(read_pack_sources(home, repo, mode="Shared", guardian="example"), tool="claude")

    warning = "The shared workflow has an Overrides section. Legion ignores this section. Move personal rules to your notes."
    ordered = [
        "Personal override",
        "Global override",
        "## Safety defaults",
        "Personal rule",
        "Global rule",
        "## Repository rules",
        warning,
        "Team choice",
        "Team rule",
        "Read `AGENTS.md` if your tool did not load it.",
    ]
    positions = [pack.text.index(item) for item in ordered]
    assert positions == sorted(positions)
    assert pack.text.count(warning) == 1
    assert all(line not in pack.text for line in ("Team override", "Nested override", "ignored.md"))
    assert "Personal only" in pack.text
    assert "Global only" in pack.text


def test_repository_personal_notes_win_regardless_of_dates(sources: tuple[Path, Path, Path, Path, Path]) -> None:
    home, repo, notes, workflow, _ = sources
    repo_override = "2025-01-01 — Take the train"
    global_override = "2026-01-01 — Take the bus"
    repo_preference = "2025-01-01 — Write compact reports"
    global_preference = "2026-01-01 — Write detailed reports"
    workflow.write_text(f"## Overrides\n- {repo_override}\n## For every agent\n- {repo_preference}\n", encoding="utf-8")
    notes.write_text(f"## Overrides\n- {global_override}\n## For every agent\n- {global_preference}\n", encoding="utf-8")

    pack = build_pack(read_pack_sources(home, repo, mode="Private"), tool="codex")

    header = pack.text.split("\n\n", 1)[0]
    instruction = "Repository personal notes and Overrides take precedence over their global counterparts regardless of date."
    assert instruction in header
    assert pack.text.count(instruction) == 1
    assert "A newer dated line wins only within the same source and precedence tier." in header
    positions = [pack.text.index(line) for line in (repo_override, global_override, repo_preference, global_preference)]
    assert positions == sorted(positions)


def test_pack_labels_absent_non_regular_and_invalid_utf8_sources(sources: tuple[Path, Path, Path, Path, Path]) -> None:
    home, repo, notes, workflow, _ = sources
    notes.write_bytes(b"\xff")
    workflow.mkdir()

    pack = build_pack(read_pack_sources(home, repo, mode="Private", guardian="example"), tool="codex")

    assert "notes.md (unreadable)" in pack.text
    assert "workflow.md (unreadable)" in pack.text
    assert "profile.md (missing)" in pack.text
    assert f"Handoff: {repo / '.legion/state/handoff.md'}" in pack.text
    assert pack.fingerprints == {}


def test_pack_refuses_linked_source(tmp_path: Path) -> None:
    home = tmp_path / "home"
    (home / ".legion").mkdir(parents=True)
    outside = tmp_path / "outside"
    outside.mkdir()
    (outside / "notes.md").write_text("Linked notes contents", encoding="utf-8")
    configuration = home / ".legion/configuration"
    if sys.platform == "win32":
        _winapi.CreateJunction(str(outside), str(configuration))
    else:
        configuration.symlink_to(outside, target_is_directory=True)
    try:
        pack = build_pack(read_pack_sources(home, tmp_path / "repo", mode="Private"), tool="codex")
        assert "notes.md (unreadable)" in pack.text
        assert "Linked notes contents" not in pack.text
    finally:
        if sys.platform == "win32":
            configuration.rmdir()
        else:
            configuration.unlink()


@pytest.mark.parametrize(
    ("tool", "channel", "required"),
    [
        ("claude", "telegram", ["legion-overseer", "legion-personalisation", "legion-claude", "legion-telegram"]),
        ("codex", None, ["legion-overseer", "legion-personalisation", "legion-codex"]),
        ("copilot", None, ["legion-overseer", "legion-personalisation", "legion-copilot"]),
    ],
)
def test_pack_names_skills_for_this_tool(sources: tuple[Path, Path, Path, Path, Path], tool: str, channel: str | None, required: list[str]) -> None:
    home, repo, _, _, _ = sources
    pack = build_pack(read_pack_sources(home, repo, mode="Private"), tool=tool, channel=channel, stale_skills=("0.44.1", "0.44.2"))
    skills = pack.text.split("## Skills\n", 1)[1]
    load_now = skills.splitlines()[1]
    assert re.findall(r"`(legion-[a-z]+)`", load_now) == required
    assert "even if already loaded" in load_now
    assert "`legion-knowledge`" in skills
    assert "two failed attempts" in skills
    assert "`legion-voice`" in skills
    assert "voice message" in skills
    assert "This session loaded Legion skills 0.44.1; 0.44.2 is installed. Ask the owner to restart the session." in skills


@pytest.mark.parametrize("tool", ["claude", "codex", "copilot"])
def test_member_pack_is_fixed_text_for_the_tool(tool: str) -> None:
    text = build_member_pack(tool)

    assert text.startswith("Legion context.")
    assert "member never starts agents or messages the owner" in text
    assert f"Load now: `legion-member`, `legion-{tool}`." in text
    assert all(heading not in text for heading in ("## Overrides", "## Owner notes", "## For every agent", "## Repository rules", "## State", "## Guardian profile"))
    assert "legion-knowledge" not in text
    assert text == build_member_pack(tool)


def test_agy_member_pack_is_fixed(sources: tuple[Path, Path, Path, Path, Path]) -> None:
    text = build_member_pack("agy", worker_only=True)
    assert text == build_member_pack("agy", worker_only=True)
    assert "member never starts agents or messages the owner" in text
    for rule in ("read-only", "repository rules", "checkout", "inbox", "commands", "edit", "Markdown", "blocked"):
        assert rule in text
    assert all(word not in text for word in ("Load now", "legion-", "Write the report", "## Skills"))
    home, repo, *_ = sources
    with pytest.raises(ValueError, match="valid tool"):
        build_pack(read_pack_sources(home, repo, mode="Private"), tool="agy")


def test_member_pack_refuses_an_unknown_tool() -> None:
    with pytest.raises(ValueError, match="valid tool"):
        build_member_pack("other")


def test_pack_size_counts_utf8_bytes_and_warns_without_trimming(sources: tuple[Path, Path, Path, Path, Path]) -> None:
    home, repo, notes, workflow, profile = sources
    for path in (notes, workflow, profile):
        path.write_text("abc", encoding="utf-8")

    def render() -> ContextPack:
        return build_pack(read_pack_sources(home, repo, mode="Private", guardian="example"), tool="codex")

    baseline = render()
    extra = 48 * 1024 - len(baseline.text.encode("utf-8"))
    payload = "abc" + "é" * (extra // 2) + "a" * (extra % 2)
    notes.write_text(payload, encoding="utf-8")
    exact = render()
    assert len(exact.text.encode("utf-8")) == 48 * 1024
    assert exact.size_warning is None

    notes.write_text(payload + "é", encoding="utf-8")
    over = render()
    assert payload + "é" in over.text
    assert over.size_warning is not None
    assert over.text.endswith(over.size_warning + "\n")
    assert "48 KiB (~12k tokens per read)" in over.size_warning
    assert over.size_warning.count("notes.md") == 1
    assert set(re.findall(r"\b[\w-]+\.md\b", over.size_warning)) == {"notes.md", "profile.md", "workflow.md"}


def test_fingerprints_normalize_endings_and_track_each_owner_part(sources: tuple[Path, Path, Path, Path, Path]) -> None:
    home, repo, notes, workflow, profile = sources
    notes.write_bytes(b"## Overrides\r\npriority\r\n## Preferences\r\npreference\r\n")
    workflow.write_bytes(b"Team rules\r\n")
    profile.write_bytes(b"abc")
    original = build_pack(read_pack_sources(home, repo, mode="Shared", guardian="example"), tool="codex")
    assert original.fingerprints["profile.md"] == "ba7816bf8f01"
    assert set(original.fingerprints) == {"global overrides", "global notes", "profile.md", "workflow.md"}

    notes.write_bytes(notes.read_bytes().replace(b"\r\n", b"\n"))
    workflow.write_bytes(b"Team rules\n")
    normalized = build_pack(read_pack_sources(home, repo, mode="Shared", guardian="example"), tool="codex")
    assert normalized.fingerprints == original.fingerprints

    notes.write_bytes(notes.read_bytes().replace(b"priority", b"new priority"))
    edited = build_pack(read_pack_sources(home, repo, mode="Shared", guardian="example"), tool="codex")
    assert edited.fingerprints.keys() == original.fingerprints.keys()
    assert {key for key, digest in edited.fingerprints.items() if digest != original.fingerprints[key]} == {"global overrides"}


def test_pack_checks_guardian_id_before_path_use(sources: tuple[Path, Path, Path, Path, Path]) -> None:
    home, repo, _, _, _ = sources
    with pytest.raises(ValueError, match="Guardian id"):
        read_pack_sources(home, repo, mode="Private", guardian="../example")
