# Run Claude Code

Pass `model` to `dispatch` only as [model tiers](../../legion-overseer/references/task-loop.md#model-tiers) allow; for Foundry, pass the deployment name as [Foundry routing](../../legion-overseer/references/task-loop.md#foundry-runs) says.

`dispatch` starts members with the plan script below; the overseer builds no command and sets no member environment. The overseer supplies the brief, report, repository and worktree inside the `dispatch` tool's `request` object, using paths within the assigned repository or worktree, and the member runs unsandboxed with the owner's installed tools. Collect the result with `legion wait <id>` and close it with `dispatch_close` as [the dispatch guide](../../legion-overseer/references/task-loop.md#dispatch) says. Legion keeps the member's host boundary: follow the [member host boundary](../../legion-member/SKILL.md#host-safety), keep credentials out of briefs and logs, and stop if the unsandboxed profile cannot be applied; never fall back to a sandbox or provision tools.

`--strict-mcp-config` with no MCP config makes the member load no MCP servers: only the overseer connects channels, and a member must never start a channel plugin or any other MCP server, or two programs poll one bot and the run swallows the owner's messages. The member writes `<report>`. When it is missing, `legion wait` names the fallback file holding the member's last response. To continue after a question, dispatch again with `request.resume` set to that dispatch's ID, on the same account and worktree. Never resume a Claude session with another account.

For SSH runs, the fallback holds the collected tail of the member's stdout.

Legion saves no quota from a run. A rejected window event in the member stream shows as a hit on the run while the member continues. A recognized terminal quota error fails the run. Follow the [limit hit guidance](../../legion-overseer/references/task-loop.md#when-an-account-hits-a-limit) when wait reports the hit.

For the Judge, read-only reviews and reviewer follow-ups, dispatch with `request.mode` set to `review` from the frozen detached worktree with the read-only brief. The reviewer may run repository gates there and writes its report under ignored scratch. The brief governs reviewer conduct. The overseer verifies the checkout after the run using the [frozen review route](../../legion-overseer/references/reviews.md#frozen-review-route).

For interactive overseer launches with explicit account/model/argument choices and selected channels, use the [launcher guide](../../legion-personalisation/references/launcher.md), then follow [takeover](../../legion-overseer/references/takeover.md) to take the lease. Install and account login steps stay in [accounts.md](accounts.md).

## Keep the session responsive

Claude Code offers background shell commands: after `dispatch` returns, start `legion wait <id>` in the background and read its result when the completion notice arrives. An `overdue` answer (exit 5) is not the end: check the member, then start the wait again so a notice is always pending. Start one wait per active dispatch. If the turn-end hook holds the turn with "Wait on run <id>", start that background wait; with "Collect run <id>", run `legion wait <id>` and close the dispatch. Exit 2 is not always an unknown ID: read its one stderr line first (see the [wait result lines](../../legion-overseer/references/task-loop.md#dispatch)). Why and the blocking notice: [Keep the main session responsive](../../legion-overseer/SKILL.md#identity-and-hard-rules).

The overseer never ends a turn on a promised result unless a background command is running that will notify on completion for that result. If the result has no process (hosted CI), start a background command that waits for its terminal state, for example `gh run watch <id> --exit-status`, and read the result when notified.

## Dispatch plan

`plan.py` in this skill folder holds the words of a Claude member run. Legion runs it with `python -I`, the request JSON `{brief, report, worktree, model, resume}` on stdin (absolute paths) and the worktree as working folder, and reads `{args, stdin, fallback}` from stdout. It uses the standard library only, never starts the tool and never sees credentials; bad input exits nonzero with one stderr line. Change the run's arguments there and in `tests/python/legion/test_dispatch_plans.py`.

## Optional local channel test

1. In a scratch project, register a local test MCP server named `teams-spike` in `.mcp.json`. Give it the `claude/channel` capability and a trigger in another terminal that emits `notifications/claude/channel` with synthetic text in `params.content`. Have its `reply` tool take `text` and record each call at a fixed local target. Keep real chats and bot credentials out of the test. [Claude's channel test guide](https://code.claude.com/docs/en/channels-reference#test-during-the-research-preview)
2. In the scratch project, run `claude --dangerously-load-development-channels server:teams-spike` interactively. Accept the local development prompt and confirm the startup notice names the scratch server. The development flag is for this local test and still requires channels to be enabled by organization policy where applicable.
3. Let Claude go idle. Inject the event with a request for a known reply from another terminal. Leave the Claude console idle and verify the event renders and the expected `reply` call reaches the fixed target within 30 seconds. Record the time and call count. Close the session and remove the scratch configuration after the test.
