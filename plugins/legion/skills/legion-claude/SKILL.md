---
name: legion-claude
description: Use when Claude Code is the member's assigned tool, the overseer dispatches Claude Code work, or the owner asks about Claude accounts, resuming work, limits, or Foundry configuration.
---

# Claude Code tool

## Identity and hard rules

If the hook declares member mode, `LEGION_ROLE=member` is set, or `LEGION_TASK` is set, use only the [member contract](../legion-member/SKILL.md) and the staged brief. Stop on an incomplete contract. Claude members have no MCP servers. Use supplied strategy evidence and report what is missing. End this skill's flow here.

## Owner operations

Start with [legion-personalisation](../legion-personalisation/SKILL.md) for owner notes, wording, credential protection, account changes and install permission.

- **Dispatch or resume.** Use [legion-overseer](../legion-overseer/SKILL.md) for routing, model consent, account choice and handoff. Use [the Claude run guide](references/run.md) for launch requirements and evidence.
- **Wait for a member, or reopen or name an overseer session.** Read [the run guide](references/run.md).
- **Check limits.** Read [Claude quota windows](references/limits.md).
- **Set up or open an account.** Read [login and Foundry setup](references/accounts.md) and [plugin setup](references/plugins.md). Use [install.md](references/install.md) for a requested CLI-only install and legion-personalisation for the interactive launcher.

## Stop and verification

Stop and report a missing account, task prompt or report path, an unsupported launch, or a resume that changes the account, config directory or checkout. Check exit status and report evidence after dispatch, validate personalisation after account changes, and verify the Guardian receipt for an interactive launch.
