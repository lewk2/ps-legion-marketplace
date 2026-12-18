---
name: legion-codex
description: Use when Codex CLI is the member's assigned tool, the overseer dispatches Codex CLI work, or the owner asks about Codex accounts, resuming work, limits, Foundry, or reasoning effort with local providers.
---

# Codex CLI tool

## Identity and hard rules

If the hook declares member mode, `LEGION_ROLE=member` is set, or `LEGION_TASK` is set, use only the [member contract](../legion-member/SKILL.md) and the staged brief. Stop on an incomplete contract. Report if the assigned Codex launch mode is unavailable. End this skill's flow here.

## Owner operations

Start with [legion-personalisation](../legion-personalisation/SKILL.md) for owner notes, wording, credential protection, account changes and install permission.

- **Dispatch or resume.** Use [legion-overseer](../legion-overseer/SKILL.md) for routing, model consent, account choice and handoff. Use [the Codex run guide](references/run.md) for launch requirements and evidence, and [local provider guidance](references/run.md#local-providers-and-reasoning-effort) for local reasoning questions.
- **Wait for a member, or reopen or name an overseer session.** Read [the run guide](references/run.md).
- **Check limits.** Read [Codex quota windows](references/limits.md).
- **Set up or open an account.** Read [login and Foundry setup](references/accounts.md) and [plugin setup and hook trust](references/plugins.md). Use [install.md](references/install.md) for a requested CLI-only install and legion-personalisation for the interactive launcher.

## Stop and verification

Stop and report a missing account, task prompt or report path, an unsupported launch, or a resume that changes the account or checkout. Check exit status and report evidence after dispatch, validate personalisation after account changes, and verify the Guardian receipt for an interactive launch.
