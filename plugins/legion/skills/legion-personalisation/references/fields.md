# Settings fields

Use the [remember guide](remember.md) to save durable owner choices. Read `~/.legion/configuration/notes.md` before selecting accounts, dispatching, communicating or knowledge work; an overseer with a context pack follows the pack ([rule](../../legion-overseer/SKILL.md#follow-pack)). Follow stated models, exclusions, account purposes, reviewer and worker order, careful-use choices and paid-use approval. Use [legion-overseer](../../legion-overseer/SKILL.md) for model tiers and when to pass a model. Re-read after edits. Current owner instructions win. Scripts never parse notes.

Telegram supports emoji reactions. A long or multi-step job, a wait or the result of a choice can call for a short text acknowledgement. A playful profile might say "Your wish is my command."

Route channel operations through `skills/legion-<kind>/SKILL.md`; stop if missing. Any chosen session may oversee without channels.

| Field | Operational consumer and purpose |
| --- | --- |
| `$schema` | The Python settings writer normalizes the stable editor URL; runtime uses the bundled schema. |
| `schemaVersion` | `legion validate` checks the bundled runtime format. |
| `reread_hours` | Turn-end hook interval for overseers. Use a nonnegative integer. The default is 2 hours. Zero disables periodic rereads and still allows rereads for owner edits. |
| `agents[].id` | Account operations, `legion --account <id>` and member runs select the account by id. |
| `agents[].tool` | Tool discovery chooses account, Foundry and launch adapters. |
| `agents[].configDir` | The account launch, Foundry adapters and root installer select the account folder. Use a concrete folder, never `default`. |
| `agents[].command` | Optional. The account's own CLI program for a local subscription account. Set it in the account record with the owner's approval. |
| `agents[].worker` | Omit for local or set to `local`. Use `container` for the packaged default or `container:<name>` for an environment approved in the host repository. Both use a dedicated container profile. Follow the [named container rules](https://github.com/BlackGad/ps-legion-marketplace/blob/main/docs/reference.md#named-container-base). For SSH, name an enrolled alias. Qualify SSH aliases named `local` or `container` with `ssh:`. |
| `agents[].provider.kind` | Foundry runner selects provider dispatch; only Foundry is implemented. |
| `provider.endpoint` | Foundry adapters connect to the selected HTTPS host. |
| `provider.default` | Foundry adapters select the default deployment. |
| `provider.deployments[].name` | Foundry picker and adapters use wire deployment IDs. |
| `provider.deployments[].model` | The model-mapping adapter maps model IDs. |
| `provider.deployments[].alias` | The alias adapter maps supported aliases. |
| `channels[].id/kind/target/guardian` | Selects a kind and verified destination owned by a Guardian. Each Guardian can own one channel per kind. |

Never save secrets. The validator enforces the required fields, unique lowercase ids, channel bindings, the default deployment and the HTTPS host; fix what it reports. Validate every edit with the bundled schema. Check the output and exit code.

```text
legion validate
```

The command also checks Guardian profiles, including the owner of each channel, and the current repository’s project file when present. To select a different home, run `legion --home <home> validate`.

Use the stable editor URL `https://raw.githubusercontent.com/BlackGad/ps-legion-marketplace/main/plugins/legion/schemas/personalisation.schema.json` or omit `$schema`. Unknown fields require setup. Do not invent defaults or copy sample preferences. Use [create.md](create.md) for setup and [notes-template.md](notes-template.md) for headings. Follow the [remember guide](remember.md) for stated models, exclusions, purposes, careful/paid-use choices, notifications, knowledge location and durable lessons. Tone, format and voice go in the Guardian's profile. Put unfinished requested work and “Finish my legion setup” under Finish later. Add no consent or status properties. The agent repairs prose references after account/channel changes and reports unresolved wording.

For tool operations read `skills/legion-<agent.tool>/SKILL.md`; stop if missing.

## Account setup

Create a local account with `legion account add <tool>`. It gets a fresh folder at `~/.legion/agents/<id>`. Never read credentials or test sign-in. Only the owner logs in, using the printed `legion account signin <id>` command to open the tool with the account folder set. Use the matching tool's account guide for commands.

Each local account needs a registered marketplace and an enabled legion plugin in its recorded config folder. Setup repairs a missing registration or disabled plugin. Use the update flow to change versions. Explain the install and get the owner's yes. Reuse approval already given. Expand `~/` against the chosen home. Use `legion setup` and `legion account add` after the owner approves installing a missing CLI or legion. Report setup as incomplete if installation fails or is declined.

For an SSH account, follow the [remote account commands](create.md#ssh-worker-accounts) and the [Remote workers checklist](https://github.com/BlackGad/ps-legion-marketplace/blob/main/docs/reference.md#remote-workers).
