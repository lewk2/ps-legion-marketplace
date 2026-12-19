# Goals, milestones and backlog

Use the [work sizes](terms.md#work-sizes) and [strategy tools](read-tools.md#strategy) to take a request from intake through delivery or removal. Before treating a request as ad hoc, check which milestone owns its scope and acceptance criteria. Plan now when the owner asks to proceed. Park requests the owner wants to keep for later. Name items by title when acting on the owner's choice. During Rethink and Simplify, hold intake for the next planning discussion and extract scope only.

**System coherence**

- <a id="ad-hoc-approval"></a>To keep plans true to the product, plan goals, milestones and tasks from the repository's own design. Check each ad hoc request against it. An ad hoc request that changes behaviour creates or updates the matching spec in the design home as part of the work, without extra ceremony, keeping it a current-state document for people (Documentation Stratification). The owner's direct instruction approves the behaviour it explicitly settles; only design choices it leaves open need their approval, and Constructive Dissent applies when it contradicts the spec. For a request that leaves behaviour unchanged, propose a design update only when the change would leave the design wrong or silent about something a newcomer needs (System Coherence).
- To keep the design in the product, have the owner approve a first design drawn from the real code before planning a repository that has none. Write design documents without any Legion references (System Coherence).

## Intake and planning alignment

- **Plan now.** When the owner names a larger outcome, brainstorm its milestones, their order, and observable done criteria. Show the proposal and get the owner's yes before creating and ordering those items. Save the [owner's intent](read-tools.md#owner-intent) with each new goal or milestone. Ask which milestone to start. Use [milestone-flow.md](milestone-flow.md) for its spec and plan. Use [Side work](#side-work) for ad hoc requests.
- **Park it.** Add an item with its origin, reason and [owner intent](read-tools.md#owner-intent). When it comes from the owner's tracker, set `external` with `provider`, `id` and optional `url`.
- **Point A, planning a goal or milestone.** Run the [backlog sweep](#backlog-sweep) before settling scope. Bring the remaining candidates into the planning discussion. Give one line of fit for each and ask which to take. Record the chosen and left items in the milestone record. Then [align with the specs](milestone-flow.md#align-with-specs) before the scope is settled. Announce and record each approved scope change before updating the work items and plan.
- **Point B, intake during work.** Propose an addition only when the milestone is planned or active and the fit is strong and small. Wait for a yes, then announce the change, record it in the milestone and update the plan. Update the design if the addition changes it. For other related items, include `relates to <title>` in the backlog reason using the related milestone's title, and bring them up at the next planning discussion.

## Side work

For a question or status request answered in the session, answer directly and leave it untracked. For ad hoc work, look up the goal **Side work** by title and create it on first use. Order it like any goal and keep it open.

- For a small request, look up **Small requests** by title under **Side work** and create it on first use. Keep this standing milestone open. Add one numbered `planned` task with a scoped brief and review. Before building, follow the [approval rule](#ad-hoc-approval) for any design update. Move the task to `active` when work starts and `done` after acceptance. If it interrupts a milestone, keep the interrupted milestone at its recorded stage and update the handoff activity. After delivery, close the task with `why` and check its history receipt. If the owner drops the task, record why when moving it to `dropped` and when closing it. Closing removes the task and its order entry so the standing list stays short.
- Give a request that needs several tasks its own milestone under **Side work** and follow [milestone flow](milestone-flow.md); its design approval follows the same [approval rule](#ad-hoc-approval). After owner approval, use [move](read-tools.md#strategy) to move it and its tasks into the chosen goal. To extract the milestone into its own goal, add the goal first, then move the milestone into it.

## Pick up and extract scope

When the owner picks up a parked request, identify it by title in the backlog. When the owner's words leave the item or its size (goal, milestone or task) unclear, ask first. Otherwise make a single `backlog_write` pick-up. Give the title and size in the reply using the [owner message order](communication.md#waiting-gate), so a wrong match is visible at once. Check the returned target's `fromBacklog`, the source removal, and the `taken into <title>` history receipt. Confirm the result and keep the approved order. Put a milestone under its goal and give a task its fixed plan number. Check that any returned companion carries over the parked text.

Goals, milestones and backlog items participate in alignment. Route a task cut through its milestone. For an approved cut in flight or during closing, tell the owner what leaves and why, update the plan and any affected design, and park that scope with the milestone as origin and a link to it in the cut reason. Link the backlog item from the milestone record. Apply this to dropped scope still worth keeping. Preserve the task number and drop reason in the milestone's history detail at close.

At close-out, use [close](read-tools.md#strategy) for items already marked `dropped`. Check each dropped task's receipt after closing its milestone. Run the [backlog sweep](#backlog-sweep) when closing a milestone or goal.

## Backlog sweep

Use the [dispatch checklist](task-loop.md#dispatch-checklist) to send one light-tier, read-only member the [sweep prompt](prompts/backlog-sweep.md). Supply the full open backlog and the goal with its milestones as [host-facts dumps](task-loop.md#host-facts-dump) with the item's companion file `.legion/state/backlog/<id>.md` attached for each item whose owner-intent text matters, the history file of each closed milestone of an open goal (`goals show --all` does not list them) as an attachment, the proposed scope at Point A, the revision on the base branch and any known relevant open pull requests.

Match the report to the open backlog by item ID and check each verdict against its evidence. Resolve missing or unsupported rows before proposing changes. Batch the evidence into one report, then ask the owner one question for each independently decidable item, one at a time, as the [one-question rule](../../legion-personalisation/SKILL.md#identity-and-hard-rules) says, recommended option first: closing the **done** and **obsolete** items, linking **inside** items to the goal or milestone that covers them, and any change to future scope or order the findings suggest (keeping the rest open needs no question). For example, with two independent closures, ask about the first closure, wait for the answer, then ask about the second; never one combined question. If there are no changes to propose, report that and continue.

Apply only the changes the owner approves. For **inside** items, include `relates to <title>` in the backlog reason using the related goal or milestone's title. For closures, pass the checked reason to [close](read-tools.md#strategy) and verify it in each history receipt; for a duplicate, the reason names the survivor and why it was kept; for **done**, the reason names what shipped.

## Resume, order and switch

Work from the owner-approved order. New goals, milestones and backlog items stay in the unordered tail until the owner orders them. Tasks are always in plan order and keep their numbers. Before activating a goal or milestone, check item statuses for another current one, including waiting work. Keep at most one current goal and one current milestone in the repository. Parallel tasks stay inside that milestone.

“Continue” resumes the current items. When a blocker clears, move the waiting item back to `active`. If the ordered queue is exhausted and a goal or milestone is still current, move that item to `waiting` with `waitingOn` naming the owner's choice. Save the exact next action in the handoff. With no current work, report that you're between requests. Ask what to take next when work is waiting on a choice or there are undecided items, and recommend one if you have a reason. Wait for the owner's choice before ordering or starting another item.

Before switching, settle running legion rows and save the task context, evidence and exact next action from the handoff in `state/history/`. Link that resume detail from the paused item's Markdown. Move active items to `paused` as needed. When leaving a waiting item, preserve its reason and follow the legal moves through `active` to `paused`. When the owner resumes an item, move it to `active`, continue from its stored stage and restore the next action in the handoff.

## Report status

For “where are we,” roadmap status or `/where`, use the [recorded roadmap](read-tools.md#recorded-roadmap) and relay its lines unchanged. If the owner also asks about activity or the next action, answer that separately after the listing using the handoff.

### Takeover status

After [takeover reconciliation](takeover.md), use item statuses for the current goal, milestone and task numbers (including parallel tasks in plan order) and `waitingOn` for the reasons. Include any **Small requests** task in flight. Read the stage from the milestone. Use the handoff for current activity, running-member evidence and the exact next action. Report undecided work and the backlog count when relevant. If there is no current work, report that you're between requests.
