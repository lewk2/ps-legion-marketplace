# Claude Code accounts

Use [legion-personalisation](../../legion-personalisation/SKILL.md) to add the account with `legion account add claude`. For local accounts, `legion account signin <id>` starts `claude` with `CLAUDE_CONFIG_DIR` set to the account folder. For container and SSH accounts, the same command opens sign-in where the account runs. Local setup adds the member launch permission and fills missing attribution defaults in `settings.json`, preserving other permissions and existing attribution. Repeating setup leaves the file untouched once those entries are in place. If setup reports a linked `settings.json`, have the owner replace the link with a regular file and repeat setup. The owner runs the command to log in. Container sign-in reports whether the expected login file is present in the dedicated profile. Only the owner handles credentials.

For a separate local Team or Enterprise account that uses Teams, follow the [Teams installation guide](../../legion-teams/SKILL.md).

## Foundry agent

Use the Foundry model mapping in [legion-personalisation](../../legion-personalisation/SKILL.md) for discovery, approval, replacement rules and whole-home setup. To apply explicit choices:

```powershell
legion account add claude <id> --provider foundry --endpoint https://<resource>.cognitiveservices.azure.com --deployment claude-opus-x --deployment claude-sonnet-x --default claude-opus-x --alias claude-opus-x=opus --alias claude-sonnet-x=sonnet
```

Aliases are optional (`opus`, `sonnet`, `haiku` or `fable`), each used once. Add writes the provider entry and uses the Claude skill's recipe to update `modelPicker` in the account's `settings.json`. Other settings remain. Invalid JSON stops with `settings.json is not valid JSON; fix or remove it`.

For a requested provider configuration change:

```powershell
legion account models --id <id> --deployment claude-opus-x --deployment claude-sonnet-x --default claude-opus-x --alias claude-opus-x=opus --alias claude-sonnet-x=sonnet
```

Omit `--alias` to keep aliases for retained names. Pass `--alias ''` to clear them.

Start it with `legion --account <id>` or `legion pick`. Legion sets `CLAUDE_CONFIG_DIR`, the Foundry endpoint, default, and alias variables. Claude uses its own Azure token refresh. Pass a model flag only when owner notes name a model or allow a tier for the run. Use [legion-overseer](../../legion-overseer/SKILL.md) for Foundry run routing. Keep the same agent and endpoint when resuming. A missing CLI stops with `claude is not installed; run legion tool install --tool claude`.

Use [legion-personalisation](../../legion-personalisation/SKILL.md) for launcher selection and launch-field examples. The base `claude` executable may be the `command` for a separately named account such as `agent-a`. Account IDs must not shadow commands on PATH.
