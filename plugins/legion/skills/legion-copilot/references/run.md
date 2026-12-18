# Run Copilot CLI

Use [legion-overseer](../../legion-overseer/SKILL.md) for model tiers and Foundry deployment selection before passing `model` to `dispatch`.

Local and container dispatches require Copilot CLI 1.0.125 or later before reservation. If Legion refuses the version, follow the [installation guidance](install.md).

SSH worker inventory can report Copilot and its installed version with exchange protocol 5. Dispatch Copilot members through local or container accounts.

Use [legion-overseer](../../legion-overseer/SKILL.md) for the dispatch request and collection, and [legion-member](../../legion-member/SKILL.md#host-safety) for placement and host rights. If the report is missing, `legion wait <id>` names the fallback.

The Copilot skill recognizes monthly quota exhaustion and unavailable-model errors from stderr. Legion reports `resets unknown` for the quota diagnostic and suggests choosing another model for a recognized model error. Use the [named limits check](limits.md) for a live reading and [legion-overseer](../../legion-overseer/SKILL.md) for account limit handling and any replacement model.

Set `request.resume` to the settled dispatch ID on the same account and worktree only when `legion wait` reports a session ID. Legion retains the ID after successful settlement, including a completed build import. A failure, quota hit, stop or late collection calls for a fresh dispatch. If the session folder is missing, Legion refuses the resume before starting the member and asks for a fresh dispatch.

The plan grants the `run` folder with `--add-dir`. A fresh run uses `--session-id=<uuid>` with a new UUID. A resume uses `--resume=<uuid>` with the recorded UUID after Legion checks `<COPILOT_HOME>/session-state/<uuid>/`. The `memberResume` entry in `tool.json` supplies the argument prefix and session directory name.

For the Judge, read-only reviews and reviewer follow-ups, dispatch with `request.mode` set to `review` and use [legion-overseer](../../legion-overseer/SKILL.md) for the frozen review.

For interactive launches, use [legion-personalisation](../../legion-personalisation/SKILL.md) for the launcher and [legion-overseer](../../legion-overseer/SKILL.md) for takeover. The launcher checks the exact saved session folder before reopening. If the folder is missing, it starts a fresh conversation. Legion sets the name to `<guardian-id> · <repository-folder>` on start. A reopened session keeps its existing name.

## Keep the session responsive

When Copilot gives no completion notice for the result, follow [legion-overseer](../../legion-overseer/SKILL.md) for the bounded foreground wait.
