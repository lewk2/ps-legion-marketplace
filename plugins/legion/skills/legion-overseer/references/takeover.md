# Takeover and handoff

Reconcile all promised future outcomes under [pending results](pending-results.md), including hosted checks and external jobs as well as worker rows.

Activate only on the owner's request in a repo with `.legion/state`. Either member marker (`LEGION_ROLE=member` or `LEGION_TASK`) disables the overseer. Read the repository rules before taking over.

Open the repository with `legion`. Run `legion lease take` in its Guardian session at every takeover, including after a resume or relaunch. Run it again after context compaction before resuming overseer work. A new take checks the launch receipt and reports the previous holder when replacing it. A repeat refreshes the context pack and leaves the lease in place. Add `--repo <repo>` from a different directory and use `legion --home <home> lease take` for an explicit home.

Read the pack in full when a hook or the lease command prints its pointer. Load the skills it lists. If the pack lists owner changes that affect work in progress, tell the owner in one line what changes and continue under the new instructions. If the pack reports older loaded skills, ask the owner to restart. Tell the owner once per session if you see its size warning. If the command reports `context pack not built`, or prints the pointer but the pack file cannot be opened, stop overseer work, tell the owner, and read the rebuilt pack after repair. If it says `open this repository with legion`, ask the owner to open it with `legion`.

Immediately after taking the lease, call the plugin's `takeover_brief` MCP tool once. If discovery or startup fails, report the fallback and run `legion takeover-brief --json` in the repository or pass `--repo <repo>`. For an explicit home, use `legion --home <home> takeover-brief --json`. When the lease names a conversation, the brief checks the identity supplied by the MCP call. If the request omits it, run the CLI in the lease-holding conversation. Follow the [lease checks](#lease-checks) on refusal.

Use the pack for owner notes, Guardian profile, repository workflow and the knowledge hub overview. If the pack marks the owner notes or the Guardian profile missing or unreadable, stop and tell the owner. Repository notes and the knowledge hub may be absent. Save new durable owner choices as the [personalisation guide](../../legion-personalisation/SKILL.md#identity-and-hard-rules) says.

The brief supplies settings state, routing accounts, local account limits, project, scripts index, handoff, strategy summary, dispatches and the pending inbox flag. Read the full handoff at its path if its preview is marked `truncated`. Do the same for any other needed file. For a collection marked `partial`, run its full read command from the brief's repository.

At the first takeover of a repository, ask the owner once whether any code must stay unchanged, and save the answer as a repository choice (`remember` with the `repo` scope; the `team` scope when the team shares it). Every brief carries that list.

Read only the follow-ups the takeover needs:

- When `inbox_pending` is true, use the [inbox read](inbox.md) to collect the messages.
- Check code Git status and recent commits. In Private mode, check the inner Git status and log too.
- Open the relevant history, spec and plan when present. Use the [strategy reads](read-tools.md) for IDs, order and detail when the brief's summary is insufficient. Follow [roadmap.md](roadmap.md#report-status) for the work position and [communication.md](communication.md) to verify a channel before sending.
- Read `limits` for one line per local account. Watch `low` windows and prefer accounts with `expiring unused` quota when the owner's routing allows it. [Account warning guidance](read-tools.md#overseer-account-warnings)

Only the lease holder edits the handoff. Append to it by section; keep earlier sections and evidence, and never rewrite it with a regex replacement. Use the [handoff template](./handoff-template.md), keeping branch and base together. Keep the handoff short and archive finished milestone details in `state/history/`. Ad hoc work records only what must survive the session, such as a running legion task, its review, or a blocked next action.

Commit handoff, history detail and item notes in the Git repository that owns `.legion/state`. Private uses `git -C <repo>/.legion` with paths such as `state/handoff.md`. Shared uses `git -C <repo>` with `.legion/state/...` paths. Keep code commits in the outer repo. Stage only the intended files. The strategy tools commit structured changes themselves.

If the repository has no Guardian, ask the owner to run `legion` in a terminal and choose an existing Guardian or create one. An unattended launch uses the saved assignment or an explicit `--guardian <id>` for an existing Guardian.

If two Codex conversations share a launch, explicitly taking the lease moves it to the calling conversation. Release and dismiss require the conversation that currently owns it. If the previous overseer is still polling the same Telegram bot, the new Codex launch starts receiving Telegram messages after the previous poller stops.

## Lease checks

At takeover, continue only after a successful takeover brief. Immediately before launching a member, run `legion lease status` and continue only if it prints `yours`. Goals and backlog writes check the lease themselves.

If Legion reports an unreadable lease, run `legion lease take` and repeat the failed check. For any other failed lease check or refusal, stop overseer work and tell the owner in one message on the console and every connected channel. If another session took over, use `legion lease status` to identify it and direct the owner there. Keep the lease while waiting for the owner. Run `legion lease release` from the same session when the owner ends overseer work or hands over.

## Reconcile running work

At takeover, including after context compaction, recover unresolved promises, evidence and local scratch references from the current handoff. Reconcile every open dispatch from the brief and its continuations with every dispatch ID in the handoff. Members run detached. An interrupted dispatch call may have left its ID only in the handoff. Poll each ID once with `legion wait <id> --timeout 0` and never dispatch a known ID again. Record the result in one table row per ID, then act on it.

| `legion wait` result | Action |
| --- | --- |
| `unknown dispatch <id>` (exit 2) | The call never reserved a row. Load the exact request from the local scratch reference and repeat `dispatch` with the same ID and inputs. If the scratch file is unavailable, record the blocker and recover the inputs before retrying. |
| `pending` or `overdue` (exit 5) | Still running. Re-arm one `legion wait <id>` with your tool's wait style. |
| `done` | Collect by ID: read the report or the fallback `legion wait` names, the log and any task commit, and review it. Reports are reviewed with `legion-member/references/report-format.md`: commit, scope, checks and questions. |
| `failed` | Collect the evidence first (report, fallback, log, commit, worktree changes), then decide the next action from it. |
| Run force-stopped by `legion update` | Run `legion collect <id>` to settle it and collect its evidence; the worktree stays reserved until then. |
| `stopped` otherwise | Collect the evidence first, as for `failed`. |
| `lost` (exit 4) | Keep the dispatch ID and worktree reservation in the handoff and run `legion collect <id>`. A late result comes back as done or failed. |
| Result still unsettled, including a `lost` or `stopped` run | Keep the dispatch ID and worktree reservation in the handoff. Use [remote collection](../../../../../docs/reference.md#collect-a-remote-result) before closure. Ask the owner before abandoning. |

For every terminal result (`done`, `failed`, `stopped`, `lost`, open or already closed), leave the milestone’s stored stage untouched while reviewing reports. Set `Activity: reviewing reports` and `Next action: review task N report, then indexed gates` before running a gate or another task action; save the evidence (state, report or fallback path, commit, checks) and the next action to the handoff; then call `dispatch_close` with the ID and remove its running row. Close needs the lease of the row's repository, and repeating it is safe. Use `legion dispatch-close <id>` if the MCP tool is unavailable. Use the returned account limits for the next routing decision.

Only work with no dispatch ID, such as an ad hoc run from before dispatch existed, falls back to evidence. For such a `Legion running` row, check in this order: a report file (review it as above); a task commit with no report (review from the commit and the plan or scoped brief, and record the missing report); otherwise work left in the worktree. Save staged and unstaged tracked work with `git diff --binary HEAD` into a patch under `.legion/temp/`, list untracked files with `git ls-files --others --exclude-standard` and copy them separately under `.legion/temp/` preserving their relative paths, and record the paths in the handoff. Then dispatch afresh under a new ID with the patch and a fresh prompt. In a dry-run scenario, describe the proposed relaunch without executing it; show commands only when requested or when the owner must run them themselves.

After every row is checked, report status in the owner's preferred style using the shared [terms](terms.md). Write the reconciled handoff before new dispatch or milestone questions. After completion, record commit/check/report evidence, remove its row, and set the next action. Each milestone step and owner question gets a write-ahead handoff update, written to disk and committed at once. Questions before taking the lease write nothing.

### Record a dispatch before calling

Save the exact MCP arguments, including their outer `request` key, in the repository's ignored local `.legion/temp/dispatch-requests/<id>.json` before writing the handoff row. Write the routing line, task, prompt/report/log paths when known, base commit, start time, dispatch ID and repository-relative scratch reference in the row. Keep attachment paths and filenames out of the handoff and other committed state. Set the next action to wait for the dispatch, then review. Add the session ID when `legion wait` reports it. Use this for reviews and ad hoc runs too.
