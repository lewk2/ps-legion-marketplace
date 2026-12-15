import re
import shutil
import subprocess
from pathlib import Path
from typing import get_args

import pytest
from click.testing import CliRunner
from conftest import REPO

from legion.cli import main
from legion.core._plugin import packaged_skills
from legion.core._strategy_models import MilestoneStage

SKILLS = REPO / "plugins/legion/skills"


def read(relative: str) -> str:
    return (SKILLS / relative).read_text(encoding="utf-8")


def test_reference_lists_bundled_skills() -> None:
    reference = (REPO / "docs/reference.md").read_text(encoding="utf-8")
    section = reference.split("## Skills\n", 1)[1].split("\n## ", 1)[0]
    listed = set(re.findall(r"`(legion-[a-z][a-z0-9-]*)`", section))
    cli_skills = {path.name for path in packaged_skills(SKILLS.parent).values()}
    other_skills = {path.parent.name for path in SKILLS.glob("*/SKILL.md") if not path.with_name("tool.json").is_file()}
    assert listed == cli_skills | other_skills


def test_teams_skill_guides_private_setup_and_confirmed_replies() -> None:
    skill = read("legion-teams/SKILL.md")
    for reference in ("install", "connect", "send"):
        assert f"(references/{reference}.md)" in skill
    install = read("legion-teams/references/install.md")
    for phrase in (
        "owner approves",
        "Teams-managed bots",
        "public preview",
        "admin consent",
        "App validation",
        "Permissions needed. Ask your IT admin",
        "Teams on the web",
        "awaiting live verification",
        "legion account add claude",
        "Organization settings → Claude Code → Channels",
        "channelsEnabled: true",
        "allowedChannelPlugins",
        '"marketplace":"ps-legion-marketplace","plugin":"legion"',
        "replaces the default",
        '"marketplace": "claude-plugins-official"',
        "Restart the Claude session after changing the policy.",
        "channels not enabled by org policy",
        "is not on the approved channels allowlist",
        "not on your org's approved channels list",
    ):
        assert phrase in install
    connect = read("legion-teams/references/connect.md")
    for phrase in (
        "Never paste the secret into the ID prompts",
        "hidden **Teams client secret** prompt",
        "re-pair while the Guardian is stopped",
        "legion channel check --kind teams --account <account>",
        "Claude's MCP log for the Legion Teams server",
        "Channel notifications registered",
        "replies still send, but incoming DMs are lost",
        "2025-11-25",
        "idle",
    ):
        assert phrase in connect
    send = read("legion-teams/references/send.md")
    for phrase in (
        "legion teams send --channel <id>",
        "standard input",
        "after Teams confirms",
        "active Claude or Codex Guardian",
        "`reply` tool",
        "inbox",
        "before the first DM",
    ):
        assert phrase in send
    assert "--target" not in send


def test_milestone_flow_matches_model_stages() -> None:
    flow = read("legion-overseer/references/milestone-flow.md")
    table = flow.split("\n| Stage |", 1)[1].split("\n\n", 1)[0]
    stages = {row.split("|")[1].strip() for row in table.splitlines()[2:]}
    assert stages == set(get_args(MilestoneStage))


def test_strategy_handoff_has_one_position_source(tmp_path: Path) -> None:
    git = shutil.which("git")
    assert git is not None
    subprocess.run([git, "init", "--quiet", str(tmp_path)], check=True)
    for key, value in (("user.name", "Fixture Owner"), ("user.email", "fixture@example.invalid")):
        subprocess.run([git, "-C", str(tmp_path), "config", key, value], check=True)
    (tmp_path / "AGENTS.md").write_text("# Fixture rules\n", encoding="utf-8")
    subprocess.run([git, "-C", str(tmp_path), "add", "AGENTS.md"], check=True)
    subprocess.run([git, "-C", str(tmp_path), "commit", "--quiet", "-m", "Seed rules"], check=True)
    result = CliRunner().invoke(main, ["repository", "setup", "--repo", str(tmp_path), "--mode", "shared"])
    assert result.exit_code == 0, result.output

    handoff = (tmp_path / ".legion/state/handoff.md").read_text(encoding="utf-8")
    assert re.findall(r"^## (.+)$", handoff, re.MULTILINE) == ["Branch", "State", "Legion running", "Next action", "Open decisions", "Recent evidence"]
    assert "## State\nActivity: none\n" in handoff
    assert "Milestone stage:" not in handoff
    assert "base commit" in handoff
    takeover = read("legion-overseer/references/takeover.md")
    assert "Activity: reviewing reports" in takeover
    assert "leave the milestone’s stored stage untouched" in takeover
    assert "handoff-template.md" in takeover
    assert "roadmap.md#report-status" in takeover
    roadmap = read("legion-overseer/references/roadmap.md")
    assert "item statuses" in roadmap.lower()
    assert "waitingOn" in roadmap
    for guidance in (takeover, roadmap, read("legion-overseer/references/setup.md"), (REPO / "docs/reference.md").read_text(encoding="utf-8")):
        assert all(stale not in guidance for stale in ("Goal and milestone;", "Current task;", "Postponed", ".legion/state/roadmap/"))


def test_member_report_starts_with_factual_summary() -> None:
    report = read("legion-member/references/report-format.md")
    assert "```markdown\n## Summary\n" in report
    assert "one or two factual lines" in report
    prompts = SKILLS / "legion-overseer/references/prompts"
    assert {p.name for p in prompts.glob("*.md") if "## Summary" in p.read_text(encoding="utf-8")} == {"judge.md"}


def test_judge_summary_and_body_require_matching_verdict() -> None:
    judge = read("legion-overseer/references/prompts/judge.md")
    assert "write exactly `Decision: accepted` or `Decision: not accepted` on line one" in judge
    assert "finish with the same decision" in judge
    flow = read("legion-overseer/references/milestone-flow.md")
    assert "If the Summary decision disagrees with the body's final verdict, treat the result as not accepted and run the Judge again." in flow


@pytest.mark.parametrize(
    "file",
    [
        *sorted(SKILLS.rglob("*.md")),
        REPO / "README.md",
        REPO / "DESIGN.md",
        REPO / "AI.md",
        REPO / "docs/reference.md",
        REPO / "docs/remote-windows.md",
        REPO / "docs/remote-linux.md",
        REPO / "docs/remote-macos.md",
    ],
    ids=lambda path: path.relative_to(REPO).as_posix(),
)
def test_local_markdown_links_resolve(file: Path) -> None:
    for link in re.findall(r"\[[^\]]+\]\(([^)]+)\)", file.read_text(encoding="utf-8")):
        target = link.split("#", 1)[0]
        if target and not re.match(r"https?://", target, re.IGNORECASE):
            assert (file.parent / target).exists(), target


@pytest.mark.parametrize("skill", ["personalisation", "overseer", "knowledge", "member"])
def test_skill_stops_when_a_required_skill_is_missing(skill: str) -> None:
    content = "\n".join(file.read_text(encoding="utf-8") for file in (SKILLS / f"legion-{skill}").rglob("*.md"))
    assert re.search(r"stop[^\n]*(missing|does not exist)|missing[^\n]*stop", content, re.IGNORECASE)


@pytest.mark.parametrize("tool", ["claude", "codex", "copilot"])
def test_tool_skills_keep_owner_approval_and_resume_constraints(tool: str) -> None:
    folder = f"legion-{tool}/references"
    accounts = read(f"{folder}/accounts.md")
    run = read(f"{folder}/run.md")
    install = read(f"{folder}/install.md")
    assert re.search(r"owner.*log in|owner.*login", accounts, re.IGNORECASE)
    assert re.search(r"same account and worktree", run, re.IGNORECASE)
    assert "--yes" in install
    if tool != "copilot":
        assert "SHA-256" in install
        assert re.search(r"vendor|checksum|integrity", install, re.IGNORECASE)
    assert "dispatch with `request.mode` set to `review`" in run
    assert "legion wait <id>" in run
    assert "reviews.md#frozen-review-route" in run


def test_frozen_review_route() -> None:
    reviews = read("legion-overseer/references/reviews.md")
    for phrase in ("git worktree add --detach", "git status --porcelain", "git rev-parse HEAD", "Discard the result", "permits the tracked checks named in the brief"):
        assert phrase in reviews
    assert "reviews.md#frozen-review-route" in read("legion-overseer/references/milestone-flow.md")


def test_foundry_limits() -> None:
    accounts = read("legion-copilot/references/accounts.md")
    for phrase in ("fixed bearer token", "does not refresh", "legion run --account <id> -- --resume"):
        assert phrase in accounts
    assert "not yet proven against Foundry" in read("legion-codex/references/accounts.md")


def test_knowledge_installation_needs_owner_approval() -> None:
    knowledge = read("legion-knowledge/references/llm-wiki-setup.md")
    assert "never run" in knowledge
    assert "only when" in knowledge
    assert "A summoned unit cannot summon" in read("legion-member/SKILL.md")


def test_overseer_routes_updates_to_the_owners_terminal() -> None:
    overseer = read("legion-overseer/SKILL.md")
    assert "Save your work, close Legion, run `legion update` in a terminal, check its result, then run `legion` in your repository." in overseer


def test_overseer_default_routing_and_reviewer_independence() -> None:
    task = read("legion-overseer/references/task-loop.md")
    routing = re.search(r"(?s)## Default routing.*?## First legion dispatch", task)
    assert routing
    for phrase in (
        "reviewer is never the author",
        "another provider",
        "task tier, capacity and cost",
        "not provider-independent",
        "no distinct account",
        "Owner notes win for the roles they name",
    ):
        assert phrase.lower() in routing[0].lower()
    reviews = read("legion-overseer/references/reviews.md").lower()
    assert "settle only the roles they name" in reviews
    assert "without preferences" not in reviews
    assert "always distinct" in reviews
    for file in ("SKILL.md", "references/reviews.md", "references/task-loop.md"):
        content = read(f"legion-overseer/{file}")
        assert "default routing" in content, file
        assert not re.search(r"spread (work|reviews)|prefer cheaper accounts|choose a different tool/provider", content, re.IGNORECASE), file


def test_repository_setup_requires_evidence_for_its_mode() -> None:
    setup = read("legion-overseer/references/setup.md")
    assert "legion repository setup --repo <repo> [--mode shared] [--gate" in setup
    layout = read("legion-overseer/references/layout.md")
    for content in (layout, setup):
        assert re.search(r"\.legion/\.git` folder or file means Private", content, re.IGNORECASE)
        assert "git ls-files .legion" in content
        assert re.search(r"otherwise.*tracked.*Shared|otherwise.*git ls-files \.legion.*tracked.*Shared", content, re.IGNORECASE)
    for content in (layout, setup):
        assert re.search(r"If neither.*setup is not finished: ask the owner the setup choice again, with Private as the default, and complete it", content, re.IGNORECASE)
        assert "Otherwise the layout is Shared" not in content


def test_private_worktrees_copy_configuration_and_scripts_before_dispatch() -> None:
    assert "legion repository setup --repo <repo>" in read("legion-overseer/references/setup.md")
    lanes = read("legion-overseer/references/lanes.md")
    assert "a new lane or review worktree has no `.legion/`" in lanes
    assert re.search(r"Before dispatch.*copies.*\.legion/configuration/.*\.legion/scripts/.*main tree.*same paths in the worktree", lanes, re.IGNORECASE)
    assert "The copies are for the overseer's own gate runs in that worktree, not for members" in lanes
    assert "Shared mode needs no copy" in lanes
    assert re.search(r"shares `info/exclude`.*copies and scratch ignored", lanes, re.IGNORECASE)
    for file in ("reviews.md", "task-loop.md"):
        assert re.search(r"Before dispatch.*configuration and scripts.*\[lanes.md\]\(lanes.md\).*Private copies.*overseer's own gate runs", read(f"legion-overseer/references/{file}"), re.IGNORECASE)
    task = read("legion-member/references/task.md")
    assert "read-only copies" not in task
    assert "In Private mode members receive no `.legion/` files" in task
    assert "In Shared mode the tracked `.legion/` files come with the commit" in task
    assert "members receive no `.legion/` files" in lanes
    assert "Never attach private gate scripts" in read("legion-overseer/references/task-loop.md")
    assert "permits the tracked checks named in the brief" in read("legion-overseer/references/reviews.md")
    assert "Run the check command in the brief and name it in the report" in task
    assert "indexed gate scripts stay with the overseer" in task
    assert "tracked command" in read("legion-overseer/references/task-loop.md")
    assert re.search(r"script or rule needs changing, stop and report.*main tree", task, re.IGNORECASE)


def test_pending_result_rule_keeps_the_session_responsive() -> None:
    rule = read("legion-overseer/references/pending-results.md")
    assert "references/pending-results.md" in read("legion-overseer/SKILL.md")
    for file in ("task-loop.md", "takeover.md", "communication.md"):
        assert "pending-results.md" in read(f"legion-overseer/references/{file}"), file
    for phrase in (
        "background worker",
        "hosted CI",
        "external job",
        "Next action",
        "owner decision",
        "technical blocker",
        "connected channel",
        "investigat",
        "approval",
        "lease",
        "session itself is ending",
        "tool skill named in your overseer context pack",
        "without pushing",
    ):
        assert phrase.lower() in rule.lower()
    assert "report to the overseer" in rule
    assert "run guide" in rule
    assert "legion-codex/references/run.md#keep-the-session-responsive" in read("legion-copilot/references/run.md")
    codex = read("legion-codex/references/run.md").lower()
    for phrase in ("within about 60 seconds", "repository inbox", "answer the owner", "Before waiting, tell the owner"):
        assert phrase.lower() in codex
    assert "unless a background command is running that will notify" in read("legion-claude/references/run.md").lower()


def test_lanes_limit_full_suites_and_use_numbered_scratch() -> None:
    lanes = read("legion-overseer/references/lanes.md")
    assert "allow two lanes to run the full test suite at once" in lanes
    assert ".legion/temp/t<N>" in lanes
    for file in sorted((SKILLS / "legion-overseer").rglob("*.md")):
        assert "floor-<n>" not in file.read_text(encoding="utf-8"), file.name


def test_every_dispatch_starts_with_one_checklist_and_a_routing_line() -> None:
    task = read("legion-overseer/references/task-loop.md")
    checklist = re.search(r"(?s)## Dispatch checklist.*?\n## ", task)
    assert checklist
    for phrase in (
        "legion limits --id <id>",
        "owner notes",
        "model tiers",
        "routing line",
        "handoff row",
        "dispatch message",
        "percent left",
        "column header",
        "clear quota error from the account establishes exhaustion",
    ):
        assert phrase in checklist[0], phrase
    for tier in ("light", "fast", "working", "strong", "frontier", "on every provider"):
        assert tier in task.lower(), tier
    assert "task-loop.md#dispatch-checklist" in read("legion-overseer/SKILL.md")
    assert "task-loop.md#dispatch-checklist" in read("legion-overseer/references/reviews.md")
    assert "#dispatch-checklist" in task


def test_task_prompt_has_a_docs_scope_slot() -> None:
    prompt = read("legion-overseer/references/prompts/task.md")
    assert "**Docs in scope** {DOCS}" in prompt
    assert "[task loop, step 1](../task-loop.md)" in prompt


def test_overseer_saves_shaped_owner_intent_in_the_add_call() -> None:
    tools = read("legion-overseer/references/read-tools.md")
    assert "Pass `intent` in the add call" in tools
    assert "preserves the owner's meaning and scope" in tools
    for relative in ("SKILL.md", "references/roadmap.md"):
        assert "read-tools.md#owner-intent" in read(f"legion-overseer/{relative}")
    dissent = read("legion-overseer/references/communication.md")
    assert "[backlog intake](roadmap.md#intake-and-planning-alignment)" in dissent


def test_planning_and_close_out_use_the_shared_backlog_sweep() -> None:
    roadmap = read("legion-overseer/references/roadmap.md")
    point_a = next(line for line in roadmap.splitlines() if line.startswith("- **Point A,"))
    close_out = next(line for line in roadmap.splitlines() if line.startswith("At close-out,"))
    assert "](#backlog-sweep)" in point_a
    assert "](#backlog-sweep)" in close_out
    sweep = roadmap.split("## Backlog sweep\n", 1)[1].split("\n## ", 1)[0]
    assert "(prompts/backlog-sweep.md)" in sweep
    flow = read("legion-overseer/references/milestone-flow.md")
    close_out_row = next(line for line in flow.splitlines() if line.startswith("| Close-out |"))
    assert "](roadmap.md#backlog-sweep)" in close_out_row
    assert "roadmap.md#pick-up-and-extract-scope" not in close_out_row


def test_overseer_skill_states_goals_and_exceptions() -> None:
    skill = read("legion-overseer/SKILL.md")
    for phrase in ("saving the owner's time", "never sit idle", "ruling", "read-only light", "numbered", "references/forge.md", "references/playground.md"):
        assert phrase.lower() in skill.lower(), phrase
    review = read("legion-overseer/references/reviews.md").lower()
    for phrase in ("batched", "second round", "never re-review", "base commit"):
        assert phrase in review, phrase
    assert "recheck the test first" in read("legion-overseer/references/prompts/investigation.md")
    assert "hand-built" in read("legion-overseer/references/prompts/review.md")
    assert "boundary" in read("legion-overseer/references/prompts/review.md")
    assert "report file" in read("legion-overseer/references/communication.md")


def test_forge_reference_covers_every_forge_and_the_draft_flow() -> None:
    forge = read("legion-overseer/references/forge.md")
    for phrase in (
        "gh pr create --draft",
        "glab mr create --draft",
        "az repos pr create --draft true",
        "gh pr edit",
        "glab mr update",
        "az repos pr update",
        "gh pr ready",
        "az repos pr update --id <pr> --draft false",
        "--allow-empty",
        "never a push",
        "legion check push",
        "tell the owner once",
    ):
        assert phrase in forge, phrase


def test_playground_reference_keeps_the_judge_apart_from_the_overseer() -> None:
    playground = read("legion-overseer/references/playground.md")
    for phrase in ("light-tier judge", "never the judge", "leak scan", "deterministic test first", "only on the owner's word", "scripts/index.md"):
        assert phrase in playground, phrase


FINALISATION = (REPO / "docs/knowledge-sources/legion-baseline/methods/milestone-finalisation.md").read_text(encoding="utf-8")


def finalisation_section(name: str) -> str:
    match = re.search(rf"^## (?:\d\. )?{name}\n.*?(?=^## |\Z)", FINALISATION, re.DOTALL | re.MULTILINE)
    assert match
    return match.group(0).rstrip()


@pytest.mark.parametrize(
    ("prompt", "stages"),
    [("rethink", ["Inquisition", "Synthesis"]), ("simplify", ["Synthesis", "Purification"]), ("judge", ["Judgment"])],
)
def test_finalisation_prompts_carry_their_stage_sections_verbatim(prompt: str, stages: list[str]) -> None:
    text = read(f"legion-overseer/references/prompts/{prompt}.md")
    for stage in stages:
        assert finalisation_section(stage) in text


def test_finalisation_prompts_share_the_methodology_kiss_rules() -> None:
    flow = read("legion-overseer/references/milestone-flow.md")
    assert "Prepend these rules to each closing prompt (Rethink, Simplify and Judge)" in flow
    for rule in (
        "A stage may conclude no change is needed.",
        "Never change things just to show a stage ran.",
        "Match depth to size, complexity and risk.",
        "Stop when the acceptance criteria are met.",
    ):
        assert flow.count(rule) == 1


KNOWLEDGE_GATE = "LEGION KNOWLEDGE GATE - Reflect"
WAITING_GATE = "STOPPED - WAITING FOR YOU"


def test_finalisation_method_ends_with_reflection() -> None:
    assert "Implementation -> Inquisition -> Synthesis -> Purification -> Judgment -> Reflection" in FINALISATION
    reflection = finalisation_section("Reflection")
    for idea in ("transfer test", "Nothing worth keeping", "New lesson", "Update of an existing lesson", "Contradiction with a recorded lesson", KNOWLEDGE_GATE, "owner's yes", "llm-wiki"):
        assert idea in reflection, idea
    assert "| Reflection |" in FINALISATION
    assert "Extract genuinely reusable engineering knowledge" not in FINALISATION


def test_overseer_closes_a_milestone_with_reflect_after_the_judge() -> None:
    flow = read("legion-overseer/references/milestone-flow.md")
    states = re.findall(r"^\| (Judge|Reflect|Close-out) \|", flow, re.MULTILINE)
    assert states == ["Judge", "Reflect", "Close-out"]
    reflect = next(line for line in flow.splitlines() if line.startswith("| Reflect |"))
    for phrase in ("communication.md#knowledge-gate", "llm-wiki", "owner's yes", "nothing worth keeping"):
        assert phrase in reflect, phrase
    assert "knowledge off; no lesson proposed" in reflect
    assert "consult.md" not in reflect
    assert "no-plugin.md" not in reflect
    assert "closing stages (Rethink, Simplify, Judge, Reflect)" in flow
    assert "Rethink, Simplify, Judge, Reflect and close-out" in read("legion-overseer/SKILL.md")


def test_reflect_has_one_entry_point_into_the_hub() -> None:
    overseer = read("legion-overseer/SKILL.md")
    consult_line = next(line for line in overseer.splitlines() if line.startswith("4. Consult `legion-knowledge`"))
    assert "and at Reflect" not in consult_line
    assert "Reflect uses only its own row in [milestone-flow.md]" in consult_line
    knowledge = read("legion-knowledge/SKILL.md")
    assert knowledge.count("Reflect") == 1
    assert "milestone closes" not in knowledge


def test_the_knowledge_gate_layout_has_one_home() -> None:
    homes = [path.relative_to(SKILLS).as_posix() for path in SKILLS.glob("legion-*/**/*.md") if "/baseline/" not in path.as_posix() and KNOWLEDGE_GATE in path.read_text(encoding="utf-8")]
    assert homes == ["legion-overseer/references/communication.md"]
    communication = read("legion-overseer/references/communication.md")
    assert '<a id="knowledge-gate"></a>' in communication
    for label in ("**Verdict**", "**What we learned**", "**What changes**", "**Why keep it**"):
        assert label in communication, label


def test_the_waiting_gate_layout_has_one_home() -> None:
    homes = [path.relative_to(SKILLS).as_posix() for path in SKILLS.glob("legion-*/**/*.md") if "/baseline/" not in path.as_posix() and WAITING_GATE in path.read_text(encoding="utf-8")]
    assert homes == ["legion-overseer/references/communication.md"]
    assert '<a id="waiting-gate"></a>' in read("legion-overseer/references/communication.md")
    assert "communication.md#waiting-gate" in read("legion-overseer/SKILL.md")


def test_knowledge_filing_points_to_reflect() -> None:
    knowledge = read("legion-knowledge/SKILL.md")
    assert "File at milestone close-out" not in knowledge
    assert "milestone-flow.md#reflect" in knowledge
    assert "milestone close-out" not in read("legion-knowledge/references/file.md")


def test_maintainers_carry_a_method_change_to_skills_by_intent() -> None:
    procedure = (REPO / "docs/knowledge-sources/legion-baseline/README.md").read_text(encoding="utf-8")
    section = procedure.split("## Change a method\n", 1)[1]
    for idea in ("does this still serve the intent?", "never pasted", "enactment"):
        assert idea in section, idea


VOICE_FILES = (
    "legion-personalisation/SKILL.md",
    "legion-overseer/SKILL.md",
    "legion-overseer/references/communication.md",
    "legion-overseer/references/terms.md",
    "legion-telegram/references/formats.md",
    "legion-telegram/references/send.md",
    "legion-voice/SKILL.md",
)


def test_owner_messages_follow_the_guardians_profile() -> None:
    personalisation = read("legion-personalisation/SKILL.md")
    for rule in (
        "Read the Guardian's profile with the notes, before the first acknowledgement.",
        "Every owner-facing message follows it on the console and every channel.",
        "Never show the profile path to the owner.",
        'In a "No Guardian" session',
        "awake Guardian's `profile.md`",
    ):
        assert rule in personalisation, rule
    assert "Follow the context pack for owner notes, routing lines, the Guardian's profile" in read("legion-overseer/SKILL.md")
    overseer = read("legion-overseer/SKILL.md")
    assert "When the owner tells you a file changed, refresh the pack with a repeat lease take." in overseer
    assert "legion-overseer/SKILL.md#follow-pack" in personalisation
    assert "legion-overseer/SKILL.md#follow-pack" in read("legion-personalisation/references/fields.md")
    for stale in ("Read it again at each dispatch", "again at each dispatch, member resume"):
        assert stale not in personalisation
    for file in VOICE_FILES:
        text = read(file)
        assert "profile" in text, file
        for stale in (
            "notes set the tone",
            "tone and format in the owner's notes",
            "owner's stated tone",
            "owner's tone",
            "notes select plain text",
            "owner's chosen format",
            "notes ask for that style",
            "notes say to",
            "choices in their notes",
            "allowed by the notes",
        ):
            assert stale not in text, (file, stale)
    template = read("legion-personalisation/references/notes-template.md")
    assert "## Communication" not in template
    assert "## Notifications and channel preferences" in template


def test_terms_keep_guardian_for_the_persona_only() -> None:
    terms = read("legion-overseer/references/terms.md")
    assert "summon a guardian" not in terms
    assert "| minion |" in terms
    assert "Floor Guardian" in terms
    assert "palantir" in terms
    assert "Albedo, overseer of the guardians" in terms
