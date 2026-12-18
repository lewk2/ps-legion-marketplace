# Use the tool's member run guide

**ID** `lb-set-up-member-runs`

**When it applies:** The overseer is starting a member in an assigned checkout.

**Action:** Start in the assigned worktree and keep the prompt, report, and logs there. Follow the selected tool's member run guide. For Claude Code, use the guide's strict MCP configuration to leave the overseer's channels with the overseer. For Copilot CLI, put the prompt file inside the checkout and pass its path in the prompt.

**Reason:** The tool's native hook starts Legion's local mode check, which needs an existing Python and access to the task files. Giving a member access to the same channel can cause it to consume the overseer's messages.

**Public evidence:** [Claude run guide](../../../plugins/legion/skills/legion-claude/references/run.md) and [Copilot run guide](../../../plugins/legion/skills/legion-copilot/references/run.md)
