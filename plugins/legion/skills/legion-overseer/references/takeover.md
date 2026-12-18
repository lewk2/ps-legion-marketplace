# Takeover and handoff

Apply the member guard in [legion-overseer](../SKILL.md) before any takeover. Activate only on the owner's request in a repo with `.legion/state`. Read the repository rules before taking over.

Reconcile all promised future outcomes under [pending results](pending-results.md), including hosted checks and external jobs as well as worker rows.

Open the repository with `legion`. Run `legion context refresh` in its Guardian session at every takeover, including after a resume or relaunch. Run it again after context compaction before resuming overseer work. It rebuilds only this launch's pack and takes no ownership, so other Guardians in the repository keep their own. Add `--repo <repo>` from a different directory and use `legion --home <home> context refresh` for an explicit home.

Read the pack in full when a hook or the refresh command prints its pointer. Load the skills it lists. If the pack lists owner changes that affect work in progress, tell the owner in one line what changes and continue under the new instructions. If the pack reports older loaded skills, ask the owner to restart. Tell the owner once per session if you see its size warning. If the command exits 1 with `context pack not built: <reason>`, or prints the pointer but the pack file cannot be opened, stop overseer work, tell the owner the reason, and resolve it before coordinating. Refresh again and read the rebuilt pack after repair. If the reason says `open this repository through Legion`, ask the owner to open it with `legion`.

After reading the pack in full, call the plugin's `takeover_brief` MCP tool once. If discovery or startup fails, report the fallback and run `legion takeover-brief --json` in the repository or pass `--repo <repo>`. For an explicit home, use `legion --home <home> takeover-brief --json`. Follow the [takeover checks](#takeover-checks) on refusal.

Use the pack for owner notes, Guardian profile, repository workflow and the knowledge hub overview. If the pack marks the owner notes or the Guardian profile missing or unreadable, stop and tell the owner. Repository notes and the knowledge hub may be absent. Save new durable owner choices as the [personalisation guide](../../legion-personalisation/SKILL.md#identity-and-hard-rules) says.

The brief supplies settings state, routing accounts, local account limits, project, scripts index, your handoff, the other Guardians' handoff paths (`handoff_peers`), strategy summary, dispatches and the pending inbox flag. Read the full handoff at its path if its preview is marked `truncated`. When your handoff is `missing`, create it from the [handoff template](./handoff-template.md). If your handoff is `unreadable` (for example a link), do not open or edit it until the owner fixes it. Read a peer's handoff only to learn their work; never edit it. Do the same for any other needed file. For a collection marked `partial`, run its full read command from the brief's repository. The brief's strategy block also carries `tags` for the goals and backlog lists and `interrupted`. Before a roadmap write, send the brief's `tags` for the files the write changes. For files outside the two lists (an item companion or a goal's hidden tasks), read them with `backlog show` or `goals show` and send those tags too. `tags` is required on every write. If `interrupted` is set, show the owner the message before any roadmap write. [Strategy reads and writes](read-tools.md#strategy)

At the first takeover of a repository, ask the owner once whether any code must stay unchanged, and save the answer as a repository choice (`remember` with the `repo` scope; the `team` scope when the team shares it). Every brief carries that list.

Read only the follow-ups the takeover needs:

- When `inbox_pending` is true, use the [inbox read](inbox.md) to collect the messages.
- Check code Git status and recent commits. In Private mode, check the inner Git status and log too.
- Open the relevant history, spec and plan when present. Use the [strategy reads](read-tools.md) for IDs, order and detail when the brief's summary is insufficient. Follow [roadmap.md](roadmap.md#takeover-status) for the work position and [communication.md](communication.md) to verify a channel before sending.
- Read `limits` for one line per local account. Watch `low` windows and prefer accounts with `expiring unused` quota when the owner's routing allows it. [Account warning guidance](read-tools.md#overseer-account-warnings)

Each Guardian edits only its own handoff, `.legion/state/handoff/<guardian>.md`, and reads a peer's handoff only to learn its work. Append to it by section; keep earlier sections and evidence, and never rewrite it with a regex replacement. Use the [handoff template](./handoff-template.md), keeping branch and base together. Keep the handoff short and archive finished milestone details in `state/history/`. Ad hoc work records only what must survive the session, such as a running legion task, its review, or a blocked next action.

Commit handoff, history detail and item notes in the Git repository that owns `.legion/state`. Private uses `git -C <repo>/.legion` with paths such as `state/handoff/<guardian>.md`. Shared uses `git -C <repo>` with `.legion/state/...` paths. Keep code commits in the outer repo. Stage only the intended files. The strategy tools commit structured changes themselves.

If the repository has no Guardian, ask the owner to run `legion` in a terminal and choose an existing Guardian or create one. An unattended launch uses the saved assignment or an explicit `--guardian <id>` for an existing Guardian.

## Takeover checks

At takeover, continue only after a successful takeover brief. Goals and backlog writes, dispatch and manual settlement check the session's Guardian launch receipt for the repository.

For a failed refresh or brief, or any refusal, stop overseer work and tell the owner in one message on the console and every connected channel. Resolve the reason before coordinating. Nothing takes over automatically. To reopen the same Guardian, finish the handoff and close the current launch first. A different Guardian reads the peer handoff listed in the brief and writes its own.

## Reconcile running work

At takeover, including after context compaction, recover unresolved promises, evidence and local scratch references from the handoff. Reconcile every open dispatch from the brief and its continuations with every dispatch ID in the handoff. Members run detached. Use a Guardian session for the run's repository to settle it, including a run started by a peer. Follow the recorded review and approval steps. If a dispatch request was interrupted, its ID may be recorded only in the handoff. Check each ID once with `legion wait <id> --timeout 0`. Record the result in one row per ID, then act on it.

- If the journal knows the ID, keep its reservation and never dispatch a known ID again. Re-arm [pending waits](pending-results.md) or follow [settlement](task-loop.md#settle-and-close) for a finished, stopped or lost run. Read results under the [legion-member](../../legion-member/SKILL.md) report contract.
- If stderr confirms `unknown dispatch <id>` for an interrupted request, load the exact saved request and repeat it with the same ID and inputs. If the scratch file is unavailable, record the blocker and recover the inputs before retrying. For any other exit 2 diagnostic, follow the [wait exit codes](task-loop.md#dispatch) before retrying.
- Resume any recorded review and next action even if its dispatch is already closed.

Only work with no dispatch ID, such as an ad hoc run from before dispatch existed, falls back to evidence. For such a `Legion running` row, check in this order: a report file (follow the member report contract above); a task commit with no report (review from the commit and the plan or scoped brief, and record the missing report); otherwise work left in the worktree. Save staged and unstaged tracked work with `git diff --binary HEAD` into a patch under `.legion/temp/`, list untracked files with `git ls-files --others --exclude-standard` and copy them separately under `.legion/temp/` preserving their relative paths, and record the paths in the handoff. Then dispatch afresh under a new ID with the patch and a fresh prompt. In a dry-run scenario, describe the proposed relaunch without executing it; show commands only when requested or when the owner must run them themselves.

After every row is checked, report status in the owner's preferred style using the shared [terms](terms.md). Write the reconciled handoff before new dispatch or milestone questions. Each milestone step and owner question gets a write-ahead handoff update, written to disk and committed at once. Questions before the context refresh write nothing.

### Record a dispatch before calling

Save the exact MCP arguments, including their outer `request` key, in the repository's ignored local `.legion/temp/dispatch-requests/<id>.json` before writing the handoff row. Write the routing line, task, prompt/report/log paths when known, base commit, start time, dispatch ID and repository-relative scratch reference in the row. Keep attachment paths and filenames out of the handoff and other committed state. Set the next action to wait for the dispatch, then review. Add the session ID when `legion wait` reports it. Use this for reviews and ad hoc runs too.
