import re
from collections.abc import Iterator
from html import unescape
from pathlib import Path, PureWindowsPath
from typing import NamedTuple, get_args
from urllib.parse import unquote, urlsplit

import pytest
from app_fakes import make_link
from conftest import REPO

from legion.core._home import is_under, resolve_directory, same_path
from legion.core._plugin import packaged_skills
from legion.core._strategy_models import MilestoneStage
from legion.core._text import markdown_headings, outside_fences

SKILLS = REPO / "plugins/legion/skills"
SKILL_MARKDOWN = sorted(SKILLS.rglob("*.md"))
REPOSITORY_BLOB_URL = "https://github.com/BlackGad/ps-legion-marketplace/blob/main/"
OWNED = (
    "legion-personalisation/SKILL.md",
    "legion-personalisation/references/create.md",
    "legion-personalisation/references/fields.md",
    "legion-personalisation/references/launcher.md",
    "legion-claude/references/accounts.md",
    "legion-codex/references/accounts.md",
    "legion-copilot/references/accounts.md",
    "legion-claude/SKILL.md",
    "legion-codex/SKILL.md",
    "legion-copilot/SKILL.md",
    "legion-overseer/references/setup.md",
    "legion-telegram/references/connect.md",
    "legion-telegram/references/install.md",
    "legion-teams/references/install.md",
    "legion-overseer/references/communication.md",
)

# Recognize single-line inline links (including images), reference definitions and code spans.
CODE_SPAN = r"(?<!\x60)(\x60+)(?!\x60).*?(?<!\x60)\1(?!\x60)"
DESTINATION = r"<([^>]+)>|((?:[^\s()<>]|\([^()\s]*\))+)"
INLINE_LINK = re.compile(rf"{CODE_SPAN}|(?<!\\)\[[^\]]+\]\(\s*(?:{DESTINATION})(?:\s+[^)]*)?\s*\)")
REFERENCE_LINK = re.compile(rf"^ {{0,3}}\[[^\]]+\]:[ \t]*(?:{DESTINATION})")
HTML_ANCHOR = re.compile(r"""<(?:[a-z][\w-]*\b[^>]*?\sid|a\b[^>]*?\sname)\s*=\s*(?:"([^"]+)"|'([^']+)'|([^\s>]+))""", re.IGNORECASE)
LITERAL_SKILL_PATH = re.compile(r"(?<![\w.-])legion-[\w-]+[/\\][\w./\\%-]*", re.IGNORECASE)


class LocalLink(NamedTuple):
    line: int
    raw: str
    path: str
    fragment: str
    repository_url: bool = False


def local_links(source: Path, *, include_repository_urls: bool = False) -> Iterator[LocalLink]:
    for index, line in outside_fences(source.read_text(encoding="utf-8").splitlines()).items():
        reference = REFERENCE_LINK.match(line)
        targets = [reference[1] or reference[2]] if reference else [match[2] or match[3] for match in INLINE_LINK.finditer(line) if not match[1]]
        for raw in targets:
            if include_repository_urls and raw.startswith(REPOSITORY_BLOB_URL):
                url = urlsplit(raw.removeprefix(REPOSITORY_BLOB_URL))
                yield LocalLink(index + 1, raw, unquote(url.path), unquote(url.fragment), repository_url=True)
                continue
            # urlsplit treats a Windows drive letter as a URL scheme.
            drive = raw[:2] if re.match(r"^[a-z]:", raw, re.IGNORECASE) else ""
            url = urlsplit(raw.removeprefix(drive))
            if not drive and url.scheme != "file" and (url.scheme or url.netloc):
                continue
            yield LocalLink(index + 1, raw, drive + unquote(url.path), unquote(url.fragment))


def markdown_anchors(target: Path) -> set[str]:
    visible = outside_fences(target.read_text(encoding="utf-8").splitlines())
    ids = {unescape(match[1] or match[2] or match[3]) for line in visible.values() for match in HTML_ANCHOR.finditer(re.sub(CODE_SPAN, "", line))}
    headings: set[str] = set()
    for _, title in markdown_headings(visible).values():
        rendered = re.sub(rf"{CODE_SPAN}|\[([^\]]+)\]\([^)]*\)|<[^>]+>", lambda match: match[0] if match[1] else match[2] or "", title)
        slug = re.sub(r"[^\w -]", "", unescape(rendered).lower()).replace(" ", "-")
        anchor = slug
        suffix = 1
        while anchor in headings:
            anchor = f"{slug}-{suffix}"
            suffix += 1
        headings.add(anchor)
    return ids | headings


def link_location(source: Path, link: LocalLink) -> str:
    path = source.relative_to(REPO) if source.is_relative_to(REPO) else source
    return f"{path.as_posix()}:{link.line}: {link.raw}"


def assert_local_link_targets(source: Path) -> None:
    for link in local_links(source, include_repository_urls=True):
        location = link_location(source, link)
        if link.repository_url:
            target = REPO / link.path
            assert is_under(target, REPO), f"{location}: target leaves checkout"
            assert is_under(target.resolve(), REPO), f"{location}: target leaves checkout"
        else:
            target = source.parent / link.path if link.path else source
        assert target.exists(), f"{location}: missing target"
        if link.fragment:
            assert target.is_file(), f"{location}: fragment requires a file"
            assert target.suffix.lower() in (".md", ".html"), f"{location}: fragment requires Markdown or HTML"
            assert link.fragment in markdown_anchors(target), f"{location}: missing fragment"


def assert_packaged_skill_links(source: Path, plugin: Path) -> None:
    root = resolve_directory(plugin)
    for link in local_links(source):
        location = link_location(source, link)
        assert not PureWindowsPath(link.path).anchor, f"{location}: absolute filesystem link"
        assert not link.raw.lower().startswith("file:"), f"{location}: absolute filesystem link"
        target = source.parent / link.path if link.path else source
        assert is_under(target, plugin, allow_equal=True), f"{location}: target leaves plugin"
        # Resolve the original path so that a redirect followed by ".." stays visible.
        assert is_under(target.resolve(), root, allow_equal=True), f"{location}: target leaves plugin"


def read(relative: str) -> str:
    return (SKILLS / relative).read_text(encoding="utf-8")


def test_personalisation_and_launcher_rules() -> None:
    create = read("legion-personalisation/references/create.md")
    assert "Preview `legion account add <tool> [<id>]`" in create
    assert "Use `legion setup` for whole-home repairs" in create
    assert "For `install failed` or `installed: open a new terminal`" not in create
    assert not re.search(r"\birm\b", "\n".join(map(read, OWNED)), re.IGNORECASE)
    personalisation = read("legion-personalisation/SKILL.md")
    assert "[launcher guide](references/launcher.md)" in personalisation
    assert personalisation.count("references/launcher.md") == 1
    launcher = read("legion-personalisation/references/launcher.md")
    assert "use `legion <verb>`" in launcher
    assert "finish setup first" in launcher
    for rule in (
        "exactly one question per message",
        "Save preferences, rulings and lessons that must persist in shared legion files",
        "independent channels with the same priority",
        "first acknowledge it there at once",
    ):
        assert rule in personalisation
    overseer = read("legion-overseer/SKILL.md")
    assert "will not respond for a while" in overseer
    assert "Keep the main session responsive" in overseer
    assert "Only the owner logs in" in read("legion-personalisation/references/fields.md")
    for tool in ("claude", "codex", "copilot"):
        assert "## Foundry agent" in read(f"legion-{tool}/references/accounts.md")


def test_setup_request_routes_before_the_orchestrated_repo_guard() -> None:
    overseer = read("legion-overseer/SKILL.md")
    setup_route = overseer.index("goes straight to [setup.md](references/setup.md), in any repository")
    assert setup_route < overseer.index("activate only on the owner's request in an orchestrated repo")
    assert "Member mode disables this skill" in overseer


def test_reference_lists_bundled_skills() -> None:
    reference = (REPO / "docs/reference.md").read_text(encoding="utf-8")
    section = reference.split("## Skills\n", 1)[1].split("\n## ", 1)[0]
    listed = set(re.findall(r"`(legion-[a-z][a-z0-9-]*)`", section))
    cli_skills = {path.name for path in packaged_skills(SKILLS.parent).values()}
    other_skills = {path.parent.name for path in SKILLS.glob("*/SKILL.md") if not path.with_name("tool.json").is_file()}
    assert listed == cli_skills | other_skills


def test_teams_skill_guides_private_setup_and_confirmed_replies() -> None:
    skill = read("legion-teams/SKILL.md")
    assert len(skill.splitlines()) <= 20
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
    assert sum(len(text.splitlines()) for text in (skill, install, connect, send)) <= 75
    for phrase in (
        "legion mcp channel_write -p action send -p text",
        "reply_to",
        "after Teams confirms",
        "active Claude or Codex Guardian",
        "`action: react`",
        "`channel`",
        "before the first DM",
    ):
        assert phrase in send
    assert "--target" not in send


def test_milestone_flow_matches_model_stages() -> None:
    flow = read("legion-overseer/references/milestone-flow.md")
    table = flow.split("\n| Stage |", 1)[1].split("\n\n", 1)[0]
    stages = {row.split("|")[1].strip() for row in table.splitlines()[2:]}
    assert stages == set(get_args(MilestoneStage))


def test_strategy_handoff_has_one_position_source() -> None:
    handoff = read("legion-overseer/references/handoff-template.md")
    assert re.findall(r"^## (.+)$", handoff, re.MULTILINE) == ["Branch", "State", "Legion running", "Next action", "Open decisions", "Recent evidence"]
    assert "## State\nActivity: none\n" in handoff
    assert "Milestone stage:" not in handoff
    assert "base commit" in handoff
    takeover = read("legion-overseer/references/takeover.md")
    task_loop = read("legion-overseer/references/task-loop.md")
    assert "Activity: reviewing reports" in task_loop
    assert "leave the milestone’s stored stage untouched" in task_loop
    assert "handoff-template.md" in takeover
    assert "roadmap.md#takeover-status" in takeover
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


def test_member_skills_use_attached_host_facts() -> None:
    member = read("legion-member/SKILL.md")
    assert "Never use Legion's MCP tools or run Legion commands" in member
    assert "exception is a task-required" not in member
    task = read("legion-member/references/task.md")
    for required in ("whole JSON dumps", "inbox basename", "what the overseer must supply"):
        assert required in task
    assert "legion mcp" not in task
    assert "evidence fallback" not in read("legion-claude/SKILL.md")
    overseer = "legion-overseer/references"
    assert "Member strategy reads" not in read(f"{overseer}/read-tools.md")
    assert "attached JSON dumps for the goal, milestone and backlog candidates" in read(f"{overseer}/prompts/plan-skeleton.md")
    assert "attached JSON dumps for the full open backlog and the goal with its milestones" in read(f"{overseer}/prompts/backlog-sweep.md")


def test_judge_summary_and_body_require_matching_verdict() -> None:
    judge = read("legion-overseer/references/prompts/judge.md")
    assert "write exactly `Decision: accepted` or `Decision: not accepted` on line one" in judge
    assert "finish with the same decision" in judge
    flow = read("legion-overseer/references/milestone-flow.md")
    assert "If the Summary decision disagrees with the body's final verdict, treat the result as not accepted and run the Judge again." in flow


@pytest.mark.parametrize(
    "file",
    [
        *SKILL_MARKDOWN,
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
    assert_local_link_targets(file)


def test_repository_web_link_requires_existing_fragment(tmp_path: Path) -> None:
    source = tmp_path / "source.md"
    url = "https://github.com/BlackGad/ps-legion-marketplace/blob/main/docs/reference.md#no-such-heading"
    source.write_text(f"[Guide]({url})\n", encoding="utf-8")

    with pytest.raises(AssertionError, match=re.escape(f"source.md:1: {url}: missing fragment")):
        assert_local_link_targets(source)


@pytest.mark.parametrize("file", SKILL_MARKDOWN, ids=lambda path: path.relative_to(SKILLS).as_posix())
def test_packaged_skill_links_stay_in_plugin(file: Path) -> None:
    assert_packaged_skill_links(file, SKILLS.parent)


def assert_public_skill_links(source: Path, skills: Path) -> None:
    root = resolve_directory(skills)
    owner = root / source.resolve().relative_to(root).parts[0]
    for link, path in skill_link_targets(source, root):
        target = path.resolve()
        if not is_under(target, root):
            continue
        sibling = root / target.relative_to(root).parts[0]
        if sibling.is_dir() and not same_path(sibling, owner):
            assert same_path(target, sibling / "SKILL.md"), f"{link_location(source, link)}: use {sibling.name}/SKILL.md"


def skill_link_targets(source: Path, skills: Path) -> Iterator[tuple[LocalLink, Path]]:
    for link in local_links(source, include_repository_urls=True):
        base = REPO if link.repository_url else source.parent
        yield link, base / link.path if link.path else source

    for index, line in outside_fences(source.read_text(encoding="utf-8").splitlines()).items():
        if REFERENCE_LINK.match(line):
            continue
        prose = INLINE_LINK.sub(lambda match: match[0] if match[1] else match[0].split("](", 1)[0], line)
        for match in LITERAL_SKILL_PATH.finditer(unquote(prose)):
            raw = match[0].rstrip(".")
            path = raw.replace("\\", "/")
            yield LocalLink(index + 1, raw, path, ""), skills / path


@pytest.mark.parametrize("file", SKILL_MARKDOWN, ids=lambda path: path.relative_to(SKILLS).as_posix())
def test_skill_links_use_public_entries(file: Path) -> None:
    assert_public_skill_links(file, SKILLS)


@pytest.mark.parametrize(
    ("route", "private"),
    [
        ("[reference](<../../../legion-b/references/report-format.md>)", True),
        ("[hook](../../../legion-b/hooks/start.json)", True),
        ("[nested entry](../../../legion-b/references/SKILL.md)", True),
        ("[directory](../../../legion-b/references/)", True),
        ("[escaped](../../../legion-b/references/../references%2freport-format.md)", True),
        ("Read `legion-b/references/report-format.md`.", True),
        ("Read plugins/legion/skills/legion-b/hooks/start.json.", True),
        ("[legion-b/references/report-format.md](../../../legion-b/SKILL.md)", True),
        ("[entry](../../../legion-b/SKILL.md#route)", False),
        ("[same page](#here)", False),
        ("[local](../adapter.md) and `references/adapter.md`", False),
        ("[normalized local](../../../legion-b/../legion-a/references/adapter.md)", False),
    ],
)
def test_public_skill_link_targets(tmp_path: Path, route: str, private: bool) -> None:
    skills = tmp_path / "legion/skills"
    source = skills / "legion-a/references/prompts/source.md"
    for path, content in {
        source: f"# Here\n{route}\n",
        skills / "legion-a/references/adapter.md": "# Adapter\n",
        skills / "legion-b/SKILL.md": '<a id="route"></a>\n',
        skills / "legion-b/references/SKILL.md": "# Nested\n",
        skills / "legion-b/references/report-format.md": "# Report\n",
        skills / "legion-b/hooks/start.json": "{}\n",
    }.items():
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(content, encoding="utf-8")

    assert_local_link_targets(source)
    if private:
        with pytest.raises(AssertionError, match=r"source\.md:2: .*: use legion-b/SKILL.md"):
            assert_public_skill_links(source, skills)
    else:
        assert_public_skill_links(source, skills)


@pytest.mark.parametrize(
    ("target", "error"),
    [
        pytest.param("../outside/guide.md", "target leaves plugin", id="traversal"),
        pytest.param("%2e%2e%2foutside/guide.md", "target leaves plugin", id="encoded-traversal"),
        pytest.param("{absolute}", "absolute filesystem link", id="absolute-in-plugin"),
        pytest.param("{file_url}", "absolute filesystem link", id="file-url"),
        pytest.param("redirect/guide.md", "target leaves plugin", id="redirect"),
        pytest.param("schemas/setting.json", None, id="bundled-schema"),
        pytest.param("#here", None, id="same-page"),
        pytest.param("https://example.invalid/guide.md", None, id="web-link"),
    ],
)
def test_packaged_link_targets(tmp_path: Path, target: str, error: str | None) -> None:
    plugin = tmp_path / "legion"
    outside = tmp_path / "outside"
    outside.mkdir()
    (outside / "guide.md").write_text("# Guide\n", encoding="utf-8")
    schema = plugin / "schemas/setting.json"
    schema.parent.mkdir(parents=True)
    schema.write_text("{}", encoding="utf-8")
    if target == "redirect/guide.md":
        make_link(plugin / "redirect", outside)
    target = target.format(absolute=schema.as_posix(), file_url=schema.as_uri())
    source = plugin / "source.md"
    source.write_text(f"# Here\n[link](<{target}>)\n", encoding="utf-8")

    if error is None:
        assert_packaged_skill_links(source, plugin)
    else:
        with pytest.raises(AssertionError, match=re.escape(f"source.md:2: {target}: {error}")):
            assert_packaged_skill_links(source, plugin)


@pytest.mark.parametrize(
    ("link", "error"),
    [
        pytest.param("[missing](missing.md)", "missing.md", id="missing-file"),
        pytest.param("[missing](#absent)", "#absent", id="missing-same-page-fragment"),
        pytest.param("[same page](#here)", None, id="same-page-fragment"),
        pytest.param("[missing](target.md#absent)", "target.md#absent", id="missing-relative-fragment"),
        pytest.param("[second](target.md#repeat-1)", None, id="duplicate-heading"),
        pytest.param("[third](target.md#repeat-2)", None, id="duplicate-skips-existing-slug"),
        pytest.param("[commands](target.md#run-legion-wait--collect)", None, id="heading-code-and-punctuation"),
        pytest.param("[table row](target.md#reflect)", None, id="explicit-id"),
        pytest.param("[named](target.md#legacy)", None, id="html-name"),
        pytest.param("[encoded](space%20name.md#caf%C3%A9)", None, id="url-escapes"),
        pytest.param("[fake](target.md#fake)", "target.md#fake", id="fenced-heading"),
        pytest.param("[folder](folder/)", None, id="folder"),
        pytest.param("[folder](folder/#missing)", "folder/#missing", id="folder-fragment"),
        pytest.param("![missing](missing.png)", "missing.png", id="image"),
        pytest.param('[reference]: <target.md#absent> "Title"', "target.md#absent", id="reference-definition"),
        pytest.param("```md\n[example](missing.md)\n```", None, id="fenced-link"),
        pytest.param("`[example](missing.md)`", None, id="inline-code-link"),
        pytest.param("[web](https://example.invalid/missing#remote)", None, id="web-link"),
        pytest.param("[web](//example.invalid/missing#remote)", None, id="network-path"),
    ],
)
def test_local_link_targets(tmp_path: Path, link: str, error: str | None) -> None:
    source = tmp_path / "source.md"
    source.write_text(f"# Here\n{link}\n", encoding="utf-8")
    (tmp_path / "target.md").write_text(
        '# Repeat\n## Repeat-1\n### Repeat\n## Run `legion wait` & Collect!\n| Reflect | <a id="reflect"></a> |\n<a name="legacy"></a>\n```md\n# Fake\n```\n',
        encoding="utf-8",
    )
    (tmp_path / "space name.md").write_text("# Café\n", encoding="utf-8")
    (tmp_path / "folder").mkdir()

    if error is None:
        assert_local_link_targets(source)
    else:
        with pytest.raises(AssertionError, match=re.escape(f"source.md:2: {error}")):
            assert_local_link_targets(source)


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
    review_dispatch = next(line for line in run.splitlines() if "dispatch with `request.mode` set to `review`" in line)
    assert "[legion-overseer](../../legion-overseer/SKILL.md)" in review_dispatch


def test_frozen_review_route() -> None:
    reviews = read("legion-overseer/references/reviews.md")
    for phrase in ("git worktree add --detach", "git status --porcelain", "git rev-parse HEAD", "Discard the result", "`{REVIEW_CHECKS}`", "`checkout: changed`"):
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
    setup = read("legion-overseer/references/setup.md")
    owner_steps = "Save your work, close Legion, run `legion update` in a terminal, check its result, then run `legion` in your repository."
    assert owner_steps in setup.partition("## Update Legion\n")[2]
    assert "(references/setup.md#update-legion)" in overseer
    assert owner_steps not in overseer


def test_overseer_default_routing_and_reviewer_independence() -> None:
    task = read("legion-overseer/references/task-loop.md")
    routing = re.search(r"(?s)## Default routing.*?## First legion dispatch", task)
    assert routing
    for phrase in (
        "reviewer is never the author",
        "task tier, capacity and cost",
        "no distinct account",
        "notes win for the roles they name",
        "follow the owner's recorded review preferences",
    ):
        assert phrase.lower() in routing[0].lower()
    assert re.search(r"task and ad hoc reviews[^.]*prefer an eligible reviewer on a different provider from the builder", routing[0])
    assert re.search(r"If none is eligible[^.]*distinct eligible account on the builder's provider", routing[0])
    assert re.search(r"Judge[^.]*including one the owner's notes name[^.]*another provider[^.]*where one is eligible", routing[0])
    assert re.search(r"If the notes require otherwise[^.]*ask the owner", routing[0])
    reviews = read("legion-overseer/references/reviews.md").split("## Frozen review route", 1)[0]
    assert "(task-loop.md#dispatch-checklist)" in reviews
    assert "(task-loop.md#default-routing)" in reviews
    assert "without preferences" not in reviews.lower()
    for file in ("SKILL.md", "references/reviews.md", "references/task-loop.md"):
        content = read(f"legion-overseer/{file}")
        assert "default routing" in content, file
        assert not re.search(r"spread (work|reviews)|prefer cheaper accounts|choose a different tool/provider|not provider-independent|same-provider fallback", content, re.IGNORECASE), file


def test_repository_setup_requires_evidence_for_its_mode() -> None:
    setup = read("legion-overseer/references/setup.md")
    assert "legion repository setup --repo <repo> [--mode shared] [--gate" in setup
    layout = read("legion-overseer/references/layout.md")
    assert re.search(r"\.legion/\.git` folder or file means Private", layout, re.IGNORECASE)
    assert "git ls-files .legion" in layout
    assert re.search(r"otherwise.*tracked.*Shared|otherwise.*git ls-files \.legion.*tracked.*Shared", layout, re.IGNORECASE)
    assert re.search(r"If neither.*setup is not finished: ask the owner the setup choice again, with Private as the default, and complete it", layout, re.IGNORECASE)
    assert "(layout.md#storage-and-ignores)" in setup
    assert "git ls-files .legion" not in setup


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
    assert "targeted, read-only tracked commands" in read("legion-overseer/references/reviews.md")
    assert "[Task flow](../SKILL.md#task-flow)" in task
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
        "session itself is ending",
        "tool skill named in your overseer context pack",
        "without pushing",
        "within about 60 seconds",
        "oldest pending dispatch",
        "every other pending dispatch",
        "read your inbox",
        "answer the owner",
    ):
        assert phrase.lower() in rule.lower()
    assert "report to the overseer" in rule
    assert "run guide" in rule
    copilot = read("legion-copilot/references/run.md").split("## Keep the session responsive", 1)[1].split("## Dispatch plan", 1)[0]
    assert "../../legion-overseer/SKILL.md" in copilot
    assert "legion-codex" not in copilot
    codex = read("legion-codex/references/run.md").lower()
    assert "no completion notice" in codex
    assert "`legion wait <id> --timeout <seconds>`" in codex
    claude = read("legion-claude/references/run.md")
    assert "`legion wait <id>` in the background" in claude
    assert "completion notice" in claude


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
        "(read-tools.md#account-limits)",
        "owner notes",
        "model tiers",
        "routing line",
        "handoff row",
        "dispatch message",
        "clear quota error from the account establishes exhaustion",
    ):
        assert phrase in checklist[0], phrase
    limits = read("legion-overseer/references/read-tools.md").split("## Account limits\n", 1)[1].split("\n## ", 1)[0]
    for phrase in ("legion limits --details", "--id <id>", "column header", "percent left"):
        assert phrase in limits, phrase
    for tier in ("light", "fast", "working", "strong", "frontier", "on every provider"):
        assert tier in task.lower(), tier
    assert "task-loop.md#dispatch-checklist" in read("legion-overseer/SKILL.md")
    assert "task-loop.md#dispatch-checklist" in read("legion-overseer/references/reviews.md")
    assert "#dispatch-checklist" in task


def test_task_prompt_has_a_docs_scope_slot() -> None:
    prompt = read("legion-overseer/references/prompts/task.md")
    assert "**Docs in scope** {DOCS}" in prompt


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
    knowledge = SKILLS / "legion-knowledge/SKILL.md"
    filing = SKILLS / "legion-knowledge/references/file.md"
    overseer = SKILLS / "legion-overseer/SKILL.md"
    assert "File at milestone close-out" not in knowledge.read_text(encoding="utf-8")
    for source in (knowledge, filing):
        assert any((source.parent / link.path).resolve() == overseer and not link.fragment for link in local_links(source))
    assert "reflect" in markdown_anchors(overseer.parent / "references/milestone-flow.md")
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
    assert "When the owner tells you a file changed, read your launch context again in full." in overseer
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
