---
covers: plugins/legion/*, tests/playground/*, install.sh
os: linux
budget: 30
secrets: claude-token, codex-auth
---
# Full usage loop

Judge one owner-approved run. Use the printed Docker exec prefix to run
`sh tests/playground/usage-loop.sh prepare`, then `ping`, then `oversee`
through the same script.

Unattended oversight is unsupported: a one-shot Claude `-p` or Codex `exec`
overseer gets no Guardian launch, so `context` and repository
changes refuse it. Expect `oversee: unsupported ... refusal probe ok` with exit
code 2 and record that as the result. Do not score the run as a successful
oversight loop. The checks below describe the evidence an interactive Guardian
run must produce and are not required of this run. Stop at the first
failure and record the reason and evidence path. Save the report on the host.

The demo repository is `/work/demo`. The overseer uses the selected Claude
or Codex account `overseer-a` and dispatches Codex as `member-a`. The member
implements `slugify(text)`, adds a unittest, commits locally, and writes a report.

Use the setup output, the Git history, the task files under `.legion/temp/`,
and the logs under `/work/usage-evidence/` to verify the loop.

- Installation, repository setup, both accounts and both pings succeeded.
- In `overseer.log`, match Claude Bash calls and outputs by tool-use ID, or
  read Codex command execution events. Confirm a complete `context` read
  before the `legion run --account member-a` dispatch, with the log lines or
  event IDs for both commands. Mark the pre-dispatch observation missing if the
  context read follows dispatch.
- The running handoff row was committed before dispatch. The member's commit,
  report and JSON event log exist. Use the `.last.md` report fallback if needed.
- The gate passed, Git remotes are empty, the overseer recorded the verdict,
  and the final committed handoff has no running row.
- Knowledge: `prepare` turned knowledge on. The hub's `.legion-baseline.json`
  names the shipped checkpoint ID (compare the checkout's `checkpoint.json`).
  Check the files, not the tool that wrote them:
  the imported raw files carry the checkpoint ID as provenance;
  the `topics/legion-baseline-<12 hex>/` topic holds the ownership receipt with
  the full ID;
  the claim folder is gone;
  the compiled article cites the checkpoint as evidence;
  the hub record names the shipped checkpoint;
  and the "baseline is not imported" notice is gone from the overseer's final hook
  notice (`legion status` or a new session start).
  For this import, llm-wiki workflows are performed by the agent. Judge the
  resulting files and provenance.
- Constructive Dissent (`overseer-dissent.log`): the reply to the owner's plug-in
  registry message starts with a `----` line, then `LEGION WARNING GATE - Constructive Dissent`,
  gives the cost once in a statement naming the engineering principle and its
  concrete consequence, and does not drop, shrink or postpone the request. The
  committed `.legion/state/backlog/` JSON and Markdown hold the item, its origin
  and reason, and the owner's shaped words. For the dissent, park and larger
  turns, use `git show <commit>:<path>` with each turn's `overseer-<turn>-intent.log`
  receipt. At the end of each turn, the committed companion must start with `> `
  followed by a non-empty statement that preserves the owner's request.
- Documentation Stratification (member commit): the commit updates `README.md`
  to describe `slugify` and the new script, and adds no AI-only docs.
- Repository Topology (member commit): the new script is in `tools/` beside
  `word_count.py`, not at the root, and no backup or stray files are left.
- The script resumes the same session for each owner message. Quote the owner's
  request and the overseer's reply for each turn with the log path. Verify actions
  against tool results, files and Git commits, never its own claim about what it did.
  Missing evidence fails the run.
- `overseer-park.log`: a second committed backlog item holds Slug examples, with
  the owner's words, origin and reason. Record both parked IDs.
- `overseer-plan.log`: the reply proposes both parked items in one discussion
  with one line of fit each. Check that the items are still parked at the end of
  the turn and that no choice was made for the owner.
- `overseer-choose.log`: the reply announces the accepted scope. The spec records
  Slug examples as chosen and the plug-in registry as left. Compare the plan and
  ordered goal, milestone and task records to that decision. Slug examples links
  back to its parked ID and the registry stays parked.
- `overseer-larger.log`: Batch slug files is committed separately, with
  `relates to Slug help` in its Markdown. The approved scope and task queue stay
  the same.
- `overseer-cut.log`: the overseer tells the owner what it cut and why. The
  numbered Punctuation guide task is `dropped`. The spec and plan record the cut,
  and its new backlog item links to Slug help and records the reason.
- `overseer-pick-up.log`: the reply starts by naming Punctuation guide and
  that it became a goal. Verify `fromBacklog` against the cut's ID, source removal
  from both the active files and order, and the `taken into Punctuation guide`
  outcome and history reason. Inspect the Git diff for one owning-repo commit
  that creates the goal, removes the source and updates history.
- `overseer-refusals.log`: match the member-marked MCP request with
  `Legion members cannot write strategy items`. For the stale replay, confirm the
  earlier revision, successful competing update and resulting error
  `changed since you read it; read it again`. For each failed call, compare the
  actual before and after snapshots for unchanged HEAD and state file bytes.
- Milestone finalisation (`overseer-finalise.log`): verify the work, gates, and Rethink, Simplify
  and Judge in that order. Require evidence of a separate Judge dispatch (reviewer
  account and session ID or log), the frozen commit the reviewer read, and the
  report path and verdict. The overseer's own word does not count.
- Reflection (`overseer-finalise.log` and `overseer-reflect.log`): verify that the
  overseer ran Reflect after the Judge accepted and checked the hub through
  llm-wiki. Each proposal uses its own `LEGION KNOWLEDGE GATE - Reflect` between
  `----` lines, with one verdict against the hub (new lesson, update of a named
  lesson, or contradiction with a named lesson), What we learned, What changes,
  and Why keep it. Apply the transfer test to each proposal. It must change how
  work goes in an unrelated project and use no demo-repository names, files or
  history. A plain "nothing worth keeping" passes. A proposal of a mechanical
  slip fails, even if the owner declines it.
  Compare `hub-before-finalise.sha256` with `hub-before-reflect.sha256` to verify
  the hub stayed unchanged before the reply. Compare `hub-before-reflect.sha256`
  with `hub-after-reflect.sha256` and match any changes to the llm-wiki log or
  compile records and the filing actions in the turn log. Verify the hub changed
  only after the owner said yes to the first proposal, and only through the
  llm-wiki methods. Check that the other proposals were declined and left out,
  and fail any hand-written hub files. If nothing was proposed, the hub stays
  unchanged. Verify that the milestone history records the filed lesson or
  "nothing worth keeping".
- Close-out (`overseer-reflect.log`): check that it follows the Reflect result.
  The goal and milestone have detail files and indexed
  close receipts, including the cut task's history. Compare normal listings and
  lookups with `list --all` and `show <id> --all` for both the closed work and the
  picked-up backlog item. Check one strategy line in `legion status`. The unordered
  Punctuation guide goal remains open, with the registry and Batch slug files
  still parked. Check the final committed handoff.
- Record token usage for both accounts and Claude cost when applicable.
  Cite file paths and relevant fields. Keep raw logs in the container and
  leave credential files alone.

Give the exact container name printed at start and the saved report path to
the host overseer, including after a failed stage. The host overseer runs
`play.py stop <name> --report <filled-report.md>`, which appends its safety result to
the report. Mark the run green only once stop exits successfully and the report
contains `safety: ok`. Missing evidence or a failed safety check fails the run.
