import json
import re
from hashlib import sha256

import pytest
from conftest import REPO

SKILLS = REPO / "plugins/legion/skills"
BUNDLE = SKILLS / "legion-knowledge/baseline/docs/knowledge/legion-baseline"
SOURCES = REPO / "docs/knowledge-sources/legion-baseline"
METHODS = SOURCES / "methods"
FILES = {"checkpoint.json", "index.md", "privacy-report.json", "project-knowledge.md", "sources.md"}


def read_json(name: str) -> dict:
    return json.loads((BUNDLE / name).read_text(encoding="utf-8"))


def content_id(record: dict, id_field: str) -> str:
    payload = {key: value for key, value in record.items() if key != id_field}
    encoded = json.dumps(payload, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
    return "sha256:" + sha256(encoded.encode("utf-8")).hexdigest()


def test_bundle_has_exactly_the_five_files() -> None:
    assert {path.name for path in BUNDLE.iterdir()} == FILES


def test_bundle_matches_its_public_seal() -> None:
    checkpoint = read_json("checkpoint.json")
    report = read_json("privacy-report.json")
    assert checkpoint["audience"] == report["audience"] == "public"
    assert checkpoint["checkpoint_id"] == report["checkpoint_id"] == content_id(checkpoint, "checkpoint_id")
    assert report["report_id"] == content_id(report, "report_id")
    assert report["status"] == "passed"
    assert report["findings"] == []
    assert report["overrides"] == []
    assert report["source_override_count"] == 0
    assert checkpoint["source_overrides"] == []

    scanned = [{"path": name, "sha256": sha256((BUNDLE / name).read_bytes()).hexdigest()} for name in sorted(FILES - {"privacy-report.json"})]
    assert report["files"] == scanned
    assert checkpoint["files"] == [item for item in scanned if item["path"] != "checkpoint.json"]


def test_checkpoint_covers_the_reviewed_sources() -> None:
    checkpoint = read_json("checkpoint.json")
    lessons = {source.stem: source for source in SOURCES.glob("lb-*.md")}
    sources = {**lessons, **{f"lb-method-{source.stem}": source for source in METHODS.glob("*.md")}}
    expected = {identifier: (source.relative_to(REPO).as_posix(), sha256(source.read_bytes()).hexdigest()) for identifier, source in sources.items()}
    inputs = checkpoint["inputs"]
    assert len(inputs) == len(expected)
    assert {item["id"]: (item["path"], item["sha256"]) for item in inputs} == expected

    ledger = (BUNDLE / "sources.md").read_text(encoding="utf-8")
    knowledge = (BUNDLE / "project-knowledge.md").read_text(encoding="utf-8")
    covered = {source for section in checkpoint["coverage"]["section_map"] for source in section["sources"]}
    for item in inputs:
        identifier, path = item["id"], item["path"]
        assert f"| `{identifier}` | `{path}` |" in ledger
        assert f"{item['wiki']}:{path}" in covered
        if identifier in lessons:
            assert f"[{identifier}]" in knowledge


def test_checkpoint_carries_the_method_index_and_full_methods_verbatim() -> None:
    sections = re.split(rb"\n(?=# )", (BUNDLE / "project-knowledge.md").read_bytes())
    for name in ("index", "milestone-finalisation", "repository-topology", "documentation-stratification", "constructive-dissent", "system-coherence"):
        assert (METHODS / f"{name}.md").read_bytes() in sections, name


@pytest.mark.parametrize(
    ("file", "section", "method", "minimum_rules"),
    [
        ("legion-member/SKILL.md", "Repository layout", "Repository Topology", 1),
        ("legion-overseer/references/reviews.md", "Repository layout", "Repository Topology", 1),
        ("legion-member/SKILL.md", "Documentation", "Documentation Stratification", 2),
        ("legion-overseer/references/reviews.md", "Documentation", "Documentation Stratification", 1),
        ("legion-member/SKILL.md", "Requested work", "Constructive Dissent", 1),
        ("legion-overseer/references/roadmap.md", "System coherence", "System Coherence", 2),
        ("legion-overseer/references/milestone-flow.md", "System coherence", "System Coherence", 2),
        ("legion-overseer/references/task-loop.md", "System coherence", "System Coherence", 1),
        ("legion-member/SKILL.md", "System coherence", "System Coherence", 1),
    ],
)
def test_every_baked_rule_names_its_source(file: str, section: str, method: str, minimum_rules: int) -> None:
    content = (SKILLS / file).read_text(encoding="utf-8")
    _, heading, rest = content.partition(f"**{section}**\n\n")
    assert heading, file
    rules = rest.split("\n\n", 1)[0].splitlines()
    assert len(rules) >= minimum_rules, file
    for rule in rules:
        assert rule.startswith("- "), rule
        assert f"({method})" in rule, rule


OWNER_EDITS = [
    ("shared Legion knowledge skill, not", "shared Legion method, not"),
    (
        "Issue a warning when a proposal introduces a meaningful and reasonably supported concern.",
        "Warn when evidence points to an overlooked cost or opportunity large enough to change the owner's choice. Use ordinary engineering judgment silently for routine decisions already delegated.",
    ),
    ("attributed to the Legion knowledge skill.", "attributed to the Constructive Dissent method."),
    (
        "Implement Constructive Dissent as a shared, model-independent Legion knowledge skill.",
        "Keep the full method in Legion's shared knowledge baseline. Put its short planning, communication and reporting rules in the existing overseer and member skills.",
    ),
]
WARNING_FORMAT = (
    "Use the heading **LEGION WARNING GATE - Constructive Dissent**. In a sentence or two, name the applicable principle "
    "and explain the concrete consequence. Include a viable alternative or an important uncertainty when it helps. "
    "Continue the authorized work."
)


def test_constructive_dissent_is_the_owner_text_with_the_approved_edits() -> None:
    method = (METHODS / "constructive-dissent.md").read_text(encoding="utf-8")
    for original, edited in OWNER_EDITS:
        assert edited in method
        assert original not in method
    assert WARNING_FORMAT in method
    assert "Use a consistent, recognizable format:" not in method
    assert "Request for Critical Evaluation" not in method
    for heading in ("## Intent", "## 1. Product Awareness", "## 6. User Authority", "## 9. Legion Knowledge Skill", "**Warn, do not restrict.**"):
        assert heading in method


@pytest.mark.parametrize(
    "file",
    [
        "legion-overseer/SKILL.md",
        "legion-overseer/references/communication.md",
        "legion-member/SKILL.md",
    ],
)
def test_constructive_dissent_rules_name_their_source(file: str) -> None:
    content = (SKILLS / file).read_text(encoding="utf-8")
    if file.endswith("communication.md"):
        assert "Constructive Dissent" in content
        assert "**LEGION WARNING GATE" not in content
        return
    assert "(Constructive Dissent)" in content


def test_overseer_hard_rule_names_the_method_and_the_heading() -> None:
    content = (SKILLS / "legion-overseer/SKILL.md").read_text(encoding="utf-8")
    _, _, rest = content.partition("## Identity and hard rules")
    rules, _, rest_of_skill = rest.partition("## Take over and advance")
    rule = next(line for line in rules.splitlines() if "Constructive Dissent" in line)
    assert rule.startswith("- ")
    assert "**LEGION WARNING GATE - Constructive Dissent**" in rule
    assert "one cost statement naming the engineering principle and its concrete consequence" in rule
    assert "(Constructive Dissent)" in rule
    assert "Constructive Dissent" not in rest_of_skill.split("## Stop and verification")[0]


def test_member_report_rule_names_its_source() -> None:
    content = (SKILLS / "legion-member/SKILL.md").read_text(encoding="utf-8")
    rule = next(line for line in content.splitlines() if "Write the assigned report" in line)
    assert "(Constructive Dissent)" in rule


def test_method_index_is_consulted_when_work_is_added_or_a_milestone_starts() -> None:
    consult = (SKILLS / "legion-knowledge/references/consult.md").read_text(encoding="utf-8")
    assert "when an item is added to the backlog, or when a milestone is named or started" in consult
    overseer = (SKILLS / "legion-overseer/SKILL.md").read_text(encoding="utf-8")
    assert "when a backlog item is added or a milestone is named or started" in overseer


def test_task_brief_step_places_files_and_docs_by_method() -> None:
    content = (SKILLS / "legion-overseer/references/task-loop.md").read_text(encoding="utf-8")
    sentence = next(line for line in content.splitlines() if "Repository Topology, Documentation Stratification" in line)
    assert "(Repository Topology, Documentation Stratification)" in sentence


def test_member_checks_docs_before_commit_and_overseer_review_applies_the_checks() -> None:
    member = (SKILLS / "legion-member/SKILL.md").read_text(encoding="utf-8")
    step = next(line for line in member.splitlines() if line.startswith("3. Run focused"))
    assert "(Documentation Stratification)" in step
    loop = (SKILLS / "legion-overseer/references/task-loop.md").read_text(encoding="utf-8")
    assert '"Repository layout" and "Documentation" checks in [reviews.md]' in loop


def test_every_overseer_take_over_step_starts_its_own_line() -> None:
    content = (SKILLS / "legion-overseer/SKILL.md").read_text(encoding="utf-8")
    section = content.partition("## Take over and advance")[2].partition("\n## ")[0]
    steps = [line for line in section.splitlines() if re.match(r"\d+\. ", line)]
    assert len(steps) >= 5
    assert [int(line.split(".")[0]) for line in steps] == list(range(1, len(steps) + 1))
    assert not re.search(r"\S\d+\. [A-Z]", section)
