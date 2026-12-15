# Foundry model mapping

Foundry accounts run locally. Only Foundry agents need a model question during setup: “Standard mapping or choose deployments yourself?” Reuse an answer already given. Subscription agents use their CLI defaults.

Discover deployments with `legion account add <tool> <id> --provider foundry --endpoint <endpoint> --list`, or `legion account models --id <id> --list` for an existing agent. Discovery uses Azure CLI; never print or save its token.

Foundry account creation shows the add plan and asks `Apply? [y/N]`. Closed input declines. Use `--yes` after the owner approves.

For standard mapping:

```powershell
legion account add <tool> <id> --provider foundry --endpoint <endpoint> --standard
legion account models --id <id> --standard
```

`--standard` uses discovered deployments. Optional `--deployment` limits it to selected discovered names. Do not combine it with `--alias` or `--default`. Explicit choices still use the commands in the tool's account guide.

Each tool descriptor lists its deployment family, permitted aliases and preferred deployment token. Legion uses that token to choose the default among deployment matches. Matching uses separate, case-insensitive tokens split on hyphens, underscores, dots and spaces. Versions compare numeric tokens left to right, using the model when the deployment name has none. Missing trailing numbers count as zero. For provider requirements, see the account guide for [Claude](../../legion-claude/references/accounts.md), [Codex](../../legion-codex/references/accounts.md) or [Copilot](../../legion-copilot/references/accounts.md).

A missing match or a tie at the newest version stops before writing files. The message names the unresolved alias and candidates. Ask the owner about that alias only. Keep resolved choices, resolve any further missing aliases, then save the full selection with explicit flags. If discovery failed, resolve discovery first.

After any Foundry change, run `legion setup` and show the owner its plan. It covers every known account, not only this one, so ask for the owner's one yes and run it again with `--yes` to install legion wherever it is missing.
