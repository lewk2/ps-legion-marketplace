# Run Codex CLI

Pass `model` to `dispatch` only as [model tiers](../../legion-overseer/references/task-loop.md#model-tiers) allow; for Foundry, pass the deployment name as [Foundry routing](../../legion-overseer/references/task-loop.md#foundry-runs) says.

`dispatch` starts members with the plan script below; the overseer builds no command and sets no member environment. The overseer supplies the brief, report and repository inside the `dispatch` tool's `request` object, plus the worktree for a build or resume, and the member runs unsandboxed with the owner's installed tools. Collect the result with `legion wait <id>` and close it with `dispatch_close` as [the dispatch guide](../../legion-overseer/references/task-loop.md#dispatch) says. Follow the [member host boundary](../../legion-member/SKILL.md#host-safety), keep credentials out of briefs and logs, and stop if the unsandboxed profile cannot be applied; never fall back to a sandbox or provision tools. The member writes `<report>`. When it is missing, `legion wait` names the fallback file holding the member's last response. To continue after a question on a supplied worktree, dispatch again with `request.resume` set to that dispatch's ID, on the same account and worktree.

Legion saves no quota from a run. At exit, the Codex skill checks the final nonempty stderr line for a terminal quota error or an unavailable-model error. Legion can report a quota hit without a session ID. A clock-only reset uses the next occurrence in the member process's time zone when it can be resolved. Follow the [limit hit guidance](../../legion-overseer/references/task-loop.md#when-an-account-hits-a-limit) when wait reports the hit.

For the Judge, read-only reviews and reviewer follow-ups, dispatch with `request.mode` set to `review` and follow the [frozen review route](../../legion-overseer/references/reviews.md#frozen-review-route). The reviewer may run repository gates there and writes its report under ignored scratch. The brief governs reviewer conduct.

For interactive overseer launches with explicit account/model/argument choices and selected channels, use the [launcher guide](../../legion-personalisation/references/launcher.md). A Teams launch delivers verified personal messages to the repository inbox and nudges the lease-holding Codex thread. Check socket readiness with `legion status`. [Teams connection steps and diagnostics](../../legion-teams/references/connect.md) · [Teams replies](../../legion-teams/references/send.md) · [Install and account login](accounts.md)

The Codex skill's `plan.py` declares interactive launch modes and the settings that carry the launch ID and Legion home to both shell commands and the Legion MCP server.

The lease checks `CODEX_THREAD_ID` for shell commands, `_meta.threadId` for MCP dispatch, close, takeover and memory calls, and `session_id` for hook events. Strategy writes use `_meta.threadId` when supplied, then the server's `CODEX_THREAD_ID`. With neither, the launch ID is sufficient for a strategy write.

Codex CLI has no launch option to name an overseer session. Follow the [Codex feature request](https://github.com/openai/codex/issues/46804).
When Codex ships the option, add this entry to [tool.json](../tool.json) and adjust the arguments and resume setting to match the CLI.
`"overseerNameArgs": {"arguments": ["--name", "{name}"], "onResume": true},`

## Keep the session responsive

Codex gets no completion notice, so ending the turn ends the watch. Before waiting, tell the owner in the console and every connected channel that replies will be slower, and why. Then wait in foreground cycles, each returning within about 60 seconds. One cycle runs `legion wait <oldest-id> --timeout 60` on the oldest pending dispatch and `legion wait <id> --timeout 0` on every other pending dispatch, so no sibling result waits uncollected. Any exit other than 5 is a terminal result: collect it at once, whichever dispatch it came from. Exit 5 means the run is still going (`pending`, or `overdue` past its expected minutes). On `overdue`, check the log and worktree and tell the owner if the run looks stuck. Keep waiting if elapsed time is the only concern. For CI, read it the way the repository is configured, with its own 60-second timeout; on GitHub Actions, for example, `gh run watch <id> --exit-status`. At the end of each cycle read the repository inbox and answer the owner on the console and connected channels, then start the next cycle until every result is terminal; then collect and act. Exit 2 is not always an unknown ID: read the one stderr line first (see the [wait result lines](../../legion-overseer/references/task-loop.md#dispatch)). These bounded waits are the allowed exception to "never poll in a loop". If the turn-end hook holds the turn with "Wait on run <id>" or "Collect run <id>", continue with this same cycle, which covers every run it names. Never end the turn while a promised result is pending, except at a real owner decision or blocker, recorded in the handoff first (if the lease was lost, follow the takeover rule instead). Why and the blocking notice: [Keep the main session responsive](../../legion-overseer/SKILL.md#identity-and-hard-rules).

## Taking the overseer lease

Open the repository with `legion`, then follow [takeover](../../legion-overseer/references/takeover.md). Legion checks the launch and conversation together, including when shell commands run through a shared app server.

## Dispatch plan

`plan.py` in this skill folder holds the words of a Codex member run. Legion runs it with `python -I`, the request JSON `{brief, report, worktree, run, model, resume}` on stdin (absolute paths) and the supplied worktree or repository as working folder. It reads `{args, stdin, fallback}` and, on resume, `session` with the recorded UUID. For a local overseer reopen, the plan uses the thread ID saved from the matching lease. It uses the standard library only, never starts the tool and never sees credentials. Bad input exits nonzero with one stderr line.
