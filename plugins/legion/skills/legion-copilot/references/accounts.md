# Copilot CLI accounts

Use [legion-personalisation](../../legion-personalisation/SKILL.md) to add the account with `legion account add copilot`. Add `--container <name>` for a container account, with `default` for the packaged environment. The owner runs `legion account signin <id>` in their own terminal to log in and answers any storage prompt. Legion verifies a container login in a fresh container and checks the same identity before quota or a run. If verification fails, have the owner sign in again. Only the owner handles credentials. Legion discards inherited `COPILOT_`, `GH_` and `GITHUB_` variables, sets `COPILOT_HOME` to the account folder and isolates the GitHub CLI configuration. SSH workers refuse Copilot account add and dispatch until the owner-authorized storage and reopen check passes for their system. [Container setup](https://github.com/BlackGad/ps-legion-marketplace/blob/main/docs/reference.md#prepare-a-container-account) · [Remote workers](https://github.com/BlackGad/ps-legion-marketplace/blob/main/docs/reference.md#remote-workers)

## Foundry agent

Copilot Foundry agents support **Claude deployments only**. Use the Foundry model mapping in [legion-personalisation](../../legion-personalisation/SKILL.md) for discovery, approval, replacement rules and whole-home setup. To apply explicit choices:

```powershell
legion account add copilot <id> --provider foundry --endpoint https://<resource>.cognitiveservices.azure.com --deployment claude-opus-x --deployment claude-sonnet-x --default claude-opus-x
```

Add writes the provider entry without a persistent Copilot provider config. The runner uses the account's CLI default unless owner notes name a model or allow a tier. Use [legion-overseer](../../legion-overseer/SKILL.md) for Foundry run routing.

For a requested provider configuration change:

```powershell
legion account models --id <id> --deployment claude-opus-x --deployment claude-sonnet-x --default claude-opus-x
```

Start it with `legion --account <id>` or `legion pick`. Legion sets `COPILOT_HOME` and points `COPILOT_PROVIDERS_CONFIG` to a per-launch file under `~/.legion/temp/`. The Copilot skill supplies the JSON format for the approved exception to the no-token-storage rule. This file holds a **fixed bearer token**. Legion creates it with the user profile's Windows permissions, or mode `0600` on other platforms, and removes it when the launch ends, including a failed start. Never read or log it.

Each Copilot Foundry launch also removes expired legion provider files left by interrupted runs, using the token expiry recorded in their filenames.

The runner prints `token valid until HH:mm; after that restart with: legion run --account <id> -- --resume` in local time. The token does not refresh during that run. After expiry, exit and restart with `legion run --account <id> -- --resume` in the same folder to obtain a fresh token. A missing CLI stops with `copilot is not installed; run legion tool install --tool copilot`.

Use [legion-personalisation](../../legion-personalisation/SKILL.md) for launcher selection and launch-field examples. The base `copilot` executable may be the `command` for a separately named account such as `agent-a`. Account IDs must not shadow commands on PATH.
