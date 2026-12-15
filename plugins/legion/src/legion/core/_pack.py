# Assemble Legion context from local sources without writing or delivering it.

import re
import stat
from dataclasses import dataclass
from hashlib import sha256
from itertools import pairwise
from pathlib import Path, PureWindowsPath
from typing import Literal

from legion.core._home import (
    check_guardian_id,
    owner_path_safe,
    repository_notes_path,
    settings_path,
)
from legion.core._text import (
    OVERRIDES_HEADING,
    RULES_FILE_CHOICE,
    markdown_headings,
    outside_fences,
)

_FIXED_HEADER = (
    "Legion context. Sections are in precedence order: when two disagree, the earlier one wins.\n"
    "Fixed boundaries no override can lift: no secrets in files or output; credentials and other accounts stay off-limits; "
    "owner-only approvals stay with the owner; a member never starts agents or messages the owner.\n"
    "The owner's own words in this conversation beat everything below."
)
_HEADER = (
    f"{_FIXED_HEADER}\n"
    "The Guardian profile decides tone, persona, question style and message format; on those topics it wins over the notes.\n"
    "Repository personal notes and Overrides take precedence over their global counterparts regardless of date. "
    "A newer dated line wins only within the same source and precedence tier. If still unclear, ask the owner.\n"
    "State is facts, not rules."
)
_SAFETY = "Ask before installing. Speak in plain words."
_OVERSEER_DEFAULT = "Talk to the owner in their channel. Ask the owner in plain messages; never use a blocking question dialog. Dispatch tasks through Legion and review the results before delivery."
_MEMBER_DEFAULT = "Work within the assigned task and checkout. Follow the repository checks and report the result to the overseer."
KNOWLEDGE_CANDIDATES = Path(".legion/knowledge-candidates.md")
_LIMIT_BYTES = 48 * 1024
_SHARED_OVERRIDES = "The shared workflow has an Overrides section. Legion ignores this section. Move personal rules to your notes."


@dataclass(frozen=True)
class ContextPack:
    text: str
    fingerprints: dict[str, str]
    size_warning: str | None


@dataclass(frozen=True)
class _Source:
    label: str
    text: str = ""
    issue: Literal["missing", "unreadable"] | None = None

    def display(self, text: str) -> str:
        if self.issue:
            return f"{self.label} ({self.issue})"
        return f"### {self.label}\n\n{text}" if text else ""


@dataclass(frozen=True)
class _Notes:
    source: _Source
    overrides: str | None
    body: str

    @classmethod
    def parse(cls, source: _Source) -> "_Notes":
        return cls(source, *_note_parts(source.text))

    def display_overrides(self) -> str:
        return self.source.display(self.overrides) if self.overrides and self.overrides.strip() else ""


@dataclass(frozen=True)
class PackSources:
    home: Path
    repo: Path
    personal: _Notes
    global_notes: _Notes
    workflow: _Notes
    profile: _Source
    shared: bool
    fingerprints: dict[str, str]


def _read(path: Path, root: Path, label: str) -> _Source:
    try:
        if owner_path_safe(path, root) and stat.S_ISREG(path.stat().st_mode):
            return _Source(label, path.read_text(encoding="utf-8-sig"))
    except FileNotFoundError:
        return _Source(label, issue="missing")
    except (OSError, UnicodeError):
        pass
    return _Source(label, issue="unreadable")


# Return the Overrides body (None when absent) and all non-override text.
def _note_parts(text: str) -> tuple[str | None, str]:
    lines = text.splitlines(keepends=True)
    headings = [(index, title if level == 2 else "") for index, (level, title) in markdown_headings(outside_fences(lines)).items() if level <= 2]
    overrides, notes = [], []
    start = headings[0][0] if headings else len(lines)
    notes.extend(lines[:start])
    for (start, heading), (end, _) in pairwise([*headings, (len(lines), "")]):
        if heading == OVERRIDES_HEADING:
            overrides.append("".join(lines[start + 1 : end]))
        else:
            notes.extend(lines[start:end])
    return "".join(overrides) if overrides else None, "".join(notes)


def _personal_parts(layer: str, overrides: str | None, notes: str) -> dict[str, str]:
    return {f"{layer} overrides": overrides or "", f"{layer} notes": notes}


def _fingerprints(parts: dict[str, str]) -> dict[str, str]:
    return {label: sha256(text.encode("utf-8")).hexdigest()[:12] for label, text in parts.items() if text}


def memory_fingerprints(scope: Literal["global", "repo", "team"], data: bytes) -> dict[str, str]:
    # Match the pack reader's BOM and newline handling using the bytes supplied to the save.
    text = data.decode("utf-8-sig").replace("\r\n", "\n").replace("\r", "\n")
    if scope == "team":
        return _fingerprints({"workflow.md": text})
    overrides, notes = _note_parts(text)
    return _fingerprints(_personal_parts("global" if scope == "global" else "repository", overrides, notes))


def _relative_reference(value: str) -> bool:
    path = PureWindowsPath(value)
    return bool(path.parts) and not path.anchor and ".." not in path.parts and not any(char in value for char in "`\r\n\0")


def _rules_reference(workflow: str) -> str:
    for line in outside_fences(workflow.splitlines()).values():
        if match := re.fullmatch(rf"{re.escape(RULES_FILE_CHOICE)}`([^`]+)`", line):
            path = match[1]
            if _relative_reference(path):
                return f"Read `{path}` if your tool did not load it."
    return ""


def _skills(tool: str, channel: str | None, stale_skills: tuple[str, str] | None) -> str:
    required = ["legion-overseer", "legion-personalisation", f"legion-{tool}"]
    if channel:
        required.append(f"legion-{channel}")
    names = ", ".join(f"`{name}`" for name in required)
    lines = [
        f"Load now, even if already loaded in this session: {names}.",
        "- `legion-knowledge`: when consulting the hub for research or planning, after two failed attempts, or when a failure looks familiar.",
        "- `legion-voice`: when the owner sends a voice message or asks about voice, transcription or spoken replies.",
    ]
    if stale_skills:
        old, new = stale_skills
        lines.append(f"This session loaded Legion skills {old}; {new} is installed. Ask the owner to restart the session.")
    return "\n".join(lines)


def _section(heading: str, *parts: str) -> str:
    body = "\n\n".join(part.strip("\n") for part in parts if part.strip())
    return f"## {heading}\n\n{body}".rstrip("\n")


# The member pack holds only fixed text and skill names, so it carries no owner text and no host path, whatever the placement.
def build_member_pack(tool: str, *, worker_only: bool = False) -> str:
    if worker_only:
        return (
            f"{_FIXED_HEADER}\n\n"
            "Perform a read-only review of the private checkout in repo/ beside this brief. Follow the repository rules. "
            "Read supplied attachments from inbox/ beside this brief, if present. "
            "Do not delegate, run commands or edit files. Return only a Markdown report. Name any blocked reads.\n"
        )
    if tool not in ("claude", "codex", "copilot"):
        raise ValueError("Context pack requires a valid tool")
    sections = [
        f"{_FIXED_HEADER} If still unclear, ask the overseer.",
        _section("Safety defaults", f"{_SAFETY} {_MEMBER_DEFAULT}"),
        _section("Skills", f"Load now: `legion-member`, `legion-{tool}`."),
    ]
    return "\n\n".join(sections) + "\n"


def read_pack_sources(home: Path, repo: Path, *, mode: str, guardian: str | None = None) -> PackSources:
    if mode not in ("Private", "Shared"):
        raise ValueError("Context pack requires a repository mode")
    if guardian is not None:
        check_guardian_id(guardian)

    shared = mode == "Shared"
    workflow = _Notes.parse(_read(repo / ".legion/configuration/workflow.md", repo, "workflow.md"))
    global_notes = _Notes.parse(_read(settings_path(home).with_name("notes.md"), home, "global notes.md"))
    personal = _Notes.parse(_read(repository_notes_path(home, repo), home, "repository notes.md")) if shared else workflow
    profile = _read(home / ".legion/guardians" / guardian / "profile.md", home, "profile.md") if guardian else _Source("profile.md", issue="missing")
    fingerprint_parts = _personal_parts("repository", personal.overrides, personal.body) | _personal_parts("global", global_notes.overrides, global_notes.body)
    if shared:
        fingerprint_parts[workflow.source.label] = workflow.source.text
    fingerprint_parts[profile.label] = profile.text
    return PackSources(home, repo, personal, global_notes, workflow, profile, shared, _fingerprints(fingerprint_parts))


# Callers supply session facts and a confirmed stale version pair.
def build_pack(
    sources: PackSources,
    *,
    tool: str,
    channel: str | None = None,
    prior_owner: dict[str, str] | None = None,
    session: str = "",
    knowledge: str = "",
    stale_skills: tuple[str, str] | None = None,
) -> ContextPack:
    if tool not in ("claude", "codex", "copilot") or (channel is not None and not re.fullmatch(r"[a-z][a-z0-9-]*", channel)):
        raise ValueError("Context pack requires a valid tool and channel kind")

    personal, global_notes, workflow, profile = sources.personal, sources.global_notes, sources.workflow, sources.profile
    handoff = sources.repo / ".legion/state/handoff.md"
    candidates = sources.home / KNOWLEDGE_CANDIDATES
    sections = [
        _HEADER,
        _section(OVERRIDES_HEADING, personal.display_overrides(), global_notes.display_overrides()),
        _section("Safety defaults", f"{_SAFETY} {_OVERSEER_DEFAULT}"),
        _section("Owner notes", personal.source.display(personal.body), global_notes.source.display(global_notes.body)),
        _section("Guardian profile", profile.display(profile.text)),
        _section(
            "Repository rules",
            _SHARED_OVERRIDES if sources.shared and workflow.overrides is not None else "",
            workflow.source.display(workflow.body) if sources.shared else "",
            _rules_reference(workflow.body if sources.shared else workflow.source.text),
        ),
        _section("State", f"Handoff: {handoff}\nUse the takeover brief to recover current work.", session, knowledge, f"Lesson candidates: {candidates}"),
        _section("Skills", _skills(tool, channel, stale_skills)),
    ]

    fingerprints = sources.fingerprints
    if prior_owner is not None:
        changed = sorted(key for key in prior_owner.keys() | fingerprints.keys() if prior_owner.get(key) != fingerprints.get(key))
        if changed:
            sections.insert(
                1,
                _section(
                    "Owner changes",
                    f"Owner text changed since your last read: {', '.join(changed)}. The current text below replaces what you read earlier.\n"
                    "If it changes work in progress, tell the owner in one line what changes and continue under the new text.",
                ),
            )

    text = "\n\n".join(sections) + "\n"
    size = len(text.encode("utf-8"))
    warning = None
    if size > _LIMIT_BYTES:
        warning = f"Legion context is {size / 1024:.0f} KiB (~{size / 4000:.0f}k tokens per read)."
        owner_parts = [(notes.source.label, (notes.overrides or "") + notes.body) for notes in (personal, global_notes)]
        if sources.shared:
            owner_parts.append((workflow.source.label, workflow.body))
        owner_parts.append((profile.label, profile.text))
        parts = [f"{label} {len(part.encode('utf-8')) / 1024:.0f} KiB" for label, part in owner_parts if part]
        if parts:
            warning += f" Your parts: {', '.join(parts)}."
        text += f"\n{warning}\n"
    return ContextPack(text, fingerprints, warning)
