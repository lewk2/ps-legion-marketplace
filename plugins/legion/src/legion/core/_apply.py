# Apply an approved plan and report each step's result.

import os
import sys
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path

import click

Say = Callable[[str], None]


@dataclass
class StepResult:
    result: str
    summary: str | None = None
    ready: bool = True


@dataclass
class Step:
    line: str
    target: str
    folder: Path
    run: Callable[[Say], str | StepResult]
    needs_yes: bool = True
    stop_on_failure: bool = False
    progress: str | None = None
    loads_skills: bool = True


@dataclass
class Failure:
    target: str
    reason: str


@dataclass
class Plan:
    name: str
    steps: list[Step] = field(default_factory=list)
    notices: list[str] = field(default_factory=list)
    dry_run: bool = False
    summary: str | None = None
    source_label: str | None = None
    failures: list[Failure] = field(default_factory=list)
    current_targets: set[str] = field(default_factory=set)
    rejected_tools: set[str] = field(default_factory=set)


@dataclass
class Results:
    failures: list[Failure]
<<<<<<< HEAD
    applied: bool = False
||||||| 48c6879d
=======
    ready_targets: set[str] = field(default_factory=set)
>>>>>>> upstream/main

    @property
    def exit_code(self) -> int:
        return int(bool(self.failures))


def _approved() -> bool:
    click.echo("Apply? [y/N]")
    try:
        answer = sys.stdin.readline() if sys.stdin is not None else ""
    except (EOFError, OSError, ValueError):
        answer = ""
    return answer.strip().lower() in ("y", "yes")


def apply(
    changes: Plan,
    *,
    yes: bool = False,
    say: Say = click.echo,
    errors: tuple[type[Exception], ...] = (OSError,),
) -> Results:
    for notice in changes.notices:
        say(notice)
    if changes.name == "update":
        return _apply_update(changes, yes, say, errors)
    if not changes.steps:
        say("Nothing changed (dry run)." if changes.dry_run else changes.summary or "Nothing to do.")
        return Results([], set() if changes.dry_run else changes.current_targets.copy())
    if not approve_plan(changes, yes=yes, say=say):
        return Results([])
    return apply_steps(changes, say=say, errors=errors)


def approve_plan(changes: Plan, *, yes: bool, say: Say = click.echo) -> bool:
    say(f"{changes.name.capitalize()} plan:")
    if changes.source_label:
        say(f"  Source: {changes.source_label}")
    for step in changes.steps:
        say(f"  {step.line}")
    if not (yes or changes.dry_run) and any(step.needs_yes for step in changes.steps) and not _approved():
        flag = "-Yes" if os.environ.get("LEGION_BOOTSTRAP_POWERSHELL") == "1" else "--yes"
        say(f"Nothing changed. Run again with {flag} to apply.")
        return False
    return True


def apply_steps(changes: Plan, *, say: Say = click.echo, errors: tuple[type[Exception], ...] = (OSError,)) -> Results:
    results = Results([])
    results.applied = not changes.dry_run
    rows = [("Target", "Folder", "Result")]
    summary = changes.summary
    for step in changes.steps:
        say(step.line)
        try:
            outcome = step.run(say)
        except errors as error:
            result = f"failed: {' '.join(str(error).split())}"
            results.failures.append(Failure(step.target, result))
            if step.stop_on_failure:
                rows.append((step.target, str(step.folder), result))
                break
        else:
            if isinstance(outcome, str):
                outcome = StepResult(outcome)
            result = outcome.result
            summary = outcome.summary or summary
            if outcome.ready and not changes.dry_run:
                results.ready_targets.add(step.target)
        rows.append((step.target, str(step.folder), result))
    if not changes.dry_run or results.failures:
        say("Results:")
        target_width = max(len(row[0]) for row in rows)
        folder_width = max(len(row[1]) for row in rows)
        for target, folder, result in rows:
            say(f"{target.ljust(target_width)}  {folder.ljust(folder_width)}  {result}")
        outcome = f"{changes.name.capitalize()} {'failed' if results.failures else 'completed'}."
        say(summary if summary and not results.failures else outcome)
    else:
        say("Nothing changed (dry run).")
    return results


def _apply_update(changes: Plan, yes: bool, say: Say, errors: tuple[type[Exception], ...]) -> Results:
    results = Results(list(changes.failures))
    if changes.steps:
        say("Planned changes")
        for step in changes.steps:
            if step.needs_yes:
                say(f"  {step.line}")
    if changes.dry_run or not changes.steps:
        if results.failures:
            say("Update failed. Nothing changed.")
        elif changes.dry_run:
            say("Preview complete. Nothing changed.")
        else:
            say("Legion is already up to date.")
        return results
    if not yes and not _approved():
        say("Update declined. Nothing changed.")
        return results
    updated = False
    relaunch = False
    scheduled = None
    for step in changes.steps:
        if step.progress:
            say(step.progress)
        try:
            outcome = step.run(say)
        except errors as error:
            reason = " ".join(str(error).split())
            results.failures.append(Failure(step.target, reason))
            say(f"{step.target} failed: {reason.rstrip('.')}.")
            if step.stop_on_failure:
                break
        else:
            if isinstance(outcome, StepResult):
                if outcome.result == "scheduled":
                    scheduled = outcome.summary
                outcome = outcome.result
            changed = outcome not in ("already done", "off", "skipped (no successful plugin copy)")
            updated = updated or changed
            relaunch = relaunch or (changed and step.loads_skills)
    _finish_update(say, results, updated, relaunch, scheduled)
    return results


def _finish_update(say: Say, results: Results, updated: bool, relaunch: bool, scheduled: str | None) -> None:
    if relaunch:
        when = "After the command replacement succeeds, relaunch" if scheduled else "Relaunch"
        targets = "for the updated targets " if results.failures else ""
        say(f"{when} open Legion sessions {targets}to load the new skills.")
    if scheduled:
        if results.failures:
            say("Some targets failed. Run legion update again after the command replacement.")
        say(scheduled)
    elif results.failures:
        say("Update incomplete. Earlier steps may have succeeded. Run legion update again.")
    else:
        say("Legion updated." if updated else "Legion is already up to date.")
