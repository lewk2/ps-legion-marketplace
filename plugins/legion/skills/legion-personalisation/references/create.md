# Set up, add or remove accounts

Read account settings and existing workers with the [read tools](../../legion-overseer/references/read-tools.md). Follow the [placement conversation](../SKILL.md#add-an-account).

1. Preview `legion account add <tool> [<id>]` for a local account, append `--container default` for Legion's default container or `--container <name>` for a named environment, or append `--remote <alias>` for SSH. Use closed input to read the preview without applying. Legion shows any pending settings and notes files, profile work and missing prerequisites. It picks a free ID when the owner leaves it open.
2. For a container, tell the owner it needs two programs besides Docker (Docker Desktop is enough for the engine). The first is the Dev Container CLI, `devcontainer`. Legion uses it to create a fresh container for each run. The second is Node.js 22.12 or newer, which that CLI needs. If either is missing, offer the install, `npm install -g @devcontainers/cli` or the Node.js LTS installer, and run it only after the owner's yes. Then confirm `devcontainer --version` works. Have the owner follow any other prerequisite instructions addressed to them and preview the same add again. On native Linux, use a UID 1000 login and a local Docker engine without user namespace remapping. When ready to apply, run the exact printed apply command with its ID and approval code. At an interactive terminal, one `y` at `Apply? [y/N]` applies the displayed plan. An empty or closed answer declines. If an add fails, use the printed retry command. For an occupied container folder, the command keeps the selected home and environment and omits the ID. Leave the occupied folder in place.
3. The owner runs `legion account signin <id>`. For a local account it opens the tool with its profile variable set. For a container, Legion prepares the tool's default image on first use, even for a named environment. The login stays in the dedicated folder.
4. Use `legion setup` for whole-home repairs. Setup installs Legion for eligible local accounts and manages the uv command and PATH. When the command refresh creates the run directory, setup also records the home version in that run. Add scopes that work to the selected account profile. Put `--home <home>` before the verb to use an alternate home.

5. Remove an account with `legion account remove <id>` and rename it with `legion account rename <id> <new-id>`. Rename and remove keep the config folder and print its location. Ask before changing or deleting that folder. Foundry uses the tool's account guide. To remove Legion itself, use `legion uninstall`, then read the results table and handover log. Use `legion uninstall --purge` when the owner asks to remove the `.legion` data folder after uv succeeds. Purge always asks separately about the knowledge hub. The standard CLI folders can still contain caches managed by their CLIs.

### SSH worker accounts

Use the [Remote workers checklist](https://github.com/BlackGad/ps-legion-marketplace/blob/main/docs/reference.md#remote-workers) for prerequisites, sign-in, recovery and removal.

Send the REMOTE administrator the [Windows worker guide](https://github.com/BlackGad/ps-legion-marketplace/blob/main/docs/remote-windows.md) or the [Linux worker guide](https://github.com/BlackGad/ps-legion-marketplace/blob/main/docs/remote-linux.md).

- Add with `legion account add <tool> [<id>] --remote <alias>`. Prepare or update with `legion remote deploy <alias>`.
- Preview with closed input. After the owner's yes, run the exact `Apply with:` command. If work remains and approval no longer matches, show the new preview and ask again. An already-current add reports a skip. After add reports the profile ready, hand the printed sign-in command to the owner.
- After sign-in, dispatch the owner's first task or use the [worker check brief](worker-check.md) on the new account. Wait for the task and collect its result.
