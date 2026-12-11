# Independent reviews

The Judge in [milestone-flow.md](milestone-flow.md) is the milestone end review. Use the same frozen review route for the Judge and every read-only review.

Read [owner notes](../../legion-personalisation/references/fields.md) again before each review round, rechecks included ([the rule](../SKILL.md#reread-notes)), and follow them. Owner preferences settle only the roles they name. Save newly stated preferences using the [shared memory rule](../../legion-personalisation/SKILL.md#identity-and-hard-rules). Follow [default routing](task-loop.md#default-routing) for every choice the owner left open. The reviewer is always distinct from the author. If the owner's choices assign the author to review their own code, ask the owner to resolve it. Reviewer content comes from an installed review skill when present. Legion owns dispatch and synthesis.

## Frozen review route

1. Give the reviewer a fixed snapshot so its evidence applies to the reviewed commit and the working branch stays untouched. Create a dedicated worktree with `git worktree add --detach <review-path> <review-commit>` under `.legion/temp/`. Before dispatch, prepare the worktree's configuration and scripts using [lanes.md](lanes.md), including the Private copies. Keep briefs, logs, reports and gate output in ignored scratch. Confirm that HEAD is the reviewed commit and `git status --porcelain` is empty.
2. Follow the [dispatch checklist](task-loop.md#dispatch-checklist) and the [write-ahead handoff](takeover.md#record-a-dispatch-before-calling). Set `mode` to `review` and include that worktree, the reviewed `commit`, and the checklist's `intent` in the `dispatch` tool's `request` object. Use the intent to describe what the review will verify. Then wait and collect as [task-loop](task-loop.md#dispatch) says. Give a read-only brief that permits the repository's gates and report writing in ignored scratch and forbids editing the checkout or changing Git state. Container and SSH reviewers get a private checkout containing only the reviewed commit. A review on a named container account uses the host checkout's approved base. Follow [custom image qualification](../../legion-repository/references/contained.md#qualify-a-custom-image) after the owner approves a source change. Collect the report and any report fallback.
3. After each run, reject the result at once if `legion wait` records `checkout: changed`, report and fallback included, even when the checkout looks restored. Otherwise check that `git status --porcelain` is empty and `git rev-parse HEAD` still returns the reviewed commit before using its result. Discard the result if either check fails. Record the outcome in the handoff, then close the dispatch. If a gate could not run in the member session, the overseer runs it on the same verified snapshot and records the result.

## Ad hoc and task reviews

Send the same [prompts/review.md](prompts/review.md) brief to each reviewer, with repo rules, base, review commit and any available spec, plan and rulings. Use [dispatch attachments](task-loop.md#dispatch-attachments) for inputs the reviewer needs from `LEGION_INBOX` and mark those inputs as attached in the brief. Keep reports separate so each reviewer works independently. Use one independent verifier per report with [prompts/verify.md](prompts/verify.md). Confirm or refute each finding against file:line evidence. Record refutations and reasons in milestone history.

Keep review volume low, in this order: batched reviews at stop points first (one review over a group's combined diff); a second round only if the first finds many issues; never re-review an approved diff. Verify a member's claim about existing tests on the base commit, not on the member's branch.

**Repository layout**

- So people can find files by purpose, check that new files live with their peers (Repository Topology).
- To keep repository-wide files easy to spot, check that the root holds only those files (Repository Topology).
- To keep one authoritative copy, flag backup or superseded files in the tree (Repository Topology).
- To avoid breaking working paths, check that the author traced who uses each moved or removed file and updated its callers (Repository Topology).
- To keep the task easy to review, flag restructuring the task does not need (Repository Topology).

**Documentation**

- So readers can trust a change, check that each doc describing the changed behavior was updated in the same change (Documentation Stratification).
- So the diff stays small and every doc stays exact, read the word-level doc diff against the base when accepting the result. Send back repeated facts, unrelated rewording and unrequested changes of meaning with the other findings (Documentation Stratification).

Merge confirmed findings by underlying rule and owner type. Rank agreement between independent reviewers first, then severity; report at most one screen to the owner. Ask for the fix round before dispatching [prompts/fix.md](prompts/fix.md). A review never edits the frozen checkout. If [default routing](task-loop.md#default-routing) or the owner's requested diversity cannot be met with configured accounts, record the limitation and ask the owner how to proceed.
