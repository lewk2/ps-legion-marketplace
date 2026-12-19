---
name: legion-copilot
description: Use when Copilot CLI is the member's assigned tool, the overseer dispatches Copilot CLI work, or the owner asks about Copilot accounts, resuming work, limits, or Foundry configuration.
---

# Copilot CLI tool

## Identity and hard rules

If the hook declares member mode, `LEGION_ROLE=member` is set, or `LEGION_TASK` is set, use only the [member contract](../legion-member/SKILL.md) and the staged brief. Stop on an incomplete contract. Report an unsupported placement or version to the overseer. End this skill's flow here.

## Owner operations

Start with [legion-personalisation](../legion-personalisation/SKILL.md) for owner notes, wording, credential protection, account changes and install permission.

- **Dispatch or resume.** Use [legion-overseer](../legion-overseer/SKILL.md) for routing, model consent, account choice and handoff. Use [the Copilot run guide](references/run.md) for the version floor, launch requirements and session evidence.
- **Wait for a member, or reopen or name an overseer session.** Read [the run guide](references/run.md).
- **Check limits.** Read [Copilot quota categories](references/limits.md).
- **Set up or open an account.** Read [login and Foundry setup](references/accounts.md). Use [install.md](references/install.md) for Legion plugin setup, the wiki fallback or a requested CLI-only install. Use legion-personalisation for the interactive launcher.

## Stop and verification

Stop and report a missing account, task prompt or report path, an unsupported launch, or a resume that changes the account or checkout. Stop paid use without owner approval. Check exit status and report evidence after dispatch, validate personalisation after account changes, and verify the Guardian receipt for an interactive launch.
