# Run Copilot CLI

Pass `model` to `dispatch` only as [model tiers](../../legion-overseer/references/task-loop.md#model-tiers) allow; for Foundry, pass the deployment name as [Foundry routing](../../legion-overseer/references/task-loop.md#foundry-runs) says.

Local and container dispatches require Copilot CLI 1.0.125 or later before reservation. If Legion refuses the version, follow the [installation guidance](install.md).

SSH worker inventory can report Copilot and its installed version with exchange protocol 5. Dispatch Copilot members through local or container accounts.

`dispatch` starts members with the plan script below; the overseer builds no command and sets no member environment. The overseer supplies the brief, report and repository inside the `dispatch` tool's `request` object, plus the worktree for a build or resume, and the member uses the selected account's host tool or container image. Collect the result with `legion wait <id>` and close it with `dispatch_close` as [the dispatch guide](../../legion-overseer/references/task-loop.md#dispatch) says. Follow the [member host boundary](../../legion-member/SKILL.md#host-safety), keep credentials out of briefs and logs, and use the selected placement. The member writes `<report>`. When it is missing, `legion wait` names the fallback file holding the member's final response. To continue after a question on a supplied worktree, dispatch again with `request.resume` set to that dispatch's ID, on the same account and worktree.

The Copilot skill recognizes monthly quota exhaustion and unavailable-model errors from stderr. Legion reports those errors at settlement. The diagnostic supplies no reset, so wait reports `resets unknown`. Use the [named limits check](limits.md) for a live reading and follow the [limit hit guidance](../../legion-overseer/references/task-loop.md#when-an-account-hits-a-limit) when collecting the run.

Use `request.resume` only when `legion wait` reports a session ID. Legion retains the ID after successful settlement, including a completed build import. A failure, quota hit, stop or late collection calls for a fresh dispatch. If the session folder is missing, Legion refuses the resume before starting the member and asks for a fresh dispatch.

The interactive launcher also checks the exact saved session folder before reopening an overseer conversation. If the folder is missing, the launcher starts a fresh conversation.

For the Judge, read-only reviews and reviewer follow-ups, dispatch with `request.mode` set to `review` and follow the [frozen review route](../../legion-overseer/references/reviews.md#frozen-review-route). The reviewer may run repository gates there and writes its report under ignored scratch. The brief governs reviewer conduct.

For interactive overseer launches with explicit account/model/argument choices and selected channels, use the [launcher guide](../../legion-personalisation/references/launcher.md), then follow [takeover](../../legion-overseer/references/takeover.md) to take the lease. Install and account login steps stay in [accounts.md](accounts.md).

## Keep the session responsive

When this tool gives no completion notice, follow the [Codex wait cycle](../../legion-codex/references/run.md#keep-the-session-responsive) for dispatches, CI and the inbox.

## Dispatch plan

`plan.py` in this skill folder holds the words of a Copilot member run. Legion runs it with `python -I`, the request JSON `{brief, report, worktree, run, model, resume}` on stdin, and the supplied worktree or repository as working folder. The paths are absolute and the plan grants the `run` folder with `--add-dir`. Legion reads `{args, stdin, fallback, session}` from stdout. A fresh run uses `--session-id=<uuid>` with a new UUID. A resume uses `--resume=<uuid>` with the recorded UUID after Legion checks `<COPILOT_HOME>/session-state/<uuid>/`. The `memberResume` entry in `tool.json` supplies the argument prefix and session directory name. The plan uses only the standard library. Bad input exits nonzero with one stderr line.
