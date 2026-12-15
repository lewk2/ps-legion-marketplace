# Codex CLI accounts

Create an account with `legion account add codex` using the [add guide](../../legion-personalisation/references/create.md). For local accounts, `legion account signin <id>` starts `codex` with `CODEX_HOME` set to the account folder. For container and SSH accounts, the same command opens sign-in where the account runs. The owner runs the command to log in and handles credential files. Container sign-in reports the presence of the expected login file.

Container and SSH setup use file storage for the dedicated profile. Legion initializes a missing or empty `config.toml` and preserves an existing file with the required setting. If sign-in asks for the file-store setting, have the owner set `cli_auth_credentials_store = "file"` above the first table header in the named file and repeat the printed sign-in command.

## Foundry agent

Codex is **not yet proven against Foundry**. Use this flow when GPT access exists and the owner wants to verify it. It replaces the subscription login flow above. One agent uses one endpoint. Use `legion --home <home>` for an alternate user folder.

Use these commands for a Foundry provider configuration request. Ask the model question and discover deployments as [Foundry model mapping](../../legion-personalisation/references/foundry-models.md) says. These examples show explicit choices:

```powershell
legion account add codex <id> --provider foundry --endpoint https://<resource>.cognitiveservices.azure.com --deployment gpt-x --default gpt-x
```

Add writes the provider entry and uses the Codex skill's recipe to update the account's `config.toml`. It sets `model`, `model_provider = "legion-foundry"`, `/openai/v1` as the endpoint path, and `wire_api = "responses"`. The auth command uses the full `az` path and the cognitive-services token resource, with `refresh_interval_ms = 1800000`. Other config keys remain. Repeating the same id, tool, provider, and endpoint prints `skip: account <id> (already done)`.

For a requested provider configuration change, reuse the supplied settings and apply the complete replacement with:

```powershell
legion account models --id <id> --deployment gpt-x --default gpt-x
```

The default must be selected. An identical result prints `skip: models <id> (no changes)` and writes nothing. Then finish with `legion setup`, as the model mapping guide describes.

Start it with `legion --account <id>` or `legion pick`. Legion sets `CODEX_HOME`; the provider config supplies the endpoint and token command. Resume only with the same agent and folder. A missing CLI stops with `codex is not installed; run legion tool install --tool codex`. Verify an actual GPT response before reporting this path as working.

Account selection and launch-field examples are in the [launcher guide](../../legion-personalisation/references/launcher.md). The base `codex` executable may be the `command` for a separately named account such as `agent-a`; account ids must not shadow commands on PATH.
