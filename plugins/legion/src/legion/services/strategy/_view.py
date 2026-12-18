# The text the strategy read commands print.

from typing import Union, get_args

from legion.core._strategy_models import (
    BacklogList,
    ClosedItem,
    Goal,
    GoalList,
    GoalShow,
    Milestone,
    MilestoneStage,
    Task,
)


def _status(item: Union[Goal, Milestone, Task]) -> str:
    return f"waiting: {item.waiting_on}" if item.status == "waiting" else item.status


def _label(item: Union[Goal, Milestone, Task], name: str) -> str:
    marker = {"active": "▶ ", "done": "✓ ", "waiting": "⏸ "}.get(item.status, "")
    text = marker + name
    if isinstance(item, (Goal, Milestone)) and item.external is not None:
        text += f" [{item.external.provider}#{item.external.id}]"
    if item.status == "waiting":
        text += f" (waiting: {item.waiting_on})"
    elif item.status in ("paused", "dropped"):
        text += f" ({item.status})"
    return text


def _task_name(task: Task) -> str:
    return f"task {task.id} {task.title}"


def _task_lines(milestone: Milestone, indent: str) -> list[str]:
    return [indent + _label(task, _task_name(task)) for task in milestone.tasks or []]


def _closed_lines(rows: list[ClosedItem]) -> list[str]:
    return ["closed", *(f"  {row.date} {row.kind} {row.title}: {row.outcome} ({row.why})" for row in rows)] if rows else []


def _problems(problems: list[str]) -> list[str]:
    return [f"problems: {'; '.join(problems)}"] if problems else []


def _roadmap_label(item: Union[Goal, Milestone, Task], name: str) -> str:
    label = _label(item, name)
    return f"{label} (planned)" if item.status == "planned" else label


def _closing_lines(milestone: Milestone) -> list[str]:
    if milestone.stage is None:
        return ["    Stage not recorded"]
    stages = get_args(MilestoneStage)
    position = stages.index(milestone.stage)
    start = stages.index("Rethink")
    lines = [f"    Stage: {milestone.stage}"]
    for index, stage in enumerate(stages[start:], start):
        status = "done" if index < position else "current" if index == position else "ahead"
        lines.append(f"    {stage} ({status})")
    return lines


def goal_list_lines(report: GoalList) -> list[str]:
    lines = ["goals"]
    ordered = set(report.goal_order)
    current_milestones = 0
    undecided_started = False
    for goal in report.goals:
        if goal.id not in ordered and not undecided_started:
            lines.append("not ordered")
            undecided_started = True
        lines.append(_roadmap_label(goal, goal.title))
        for milestone in goal.milestones or []:
            lines.append("  " + _roadmap_label(milestone, milestone.title))
            tasks = milestone.tasks or []
            next_task = next((task for task in tasks if task.status == "planned"), None) if milestone.status == "active" else None
            for task in tasks:
                label = _roadmap_label(task, _task_name(task))
                lines.append("    " + (label.removesuffix("(planned)") + "(next)" if task is next_task else label))
            if milestone.status in ("active", "waiting"):
                current_milestones += 1
                if not tasks and not report.problems:
                    lines.append("    No tasks recorded")
                lines.extend(_closing_lines(milestone))
            elif milestone.stage is not None:
                lines.append(f"    Stage: {milestone.stage}")
    if current_milestones > 1:
        lines.insert(1, "Multiple current milestones")
    return [*lines, *_closed_lines(report.closed), *_problems(report.problems)]


def goal_show_lines(report: GoalShow) -> list[str]:
    if report.goal is None:
        return [f"{row.id} {row.kind} {row.title}: {row.outcome} ({row.why}) {row.date}" for row in [report.closed] if row is not None] + _problems(report.problems)
    goal = report.goal
    lines = [f"{goal.title} ({_status(goal)})", "Queue    Status   Milestone"]
    for milestone in goal.milestones or []:
        lines.append(f"{milestone.queue or '-':<9}{_status(milestone):<9}{milestone.title}")
    for milestone in goal.milestones or []:
        if milestone.tasks is not None:
            lines.extend([f"Tasks of {milestone.title}", *_task_lines(milestone, "  ")])
    return [*lines, *_problems(report.problems)]


def backlog_lines(report: BacklogList) -> list[str]:
    lines = ["backlog"]
    ordered = set(report.order)
    undecided_started = False
    for item in report.items:
        if item.id not in ordered and not undecided_started:
            lines.append("not ordered")
            undecided_started = True
        text = f"{item.id[:4]}-{item.id[4:6]}-{item.id[6:8]} {item.title} ({item.origin})"
        if item.external is not None:
            text += f" [{item.external.provider}#{item.external.id}]"
        lines.append(text)
    return [*lines, *_closed_lines(report.closed), *_problems(report.problems)]
