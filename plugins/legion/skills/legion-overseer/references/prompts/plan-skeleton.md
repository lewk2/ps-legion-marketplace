# Milestone implementation plan — {PLAN}

Use the installed writing-plans skill when present. Read {RULES_FILE} and the approved {SPEC}. Read the current goal and milestone, including the milestone's chosen and left backlog candidates, through the [strategy tools](../read-tools.md#strategy). This plan starts from {BASE}. Put reusable repo facts in configuration. Save at {PLAN}, using the plan path in `workflow.md`. For the method's execution choice, follow [milestone-flow.md](../milestone-flow.md#execution-choice).

## Goal and architecture

## Global constraints

Include repository rules, preserved behavior, scope boundary, named base and indexed gates, and any performance budget.

## User rulings

For each ruling, say where it applies and where it does not.

## Overseer rulings

## Scope and review focus

Name input classes and failure modes the task tests might miss.

## File map and contract choices

Give each new type one job; identify reused owners.

## Tasks

For each task, give its fixed number in plan order, dependencies and lane, owned files, the library or framework functions it must use instead of hand-built code, test names and failure first, the repository's check command for the member and the indexed check scripts for the overseer, estimated lines of code, tests and docs, report, local commit message, and expected wall minutes through acceptance. Size each task as one reviewable pull request: one finished feature of reasonable size. Merge order and stacking follow the client repository's own rules.

## Stages

Give each remaining stage a rough expected wall time, counting parallel lanes.

## Dry-run rulings and self-review

Keep the finished plan at {PLAN}; the overseer writes it there (it stays local and is never committed), then sends a read-only dry-run. This template is not a legion task.
