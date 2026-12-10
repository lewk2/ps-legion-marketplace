# Takeover and handoff

Reconcile all promised future outcomes under [pending results](pending-results.md), including hosted checks and external jobs as well as worker rows.

Activate only on the owner's request in a repo with `.legion/state`. Either member marker (`LEGION_ROLE=member` or `LEGION_TASK`) disables the overseer. Read the repository rules before taking over.

Open the repository with `legion`. Run `legion lease take` in its Guardian session at every takeover, including a resumed conversation or a relaunch. Run it again after context compaction before resuming overseer work. Repeating from the current holder skips. A new take checks that the launch receipt names this repository and reports the previous holder when replacing it. If you see `open this repository with legion`, ask the owner to open it with `legion`. Add `--repo <repo>` to name the session's repository from a different directory. Use `legion --home <home> lease take` for an explicit home.

Immediately after taking the lease, call the plugin's `takeover_brief` MCP tool once. If discovery or startup fails, report the fallback and run `legion takeover-brief --json` in the repository or pass `--repo <repo>`. For an explicit home, use `legion --home <home> takeover-brief --json`. A Codex MCP call carries `_meta.threadId` from the current conversation. If the host omits it, use the CLI in that conversation to establish ownership. Follow the [lease checks](#lease-checks) on refusal.

Read the notes and Guardian profile from the brief before addressing the owner. Choices saved earlier with `remember` come back in the notes and the repository workflow, whichever tool saved them; the brief also lists any lesson candidates waiting for Reflect. Save new durable owner choices as the [personalisation guide](../../legion-personalisation/SKILL.md#identity-and-hard-rules) says. The brief also supplies settings state, routing accounts, project, workflow, scripts index, handoff, strategy summary, dispatches, knowledge index and pending inbox flag. For a needed file marked `truncated`, read its full path. For a collection marked `partial`, use its full read command from the brief's repository or open the knowledge index. Get all dispatch IDs and any omitted handoff rows before reconciling.

Read only the follow-ups the takeover needs:

- When `inbox_pending` is true, use the [inbox read](inbox.md) to collect the messages.
- Check code Git status and recent commits. In Private mode, check the inner Git status and log too.
- Open the relevant history, spec and plan when present. Use the [strategy reads](read-tools.md) for IDs, order and detail when the brief's summary is insufficient. Follow [roadmap.md](roadmap.md#report-status) for the work position and [communication.md](communication.md) to verify a channel before sending.
- Check the launch account's limits when the warning check is due. [Account warning guidance](read-tools.md#overseer-account-warnings)

Only the lease holder edits the handoff. Use the [handoff template](handoff-template.md), keeping branch and base together. Adopt its stage, activity and evidence lines on the next ordinary handoff edit. Keep the handoff short and archive finished milestone details in `state/history/`. When direct work settles, commit its outcome under `## Recent evidence`, citing its code commit when available. Keep any running task, review or blocked next action needed for takeover.

Commit handoff, history detail and item notes in the Git repository that owns `.legion/state`. Private uses `git -C <repo>/.legion` with paths such as `state/handoff.md`. Shared uses `git -C <repo>` with `.legion/state/...` paths. Keep code commits in the outer repo. Stage only the intended files. The strategy tools commit structured changes themselves.

If the repository has no Guardian, ask the owner to run `legion` in a terminal and choose an existing Guardian or create one. An unattended launch uses the saved assignment or an explicit `--guardian <id>` for an existing Guardian.

If two Codex conversations share a launch, explicitly taking the lease moves it to the calling conversation. Release and dismiss require the conversation that currently owns it. If the previous overseer is still polling the same Telegram bot, the new Codex launch starts receiving Telegram messages after the previous poller stops.

## Lease checks

At takeover, continue only after a successful takeover brief. Immediately before launching a member, run `legion lease status` and continue only if it prints `yours`. Goals and backlog writes check the lease themselves.

If Legion reports an unreadable lease, run `legion lease take` and repeat the failed check. For any other failed lease check or refusal, stop overseer work and tell the owner in one message on the console and every connected channel. If another session took over, use `legion lease status` to identify it and direct the owner there. Keep the lease while waiting for the owner. Run `legion lease release` from the same session when the owner ends overseer work or hands over.

## Reconcile running work

At takeover, reconcile the union of the dispatch IDs from the brief and its continuations and the dispatch IDs in the handoff. After context compaction, retake the lease, refresh the dispatch list with the [status read](read-tools.md), and reread the handoff. Members run detached. The list omits closed dispatches, and an interrupted dispatch call may have left its ID only in the handoff. Poll each ID once with `legion wait <id> --timeout 0` and never dispatch a known ID again. Record the result in one table row per ID, then act on it.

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

For every terminal result (`done`, `failed`, `stopped`, `lost`, open or already closed), preserve the milestone ID and stage. Set `Activity: reviewing reports` and `Next action: review task N report, then indexed gates` before running a gate or another task action. Once collected, commit a receipt under `## Recent evidence` naming the dispatch ID, collected outcome and exact path of any report or fallback used. Keep the run state, commit, checks and next action in the handoff. Then call `dispatch_close` with the ID and remove its running row. `dispatch_close` needs the lease of the row's repository, and repeating it is safe.

Only work with no dispatch ID, such as an ad hoc run from before dispatch existed, falls back to evidence. For such a `Legion running` row, check in this order: a report file (review it as above); a task commit with no report (review from the commit and the plan or scoped brief, and record the missing report); otherwise work left in the worktree. Save staged and unstaged tracked work with `git diff --binary HEAD` into a patch under `.legion/temp/`, list untracked files with `git ls-files --others --exclude-standard` and copy them separately under `.legion/temp/` preserving their relative paths, and record the paths in the handoff. Then dispatch afresh under a new ID with the patch and a fresh prompt. In a dry-run scenario, describe the proposed relaunch without executing it; show commands only when requested or when the owner must run them themselves.

After every row is checked, report status in the owner's preferred style using the shared [terms](terms.md). Write the reconciled handoff before new dispatch or milestone questions. After completion, record commit/check/report evidence, remove its row, and set the next action. Each milestone step and owner question gets a write-ahead handoff update, written to disk at once and committed with its stage. Questions before taking the lease write nothing.

### Record a dispatch before calling

Save the exact MCP arguments, including their outer `request` key, in the repository's ignored local `.legion/temp/dispatch-requests/<id>.json` before writing the handoff row. Write the routing line, task, prompt/report/log paths when known, base commit, start time, dispatch ID and repository-relative scratch reference in the row. Keep attachment paths and filenames out of the handoff and other committed state. Set the next action to wait for the dispatch, then review. Add the session ID when `legion wait` reports it. Use this for reviews and ad hoc runs too.
