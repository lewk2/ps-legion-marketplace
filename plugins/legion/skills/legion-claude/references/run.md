# Run Claude Code

Use [legion-overseer](../../legion-overseer/SKILL.md) for model tiers and Foundry deployment selection before passing `model` to `dispatch`.

Use [legion-overseer](../../legion-overseer/SKILL.md) for the dispatch request and collection, and [legion-member](../../legion-member/SKILL.md#host-safety) for host rights by placement. Stop if the selected placement cannot apply the required unsandboxed CLI profile. Do not substitute a sandbox or provision tools.

`--strict-mcp-config` with no MCP config makes the Claude member load no MCP servers. Keep this isolation for every Claude member. Follow legion-overseer to supply strategy evidence. Set `request.resume` to the settled dispatch ID on the same account and worktree with the same Claude config directory.

When the member report is missing, `legion wait <id>` names the fallback. On SSH it holds the collected tail of stdout.

The Claude skill reads usage errors from bounded stream lines in `stream.py`. A rejected window event alone leaves the run active. A terminal quota error fails the run. Other errors use the general failure output. When wait reports a quota hit, use the account limit procedure in [legion-overseer](../../legion-overseer/SKILL.md).

For the Judge, read-only reviews and reviewer follow-ups, dispatch with `request.mode` set to `review` and use [legion-overseer](../../legion-overseer/SKILL.md) for the frozen review.

For interactive launches, use [legion-personalisation](../../legion-personalisation/SKILL.md) for the launcher and [legion-overseer](../../legion-overseer/SKILL.md) for takeover. Claude reopens the saved conversation only when its exact transcript exists in the account's projects folder. Legion sets the session name to `<guardian-id> · <repository-folder>` on start and resume. [Teams registration and replies](../../legion-teams/SKILL.md)

## Keep the session responsive

Claude Code delivers a completion notice for a background shell command. Run `legion wait <id>` in the background for a worker, or start a background command such as `gh run watch <id> --exit-status` for a hosted check. Read the result when the completion notice arrives. Follow [legion-overseer](../../legion-overseer/SKILL.md) for pending results and inbox handling.

Claude Code's AskUserQuestion blocks the session. Use the plain-message question flow in [legion-personalisation](../../legion-personalisation/SKILL.md).
