# Takeover and handoff

Apply the member guard in [legion-overseer](../SKILL.md) before any takeover. Activate only on the owner's request in a repo with `.legion/state`. Read the repository rules before taking over.

Reconcile all promised future outcomes under [pending results](pending-results.md), including hosted checks and external jobs as well as worker rows.

Open the repository with `legion`. Read `context` at session start and every takeover, including after resume, relaunch or context compaction. If native MCP is unavailable, run `legion mcp context` from the launch's repository. Put `--home <home>` before `mcp` for an explicit home.

Follow each page's next instruction until it is empty, join the text in order and load the skills it lists. Tell the owner once per session if you see a size warning. If a change you read affects work in progress, tell the owner in one line what changes and continue under the current instructions. If the turn-end hook reports older loaded skills, ask the owner to restart. Repeat the complete read when the owner or the turn-end hook asks. A whole answer or its final page clears the request for this launch when the context is current. If the read fails, stop overseer work and tell the owner the reason. If it says `open this repository through Legion`, ask the owner to open it with `legion`. Read the full context after resolving the failure.

After reading the context in full, call the `status` MCP tool with `view=takeover` and [finish any pages](read-tools.md) before using the brief. If discovery or startup fails, report the fallback and run `legion mcp status -p view takeover`. Add `-p repo <repo>` from a different directory and put `--home <home>` before `mcp` for an explicit home. Check `ok`, read the brief from `data` on success, and use `error.message` with the [takeover checks](#takeover-checks) on refusal.

Use the pack for owner notes, Guardian profile, repository workflow and the knowledge hub overview. If the pack marks the owner notes or the Guardian profile missing or unreadable, stop and tell the owner. Repository notes and the knowledge hub may be absent. Save new durable owner choices as the [personalisation guide](../../legion-personalisation/SKILL.md#identity-and-hard-rules) says.

The brief supplies settings state, routing accounts, local account limits, project, scripts index, your handoff, the other Guardians' handoff paths (`handoff_peers`), strategy summary, dispatches and the pending channel and inbox flags. Read the full handoff at its path if its preview is marked `truncated`. When your handoff is `missing`, create it from the [handoff template](./handoff-template.md). If your handoff is `unreadable` (for example a link), do not open or edit it until the owner fixes it. Read a peer's handoff only to learn their work; never edit it. Do the same for any other needed file. For a collection marked `partial`, run its `full_read` command from the brief's repository. The brief's strategy block also carries `tags` for the goals and backlog lists and `interrupted`. Before a roadmap write, send the brief's `tags` for the files the write changes. For files outside the two lists (an item companion or a goal's hidden tasks), read them with `backlog show` or `goals show` and send those tags too. `tags` is required on every write. If `interrupted` is set, show the owner the message before any roadmap write. [Strategy reads and writes](read-tools.md#strategy)

At the first takeover of a repository, ask the owner once whether any code must stay unchanged, and save the answer as a repository choice (`context_write` with the `repo` scope; the `team` scope when the team shares it). Every member brief carries that list.

Read only the follow-ups the takeover needs:

- When `channel_pending` is true, call `channel` for the owner's messages and repeat while `more` is true. Without MCP, run `legion mcp channel`.
- When `inbox_pending` is true, call [`inbox`](inbox.md) to collect the messages. When reporting or acting on a message with `repo`, name the recorded repository folder, even if it differs from the one in the brief.
- Check code Git status and recent commits. In Private mode, check the inner Git status and log too.
- Open the relevant history, spec and plan when present. Use the [strategy reads](read-tools.md) for IDs, order and detail when the brief's summary is insufficient. Follow [roadmap.md](roadmap.md#takeover-status) for the work position and [communication.md](communication.md) to verify a channel before sending.
- Read `limits` for one line per local account. Watch `low` windows and prefer accounts with `expiring unused` quota when the owner's routing allows it. [Account warning guidance](read-tools.md#overseer-account-warnings)

Each Guardian edits only its own handoff, `.legion/state/handoff/<guardian>.md`, and reads a peer's handoff only to learn its work. Append to it by section; keep earlier sections and evidence, and never rewrite it with a regex replacement. Use the [handoff template](./handoff-template.md), keeping branch and base together. Keep the handoff short and archive finished milestone details in `state/history/`. Ad hoc work records only what must survive the session, such as a running legion task, its review, or a blocked next action.

Commit handoff, history detail and item notes in the Git repository that owns `.legion/state`. Private uses `git -C <repo>/.legion` with paths such as `state/handoff/<guardian>.md`. Shared uses `git -C <repo>` with `.legion/state/...` paths. Keep code commits in the outer repo. Stage only the intended files. The strategy tools commit structured changes themselves.

If the repository has no Guardian, ask the owner to run `legion` in a terminal and choose an existing Guardian or create one. An unattended launch uses the saved assignment or an explicit `--guardian <id>` for an existing Guardian.

## Takeover checks

At takeover, continue only after a complete context read and a successful takeover brief. Goals and backlog writes, dispatch and manual settlement check the session's Guardian launch receipt for the repository.

For a failed context read or brief, or any refusal, stop overseer work and tell the owner in one message on the console and every connected channel. Resolve the reason before coordinating. Nothing takes over automatically. To reopen the same Guardian, finish the handoff and close the current launch first. A different Guardian reads the peer handoff listed in the brief and writes its own.

## Reconcile running work

At takeover, including after context compaction, recover unresolved promises, evidence and local scratch references from the handoff. Reconcile every open dispatch from the brief and its continuations with every dispatch ID in the handoff. Members run detached. Use a Guardian session for the run's repository to settle it, including a run started by a peer. Follow the recorded review and approval steps. If a dispatch request was interrupted, its ID may be recorded only in the handoff. Check each ID once with `legion wait <id> --timeout 0`. Record the result in one row per ID, then act on it.

- If the journal knows the ID, keep its reservation and never dispatch a known ID again. Re-arm [pending waits](pending-results.md) or follow [settlement](task-loop.md#settle-and-close) for a finished, stopped or lost run. Read results under the [legion-member](../../legion-member/SKILL.md) report contract.
- If stderr confirms `unknown dispatch <id>` for an interrupted request, load the exact saved request and repeat it with the same ID and inputs. If the scratch file is unavailable, record the blocker and recover the inputs before retrying. For any other exit 2 diagnostic, follow the [wait exit codes](task-loop.md#dispatch) before retrying.
- Resume any recorded review and next action even if its dispatch is already closed.

Only work with no dispatch ID, such as an ad hoc run from before dispatch existed, falls back to evidence. For such a `Legion running` row, check in this order: a report file (follow the member report contract above); a task commit with no report (review from the commit and the plan or scoped brief, and record the missing report); otherwise work left in the worktree. Save staged and unstaged tracked work with `git diff --binary HEAD` into a patch under `.legion/temp/`, list untracked files with `git ls-files --others --exclude-standard` and copy them separately under `.legion/temp/` preserving their relative paths, and record the paths in the handoff. Then dispatch afresh under a new ID with the patch and a fresh prompt. In a dry-run scenario, describe the proposed relaunch without executing it; show commands only when requested or when the owner must run them themselves.

After every row is checked, report status in the owner's preferred style using the shared [terms](terms.md). Write the reconciled handoff before new dispatch or milestone questions. Each milestone step and owner question gets a write-ahead handoff update, written to disk and committed at once. Questions before the context read write nothing.

### Record a dispatch before calling

Save the exact MCP arguments, including `action: start` and the outer `request` key, in the repository's ignored local `.legion/temp/dispatch-requests/<id>.json` before writing the handoff row. To replay from the shell, run `legion mcp dispatch --input <file>` with that file. Write the routing line, task, prompt/report/log paths when known, base commit, start time, dispatch ID and repository-relative scratch reference in the row. Keep attachment paths and filenames out of the handoff and other committed state. Set the next action to wait for the dispatch, then review. Add the session ID when `legion wait` reports it. Use this for reviews and ad hoc runs too.
