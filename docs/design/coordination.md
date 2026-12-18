# Coordination between overseers

**Status: Shared work built.** Strategy writes use one repository guard, check destructive changes, run from the main checkout, and maintain the head, log and file table. Outside edits are logged at the start of each strategy call, reads included. Interrupted writes block further writes until `legion repair`. Strategy reads and write results return tags, every strategy write requires the tags its caller saw, and `activity` reads the log from a tag. Dispatch start, collection, abandonment and close, and saved notes add informational entries to the log. A dispatch with a `task_key` is refused while another unsettled dispatch in the same repository holds that key. Each Guardian has its own handoff file and inbox. Strategy writes, `legion repair`, dispatch admission and manual settlement require a Guardian launch receipt for the repository. Context refresh, the takeover brief and saved notes also require that receipt, and members keep list and show. [Rollout](#rollout) lists the planned steps.

Several overseers (Guardians) can work in one repository without a lease. They change state only through Legion's API (CLI and MCP). Legion stamps every change with a **tag**, and a state file's current tag is its version. A write sends the tags its caller saw. If a file changed since then, Legion refuses and names the file. The overseer reads the log from that tag, learns who changed what, rereads, and then retries, moves on or asks the other overseer.

| Entity | What it is |
| --- | --- |
| Tag | Legion's stamp for one change: unique, increasing, decodable to a local time |
| Head | Durable record of the last issued tag and any write in progress |
| Log | The last 1000 changes: tag, who, what, files. Temporary, not history |
| File table | Each state file's current tag and the hash of the bytes Legion last saw or wrote |

History stays in Git: every strategy write is one commit, and closed items get rows in the yearly history files.

## Tags

A tag is the number of microseconds since 1970 on the local clock, in lowercase base36, such as `hp5ydxf1da`. That is 10 characters until about 2086, so tags compare correctly as text. Legion issues each tag inside its command as `max(now, last issued + 1 µs)`. Callers never make tags. All overseers of a repository run on one computer and share its clock.

## The repository guard

One lock covers everything on this page. The repository guard lives in the Git directory (`overseer.lock.takeover`). Strategy reads and writes, log appends, `remember` and `dismiss` hold it for their short critical section, and interactive callers wait up to 5 seconds to acquire it, including for dispatch admission, collect and close. Background settlement waits up to 60 seconds. Dismiss and the turn-end hook attempt the guard without waiting. A timeout reports that the repository is busy. I/O failures report their own error. Admission holds the home dispatch lock while waiting for the repository guard and recording the start, so a busy repository can delay admissions for other repositories in the same home.

Account probes and waits stay outside the guard. Inside the guard, a call first checks that the repository is still orchestrated. The separate strategy lock goes. Known limit: a new file is checked absent immediately before its atomic replace, so an editor that creates the same name in the microseconds between that check and the replace can still lose its file. Legion detects hand edits made between its calls and commits only the files it checked. A save that lands in the very instant Legion writes that same file is not protected: it may be overwritten or carried into Legion's commit.

## Head, log and file table

**Head**, `<git-dir>/legion/head.json`, holds `last` (the last issued tag) and `pending` (the write in progress, or none). It sits beside the guard in the Git directory. It is never tracked, it survives the loss of `.legion/temp` and `dismiss`, and each clone has its own. A lost log can therefore neither reuse a tag nor forget an interrupted write. While `pending` is set, reads return no tags (see [Interrupted writes](#interrupted-writes)). In a linked worktree it is the main repository's Git directory, the only place roadmap writes run.

**Log and file table**, `<code_root>/.legion/temp/activity.json`, are replaced together atomically:

```json
{
  "files": {"goals/order.json": {"tag": "hp5ydxf1da", "hash": "b2:6f1c…"}},
  "entries": [{"tag": "hp5ydxf1da", "by": "claude-b", "what": "goals: reorder \"Goals\"", "files": ["goals/order.json"]}]
}
```

- `files` covers every file under `.legion/state` except `.git`, by POSIX path relative to it. `hash` is BLAKE2b (`hashlib.blake2b`, 16-byte digest) of the bytes. It only detects edits made outside Legion; the tag is the version.
- `by` is the writer's Guardian ID from the launch receipt. It is empty when there is no receipt or the scan found the change. `what` is the commit subject for a strategy write.
- The log keeps 1000 entries, a constant. The file table is never trimmed.
- When the file is missing, Legion gives every state file a new tag in one entry, "log started", so every tag a caller holds is stale. If the file cannot be parsed as an activity record, Legion moves it to `activity.json.bad` before starting the log. A busy file is retried a few times and then fails with "activity log busy; try again".

## Outside edits

At the start of each strategy call and before appending an informational entry for dispatch start, collection, abandonment, close or `remember`, Legion hashes every state file inside the guard and compares the result with the table. Files that were added, changed or removed without a matching entry get one new entry with an empty `by` and the text "changed outside Legion". This catches hand edits, Markdown companions edited with file tools, and `git pull`. One pull gives one entry.

## Reads

Strategy reads (goals and backlog list and show, and the takeover brief) return `tags`, a map from each state file read to its tag:

- Show of a goal or milestone covers every file under its folder.
- Show of a backlog item covers the item file and its companion.
- A list covers each listed item file and each shown collection's order file.
- A file that does not exist is returned with tag `none`.
- While a write is pending, `tags` is empty and the read carries the interruption message, so nothing read during an interruption can authorize a write.

Members' reads skip the scan, return no tags and write nothing, so a frozen checkout stays unchanged.

`activity` (CLI `legion activity <tag>` and MCP `activity`) returns the log entries from a given tag onward. If the tag is older than the log, it answers "read fresh".

## Writes

`goals_write` and `backlog_write` require `tags`, copied from the read the change was built from. Inside the guard, after the outside-edit scan, Legion lists every file the write will create, change or remove: files under a folder it removes or moves, order files, companions and history files. Rules 1 to 4 apply to every write, and an empty map is valid only when the write touches no existing file and no order file.

1. Every existing listed file, except history files, needs a tag in the request equal to its current tag. Otherwise the answer is "read `<path>` first" or a [refusal](#refusals). A file under a removed or moved folder that the request does not name counts as changed.
2. An order file the write will create needs an explicit `none`. This covers the first task add or reorder in a collection with no order file. A guarded file sent as `none` must still be absent. Once the write has been planned, extra tags for untouched files are ignored.
3. Every file the write creates must be absent. A generated ID or task number that appeared meanwhile is refused.
4. Every file the write removes must match the state repository's last commit. Otherwise the answer is "commit or restore `<path>` first", so a drop, close, move or pickup never loses unsaved text.

Per-item `revision` stays as today. If planning reports a stale revision, any supplied real tags that differ from the file table give the tag refusal. Otherwise the stale revision message applies.

| Write | Tags needed |
| --- | --- |
| Add goal, milestone or backlog item | None. A new item does not rewrite an order file |
| Add task | The milestone's `tasks/order.json` (or `none`) |
| Set, or move to another status | The item file |
| Reorder | The order file (or `none`) |
| Drop or close a goal or milestone | Every file under its folder, and the parent's order file if it lists the item |
| Close a task | The task file, and the milestone's `tasks/order.json` if it lists the task |
| Close a backlog item | The item file, its companion if one exists, and `backlog/order.json` if it lists the item |
| Move a milestone to another goal | Every file under its folder, and the old goal's `milestones/order.json` if it lists the milestone. The new goal's order file is not rewritten |
| Pick up a backlog item | The item file, its companion if one exists, `backlog/order.json` if it lists the item, and for a new task the milestone's `tasks/order.json` (or `none`) |

A companion's tag is needed only where the companion exists, and an order file's tag only where the write changes that order file.

Pickup into a goal or milestone copies the source Markdown into the new companion. A task has no companion, so pickup into a task removes the source Markdown. Its committed text stays in the state Git history, and rule 4 refuses the pickup if that text has unsaved edits.

Order of a write, all inside the guard:

1. Issue the tag and save head with `pending`: the tag, who, what, and the listed files.
2. Just before replacing or removing each file, hash it again. If it changed since the scan, stop. This leaves `pending`; see below.
3. Write the files and commit exactly the planned files, never a folder, so a new file saved in a folder meanwhile is not swept in by the folder name.
4. Append the entry and set each changed file's tag and the hash **of the bytes Legion wrote**, computed from memory, not read back. An editor save after the write therefore shows up as an outside edit.
5. Clear `pending` in head.

The result returns the new tags of the changed files. They are safe for a follow-up write to the same files.

## Interrupted writes

If head still has `pending`, every roadmap write is refused with one message:

```text
an earlier write was interrupted: hp5ye0k2qq codex-a goals: move "Auth"
files: goals/20261217-093000-a1b2/milestones/20261217-094500-c3d4/milestone.json, …
repair these files from the state Git history, then run legion repair
```

Legion does not roll back. The overseer shows the message to the owner. The listed files are then put right by hand, or with the owner, from the state Git history: committing or restoring them. `legion repair` refuses while the state checkout has uncommitted changes, and then gives the listed files new tags and hashes in one entry, "repaired by hand", and clears `pending`. If the log already recorded the write, repair clears `pending`. If the log needs to start again, every file gets a new tag. Dismiss clears `pending` and keeps the last issued tag, but only after the state files are removed; a failed removal keeps the interrupted-write mark.

A clean state checkout rebuilds a missing head automatically from the log, file table and `Legion-Tag` commit trailers. Each new tag is greater than the last tag in head and the newest trailer, including one pulled from another clone. An unreadable head or a missing head with unreconciled state needs repair. Repair of a lost head or an interrupted write requires a clean state checkout and also considers the available head file modification time plus one second. If both the head directory and temp log are lost after scan-only tags were issued, setting the clock back can let a future call reuse one of those tags.

## Refusals

```text
changed since you read it:
goals/20261217-093000-a1b2/milestones/order.json (you saw hp5ydxf1da)
read the log from hp5ydxf1da
```

The overseer then:

1. reads `activity` from that tag;
2. forgets what it knew about the changed items and rereads them;
3. tells the owner in one line who did what;
4. retries, drops its change, or asks the other overseer by a Guardian-to-Guardian message.

The refusal uses the oldest real tag in the conflicting paths, or says `read fresh` when every conflict was `none` or unnamed. If the tag is older than the log, reread the affected items. The overseer skill holds this workflow.

## Worked example

1. `codex-a` shows goal Login and gets `…/milestones/order.json` → `hp5ydxf1da`.
2. `claude-b` reorders those milestones. The order file's tag becomes `hp5ye0k2qq`.
3. `codex-a` sends its own reorder with `hp5ydxf1da` and is refused.
4. `codex-a` reads the log from `hp5ydxf1da`, sees `claude-b`'s reorder, shows Login again and gets `hp5ye0k2qq`. It tells the owner "claude-b reordered Login first; keeping their order and moving my milestone to the top".
5. `codex-a` sends the adjusted order with `hp5ye0k2qq` and is accepted.

A backlog add by `claude-b` in between touches no file `codex-a` sent, so it causes no refusal.

## Dispatches, handoff, inbox and notes

- **Task key:** a dispatch takes an optional `task_key`, the task's ID `<milestone-id>/<n>`. Milestone IDs are unique and survive a move to another goal, so a move does not change the key. The overseer workflow must send it for roadmap tasks; unrelated work omits it.
- **Admission:** admission validates the caller's Guardian receipt before returning an exact repeat. Admission rechecks the receipt under the guard before reserving a new run. Then admission refuses a key held by another dispatch of the same repository that is active or awaiting settlement: `active dispatch for this task: <id>`. A resume keeps its key and skips its own row. The check runs in the journal under the existing admission lock. Protection covers only matching keys in one Legion home.
- **Collect, abandon and close:** start, collect, abandon and close add informational log entries and need no tags. Any Guardian of the run's repository can collect, abandon or close it. A plain owner shell is refused. The runner can settle after the starting Guardian exits.
- **Handoff:** each Guardian has `.legion/state/handoff/<guardian>.md` and only it edits that file, with file tools. Changes show as outside edits. The takeover brief previews the caller's handoff and lists the peers' paths.
- **Inbox:** each Guardian has its own inbox under `<home>/.legion/inbox/<guardian>/`. A send names the recipient Guardian, or only a repository to reach its assigned Guardian. The sender comes from the launch receipt. Messages wait for a sleeping recipient. The nudge goes only to the recipient's live session, when its tool supports nudges and its thread is known. `inbox read` and `inbox_pending` use the caller's Guardian. The owner's `--repo` override reads the repository's assigned Guardian's inbox.
- **Notes:** `remember` keeps its locked merge and skip, takes no tags, and logs `notes: saved to <scope>` under the saving Guardian with an empty file list.

## Launch and dismiss

- Several Guardians may be awake on one repository. The assigned Guardian (`.legion/guardian`) stays the default for a bare launch. An explicit launch of another Guardian is allowed without reassigning. Each Guardian has at most one live launch. Role checks stay. The owner's launch is never refused because another Guardian is awake.
- Launch admission and both dismiss paths take the Guardian registration lock (`guardians.lock`). A dismiss holds it from the peer check until the files are removed, so no Guardian can register in between.
- `dismiss` from a Guardian session is refused while another Guardian of the repository has a live registration.
- `dismiss` from the owner's own shell keeps its confirmation. It signals the repository's awake Guardians to stop and waits up to 30 seconds, outside the guards. It then takes the registration lock and the repository guard and removes the Legion files. If a Guardian is still registered, it stops with "`<guardian>` did not stop; close that session and run dismiss again". It never needs a lease release or a repair.

## Rollout

| Step | Ships | Authority |
| --- | --- | --- |
| Activity log | One guard; head, log and file table; outside-edit entries; `tags` in reads; `tags` on strategy writes (optional) with refusals; `activity`; interrupted-write refusal and `legion repair`; roadmap writes only from the main checkout | A Guardian launch receipt for the repository |
| Shared work | `task_key` and its refusal; per-Guardian handoff and inbox; informational dispatch and notes entries; `tags` **required** on every strategy write | A Guardian launch receipt for the repository, including for dispatch and manual settlement |
| Lease removed | No lease file, take, release, liveness, force or conversation binding; several Guardians per repository; the dismiss rules above; pack refresh replaces lease take; status shows the newest tag and the awake Guardians | Strategy writes, `legion repair`, agent writes, brief, pack refresh, dispatch, collect, abandon, close and `remember` need a Guardian receipt for the repository (for collect and close, the run's repository). Generic launches and members are refused; members still list and show. Turn-end attention and the pack go to every Guardian launch whose receipt matches the repository. The unconnected Telegram pairing launch still finishes pairing first. Resume history is keyed by repository and Guardian. The first matching session hook event records the launch's thread for tools that declare thread evidence. |

The owner's own shell commands are never refused because a Guardian is awake.
