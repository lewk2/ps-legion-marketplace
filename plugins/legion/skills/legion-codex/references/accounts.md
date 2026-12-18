# Codex CLI accounts

Use [legion-personalisation](../../legion-personalisation/SKILL.md) to add the account with `legion account add codex`. For local accounts, `legion account signin <id>` starts `codex` with `CODEX_HOME` set to the account folder. For container and SSH accounts, the same command opens sign-in where the account runs. The owner runs the command to log in. Container sign-in reports whether the expected login file is present in the dedicated profile. Only the owner handles credentials.

Container and SSH setup use file storage for the dedicated profile. Legion initializes a missing or empty `config.toml` and preserves an existing file with the required setting. If sign-in asks for the file-store setting, have the owner set `cli_auth_credentials_store = "file"` above the first table header in the named file and repeat the printed sign-in command.

## Foundry agent

Codex is **not yet proven against Foundry**. Use this flow when GPT access exists and the owner wants to verify it. Use the Foundry model mapping in [legion-personalisation](../../legion-personalisation/SKILL.md) for discovery, approval, replacement rules and whole-home setup. To apply explicit choices:

```powershell
legion account add codex <id> --provider foundry --endpoint https://<resource>.cognitiveservices.azure.com --deployment gpt-x --default gpt-x
```

Add writes the provider entry and uses the Codex skill's recipe to update the account's `config.toml`. It sets `model`, `model_provider = "legion-foundry"`, `/openai/v1` as the endpoint path, and `wire_api = "responses"`. The auth command uses the full `az` path and the cognitive-services token resource, with `refresh_interval_ms = 1800000`. Other config keys remain.

For a requested provider configuration change:

```powershell
legion account models --id <id> --deployment gpt-x --default gpt-x
```

Start it with `legion --account <id>` or `legion pick`. Legion sets `CODEX_HOME`; the provider config supplies the endpoint and token command. Resume only with the same agent and folder. A missing CLI stops with `codex is not installed; run legion tool install --tool codex`. Verify an actual GPT response before reporting this path as working.

Use [legion-personalisation](../../legion-personalisation/SKILL.md) for launcher selection and launch-field examples. The base `codex` executable may be the `command` for a separately named account such as `agent-a`. Account IDs must not shadow commands on PATH.
