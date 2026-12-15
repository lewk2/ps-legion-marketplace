# Independent reviews

The Judge in [milestone-flow.md](milestone-flow.md) is the milestone end review. Use the same frozen review route for the Judge and every read-only review.

Follow the owner notes in the context pack at each review round, rechecks included ([the rule](../SKILL.md#follow-pack)). Owner preferences settle only the roles they name. Save newly stated preferences using the [shared memory rule](../../legion-personalisation/SKILL.md#identity-and-hard-rules). Follow [default routing](task-loop.md#default-routing) for every choice the owner left open. The reviewer is always distinct from the author. Every Judge selection, including an account the owner named, runs on another provider than the work it judges; if no other provider is usable, record that and ask the owner. Other reviews keep the same-provider fallback of [default routing](task-loop.md#default-routing), with disclosure. If the owner's choices assign the author to review their own code, ask the owner to resolve it. Reviewer content comes from an installed review skill when present. Legion owns dispatch and synthesis.

## Frozen review route

1. Give the reviewer a fixed snapshot so its evidence applies to the reviewed commit and the working branch stays untouched. For a fresh review, put the brief and report under the repository's `.legion/temp/` and let Legion create the checkout. When you prepare a worktree for local checks or a later resume, create it with `git worktree add --detach <review-path> <review-commit>` under `.legion/temp/`. Before dispatch, prepare its configuration and scripts using [lanes.md](lanes.md), including the Private copies (for the overseer's own gate runs, not for the reviewer), and verify it is clean.
2. Follow the [dispatch checklist](task-loop.md#dispatch-checklist) and the [write-ahead handoff](takeover.md#record-a-dispatch-before-calling). Set `mode` to `review` and include the reviewed `commit` and the checklist's `intent` in the `dispatch` tool's `request` object. Use the intent to describe what the review will verify. Then wait and collect as [task-loop](task-loop.md#dispatch) says. State the repository's full-suite policy in the brief ([task loop, step 1](task-loop.md)): the hosted run where hosted checks run the full suite, or the overseer's stop-point gate where they do not. For Antigravity, replace the template's test and file-writing instructions with the `legion-agy` review instructions. For plugin members, give a read-only brief that permits the tracked checks named in the brief and report writing in ignored scratch and forbids editing the checkout or changing Git state. All reviewers get a private checkout containing only the reviewed commit. A review on a named container account uses the host checkout's approved base. Follow [custom image qualification](./contained.md#qualify-a-custom-image) after the owner approves a source change. Collect the report and any report fallback.
3. After each run, reject the result at once if `legion wait` records `checkout: changed`, report and fallback included, even when the checkout looks restored. For a supplied worktree, also verify that `git status --porcelain` is empty and `git rev-parse HEAD` still returns the reviewed commit. Discard the result if either check fails. If a gate could not run in the member session, run it on a verified checkout of the same commit and record the result. Record the outcome in the handoff, then close the dispatch. Legion removes its own checkout if it is still clean and unchanged, and gives its path if inspection is needed.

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
