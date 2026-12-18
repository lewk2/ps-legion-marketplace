# Task loop

Use the terms and work sizes in [the overseer skill](../SKILL.md#terms-and-work-size).
Keep each dispatched worker owned through its report, review and owner update under [pending results](pending-results.md). For planned work, move the task to `active` at dispatch, `waiting` with `waitingOn` for a blocker, back to `active` on resume, and `done` after acceptance. Follow the milestone's task order and dependencies when selecting parallel lanes. Route a task cut via its milestone's [scope record and backlog extraction](roadmap.md#pick-up-and-extract-scope), then mark the task `dropped` with the reason. Keep its number through milestone close.

1. Read the task from the plan and its spec. For a small request, follow [Side work](roadmap.md#side-work) from its scoped brief through closure after delivery. Dispatch inside the assigned repository worktree. Put the available spec and plan, rules file, base commit, file scope, checks, commit message, and stop points into [prompts/task.md](prompts/task.md). So the result is easy to find and its docs stay true, place each new file beside its peers and include every doc that describes the changed behavior in the file scope (Repository Topology, Documentation Stratification). Fill `{DOCS}` with those paths or “none, because …” and include any doc updates in the same commit. For an ad hoc brief, omit absent plan/spec inputs from the prompt. Fill `{NAMED_APIS}` with the library or framework functions the plan names for the task and `{SIZE}` with its estimate. Use [Check ownership](#check-ownership) to fill the check and full-suite slots. Fill `{PROTECTED}` with the repository's unchanged-code list and `{RULING_SCOPE}` with where each ruling applies and where it does not (“none” when empty). Size each task as one reviewable pull request. Follow [dispatch attachments](#dispatch-attachments) for the attachment line and any strategy evidence the member needs. Use `legion-member` for the worker contract.
2. Work through the [dispatch checklist](#dispatch-checklist) before choosing or launching a run. If no legion account is usable, follow [milestone-flow.md](milestone-flow.md#execution-choice) for a milestone. For ad hoc work, use the [overseer's in-session fallback](../SKILL.md#identity-and-hard-rules) if possible. Otherwise record the blocked next action and tell the owner.
3. Create the task prompt and report paths under the assigned worktree's `.legion/temp/` (use the repository's `.legion/temp/` for a review with no supplied worktree). Set the host destination in `request.report` and keep it out of the task prompt because Legion puts the member's destination in the staged brief. Choose the dispatch ID and follow the [write-ahead handoff](takeover.md#record-a-dispatch-before-calling) **before** calling `dispatch`. Record the effective `task_key` with the recovery record. For a resume, use the prior run’s key even if the saved request omits it. Call the [`dispatch` MCP tool](#dispatch) from a Guardian session for the repository. The tool uses the selected account's worker and the tool skill's plan script. Then follow [pending results](pending-results.md) for the wait. A simulation describes the proposed dispatch without making it; show commands only when requested or when the owner must run them themselves.
4. [Settle and close](#settle-and-close) each dispatch as its result arrives. Review the saved evidence, inspect status, commit message, changed-file list and risky changes against the task scope, and compare code, tests and docs separately with the estimate. Explain material growth, including work in a part estimated at zero, and send back hand-built code that duplicates a library or helper. Apply the "Repository layout" and "Documentation" checks in [reviews.md](reviews.md#ad-hoc-and-task-reviews). Check tests, script results, open questions, encoding and user rulings. Use the fixed before/after gates in `workflow.md` and `scripts/index.md`. Never run a missing or unindexed gate. If you supplied the linked worktree, remove it with plain `git worktree remove` once its reports and patches are archived ([lanes](lanes.md)).
5. If a real defect remains, add the scoped fix to the plan or ad hoc brief before dispatch. A scope or API question goes to the owner. Use [placement rules](#placement-rules) for capability failures and [limit hit guidance](#when-an-account-hits-a-limit) for exhaustion. Do not amend or force-push. Record the result, run the [pace check](../SKILL.md#pace-check) after acceptance, and write and commit the next handoff state before the next task.

**System coherence**

- To keep fixes inside the design, pause work that would change an approved decision, and get the owner's ruling before a third fix round on one task. Return growth to the split, never to a percentage cut (System Coherence).

Carry the approved design decisions that govern each task into its brief as concrete instructions.

Legion writes its report; overseer alone writes handoff. Delivery follows `workflow.md` and owner rulings. Do not merge to main for `merge-request` delivery.

Before dispatch in a worktree, prepare its configuration and scripts using [lanes.md](lanes.md), including the Private copies, which are for the overseer's own gate runs in that worktree. In Private mode, all worktrees share `.git/info/exclude`. The `.legion/` entry keeps each worktree's prompts, reports, and logs out of code Git. Commit state through the owning Git repository in [takeover.md](takeover.md).

## Check ownership

Before staging a task, fix or investigation brief, fill `{CHECK_COMMAND}` with the actual tracked command for the affected tests. Narrow a fix brief to its findings. For an investigation, name any allowed reproduction or stress checks too, or specify “Report only” when the assignment is limited to inspection. Use the [frozen review route](reviews.md#frozen-review-route) for review permissions. Indexed gates and overseer wrappers stay with the overseer and are excluded from member briefs.

Fill `{FULL_SUITE_OWNER}` with the hosted check when it runs the repository's full suite. Skip a local full run before push in that case. Otherwise name the overseer, who runs the full gate once at the stop point before merge. For a hosted failure, diagnose it, use targeted tests for the fix, push and obtain the new hosted result ([pending results](pending-results.md)).

## Dispatch checklist

Start here for every dispatch, resume, review round (including rechecks) and replacement. Use this checklist to choose the account and model that will actually launch.

1. Follow the owner notes, repository choices and Guardian profile in the [context pack](../SKILL.md#follow-pack). Apply [placement rules](#placement-rules), including the SSH worker tool-version check, before any default routing. Check [first legion dispatch](#first-legion-dispatch) consent, exclusions and paid-use approval before launch. Resume only on the original account and worktree.
2. Use [default routing](#default-routing) for account and reviewer selection and [model tiers](#model-tiers) for model choice and cost consent. Apply the research and design tier rule before launch. Split long work into bounded outcomes at points where another member can pick it up. Use an authorized account the owner can spare, following their notes about protected accounts and resets.
3. Prefer `expiring unused` quota when routing allows it. Follow [account limits](read-tools.md#account-limits) for current readings. Unknown capacity or an unknown reset allows ordinary admission without a quota warning. A spent window with a known future reset blocks dispatch if it covers the whole account or its model scope matches the dispatch's model ID exactly. Apply a quota block to a pool mate only if its own current reading shows the same exhausted window and scope. A mate with quota left for the dispatch stays eligible. Count running members across the pool before adding a parallel lane. For a block, use [the limit hit guidance](#when-an-account-hits-a-limit).
4. Write one routing line with the task, tier, account, model, and the notes line followed. Put it in the handoff row and at the top of the dispatch message. A run without a routing line is not dispatched.
5. Write `request.intent` in one or two plain sentences on why this run is needed and what it changes. Use 1–200 characters on one line. Give the member its instructions in the brief.

### When an account hits a limit

The selected skill reads quota diagnostics from the member's output. A clear quota error from the account establishes exhaustion for that run. If a member is still running, follow the usual wait flow and read its final result. Collect the journal result, report or fallback, and save any available partial work as a patch. Tell the owner what finished and when the account resets, if known. Use the [dispatch checklist](#dispatch-checklist) for any replacement, including a pool mate, and send only the remaining brief as a fresh run. You can also wait in the background when supported. After reset, reapply the checklist before resuming. An unknown reset gives no time to schedule a retry.

For a large merge, give one member a single group of conflicts and its focused checks. If that account hits its limit, collect the report and inspect the worktree for resolved and unfinished conflicts. Give an allowed account only the remaining conflicts and checks, or wait for the reset and check again before continuing on the same account.

## Model tiers

Use the cheapest tier whose capability covers the task. Step up after a failure. A tier means the same capability on every provider.

- **Light** follows exact written steps with little judgement. Examples include named fixes, doc edits, mechanical moves, digests, and judging against a fixed form.
- **Fast** handles small, self-contained work that calls for judgement in one place.
- **Working** builds across files, writes tests, and debugs to a spec.
- **Strong** holds the whole system in view for research, design, planning, reviews, and unclear failures.
- **Frontier** tackles the hardest open problems, only on the owner's word.

The milestone Judge's provider rule is in [default routing](#default-routing). Keep model names in owner notes and the knowledge hub. Do not discover models or offer model lists for subscription accounts. Pass the full versioned name when selecting a model. Omit the flag when notes name none and the account default fits.

Research and design use the strong tier the owner allowed so the scope and design reflect the whole system. Launch with the account and model selected in the routing line. If the owner's named research model is unavailable, say so before spending on a substitute. Use an account default only when it fits the allowed tier and the owner's model choice.

Before the first strong-tier choice, read notes and the current conversation for an answer. If none exists, ask once: “Stronger models can cost more. May I use them for reviews, design and planning?” Wait for the answer. Save a free-form line in owner notes, such as “Strong models are allowed for reviews and design.” Save a refusal too, such as “Use each agent's default model; do not choose stronger models.” On refusal, pass no model flag. Never ask again while notes hold an answer; only a later owner change replaces it.

Tell the owner once: “The overseer works best when you start its session on a stronger model; it cannot switch its own model.” Record that this was said in owner notes so later sessions do not repeat it.

## Foundry runs

For a Foundry agent, match the requested tier against deployment names or models using [legion-personalisation](../../legion-personalisation/SKILL.md)'s Foundry model mapping. Pass the newest matching deployment name. If the word has no match or the newest versions tie, ask the owner about that choice only.

## Dispatch

If dispatch says a tool cannot run as a member, choose a member account for that work.

Local dispatch needs a fresh run folder. If admission reports a leftover folder or a link in the run path, tell the owner which path Legion refused and relay the correction in the message.

For container runs, choose a dedicated container account. Runs on separate targets can share the account in separate containers. Submit host paths. Legion starts a fresh container with a one-commit checkout, confirms it stopped before opening its result, publishes the evidence to the reserved paths and removes the container. Follow [settlement](#settle-and-close) before closing a lost or stopped run or reusing its target. Review the imported diff before running the worktree on the host. The dedicated account folder persists across runs. Use [legion-member](../../legion-member/SKILL.md) for private checkout inputs and outputs.

If closure reports pending container cleanup, retry shortly while startup finishes or once the same Docker engine is available. If the recorded engine and its containers are permanently gone, ask the owner to clear the named dispatch from a host terminal with `legion forget-container <id> --engine-gone`. Settle the result separately before retrying closure.

For SSH, the member sees only the admitted commit, its brief and the supplied attachments. Include any older history it needs in the brief. Leave `expected_minutes` optional for SSH runs. The runner uses the heartbeat to detect silence independently of the estimate. [Remote workers](https://github.com/BlackGad/ps-legion-marketplace/blob/main/docs/reference.md#remote-workers)

Call `dispatch` with one `request` object. In it, set `id` (a new name for each run), `account`, `mode` (`build` or `review`), `intent` from the checklist (for example, `"intent": "Recent runs are hard to find. Show closed runs in status."`), and the absolute paths `brief`, `report` and `repo`. Supply `worktree` for a build or a resume. For a fresh review, follow the [frozen review route](reviews.md#frozen-review-route). Add `model` only as the [model tiers](#model-tiers) allow, `commit` for a review, `resume` with the earlier dispatch ID to continue a run on its account and folder, `task` as a one-line title, `expected_minutes` when you have an estimate useful for the overdue label, and `attachments` as the list of absolute host file paths the member needs in its inbox. Omit the field or pass an empty list when there are no attachments. Include each needed file in the new request when resuming. Record the task's first activation once in the handoff and keep it through waits, retries, resumes and reviews; each dispatch keeps its own start and estimate. Legion refuses an unknown account, a missing Guardian launch receipt for the repository and brief or report paths outside the assigned scratch directory; it never judges routing, so apply the routing line yourself. The receipt includes the evidence paths and warns if the attachments exceed 1 GiB. The receipt marks the live account check pending until the runner checks before staging. Follow the limit hit guidance if wait reports exhaustion. Use `attention.wait` to find runs that need a wait and `attention.collect` to find finished runs to collect. If `attention.error` is present, follow the normal wait for the receipt's ID. If the call is cut off, follow [dispatch recovery](takeover.md#reconcile-running-work). If repeat or resume reports that the earlier run has no recorded worker, settle any outstanding result and start a fresh dispatch with a new ID. [Dispatch inputs and results](https://github.com/BlackGad/ps-legion-marketplace/blob/main/AI.md#mcp-tools)

`legion wait <id>` prints one result and exits: 0 done, 1 failed, 2 unknown ID or bad usage (read the one stderr line: `unknown dispatch <id>` is an ID that was never reserved; anything else is a usage or journal error to fix before retrying), 3 stopped, 4 lost, 5 still pending or `overdue` (past `expected_minutes`). The first line is the state: `done`, `failed`, `stopped`, `lost`, `pending` or `overdue`, with the exit code and minutes. It is followed by `report:` and `fallback:` (each with its path and `present` or `missing`), `bundle:` (when a failed or stopped build left a bundle), `log:`, and, when known, `session:` and `checkout:` (a review's snapshot result; `changed` means the reviewed checkout was modified). Reviews follow the [frozen review route](reviews.md#frozen-review-route) with `mode` set to `review`.

For roadmap work, send `task_key` as `<milestone-id>/<n>`. Omit it for unrelated work. Keep the newest tag from the last strategy read as the pre-dispatch tag. If you receive `active dispatch for this task: <id>`, call `activity` from that tag and look for the `dispatch: started` entry with that exact dispatch ID. Tell the owner the holding ID and use only the entry's `by` field to name the starter. If you have no tag, the cursor is refused as stale, the entry is missing or `by` is empty, give the ID and say the starter is unknown. Then choose other work or ask the Guardian the entry names.

### Settle and close

Any Guardian of the run's repository can settle it. After a lost or stopped run, keep its ID, worktree and outputs reserved in the handoff and run `legion collect <id>` to settle the result or retry cleanup. If an update force-stopped the run, collect it before releasing the worktree. Exit 4 means retry after connectivity returns or Docker can confirm the stop. A late result can settle as done or failed. A stopped run keeps its stop reason and can return sealed diagnostics. For an unsettled result, follow [remote collection](https://github.com/BlackGad/ps-legion-marketplace/blob/main/docs/reference.md#collect-a-remote-result) and report unconfirmed cleanup to the owner. Ask the owner before abandoning an indeterminate result with `legion collect <id> --abandon`. Explain that abandonment releases the reservation and gives up any later result.

Read the report or the fallback named by `legion wait` under the [legion-member](../../legion-member/SKILL.md) report contract. Collect the log, any task commit and worktree changes. Wait and collect show recorded failure reasons. Local run I/O errors include the affected path. For tool-specific failures, use the selected tool skill's run guidance. For other nonzero exits without a report, use the member error output path when shown. Read intermediate output with MCP `progress` or `legion progress <id>`.

A saved bundle comes from a failed member. Before closing the dispatch, open the bundle in a throwaway clone that has the base commit, check it with `git bundle verify`, and read the diff before bringing over any changes. [Review command](https://github.com/BlackGad/ps-legion-marketplace/blob/main/docs/reference.md#collection-and-import)

For every settled run, open or already closed, leave the milestone’s stored stage untouched while reviewing reports. Save the state, report or fallback path, commit and checks in the handoff. Set `Activity: reviewing reports` and record the exact `Next action`, such as reviewing the task report and then running indexed gates. Then call `dispatch_close` and remove the terminal running row after closure. Close checks your Guardian launch for the run's repository and is safe to repeat after a restart. Use `legion dispatch-close <id>` if MCP is unavailable. Use the returned account limits for the next routing decision. Keep the review activity and next action current through gates and acceptance.

### Dispatch attachments

For builds and reviews, supply needed ignored, untracked or external files through the `attachments` list inside `request`. Replace their paths in the brief with inbox basenames and tell the member to read them from `LEGION_INBOX`. Use checkout-relative paths for inputs in the admitted commit. Fill `{ATTACHMENT_BASENAMES}` where the template includes it and drop the attachment line when there are no attachments. Never attach private gate scripts (`.legion/scripts/`): members run the tracked check named in the brief. Before dispatch or resume, if the member will lack a needed live strategy read, put the minimum relevant extract in the brief or a read-only attachment. Keep owner notes and private state files out of these inputs.

## Dispatches and updates

Each dispatch registers its runner so an update's global stop reaches it. The terminal update shows affected dispatches before asking for approval. A dispatch force-stopped by an update keeps its worktree reserved. Follow [settlement](#settle-and-close) before reusing that worktree. An overseer restart leaves member runs in progress when no global stop was issued.

## Placement rules

Save explicit owner placement rules wherever they state them, such as "all Windows testing goes to <worker>". Use [legion-personalisation](../../legion-personalisation/SKILL.md) for `remember`, choosing repository or global scope by the rule's meaning. Apply saved rules before default routing and reuse them on later runs.

List the task's operating system, GPU or other hardware, driver, tool and service needs. Match those needs to the [account's placement](read-tools.md#placement-and-system). Verify local needs against the host. A Legion container is Linux without access to a host GPU. For SSH, use the recorded worker system. An unknown system or capability leaves the placement unverified.

- If an SSH worker's system is missing, use the authorized remote deployment flow in [legion-personalisation](../../legion-personalisation/SKILL.md) to record it before dispatch. Legion checks tool support for the recorded system at account add and dispatch.
- Before SSH dispatch, check the last approved `legion remote deploy <alias>` result for the selected worker and tool version. If it gives no version, use only the owner's saved answer for that worker and tool, which applies until that worker's next deploy. If the deploy gives no version and there is no current answer, ask the owner after sign-in before dispatching. The owner can override the version at any time by stating it. Use [legion-personalisation](../../legion-personalisation/SKILL.md) to save the answer or override in the repository choices as a dated observation with the owner as its source, replacing any previous answer for that worker and tool. Host versions, the worker OS and the SSH plugin version cannot prove it. Members never launch an agent CLI to supply this evidence.
- The OS proves only the operating system. Read dated repository observations for the intended placement first. For a need still unknown, use a short, authorized read-only probe on the intended account that checks only that need. Apply the checklist to the probe's own prerequisites and keep member restrictions in force. Dispatch the full task only after there is evidence the placement meets its needs.
- Use `remember` to save verified findings from probes and capability failures as dated, sourced repository observations tied to the placement. Keep observations separate from owner rules. Quota, transient and unrelated failures give no capability evidence. Reuse applicable findings and stop dispatching work to a known mismatch. If a tool is missing or the wrong version, leave installation to the owner's approved setup flow.
- If a binding placement rule conflicts with capability, consent or limits, pause and ask the owner one question. For unbound work, use another eligible placement only after reapplying the checklist. If none is eligible, ask the owner.

## Default routing

Owner notes win for the roles they name and for any model they specify. Follow the owner's recorded review preferences for every review. After applying the rules below, use task tier, capacity and cost to choose among the remaining eligible accounts. Say which account you chose.

The reviewer is never the author. For task and ad hoc reviews left open by the owner's notes, prefer an eligible reviewer on a different provider from the builder. If none is eligible, use a distinct eligible account on the builder's provider.

Choose the Judge, including one the owner's notes name, on another provider than the work it judges where one is eligible. If the notes require otherwise, no distinct account can review, a binding instruction cannot be met, or the Judge has no eligible account on another provider, record the limitation and ask the owner before launching.

## First legion dispatch

Read notes and the current conversation for the owner's legion access answer. If an explicit answer exists, follow it and record it in notes if missing. Never ask again. If no answer exists, explain and ask before the first dispatch:

Describe the placement of the selected account and the access the task needs. Local members use the owner's host rights and installed tools. SSH members use the worker login's rights and tools. Container members use an image for the selected tool built from the default base or a named base approved by the owner. They have a dedicated account mount and public network access. Each gets a private one-commit checkout. Ask whether the owner allows Legion work with those rights. [Member placement](https://github.com/BlackGad/ps-legion-marketplace/blob/main/docs/reference.md#member-placement)

Wait for the answer. Record approval or refusal as a plain sentence in owner notes, then re-read them. Reuse an explicit answer already given in the conversation. A refusal leaves legion unused; follow the execution fallback above. Only an explicit later change from the owner replaces the recorded answer. Add no JSON setting.
