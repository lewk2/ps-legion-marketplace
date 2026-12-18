# Foundry model mapping

Use this provider setup for a Foundry endpoint in place of subscription sign-in. Foundry accounts run locally, with one endpoint per agent. Put `--home <home>` before the verb for an alternate home. Only Foundry agents need a model question during setup: “Standard mapping or choose deployments yourself?” Reuse an answer already given. Subscription agents use their CLI defaults.

Discover deployments with `legion account add <tool> <id> --provider foundry --endpoint <endpoint> --list`, or `legion account models --id <id> --list` for an existing agent. Discovery uses Azure CLI; never print or save its token.

Foundry account creation shows the add plan and asks `Apply? [y/N]`. Closed input declines. Use `--yes` after the owner approves.

For standard mapping:

```powershell
legion account add <tool> <id> --provider foundry --endpoint <endpoint> --standard
legion account models --id <id> --standard
```

`--standard` uses discovered deployments. Optional `--deployment` limits it to selected discovered names. Do not combine it with `--alias` or `--default`.

Each tool descriptor lists its deployment family, permitted aliases and preferred deployment token. Legion uses that token to choose the default among deployment matches. Matching uses separate, case-insensitive tokens split on hyphens, underscores, dots and spaces. Versions compare numeric tokens left to right, using the model when the deployment name has none. Missing trailing numbers count as zero.

A missing match or a tie at the newest version stops before writing files. The message names the unresolved alias and candidates. Ask the owner about that alias only. Keep resolved choices, resolve any further missing aliases, then save the full selection with explicit flags. If discovery failed, resolve discovery first.

For account requirements and explicit choices, use [legion-claude](../../legion-claude/SKILL.md), [legion-codex](../../legion-codex/SKILL.md) or [legion-copilot](../../legion-copilot/SKILL.md). Keep the selection within the supported family. Reuse the supplied settings for a change. The models command replaces the full deployment list, and the default must be in that list. Repeating an add with the same ID, tool, provider and endpoint reports `skip: account <id> (already done)`. An unchanged selection reports `skip: models <id> (no changes)` and writes nothing.

After any Foundry change, run `legion setup` and show the owner its plan. It covers every known account. Ask for the owner's one yes and run it again with `--yes` to install Legion wherever it is missing.
