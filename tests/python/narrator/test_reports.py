import sys
from pathlib import Path
from types import ModuleType

import pytest
from test_replay import DATE
from test_replay import watch as watch_fixture
from test_sources import STATUS, dispatch, status
from test_sources import commands as commands_fixture

if sys.platform == "win32":
    import _winapi

watch = watch_fixture
commands = commands_fixture


@pytest.mark.parametrize(
    "summary",
    [
        "Added live facts. The focused gate passed.",
        "Reviewer found a stale head could hide a failure.",
        "Dry-run identified a missing route. Owner ruling required.",
        "Rethink proposes dropping the second adapter.",
        "Simplify removed the adapter. Import checks passed.",
        "Decision: accepted\nThe frozen checks passed.",
        "Decision: not accepted\nThe replay omitted a stage.",
    ],
)
def test_only_run_admitted_literal_summaries_are_read(tmp_path: Path, watch: ModuleType, commands: dict, summary: str) -> None:
    report = tmp_path / "report.md"
    body = "\n## Checks\nBody only.\n"
    if summary.startswith("Decision:"):
        body += summary.splitlines()[0] + "\n"
    report.write_text(f"## Summary\n\n{summary}\n{body}", encoding="utf-8")
    commands[STATUS] = status(dispatch("done", report))
    terminal = watch.read_status(tmp_path, {}, DATE)
    assert terminal.events[-1]["source"] == "run-17"
    assert terminal.events[-1]["type"] == "done"
    assert terminal.events[-1]["summary"] == summary

    fallback = tmp_path / "a report.md.last.md"
    report.rename(fallback)
    settled = watch.read_status(tmp_path, terminal.runs, DATE)
    assert settled.runs["run-17"]["summary"] == summary
    assert settled.events == []
    receipt = f"- dispatch run-17 | Collected fallback `{fallback}`."
    records = watch.records("handoff.md", f"## Recent evidence\n{receipt}\n")
    events = watch.receipt_events(tmp_path, watch.transitions("abc", DATE, "handoff.md", records, []), {})
    assert events[0]["summary"] == summary
    assert events[0]["source"] == "abc"
    assert events[0]["dispatch"] == "run-17"
    assert watch.read_status(tmp_path, {}, DATE, handoff=records).events[-1]["summary"] == summary
    commands[STATUS] = status(dispatch("done", report, "run-1"))
    assert watch.read_status(tmp_path, {}, DATE, handoff=records).events[-1]["summary"] == "summary unavailable"
    assert watch.read_status(tmp_path, {}, DATE).events[-1]["summary"] == "summary unavailable"


def test_receipt_preserves_run_attribution_and_ignores_streams(tmp_path: Path, watch: ModuleType, commands: dict) -> None:
    report = tmp_path / "report.md"
    report.write_text("## Summary\nOnly the listed run owns this.", encoding="utf-8")
    commands[STATUS] = status(dispatch("running", report))
    listed = watch.read_status(tmp_path, None, DATE)
    raw = tmp_path / "stdout.tail"
    raw.write_bytes(report.read_bytes())
    outcome = f"Collected report `{report}`."
    records = watch.records("handoff.md", f"## Recent evidence\n- dispatch run-17 | {outcome}\n- dispatch run-170 | {outcome}\n- dispatch run-18 | Collected fallback `{raw}`.\n")
    events = watch.receipt_events(tmp_path, watch.transitions("abc", DATE, "handoff.md", records, []), listed.reports)
    assert [e["summary"] for e in events] == ["Only the listed run owns this.", "summary unavailable", "summary unavailable"]


def test_terminal_accepts_a_named_fallback_without_claiming_collection(tmp_path: Path, watch: ModuleType, commands: dict) -> None:
    fallback = tmp_path / "answer.md"
    fallback.write_text("## Summary\nReviewed the failing check.", encoding="utf-8")
    records = watch.records("handoff.md", "## Recent evidence\n- dispatch run-17 | Review finished. Fallback: answer.md")
    commands[STATUS] = status(dispatch("done", tmp_path / "missing"))
    events = watch.read_status(tmp_path, {}, DATE, handoff=records).events
    assert [e["type"] for e in events] == ["dispatched", "done"]
    assert events[-1]["summary"] == "Reviewed the failing check."

    # An unquoted name with a space must never open a different file at its prefix.
    fallback.rename(tmp_path / "answer")
    records = watch.records("handoff.md", "## Recent evidence\n- dispatch run-17 | Review finished. Fallback: answer from review.md")
    assert watch.read_status(tmp_path, {}, DATE, handoff=records).events[-1]["summary"] == "summary unavailable"


@pytest.mark.parametrize(
    "contents", ["Old outcome: accepted", "# Task\n## Summary\nInterior heading", "## Summary\n", "## Summary\nDecision: accepted\nChecks passed.\n## Verdict\nDecision: not accepted"]
)
def test_unavailable_summary_preserves_confirmed_state(tmp_path: Path, watch: ModuleType, commands: dict, contents: str) -> None:
    report = tmp_path / "review.md"
    report.write_text(contents, encoding="utf-8")
    commands[STATUS] = status(dispatch("failed", report))
    terminal = watch.read_status(tmp_path, {}, DATE).events[-1]
    assert (terminal["type"], terminal["summary"]) == ("failed", "summary unavailable")


def test_redacts_before_clipping_utf8_bytes(tmp_path: Path, watch: ModuleType, commands: dict) -> None:
    report = tmp_path / "task.md"
    report.write_text("## Summary\napi_key=" + "x" * 2000 + "\n" + "é" * 600 + "\n## Checks\nprivate", encoding="utf-8")
    commands[STATUS] = status(dispatch("done", report))
    summary = watch.read_status(tmp_path, {}, DATE).events[-1]["summary"]
    assert summary.startswith("[redacted]\né")
    assert "x" not in summary
    assert 1022 <= len(summary.encode()) <= 1024


def test_report_behind_link_or_junction_is_refused(tmp_path: Path, watch: ModuleType, commands: dict) -> None:
    folder = tmp_path / "reports"
    folder.mkdir()
    report = folder / "answer"
    report.write_text("## Summary\nPrivate", encoding="utf-8")
    linked = tmp_path / "alias"
    if sys.platform == "win32":
        _winapi.CreateJunction(str(folder), str(linked))
    else:
        linked.symlink_to(folder, target_is_directory=True)
    for path in (linked / report.name, folder, folder / ".." / folder.name / report.name):
        commands[STATUS] = status(dispatch("lost", path))
        assert watch.read_status(tmp_path, {}, DATE).events[-1]["summary"] == "summary unavailable"
