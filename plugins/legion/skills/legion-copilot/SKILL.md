---
name: legion-copilot
description: Use when the overseer dispatches Copilot CLI work or the owner asks about Copilot accounts, resuming work, limits, or Foundry provider configuration.
---

# Copilot CLI tool

Follow [owner notes](../legion-personalisation/references/fields.md) before choosing accounts, models or channels.

## Identity and hard rules

Use this tool skill for Copilot CLI operations only. Load `legion-personalisation` and its notes first. Pass a model only as the overseer's [model tiers](../legion-overseer/references/task-loop.md#model-tiers) allow. Respect any paid-account approval in notes. The overseer owns account and task selection and the handoff. Speak to the owner in plain words; show commands only when asked or when they must run them themselves.

- Legion applies the member settings when it dispatches work. Keep interactive sessions separate. See [run.md](references/run.md) for waiting and collecting results.
- Copilot members use the owner's host rights on local accounts or a dedicated profile in a container. Follow the [member safeguards](../legion-member/SKILL.md#host-safety).
- A dispatched review relies on the read-only brief plus the before and after snapshot checks (the recorded `checkout:` result and the overseer's live checks); per-reviewer write denials come later with Sentinel mode. Never let a review modify the frozen checkout.
- Resume only on the same account and folder. Never read credentials.
- Use the [dispatch checklist](../legion-overseer/references/task-loop.md#dispatch-checklist) for limits and routing.
- Wait the way the overseer's own tool allows, whichever tool runs the member: see [run.md](references/run.md#keep-the-session-responsive). Do not poll logs. Capture the report and exit status.

## Operations

1. **Run or resume:** follow [run.md](references/run.md) to dispatch the task; a review is dispatched with the read-only brief.
2. **Limits:** check the selected account's quota. Use [limits.md](references/limits.md) to read the Copilot categories.
3. **Accounts:** use [accounts.md](references/accounts.md) for this tool's login and Foundry setup; [create.md](../legion-personalisation/references/create.md) covers add, register, rename and remove. Setup installs legion before the owner logs in.
4. **Missing CLI:** setup installs it with the owner's yes; use [install.md](references/install.md) only for a CLI-only install the owner asks for.

## Stop and verification

Stop when the account or report path is missing, a resume would switch accounts, a paid account lacks owner approval. After a run, inspect exit status and captured report; after account changes, validate personalisation.

## Launcher and plugins

Use the [launcher guide](../legion-personalisation/references/launcher.md) to open an overseer session with the chosen account, channels and repository.
Use [install.md](references/install.md) to install the CLI and legion in the selected account.
