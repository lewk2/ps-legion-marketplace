# Run Copilot CLI

Pass `model` to `dispatch` only as [model tiers](../../legion-overseer/references/task-loop.md#model-tiers) allow; for Foundry, pass the deployment name as [Foundry routing](../../legion-overseer/references/task-loop.md#foundry-runs) says.

`dispatch` starts members with the plan script below; the overseer builds no command and sets no member environment. The overseer supplies the brief, report and repository inside the `dispatch` tool's `request` object, plus the worktree for a build or resume, and the member runs unsandboxed with the owner's installed tools. Collect the result with `legion wait <id>` and close it with `dispatch_close` as [the dispatch guide](../../legion-overseer/references/task-loop.md#dispatch) says. Follow the [member host boundary](../../legion-member/SKILL.md#host-safety), keep credentials out of briefs and logs, and stop if the unsandboxed profile cannot be applied; never fall back to a sandbox or provision tools. The member writes `<report>`. When it is missing, `legion wait` names the fallback file holding the member's final response. To continue after a question on a supplied worktree, dispatch again with `request.resume` set to that dispatch's ID, on the same account and worktree.

Legion reports Copilot's monthly-quota exhaustion diagnostic from stderr. The diagnostic supplies no reset, so wait reports `resets unknown`. Use the [named limits check](limits.md) for a live reading and follow the [limit hit guidance](../../legion-overseer/references/task-loop.md#when-an-account-hits-a-limit) when collecting the run.

For the Judge, read-only reviews and reviewer follow-ups, dispatch with `request.mode` set to `review` and follow the [frozen review route](../../legion-overseer/references/reviews.md#frozen-review-route). The reviewer may run repository gates there and writes its report under ignored scratch. The brief governs reviewer conduct.

For interactive overseer launches with explicit account/model/argument choices and selected channels, use the [launcher guide](../../legion-personalisation/references/launcher.md), then follow [takeover](../../legion-overseer/references/takeover.md) to take the lease. Install and account login steps stay in [accounts.md](accounts.md).

## Keep the session responsive

When this tool gives no completion notice, follow the [Codex wait cycle](../../legion-codex/references/run.md#keep-the-session-responsive) for dispatches, CI and the inbox.

## Dispatch plan

`plan.py` in this skill folder holds the words of a Copilot member run. Legion runs it with `python -I`, the request JSON `{brief, report, worktree, model, resume}` on stdin (absolute paths) and the supplied worktree or repository as working folder, and reads `{args, stdin, fallback}` from stdout. It uses the standard library only, never starts the tool and never sees credentials; bad input exits nonzero with one stderr line. Change the run's arguments there and in `tests/python/legion/test_dispatch_plans.py`.
