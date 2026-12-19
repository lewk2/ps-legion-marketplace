# Technical reference

- **Install or remove Legion** · [Requirements](#requirements) · [Install](#install) · [Bootstrap options](#installer-parameters) · [Update a running installation](#running-sessions-and-the-stop-event) · [Uninstall](#uninstall)
- **Set up an account** · [First run](#first-run) · [Choose placement](#member-placement) · [Container bases](#named-container-base) · [SSH workers](#remote-workers)
- **Operate a repository** · [Command lookup](#legion-commands) · [Modes](#modes) · [Strategy](#strategy-commands-and-tools) · [Telegram](#pairing-telegram) · [Teams](#pairing-and-repairing-teams)
- **Run a member** · [Access and consent](#member-security) · [Run lifecycle](#one-run-lifecycle) · [Dispatch and collect](#member-dispatches) · [Account limits](#account-limits)
- **Find configuration and guidance** · [Files and folders](#files-and-folders) · [Knowledge](#knowledge-baseline) · [Skills](#skills)

## Requirements

- [uv](https://docs.astral.sh/uv/) on every machine. Legion runs through uv with Python 3.12.4 or newer.
- On Windows: the built-in Windows PowerShell 5.1 (or PowerShell 7) to start the bootstrap.
- On macOS and Linux: `sh`, `curl` and `tar`.
- At least one of: Claude Code, Codex CLI, Copilot CLI.

To run members in [local containers](#member-placement), the host also needs a working Docker engine and the Dev Container CLI.

## Install

The install one-liners are in the [README](../README.md#quick-start). The bootstrap uses the release track by default. Use `-Ref main` or `--main` to follow main. Install can skip an older enabled plugin, so run an update to refresh it.

### Bootstrap and approve the plan

1. If uv is missing, the bootstrap offers to download it over HTTPS and verifies the published SHA-256 digest. Downloading missing Python through uv has its own approval. POSIX needs no sudo.
2. After checking prerequisites, the bootstrap prints `Preparing legion (first run can take a minute)...`. Use `-DryRun` (`--dry-run`) to report missing prerequisites without installing them or printing the notice.
3. The install plan names the marketplace source. See [plan approval and results](#first-run). Use `-Yes` for the PowerShell bootstrap or `sh -s -- --yes` for the piped POSIX bootstrap to approve the questions in advance. For a POSIX bootstrap with a directly supplied yes or no, run the script from a file so its stdin can carry the answer.
4. Open a new terminal if the approved PATH change has yet to take effect. Add the uv tool folder named in the result only if Legion is still unavailable. Update leaves PATH alone.

### Install and update targets

Install, update and uninstall target the stock CLI folders (`~/.claude`, `~/.codex`, `~/.copilot`) and local accounts recorded in personalisation. When a packaged skill defines a version banner, install and update check that the stock command on PATH reports the expected CLI and meets any minimum version. On install, Legion shows version-check progress for tools with targets that need a plugin copy. If the check fails, Legion skips the stock folder and prints the reason and any install hint. Each registered account that relies on that command fails, while accounts with their own commands continue. With no eligible CLI and no failed accounts, Legion installs or refreshes the `legion` command. If installation succeeds and `legion` is on PATH (including the saved Windows PATH) but no Guardian CLI has a working plugin, open a new terminal and preview the suggested `legion tool install --tool <id>` or follow the platform instructions. After installing the CLI, run `legion install` again. If every Guardian CLI failed the check, put a supported CLI first on PATH and rerun install. To install a CLI with a local account, run `legion account add <tool>`.

- **Install** skips completed steps and preserves hook approval. It can create missing account folders.
- **Update** refreshes installed copies, including disabled ones, and installs missing copies across accounts and outlanders. With no changes it prints `Nothing to do. Legion is already up to date.`
- **Missing command** — install and update report the registered target as failed. Uninstall skips its folder.
- **Install and uninstall results** — targets that need no changes show `already done`, an empty plan prints `Nothing to do`, and a failed target shows `failed: <reason>` while others continue. Dry runs show commands and end with `Nothing changed (dry run).`

Each CLI skill supplies the listing and installed manifest formats. Legion checks the marketplace source and the installed copies before reusing them. The default release source refuses an unverified marketplace. With a selected checkout, explicit repository or main ref, Legion can replace an unverified registration after approval. A malformed listing, a linked root or ambiguous copies can stop the affected target.

### Running sessions and the stop event

1. Save your work, close Legion, and run `legion update` from a separate terminal. Windows refuses updates from a registered session. Uninstall and purge first reconcile dispatches and refuse while any are active.
2. Review the plan for each active dispatch, account and start time. Update shows progress before planning, slow checks and changes. A dry run shows checks and the plan. Tool commands default to three minutes. If a step times out, the result names what could not finish. Earlier steps may have succeeded. Retry `legion update`.
3. On Windows, check the reported replacement or removal log at `<home>/.legion/temp/uv-tool.log` before restarting. `legion status` also reports failed command operations. Close any remaining sessions holding files and retry.
4. When the update ends with a relaunch reminder, relaunch open Legion sessions; run `legion` in the repository to load updated skills. A knowledge hub repair alone needs no relaunch. Resume or rerun stopped work from the handoff. Bootstrap commands for update and removal are under [installer parameters](#installer-parameters).

#### What the stop event waits for

- MCP servers and `legion run` wrappers register PIDs in `<home>/.legion/run/` and check the stop file about once a second. Update and uninstall signal sessions in that home, exempt the caller and its ancestors, and wait up to 30 seconds.
- An approved update also waits for starting and running dispatches with recorded runner identities. After the wait it records `stopped` with reason `force-stopped by legion update` before attempting to end surviving runner trees with matching PID and creation time, including unregistered runners.
- Unsettled worktrees stay reserved until `legion mcp dispatch -p action collect -p id <id>` clears them. If other registered sessions remain, Legion clears the stop file and stops before replacing the command. An interrupted stop file expires after ten minutes. The Windows helper waits up to 60 seconds for the executable to be released.

### Installer parameters

The Windows and POSIX bootstraps select `legion install`, `legion update` or `legion uninstall`. On macOS and Linux, put options after `sh -s --`.

```sh
curl -fsSL https://raw.githubusercontent.com/BlackGad/ps-legion-marketplace/main/install.sh | sh -s -- --update --yes
```

| Shell option | Windows parameter | Legion command or option |
| --- | --- | --- |
| Default | Default | `legion install` |
| `--main` | `-Ref main` | Use the main archive and pass `--ref main` to install or update |
| `--update` | `-Update` | `legion update` |
| `--uninstall` | `-Uninstall` | `legion uninstall` |
| `--purge` | `-Purge` | `legion uninstall --purge` |
| `--source <source>` | `-Source <source>` | Select a marketplace repository or checkout for install or update |
| `--dry-run` | `-DryRun` | `--dry-run` |
| `--yes`, `-y` | `-Yes` | `--yes` |

For options, use the script-block form in Windows PowerShell.

```powershell
& ([scriptblock]::Create((irm https://raw.githubusercontent.com/BlackGad/ps-legion-marketplace/main/install.ps1))) -Update -DryRun
```

If the command is unavailable, use the PowerShell bootstrap to update, uninstall or purge.

```powershell
& ([scriptblock]::Create((irm https://raw.githubusercontent.com/BlackGad/ps-legion-marketplace/main/install.ps1))) -Update
& ([scriptblock]::Create((irm https://raw.githubusercontent.com/BlackGad/ps-legion-marketplace/main/install.ps1))) -Uninstall
& ([scriptblock]::Create((irm https://raw.githubusercontent.com/BlackGad/ps-legion-marketplace/main/install.ps1))) -Uninstall -Purge
```

#### Select the source, track and home

- **Source.** `-Source <source>` or `--source <source>` selects a GitHub marketplace or local checkout for install and update. The default is `BlackGad/ps-legion-marketplace`. To test a checkout on Linux, run `sh /work/legion/install.sh --source /work/legion`. An explicitly selected checkout applies even at the same version. Identical contents and registrations skip.
- **Track.** `-Ref release|main` defaults to `release` (the `stable` branch). Add `-Ref main` to follow main. Select both source and ref explicitly when switching tracks.
- **Home.** `-HomeRoot <folder>` puts `~/.legion` and installer-written files under that folder. The default is your login home.

### Version checks and catalog revisions

Run `legion update --check` to compare the installed version with the published release on the `stable` branch. `--force` refreshes the result in `~/.legion/temp/update.json` and reports check failures. The check leaves the installation untouched. An update follows the registered track unless you select a different one.

The default release source uses the bundled `tools.json`. Other remote sources or branches (including `-Ref main`) use their remote catalog. Dry runs read it once. Local checkouts use their own catalog.

With knowledge enabled, update reports accounts whose tools are absent from the selected catalog and continues checking the other targets. A preview with any failed checks exits with an error.

### Tools catalog

Contributors can follow [Adding a CLI](adding-a-cli.md) to add and verify a tool skill.

- `plugins/legion/tools.json` lists the supported coding CLIs (claude, codex, copilot): how to find each one, its account folder variable and its plugin and hook commands. It is generated from each tool skill's `tool.json`, never edited by hand.
- `plugins/legion/helpers.json` lists the helper programs `legion tool install --tool <id>` can install, such as git or node, with their checks and download steps.
- `tools/generate.py` refreshes the tools index, repository tools index, editor schemas, bootstrap copies and native hook JSON. Edit the native hook templates in the tool skills and regenerate.
- Run `uv run --no-project python tools/flaky.py` with an authenticated GitHub CLI to find failures across the latest 100 completed runs per workflow. Use `--integration-only` for integration results or `--json` for machine-readable output. `--workflow stress.yml` reads only the stress runs and `--since <sha or YYYY-MM-DD>` counts only runs from that commit or date on; a clean scan says "zero failures".
- When investigating a flaky failure, start the `stress` workflow on demand. It repeats the process tests on Windows, macOS and Linux with six workers per system (`repeats` defaults to 5). Run `uv run --no-project python tools/flaky.py --workflow stress.yml --since <sha>` to review failures and JUnit coverage for runs created on or after that commit’s date.

### Prerequisites and CLI guides

For optional prerequisite hints, use `legion tool install --tool <helper-id>`. Add `--yes` only after choosing to install. See [repository helper sources and approval policy](../plugins/legion/skills/legion-overseer/references/tools.md).

- Claude Code: [installation](../plugins/legion/skills/legion-claude/references/install.md), [accounts](../plugins/legion/skills/legion-claude/references/accounts.md), [plugins and hooks](../plugins/legion/skills/legion-claude/references/plugins.md).
- Codex CLI: [installation](../plugins/legion/skills/legion-codex/references/install.md), [accounts](../plugins/legion/skills/legion-codex/references/accounts.md), [plugins and hook trust](../plugins/legion/skills/legion-codex/references/plugins.md).
- Copilot CLI: [installation and plugin commands](../plugins/legion/skills/legion-copilot/references/install.md), [accounts](../plugins/legion/skills/legion-copilot/references/accounts.md).

### Manual CLI installation

Run these in the selected account: `legion run --account <id> -- <arguments after the tool name>` ([details](#run-an-accounts-tool-directly)). Setup normally installs legion before login. The linked tool guides cover account selection and hook approval.

#### Claude Code

```text
claude plugin marketplace add BlackGad/ps-legion-marketplace#stable
claude plugin install legion@ps-legion-marketplace
```

#### Codex CLI

```text
codex plugin marketplace add BlackGad/ps-legion-marketplace --ref stable
codex plugin add legion@ps-legion-marketplace
```

#### Copilot CLI

```text
copilot plugin marketplace add BlackGad/ps-legion-marketplace#stable
copilot plugin install legion@ps-legion-marketplace
```

Codex hooks need trust through `/hooks` in the selected account. Reinstalling preserves trust. If Codex asks for review after an update, open `/hooks` in the affected account, inspect the Legion commands and approve them there. Codex updates refresh all Git marketplaces in that account, including unrelated ones.

## Uninstall

Run `legion uninstall`, or say "Uninstall legion". Uninstall then install is an upgrade: your settings, notes and account folders stay in place. The bootstrap one-liners are in [installer parameters](#installer-parameters).

### Remove the command and plugins

1. Preview with `--dry-run`, or run uninstall and approve `Apply? [y/N]`. Use `--yes` for an approved plan. Uninstall, purge and their dry runs list active dispatches and exit 1. Let those runs finish before retrying.
2. Uninstall waits for other registered Legion sessions and their Windows launchers, then removes plugins and marketplaces through each CLI. A failed target leaves the others running and gives exit 1 after the results table.
3. Uninstall removes the command on macOS and Linux or schedules removal on Windows. If the bootstrap downloads uv, its temporary copy stays available to the removal helper after exit. See [running sessions and recovery](#running-sessions-and-the-stop-event).

Settings, notes, account folders, logins, repositories, stock CLIs, uv and its PATH entry survive uninstall.

When knowledge is enabled, uninstall also removes the llm-wiki plugin and marketplace from the registered accounts and keeps the hub and its pointer. Legion manages llm-wiki only in accounts. Outlanders keep any manual wiki installs.

### Purge a home

Run `legion uninstall --purge`, or use `-Purge` (PowerShell) or `--purge` (POSIX). The bootstrap can repeat removal after the command is gone.

- After uv uninstall succeeds or the command is already absent, purge removes recorded portable-tool PATH entries and deletes `~/.legion`, including settings, notes, account folders, Legion-made logins and the footprint index. Windows schedules deletion. Purge omits the link to the deleted log.
- If `~/.legion/knowledge` exists, answer the separate hub deletion question. Declining or closing input keeps it. `--yes` and `-Yes` approve only the plan.
- Outlander folders and repositories stay. Stock CLIs manage their own plugin caches, which can remain after purge.

## First run

Ask your AI tool to add the first account, or add it yourself. For a local Claude Code account, run

```text
legion account add claude
```

### Choose the account and sign in

From any directory, use `legion account add <tool> [<id>] [--remote <alias>] [--container <name>]`. Omit both placement flags for local, use `--container default` or `--container <name>` for a container, or use `--remote <alias>` for SSH. See [member placement](#member-placement).

1. Review the selected ID. Adding the same tool again without an explicit ID creates another account. For SSH, Legion verifies the ID at both ends and checks the stock tool on the worker's non-interactive PATH. Supply an existing ID to adopt a matching account.
2. Approve the plan when prompted. To apply separately, use the printed command with its ID and approval code. Adding an account can run during an overseer session. The plan names any remote installer it needs.
3. After setup succeeds, run the printed sign-in command yourself. On failure, use the printed retry command. An occupied container account folder is preserved. Its retry uses the same home and environment and omits the ID.

For a local account, setup installs the missing stock tool, prepares `~/.legion/agents/<id>`, and installs Legion and the optional knowledge plugin before login. It displays plugin commands and output. Run the printed `log in: <command>` outside Legion once. It starts the tool with the account folder variable set.

If CLI installation fails or needs a new terminal, retry the add when the tool is available. If the account exists but plugin installation failed, run `legion setup`. For command, PATH or whole-home repairs, run setup or update explicitly. Start the overseer with `legion --account <id>` or `legion pick`.

### Read and apply the setup plan

Install, update, uninstall, setup and `legion account add` show their plans and ask `Apply? [y/N]` once when the plan needs approval. Answer `y` in the terminal or pipe a yes into the command. Pressing Enter or closing input declines. Use `--yes` when you have already approved the plan. Update ends with one result line. The other commands show target results in a table.

- **After a version change.** Launching the overseer, requesting text status, running setup or adding an account checks for pending work. A Finish plan appears only when needed. It applies steps needing no new approval (such as restoring notes) and directs you to `legion setup` for the rest.
- **What setup checks.** Recorded accounts need a registered marketplace and enabled Legion plugin. The plan shows prerequisite repairs on the `cli` line, including a Node.js executable on PATH that cannot run. A completed plan prints `Nothing to do.` With `legion --home <home> setup`, generated commands carry that home. Setup reports an unknown tool if the selected catalog has no entry for a local account's tool. The automatic first-run check reports this error on stderr and continues the launch.
- **Version record.** A successful check records `~/.legion/version`, including during setup when refreshing the command creates the runtime directory. On failure Legion reports the error to stderr, continues the command and retries on the next eligible invocation.

#### Command installation and PATH

Setup installs the command from the plugin copy using `uv tool install` and the plugin's `uv.lock`. The same plan includes `uv tool update-shell` to edit the shell profile or Windows user PATH. Dry runs list it. Without approval, setup makes no edits.

The standard installation has prebuilt Windows ARM64 wheels wherever the lock includes Windows x64 wheels for CPython 3.12 to 3.15. The optional Teams dependency `dependency-injector` lacks a Windows ARM64 wheel. If an install stops with a compiler error such as a missing `link.exe`, report your OS, architecture and Python version.

If the command is installed but its folder is missing from PATH, status reports it and setup or install offers just the PATH repair. Windows checks saved user and machine PATH. On macOS and Linux, Legion checks your shell's PATH without the temporary change made by `install.sh`. Open a new terminal if needed.

The footprint index is `~/.legion/footprints.json`. It records what legion needs to find again: the user PATH entries of the portable tools it installs.

#### Settings and Claude permissions

- `~/.legion/configuration/personalisation.json` holds account folders, verified channels owned by Guardians and runtime settings. Each Guardian can own one channel per kind. Validate edits against `plugins/legion/schemas/personalisation.schema.json`. Keep tokens out of this file.
- The context reread interval, `reread_hours`, is a nonnegative integer and defaults to 2 hours. Zero disables the timer. The turn-end hook asks for a whole context read when the launch's read record is missing or invalid, the context changed or the interval elapsed. When the context changed, it asks the overseer to tell the owner in one line if the change affects work in progress.
- `~/.legion/configuration/notes.md`: free-form preferences and lessons.

For local Claude accounts, setup adds the permission rule `Bash(LEGION_ROLE=member *)` to `settings.json` so the overseer can start Legion members without a prompt. Setup also fills missing `attribution.commit` and `attribution.pr` values with empty strings to turn off Claude's default commit and pull request attribution. Setup preserves existing permission entries and attribution values. On repeat, it reports `skip: attribution in <folder> (already done)` and leaves the file untouched when no edits are due.

Legion records only what it adds. A pre-existing permission rule stays yours. If setup reports a symbolic link or hard link in place of the settings file, replace the link with a regular file and repeat setup.

<<<<<<< HEAD
The standard command installation includes MCP. To add the optional Teams dependencies, preview `legion setup --teams`. Answer `y` at the prompt or use `legion setup --teams --yes` to apply. You can use the plugin installed from the marketplace in your default CLI folder. Setup can add Teams to the current Legion version, and a repeat skips the command replacement once Teams is installed. Teams setup requires a uv version that supports `uv tool list --show-extras`. Manual update carries the installed Teams choice forward, including a replacement deferred until the current command exits.

An outlander is your default `~/.claude`, `~/.codex` or `~/.copilot` folder when that tool's stock command is on PATH. Install puts Legion there for first setup and your own work; `legion status` lists outlanders separately from accounts. The optional llm-wiki plugin goes into Legion accounts only.
||||||| 48c6879d
An outlander is your default `~/.claude`, `~/.codex` or `~/.copilot` folder when that tool's stock command is on PATH. Install puts Legion there for first setup and your own work; `legion status` lists outlanders separately from accounts. The optional llm-wiki plugin goes into Legion accounts only.
=======
An outlander is your default `~/.claude`, `~/.codex` or `~/.copilot` folder when that tool's stock command is on PATH. Install puts Legion in [eligible outlanders](#install-and-update-targets) for first setup and your own work. `legion status` lists outlanders separately from accounts. The optional llm-wiki plugin goes into Legion accounts only.
>>>>>>> upstream/main

#### Validate the selected home

Run `legion validate` for the home settings, Guardian profiles and the current repository's `.legion/configuration/project.json`, if present. Each Guardian needs a lowercase directory ID and `profile.md`. Validation identifies channel owners missing a usable profile. Stray bot-token warnings also appear in status and do not affect the validation result.

Legion uses `LEGION_HOME` for the session, otherwise your login home. Set the home explicitly with `legion --home <folder> validate`.

### Read status before making changes

Run `legion status`. It reads local plugin versions from disk without launching CLIs.

For the commands that accept `--json`, read `data` when `ok` is true. A command failure exits 1 and gives the reason in `error.message`. `warnings` can carry messages on success. Usage errors exit 2 with text on stderr. [JSON answer fields](../AI.md#cli)

- **`accounts` and `outlanders`.** A remote row includes the worker, for example `claude-remote  claude  worker build-box`. The separate outlanders heading appears when a stock command is available.
- **Guardians and channels.** Status lists valid Guardians, where each awake Guardian is registered, and this repository's assignment (`none` if missing). CLI `data` and the MCP result include `outlanders`, `guardians` and `repository.guardian`. The status report flags settings with account-bound channel rows as `outdated`.
- **Repository and work.** Status includes knowledge, strategy, active dispatches and finished runs still open. Dispatch rows show ID, task title, account, mode, state, start time and report path. With no open runs, text omits the section and JSON has an empty `data.dispatches` array. JSON dispatch rows also show `intent`, with `null` for older runs. In JSON, `data.recent_dispatches` lists up to 20 closed runs for this repository that ended in the last 24 hours. It shows the same fields plus the UTC end time (`ended`), newest first.

Before setup, outside an orchestrated repository with no stock CLI on PATH, status prints

```text
No legion settings yet at "<home>/.legion/configuration/personalisation.json". Run legion account add <tool> to add an account.
guardians: none
knowledge: off (not asked)
repo none
assigned Guardian: none
```

### Give the overseer a request

- "Continue." / "Next milestone."
- "Add a Codex agent called `codex-a`." or "Summon a minion."
- "Check limits for `codex-a`."
- "Change my notification preferences."
- "Can you hear voice messages or reply out loud?"
- "Add an Azure Foundry agent."
- "What was learned elsewhere?"

Add preferences later in your own words. The overseer saves how it talks to you (tone, format, question style, voice) in its Guardian's profile, `~/.legion/guardians/<id>/profile.md`, and everything else in notes. A session not started by `legion` in the repository has no Guardian and follows the notes.

Open the repository with `legion` and read the Guardian's context with `context` or `legion mcp context`. Context, the takeover brief, saved notes and changes to goals or the backlog need a session opened through Legion for the repository. Several Guardians can work in one repository, each with its own handoff.

### Legion commands

Run `legion help` for the full list.

#### Install and maintain Legion

| Command | What it does |
| --- | --- |
| `legion install [--source <source>] [--ref release\|main] [--dry-run] [--yes]` | Install legion in the available CLI targets and set up the legion command with uv |
| `legion update [--source <source>] [--ref release\|main] [--dry-run] [--yes]` | Update listed targets along the registered marketplace track (release or `main`). Run from a terminal after closing the Legion session. The stop warning for an active dispatch gives a collect command to run from the Guardian session for its repository. |
| `legion update --check [--force] [--json]` | Check for a newer release. `--force` refreshes the cached result. JSON puts `installed`, `available` and `newer` in `data` and sends progress to stderr. `--json` requires `--check`. |
| `legion uninstall [--purge] [--dry-run] [--yes]` | Remove Legion once all dispatches have finished. Purge also removes settings, notes and Legion-made logins. |
| `legion setup [--yes]` | Finish Legion setup |
| `legion setup --teams [--yes]` | Preview or approve adding the optional Teams dependencies to the Legion command. |
| `legion setup --knowledge/--no-knowledge` | Choose whether accounts use llm-wiki. See [Knowledge baseline](#knowledge-baseline). |

#### Manage accounts and placement

| Command | What it does |
| --- | --- |
| `legion account add <tool> [<id>] [--remote <alias>] [--container <name>] [--yes]` | Prepare an account and print its sign-in command. |
| `legion account signin <id>` | Sign in interactively where the account was set up. |
| `legion account add <tool> <id> --provider foundry --endpoint <url> --deployment <name> --default <name> [--yes]` | Plan and ask before creating a Foundry account. Use `--list` for read-only discovery. |
| `legion account models --id <id> [--deployment <name> --default <name>] [--alias <a>=<b>] [--standard] [--list]` | Show or change a Foundry account's deployments |
| `legion account rename <id> <new-id>` | Rename an account and keep its folder. |
| `legion account remove <id> [--forget]` | Remove an account and keep its folder. Removal clears remembered quota pool membership and any saved identity pin when the binding is known. `--forget` drops the record of an account on a worker that cannot be reached. |

#### Run an account's tool directly

`legion run --account <id> -- <tool arguments>` runs the account's own CLI with that account's folder, so what you do there (a sign-in, a plugin install, a setting) changes that account only. Put `--` before the tool's arguments.

- Without arguments after `--`, it starts the tool interactively in the current folder. Resume the session of a Foundry-backed Copilot account this way.
- Legion records interactive account runs using the selected tool's mode list. Use the repository launcher when you need a Guardian session for repository commands.
- Only accounts on this machine run. An SSH or container account is refused with a message naming where it runs, and nothing starts.
- A missing CLI stops with the `legion tool install` hint; an unknown id exits 1.
- Copilot launches and sign-in use the selected account's folder. Legion removes inherited `COPILOT_`, `GH_` and `GITHUB_` variables and gives GitHub CLI an empty configuration folder.

```text
legion run --account claude-a --
legion run --account copilot-a -- plugin marketplace add <owner>/<marketplace>
legion run --account copilot-a -- plugin install <plugin>@<marketplace>
```

The first line starts the account's tool. The next two add a marketplace and install a plugin into that one account. Claude uses the same `plugin marketplace add` and `plugin install`. Codex uses `plugin marketplace add` and `plugin add <plugin>@<marketplace>`, then start `legion run --account codex-a --` and trust the plugin's hooks with `/hooks`.

A plugin added this way belongs to that account only. `legion update` updates only Legion's own plugin and the wiki plugin; update any other plugin with the tool's own commands through `legion run`.

#### Enroll a worker or inspect an environment

| Command | What it does |
| --- | --- |
| `legion remote deploy <alias> [--tool claude\|codex\|copilot]... [--ref main] [--yes]` | Preview and prepare or update an SSH worker after approval. Repeat `--tool` once per tool. |
| `legion remote remove <alias>` | Forget the enrollment after removing its accounts. |
| `legion container lock <name> [--build-secret NAME]... [--runtime-secret NAME]...` | Approve a [named container base](#named-container-base) in an interactive owner terminal. |
| `legion container info [<name>] [--json]` | Inspect sources, approval, local images per tool and matching accounts. JSON puts each report line in `data` in the order shown in text. |

To prepare an SSH login, enroll the worker and sign in, see [Remote workers](#remote-workers).

#### Launch a Guardian

| Command | What it does |
| --- | --- |
<<<<<<< HEAD
| `legion [--guardian <id>] [--channel <id> \| --no-channel]` | Start the assigned Guardian or select one. |
| `legion pick [--guardian <id>] [--channel <id> \| --no-channel]` | Choose the overseer's account. Repeat `--channel` to select several bindings in order. |
| `legion lease take\|status\|release` | Manage the repository's overseer lease. |
| `legion context refresh [--repo <path>]` | Rebuild this launch's context pack and print where to read it. |
| `legion takeover-brief --json [--repo <path>]` | Read takeover context and local account limits once, after the pack (MCP `takeover_brief`). |
| `legion dispatch-close <id>` | Close a finished dispatch and show its account limits (MCP `dispatch_close`). |
| `legion status` | Show accounts, channels and their supported tools, knowledge, repository and work. |
||||||| 48c6879d
| `legion [--guardian <id>] [--channel <id> \| --no-channel]` | Start the assigned Guardian or select one. |
| `legion pick [--guardian <id>] [--channel <id> \| --no-channel]` | Choose the overseer's account and at most one channel selector. |
| `legion lease take\|status\|release` | Manage the repository's overseer lease. |
| `legion context refresh [--repo <path>]` | Rebuild this launch's context pack and print where to read it. |
| `legion takeover-brief --json [--repo <path>]` | Read takeover context and local account limits once, after the pack (MCP `takeover_brief`). |
| `legion dispatch-close <id>` | Close a finished dispatch and show its account limits (MCP `dispatch_close`). |
| `legion status` | Show accounts, channels and their supported tools, knowledge, repository and work. |
=======
| `legion [--guardian <id>] [--channel <id> \| --no-channel]` | Start the assigned Guardian or launch a named peer. |
| `legion pick [--guardian <id>] [--channel <id> \| --no-channel]` | Choose the overseer's account and at most one channel selector. |
| `legion mcp context` | Read this Guardian launch's full context as Markdown in `data`. Run it from the launch's repository. |
| `legion mcp status -p view takeover [-p repo <path>]` | Read takeover context and local account limits once, after reading all of the launch context. JSON puts the brief in `data`. Put `--home <home>` before `mcp` to use an explicit home. |
| `legion mcp dispatch -p action close -p id <id>` | Close a finished dispatch and show its account limits. |
| `legion status [--json]` | Show accounts, channels and their supported tools, knowledge, repository (including its last issued activity tag) and work. JSON puts the status report in `data`. |
>>>>>>> upstream/main

#### Set up or dismiss a repository

| Command | What it does |
| --- | --- |
| `legion repository setup --repo <path> [--mode shared] [--gate <command>] [--rules-file <file>]` | Set up repository orchestration |
| `legion dismiss [--yes]` | Release this repository from the legion and report the results |
| `legion check push --repo <path> --base <ref> [--body <file>]` | Check commit attribution and optionally the pull request body |

A bare `legion` offers to set up Private orchestration when the repository needs setup. Ask the tool for [Private or Shared](../plugins/legion/skills/legion-overseer/references/setup.md#choose-where-notes-live) storage and a repository check command when needed.

1. Run `dismiss` from the owner's shell or a Guardian session launched for this repository. Dismiss names any awake Guardian in the repository other than the caller. Close each named session and run dismiss again. When the plan appears, review it before answering `Apply? [y/N]`. Closed input declines. Use `--yes` to approve directly. A Private repository warns that deletion includes its Legion history. Dismiss rebuilds its steps after your yes, so a change made while the prompt waits can change what is removed, including forced lane removals, without a second preview.
2. Dismiss removes the orchestration section from the packaged tools' rules files and the file named in `.legion/configuration/workflow.md`, even with no edits record. It reverses external edits recorded in `.legion/configuration/repository-edits.json` and lists unrecorded ignore lines left in `.gitignore` or the Git exclude file. Shared changes stay uncommitted for review.
3. Dismiss removes lane worktrees under `.legion/temp/`, runs `git worktree prune` and deletes `.legion/`. Repeating it prints `skip: legion in this repository (already dismissed)`.

#### Assign and reopen a Guardian

1. Set the first assignment by running `legion` in a terminal and choosing a Guardian, or pass `--guardian <id>`. To create one, enter its name. Legion derives and shows a lowercase ID. It uses `guardian` if the name yields no valid ID and adds `-2`, `-3`, and so on when the ID is taken. Press Enter to skip persona and tone.
2. Keep the local `.legion/guardian` assignment outside Git. Launch refuses a tracked assignment. An unattended launch needs a prepared repository, an assigned or explicit Guardian and an account selectable without prompting.
3. Run `legion` for the assigned Guardian. In a second terminal in the same repository, run `legion --guardian peer-guardian` to open an existing peer and keep the current default. Close a Guardian's session before reopening that Guardian here or moving it to another repository. To choose a new default, remove `.legion/guardian` and run `legion` again.

The launcher offers only accounts whose tools declare the `overseer` role, including for pairing. It skips a saved account without it, and refuses an explicit `--account` or `--tool` for a tool without it. `legion run` is unaffected. Bare launch attaches the Guardian's supported channels in settings order. Legion supervises the first one. To receive Teams messages, select that channel explicitly or put it first. Use `legion status` to see which tools support each binding. Telegram and Teams work with Claude and Codex. An explicit `--channel` request for an unsupported tool stops before launch. `--no-channel` selects console-only for this launch. [Launcher defaults](../plugins/legion/skills/legion-personalisation/references/launcher.md)

Legion uses the naming options declared by each CLI skill. Claude receives the name on start and resume, and Copilot receives it on start. The name uses the Guardian ID and repository folder, for example `my-guardian · my-project`. Copilot keeps the saved session's name on resume. Codex has no launch option to set a session name.

Each repository and Guardian has its own saved launch. `legion` and `legion --guardian <id>` can reopen the selected Guardian's conversation when the account matches and the tool can verify the session. Copilot needs the saved session folder. Member resume uses the ID of a settled dispatch with a session UUID on the same account, worker and checkout.

The launcher prints a size warning when the overseer's context pack exceeds 48 KiB. It shows the sizes of your contributions and keeps the full text. At startup it removes context folders whose launch receipts are gone.

The [launcher guide](../plugins/legion/skills/legion-personalisation/references/launcher.md) covers saved launches, account selection and how the Guardian’s channel connects.

#### Member dispatches

Local Copilot members require Copilot CLI 1.0.125 or later. Legion checks the selected executable before reserving the run. If the stock CLI is missing, Legion shows how to install it. If Legion reports an unreadable version, check the installation. If it reports an older version, update the CLI before dispatching again.

| Command | What it does |
| --- | --- |
| `legion wait <id> [--timeout <seconds>]` | Wait for a journaled dispatch outcome or poll with `--timeout 0`. |
| `legion mcp dispatch -p action progress -p id <id>` | Read the latest output available from a dispatched member. |
| `legion mcp dispatch -p action collect -p id <id>` | Settle a dispatch result or retry its cleanup. Giving up a result requires the owner's approval. |
| `legion forget-container <id> --engine-gone` | Clear one dispatch's pending cleanup after confirming permanent loss of its Docker engine and containers. |

`legion wait` and both first and repeat dispatch collection show recorded failure reasons. Legion names the requested model and account and suggests picking another model for Copilot's unavailable-model error. For Codex, the hint applies only to the ChatGPT-account wording on the final nonempty stderr line. Claude uses the general failure output, and its fallback can contain the CLI result. For other nonzero exits without a report, Legion gives the path to the saved member error output (`<log>.member-stderr`) when available.

Dispatch admission, collect and close wait up to 5 seconds for another session's repository work. If Legion says `repository is busy in another session; try again`, retry once the other session finishes its repository operation. Use the same ID and inputs when retrying admission. The background runner waits up to 60 seconds for the repository before reporting that settlement needs attention.

##### Submit or recover a request

1. From a Guardian session for the repository, call MCP `dispatch` with `action: start` and one `request` naming the account, repository, worktree, instruction and report paths, a dispatch ID, and an `intent`. Write one or two plain sentences on why the run is needed and what it changes, using 1–200 characters on one line. Legion keeps the intent for status and gives the member the brief.
2. Read the receipt for the runner PID (when available), evidence paths and repository runs that need a wait or collection. A failed attention check reports its error. A refused dispatch returns the reason. A fresh or resumed dispatch requires a tool that declares `member`, checked before the run is prepared. Repeating an existing ID still recovers its receipt.
3. The runner continues after MCP stdin closes. After cancellation or disconnection, repeat the same ID and inputs to recover the receipt. If the earlier record has no worker, settle any outstanding result with `legion mcp dispatch -p action collect -p id <id>` and use a fresh dispatch ID for a repeat or resume.

Use `task_key` to tie a roadmap dispatch to `<milestone-id>/<n>`. If Legion names a dispatch already holding that task, choose other work or coordinate with its starter. A resume keeps the earlier key. [Dispatch inputs and refusals](../AI.md#dispatch-and-strategy)

##### Supply private inputs

Dispatch refuses brief references to existing lane or repository files missing from the member's commit. To supply one, pass its absolute host path in the optional `attachments` field, for example `"attachments": ["/home/owner/inputs/sample.csv"]`. Replace the path in the brief with an instruction to read `sample.csv` from `LEGION_INBOX`. Omit the field or pass `[]` for no attachments.

Retries with the same ID and inputs reuse the original snapshot even if sources change or disappear. Each resume takes its own list. MCP clients requesting progress can see the copy. There is no size or count cap. The receipt warns above 1 GiB.

##### Check capacity before staging

The receipt marks the live check pending. After claiming the reserved run, the runner checks the account before staging member inputs, including on resume. A spent window with a known future reset blocks all models for an account-wide limit or just the exactly matching model ID for a model-specific limit.

A blocked run fails with `limit reached on <account>, resets <time>` in `wait`. A terminal limit hit belongs to the run that reported it. Each new run probes again.

##### Wait, settle and close

1. Use `legion mcp dispatch -p action progress -p id <id>` for the latest 64 KiB of available member output and skipped-byte count. Use `legion wait <id>` for the journaled outcome. Claude Code overseers wait in the background and repeat after `overdue`. Codex and Copilot use bounded `--timeout 60` cycles and check the inbox between waits.
2. After restart, reconcile dispatch IDs from the takeover brief and handoff. The runner normally collects automatically, even after the starting Guardian exits. Any Guardian of the run's repository can run `legion mcp dispatch -p action collect -p id <id>` to settle it.
3. Once collected, call `dispatch` with `action: close` and the ID or run `legion mcp dispatch -p action close -p id <id>` from a Guardian session for the run's repository. Closing removes the private attachment snapshot, preserves the journal and evidence, and prints one line of account limits after the result. [Dispatch tool inputs and results](../AI.md#mcp-tools)

If close asks you to remove leftover files, find the run's attachment folder under `<home>/.legion/run/`. Its name is the `attachment_directory` in that dispatch's launch record in `<home>/.legion/dispatch.sqlite3`. Remove the leftover entries in that folder, then close the dispatch again.

#### Account limits

`legion limits [--id <id>]... [--details] [--json]` checks quota and counts live members. Repeat `--id` to select accounts. Bare text selects all configured accounts. JSON requires explicit IDs and puts the account readings in `data`. `--details` applies to text output.

The default readout shows five-cell bars and percentages left. Any positive percentage fills at least one cell. The 5 hours and week columns show the five-hour and all-models weekly windows for 🟠 Claude and 🔵 Codex. For ⚫ Copilot, the 5 hours, week and month columns show its Session, Weekly and monthly included budgets. A missing window in a tool's readout shows `—`, and an unknown reading shows `?` with a short reason for a failed check. Columns that do not apply to a tool stay blank. A paid line appears when there is a paid percentage. An account-wide block shows `out until` with the reset time in local 24-hour time.

Each pool shows the first selected account with a current reading, or the first selected account if all readings are unknown. Known pool mates appear on a shared line. `▶N` counts live members on the selected accounts in that row.

Use `legion limits --id codex-a --details` for the full table, including window names, resets and paid amounts. Each subscription check that returns windows shows a `paid` row alongside them and reports the live member count. Copilot labels the plan allowance `included`. A paid budget percentage requires a confirmed amount spent and a positive cap in the same unit. The paid row shows `-` when paid use is off, there are no credits, or there is a credit balance without a cap. It shows `unknown` when the answer leaves the paid budget unclear. Codex reports `0%` left when the provider spend control prevents paid use. The JSON also includes the time of the check. Legion allows up to 30 seconds for one metadata attempt per account, including startup and cleanup. The check runs without a model turn. A failed check shows unknown capacity and a short reason. The detailed table labels Foundry `pay per use · current deployment headroom unknown`.

- **Claude** reads subscription five-hour, seven-day and scoped windows directly from Anthropic over HTTPS without a proxy. Empty windows are omitted, each scope appears once, and all-empty yields unknown capacity with `no limit readout`. [Claude Code limits and access-token renewal](../plugins/legion/skills/legion-claude/references/limits.md).
- **Codex** reads app-server buckets for subscriptions. A self-hosted provider with a base URL and no configured credential sources shows `local · no limit` in both text views.
- **Copilot** reports the plan, Session and Weekly budgets confirmed by refresh. Estimated resets remain unknown. All three tools report `check timed out` on deadline.

An explicit limits request for a remote account checks over SSH. An unreachable worker produces `unknown` with `worker unreachable`. An explicit check for a Contained guest can report a local Codex provider from its profile. Other Contained checks show `container check unavailable` without starting a container.

Accounts signed in to the same subscription share one quota pool. The detailed table shows matching windows once when it checks multiple accounts in a pool. It shows each reading in full if the windows differ at the table's precision, and keeps `Running` per account. The `Plan` column uses the first account in the pool with a current reading, or the first account shown if every reading is unknown. Its plan appears on its first row. The column shows `-` on rows that say `same pool as` and wherever a plan is unavailable. A single-account check names any known pool mates in Status. JSON lists all known mates in `pool`, including the selected account, and gives each account's plan in `plan`. Foundry, local providers and accounts with unknown subscriptions show a null pool. Copilot, Foundry, local providers and accounts without a remembered plan show a null plan.

Legion remembers a fingerprint and any reported plan when it learns a subscription during a limits check or dispatch. Sign-in and account removal clear both for that account. A check without subscription identity keeps the remembered pool and plan. A failed usage check shows unknown capacity and a short reason such as a timeout, a missing tool, a signed-out account or an unreadable reply. Codex groups accounts by email, plan and workspace account ID when available. If Codex omits the ID, accounts with the same email and plan can appear in one pool across different ChatGPT workspaces. Check each account's current quota when routing work.

##### Read resets and quota hits

After closing a dispatch, Legion reports the limits for that dispatch's account. Use `legion limits` to check other accounts for routing. The takeover brief's `limits` field lists one line for each configured local account in settings order. Both reuse readings younger than five minutes and attempt a refresh at five minutes. Takeover refreshes accounts in parallel. Signing in again clears the cached reading for that account. A line shows quota left and UTC reset times where available. A window gets `low` below 30% left or `expiring unused` above 50% left when it resets within 24 hours. When a check is unavailable, the line gives a short reason. Close can check SSH accounts through their worker. A Contained check can read an unlimited local Codex profile and otherwise reports that the check is unavailable.

The detailed limits table rounds reset times to the nearest minute in UTC, for example `2026-12-07 10:00 UTC`. An active account-wide block shows `out until` with the same format. A `-` in Status means the window has no status message. JSON retains the exact ISO timestamp. When the provider gives a retry deadline for a throttled check, Legion keeps that deadline and answers `check throttled` for that account until it passes. [JSON and MCP fields](../AI.md#cli)

When a member hits a quota during a run, `wait` reports the hit and its reset in UTC when known, even if the member has no session ID. The next dispatch probes capacity again. [Overseer account warnings](../plugins/legion/skills/legion-overseer/references/read-tools.md#overseer-account-warnings)

#### Strategy commands and tools

| Command | What it does |
| --- | --- |
| `legion goals list` / `legion goals show <id-or-title-part>` | Show the full open roadmap or look up one goal with its milestones and queue. JSON puts the result in `data`. |
| `legion backlog list` / `legion backlog show <id>` | List parked requests or show one item. JSON puts the result in `data`. |
| `legion mcp <tool> [-p <path> <value>]... [--input <file-or-->]` | Call an MCP tool once from a shell and print one JSON answer with the tool result in `data`. Without a tool it serves MCP. Use `--help` to list tools or `<tool> --help` to see a tool's description and input schema. Use `--input args.json` or `--input -` for one JSON object, or use `-p` to set individual values. Bad usage exits 2 with `usage`. Any member tool call exits 1 with `refused`. Other failures exit 1 with `failed`. [Details](../AI.md#cli) |
| `legion mcp activity -p since <tag>` | List roadmap changes, dispatch activity and note saves from the given tag, oldest first. JSON puts the entries and interruption field in `data`. An empty `by` means no Guardian was recorded. A tag older than the log, or `none`, says `read fresh`. Run from the main checkout. Members cannot use it. |
| `legion repair [--repo <path>]` | Repair the strategy activity record after reconciling interrupted writes in Git, or rebuild a lost tag record. Run from the main checkout in a session opened through Legion for the repository, as for a strategy write. |
| `legion mcp context_write -p action add -p text "<line>"` | Save a durable owner choice or record a lesson candidate for Reflect. Optional fields are `scope`, `override` and `repo`. JSON puts the receipt in `data` and activity warnings in `warnings`. |

##### Read the queue or find a receipt

Goal and backlog reads accept `--json` and `--all`. Owner-ordered items come first. The overseer follows the approved order. When the queue runs out, it records what is waiting and asks which item to take next.

Task numbers stay fixed across reordering and parallel work. `goals list` and `goals show` mark open dropped tasks `(dropped)`. Goals, milestones and backlog items can show a tracker reference such as `github#142`.

Plain `goals list` labels each item with its status. In an active milestone the first planned task shows `(next)` instead of `(planned)`. Each active or waiting milestone shows its recorded stage and marks the closing steps from Rethink through Close-out as done, current or ahead for that pass. The listing flags multiple current milestones once and calls out missing stages and read problems. It reports empty task lists for current milestones on clean reads.

Goal and backlog reads also say the tag of each state file they read, taken from the same bytes they return. While a write is interrupted, the read shows that message instead of tags. Linked worktrees read without tags.

Run `legion mcp activity -p since hp5ydxf1da` with a tag from a roadmap read to see entries such as `dispatch: started review-login`, `dispatch: collected review-login done`, `dispatch: closed review-login` or `dispatch: abandoned review-build`.

The MCP read tools `goals` and `backlog` return the same result as `data` from the corresponding commands when the answer fits on one page. Native MCP defaults to 20,000 tokens per page for `goals`, `backlog`, `activity` and both `status` views. The shell bridge defaults to the whole answer, and either route accepts `max_tokens: 0` for the whole answer. For a split answer, follow `next` and join the page text before parsing the JSON. [Paging details](design/paged-answers.md)

Pass `action` as `list` or `show`, `id` for `show`, and optional `all` and `repo`. `--all` adds archived summaries from the history indexes. For a closed task, find its receipt in `goals list --all`. For a closed goal, milestone or backlog item, use `show <id> --all`.

##### Track or park a request

The overseer tracks a small request as one task in **Side work → Small requests** and saves a history receipt when it closes the task. A request that needs several tasks gets its own Side work milestone. You can move a milestone and its tasks to another goal or give it a goal of its own. Questions answered in the session stay untracked.

Say "Park better slug examples for later." The overseer saves what you asked for and why it waits in the same commit as the backlog item, and at the next planning discussion explains where it fits. Say "Pick up Better slug examples as a milestone" to create linked work and save a receipt for the original request.

When planning or closing a goal or milestone, a read-only member checks every open backlog item against the code, strategy and closed-milestone records. The overseer verifies the findings and asks once before closing completed or obsolete items or linking ones already covered by a goal or milestone. Closure receipts keep the reason. See the [backlog sweep](../plugins/legion/skills/legion-overseer/references/roadmap.md#backlog-sweep).

##### Write, move or close work

Strategy writes create, edit, move, reorder or close work. A title is 1 to 60 characters on one line. Picking up a parked request creates linked work and closes the original in one commit. Writes run only in the main checkout, need a session opened through Legion for the repository (a plain shell is refused with `open this repository through Legion`), and a close, drop, move or pick-up refuses to delete a file that is not saved in the last commit (`commit or restore <path> first`). MCP writes must send the tags from a read and are refused if a file the write guards has changed (`{}` only when the write touches no existing file and no order file; a missing order file needs its `none`). Follow the refusal's log hint when it gives one, and reread the affected work before retrying. [MCP action guide](../plugins/legion/skills/legion-overseer/references/read-tools.md#strategy)

**Create.** Supply the owner's shaped words as `intent`. The item and its editable Markdown companion commit together. The companion quotes the intent, followed by `item.reason` for a backlog item or `why` for a goal or milestone when supplied. Tasks have no companion.

If Legion reports an interrupted write, commit or restore the listed files in the state Git repository, then run `legion repair`. A clean state checkout rebuilds a missing tag record automatically. If repair is still needed, follow the message. Read the affected items again before retrying a write.

**Milestone stage.** Read the stage in `data` from `legion goals list --json` or `legion goals show <id-or-title-part> --json`. On entering a stage, use `goals_write` with action `set` and `target.kind` set to `milestone`. Send the full milestone at its read revision with `stage` set to a name from the [milestone flow](../plugins/legion/skills/legion-overseer/references/milestone-flow.md). Waiting and paused milestones retain their stage. Planned, done and dropped milestones have none.

**Move.** Send the item's ID, revision and requested status, plus any move-specific fields. The tool refuses other fields from the read item. Planned work can move straight to `done` when nothing under it, at any depth, is unfinished; the write cannot also change its goal. Add a new goal first if extracting a milestone. The milestone leaves its old order and enters the destination unordered. It keeps its task order. Parent IDs and revisions update, while milestone and task IDs stay fixed. [Move payload](../AI.md#dispatch-and-strategy)

**Close.** `goals_write close` archives a `done` or `dropped` item with its outcome and `why`, then removes its files and order entry in the same commit. For a goal or milestone supply the existing `target.historyFile`.

Closing a milestone writes a receipt for each remaining dropped task, using its recorded reason or the milestone close reason. Close delivered small requests individually in the standing **Small requests** milestone. [Side work](../plugins/legion/skills/legion-overseer/references/roadmap.md#side-work)

#### Push check

Run `legion check push --repo . --base <ref>` before pushing. Use a ref or commit that refers to the last commit you want to exclude. The command checks each commit in `<ref>..HEAD` for `Co-Authored-By:` trailers, `Generated with` footers, and an author email different from the repository's effective `git config user.email`. Add `--body <file>` to check the proposed pull request body for the same footer before publishing it.

The check is read-only. It prints one line per finding and exits 1 if it finds any. A clean check prints `push check: ok` and exits 0. Set `user.email` before running the check.

### Pairing Telegram

| Command | What it does |
| --- | --- |
| `legion --pair <id> [--guardian <g>]` | Pair a new Telegram channel using interactive Claude. |
| `legion channel add --id <id> --kind telegram --target <chat> --guardian <id>` | Bind a verified Telegram destination to a Guardian |
| `legion channel check --kind telegram --account <account> [--account <account>]... [--json]` | Show prerequisites for the requested accounts without launching a tool. Only Claude checks for Bun. JSON puts each report line in `data` in the order shown in text. |
| `legion channel remove --id <id>` | Remove a channel binding while its Guardian is asleep |
| `legion telegram menu --channel <id>` | Set the selected channel bot's command menu |

On first assignment, an eligible Claude subscription account lets Legion offer `Console only` and pairing options such as `Pair a Telegram channel`. `Console only` skips pairing and keeps existing channels supported by the chosen account. The channel list shows available IDs on their own and marks bound channels with `(occupied by <Guardian name>)`. Legion uses the Guardian ID when the profile has no name heading. Pick an available ID to continue pairing, or choose `Create a new channel` to use the suggested `<guardian>-<kind>` ID. Picking an occupied channel shows `<id> is occupied by <name>.` and asks again. Legion finishes asking about the Guardian, connection, account and repository before saving the assignment or preparing the repository.

To pair explicitly, close the Guardian's session and run `legion --guardian <g> --pair <id>` from the repository terminal. You can omit `--guardian` for the assigned Guardian. When the credential file is missing, Legion prepares the folder and prints the channel kind's setup steps and the path where you save the credential privately. In the pairing session, message the bot privately and approve access with `/telegram:access`. At turn end, Legion saves the binding when exactly one chat is approved and that approval is still current. If several chats are approved, use `/telegram:access` to leave only the intended chat approved. This revokes access for the other chats. If Legion reports a retry, another turn will check access again. Once Legion confirms pairing, close the session and relaunch with `--channel <id>`. [Telegram connection steps](../plugins/legion/skills/legion-telegram/references/connect.md)

### Pairing and repairing Teams

With the Teams extra installed, first assignment offers `Pair a Teams channel` when you launch without account, tool or argument options and the Guardian has no Teams binding. Preview the Teams dependencies with `legion setup --teams`. The installation guide covers the personal Teams app, socket-mode bot and Claude organization policy. [Teams installation guide](../plugins/legion/skills/legion-teams/references/install.md)

Close the Guardian's session and run `legion --pair <id> --kind teams` from the repository to pair, repair or rotate a secret. Use `legion channel remove --id <id>` to remove a channel, including the saved state from an interrupted pairing. [Teams pairing and repair steps](../plugins/legion/skills/legion-teams/references/connect.md)

### Teams channel admission

Run `legion channel check --kind teams --account <account>` for an active check or `legion status` for passive status. Open the channel with `legion --account <account> --channel <id>` using a local Claude or Codex subscription account. Legion reminds Claude users to check channel registration in the MCP log. A ready socket means the bot is connected. Claude delivery also requires registration under the organization's policy. [Teams diagnostics](../plugins/legion/skills/legion-teams/references/connect.md#check-and-open-the-channel)

Claude replies with the `reply` tool and Codex reads Teams messages in the Guardian's inbox. Either Guardian can pipe a reply to `legion teams send --channel <id>` from the active repository. [Teams sending guide](../plugins/legion/skills/legion-teams/references/send.md)

### Telegram command menu

Legion checks the bot's command menu on each Guardian launch with Telegram connected. If the check fails, Legion prints a warning and continues the launch. To refresh a menu outside a launch, run `legion --home <session home> telegram menu --channel <id>`. Use the session's `LEGION_HOME` value for `<session home>`. The channel ID selects the folder under `<session home>/.legion/channels/telegram/`.

Legion reads the bot token from the selected folder's `.env` in-process and keeps it out of the output. It compares the five fixed commands against the bot's default menu and the menu for each chat in `access.json` under `allowFrom`. A chat-specific menu takes precedence over the private-chat menu the Telegram plugin sets on startup. Legion updates only scopes that differ and ends with `set: telegram menu` or `skip: telegram menu (already done)`.

### Check a channel or reconnect

Run `legion status` to find bot token files in tool-default channel folders. A second poller can take messages meant for the Guardian. Move the token into the Guardian's channel folder or delete the extra file.

- Launch refuses a bot folder missing its token or naming a live receiver for either tool. The refusal names the file and next action. Console-only sessions, members, direct account runs, probes and inbox nudges use `~/.legion/channels/telegram/.none`. Keep it empty.
- Codex waits five seconds before retrying a crashed bridge, with up to five restarts in any rolling ten minutes. The terminal warns once when retries run out.
- For Telegram on Claude, Legion warns once in the terminal and connected chat if the receiver fails to start within 60 seconds or the session stays open three seconds after the receiver exits. Close and reopen the session to reconnect.

Claude sessions can download incoming Telegram audio to a file. The Codex inbox receives text or captions only. Both the Claude plugin and Legion sender send audio as a document. [Claude audio](../plugins/legion/skills/legion-telegram/references/tools/claude.md#receive-and-reply) and [Codex audio](../plugins/legion/skills/legion-telegram/references/tools/codex.md)

For offline voice recognition and spoken replies on any channel, see [legion-voice](../plugins/legion/skills/legion-voice/SKILL.md). For incoming voice messages, the overseer checks for usable audio before asking to set up transcription. When audio is unavailable, it uses a usable caption or asks for text or a caption. The overseer sets up voice with the owner's approval in `<home>/.legion/temp/voice`, shared across repositories. uv and ffmpeg are host prerequisites.

The console and each connected channel are equal; the rules are in the [personalisation skill](../plugins/legion/skills/legion-personalisation/SKILL.md#identity-and-hard-rules).

## Modes

Several Guardians can oversee the same repository at once. Each can plan, dispatch tasks, review results and keep its own tracked handoff. Each member does one task and reports back. The session-start hook supplies context for its mode.

| Mode | When | What happens |
| --- | --- | --- |
| Member | The overseer started this process with `LEGION_ROLE=member` and `LEGION_TASK` | One task, local commits, a report and read-only attachments |
| Overseer | You say continue, progress or next in a repo with `.legion/state/` | Reads its launch context in full, then reads the takeover brief once, and continues the work |
| Setup | You ask to set up orchestration | Creates the repo layout |
| Ad hoc | Anything else | Nothing changes; an orchestrated repo shows one hint line |

A session you start yourself is never a legion member.

### Resolve startup and turn-end notices

- **Installer or knowledge notice.** If startup asks you to run the Legion installer, install the missing prerequisite and reopen the session. With knowledge on and a hub present, the overseer gets a topic list and sees `Legion baseline <id> (shipped lessons and methods) is not imported; follow legion-knowledge "Baseline".` when it needs to import the shipped baseline.
- **Alternate home.** Legion passes its configured home to overseer accounts and members. Standalone hooks default to your login home. For a direct launch with an alternate `legion --home` installation, set `LEGION_HOME` to the same absolute path. Use the parent of `.legion` as `<home>`. Passing the data folder exits 1 and names its parent. [Account launcher and `legion run`](../DESIGN.md#accounts-and-legion-run)
- **Outstanding waits or results.** Claude Code `Stop`, Codex `Stop` and Copilot `agentStop` hold a turn once and name runs needing a wait or collection. The overseer handles them without notifying the owner. A busy journal, heavy load or missing receipt can suppress the reminder. A wait-home alias can cause one redundant wait. Codex needs one-time hook trust again after an update that adds the hook.

### Take over a repository

1. Open the repository with `legion`. Read all of `context` or use `legion mcp context` from the repository. Put `--home <home>` before `mcp` for an alternate launch home. Read the takeover brief once, then repeat both reads after context compaction.
2. The context read, the brief and saved notes need the session's Guardian launch receipt for this repository. A missing or other-repository receipt (including direct `legion run` sessions) gives `open this repository through Legion`. Resolve a refusal before coordinating.
3. Nothing takes over automatically. To reopen the same Guardian, finish its handoff and close the current launch first. A different Guardian reads the peer handoff listed in the brief and writes its own. [Takeover checks and stop rule](../plugins/legion/skills/legion-overseer/references/takeover.md#takeover-checks)


Read the launch context in full at takeover, including after a resume and after context compaction, then recover current work from the takeover brief. Both MCP status views can return pages. Follow `next` and join the text before using the brief, or use `max_tokens: 0` for the whole view in one response. Read the full handoff if its preview is truncated and reconcile it with the full set of open dispatches. [Takeover steps](../plugins/legion/skills/legion-overseer/references/takeover.md) · [Paging details](design/paged-answers.md)

- **Context.** Repository mode, launch and routing, project file, scripts index, the caller's handoff and the other Guardians' handoff paths. Owner notes, Guardian profile and workflow come from `context`, which the overseer reads in full.
- **Work.** Strategy summary, active and unclosed dispatches, lesson candidates and launch account's saved usage. Truncated files have paths and partial collections have follow-up reads.
- **Messages.** If the brief reports pending messages, run `legion inbox read`. From a Guardian session it reads that Guardian's messages. From your own shell, pass `--repo <root>` to read the assigned Guardian's messages. Sending saves the message first. A supported tool can then nudge the recipient's live thread once Legion knows its ID. [Send and read messages](../plugins/legion/skills/legion-overseer/references/inbox.md)

### Save a decision or route work

A Guardian session for the repository can use `context_write` to save one line in the owner's words. The default scope, `repo`, saves a personal repository choice in the Legion home in Shared mode and in the inner workflow file in Private mode. Use `global` for a personal choice across repositories, `team` for the tracked workflow in Shared mode, or `knowledge` to queue a lesson candidate for Reflect. Filing a candidate in the knowledge hub requires the owner's approval.

Use `--override` for an explicit owner override in either personal layer. It files the line under `## Overrides`. Put task requirements for members in the brief. A repeated line in the same section keeps its original date. The receipt gives the scope, file path and whether Legion saved or skipped the line. [Shared memory contract](../AI.md#shared-memory)

The overseer follows your recorded review preferences. The reviewer is separate from the agent that wrote the change. For task and ad hoc reviews your notes leave open, the overseer prefers another provider when you have an eligible account there. Otherwise it uses a distinct eligible account on the builder's provider. The milestone Judge uses another provider where one is eligible. For the remaining choices, the overseer picks among eligible accounts by task, capacity and cost, and says which account it chose. Runs pass no model flag by default; a flag is passed only when owner notes name a model or allow a tier ([model tiers](../plugins/legion/skills/legion-overseer/references/task-loop.md#model-tiers)). See [default routing](../plugins/legion/skills/legion-overseer/references/task-loop.md#default-routing).

Foundry agents use one Azure endpoint per agent, such as `https://<resource>.cognitiveservices.azure.com`, and the owner's `az` login. For an explicit provider configuration request, use the matching account guide with values already supplied by the owner. Model preferences for work remain in notes.

The tool's packaged skill supplies its provider configuration and standard mapping preference. Legion removes any temporary provider file when the launch ends, including when the tool fails to start.

Manage accounts through the account's tool skill. See the shared [terms](../plugins/legion/skills/legion-overseer/references/terms.md) for account actions and model preferences.

<a name="security-legion-runs-without-a-sandbox"></a>

## Member security

Before the first dispatch to a placement, the overseer explains the account's access, asks for consent and records approval or refusal in notes. Route work only to accounts you trust. Leave Legion unused to opt out.

- **Host access.** A local member runs with your user rights, installed SDKs, PATH and tools. Its private one-commit checkout lives under `<home>/.legion/run/local/`. Include needed history in the brief and extra files in attachments.
- **Assignment.** The overseer assigns a worktree and task. Members leave pushes and tool installation to the owner and report missing or incompatible tools. A member has the rights of the login running its coding tool.
- **Strategy access.** Legion refuses member MCP calls and every `legion` shell command except its turn-end hook and runner, `mcp` (which refuses with its own answer) and `check push`. The overseer attaches whole JSON dumps of the needed host records to the read-only inbox. Each Guardian edits only its own handoff. Strategy writes require a Guardian launch receipt for the repository.

### One run lifecycle

```mermaid
sequenceDiagram
    participant O as Overseer
    participant H as Legion host
    participant M as Member environment
    O->>H: Dispatch from the repository's Guardian session
    H->>H: Reserve target and start runner
    H->>M: Check account capacity
    H->>M: Stage inputs and start member
    M-->>H: Report progress and finish
    alt Container
        H->>M: Stop and confirm shutdown
        M-->>H: Copy sealed result to spool
    else SSH
        M-->>H: Download result sealed after shutdown
    else Local
        M-->>H: Read sealed result from local files
    end
    H->>H: Validate result and publish evidence
    opt Successful build without a stop or terminal limit hit
        H->>H: Verify commits and update clean target
    end
    O->>H: Read outcome, settle if needed, then close
```

#### Admission and execution

1. Supply a clean, attached linked worktree for a build. For a fresh review, give the commit and omit the worktree to let Legion prepare a clean, detached checkout. Put its brief and report in the repository's `.legion/temp/`. A frozen review can run only named, targeted, read-only checks allowed by its brief. A report-only brief permits no checks. You can supply a clean, detached worktree if you need to manage it yourself. Legion captures the target and reserves the worktree and outputs. Local admission refuses a leftover run folder or a link in its path below the Legion home.
2. Legion starts a detached runner and returns a receipt. The live account check runs after the runner claims the reservation. For Contained, the runner starts and inspects the fresh container before using it to probe the account or stage inputs. A failed inspection prevents member execution.
3. After the capacity check, the runner stages the admitted commit, brief and inbox in a fresh checkout. The brief starts with a fixed member pack, the same for every placement, with no owner notes, repository text or host paths. Members work from the checkout and supplied inputs and leave private owner state unread. Builds use the admitted target's Git author name and email. The checkout path derives from the host worktree so folder-based sessions can reopen there. A Copilot member also gets its run folder granted with `--add-dir`, so it can read the brief and inbox and write `out/` without a prompt. The runner attempts member start once and monitors the heartbeat.

Legion assigns a new session ID to each fresh local Copilot dispatch. To resume, use the earlier dispatch ID on the same account and worktree. Legion checks the account's session folder before starting the member and reopens that exact session. If the folder is missing, start a fresh dispatch.

#### Collection and import

Local results come from files on the host. For Contained, Legion confirms the container stopped, then copies the sealed result to a private spool. SSH downloads the size-limited archive sealed by the worker after confirmed shutdown.

- **Evidence.** The runner validates the sealed result and publishes available reports and stream tails. Reviewers leave the checkout and Git state unchanged. The result records whether the snapshot changed. If it did, the overseer rejects the report and any fallback. Closing a review removes a checkout Legion created if it is still clean and unchanged. Reports remain available, and close prints the checkout path if it needs inspection.
- **Builds.** Only a successful build with a result bundle can advance the clean admitted worktree on its original branch and commit. Legion verifies that the proposed tip descends from the admitted commit and checks changed paths. A retry can reuse a clean target already at the verified tip. A stop observed before the checkout write or a terminal limit hit prevents import. Dirty targets are refused with the dirty paths listed.
- **Failed or stopped builds.** When the build sealed commits, collection saves them beside the report as `<report>.<id>.unimported.bundle` (`<id>` is the dispatch ID) and leaves the target branch at its existing commit. `legion wait` prints the saved path on a separate `bundle:` line. The bundle comes from a failed member, so treat it as unchecked data. Open it in a throwaway clone that has the admitted commit, check it there with `git bundle verify "<bundle-path>"`, list its full refs with `git bundle list-heads "<bundle-path>"`, fetch each listed ref into a ref of its own and read `git log <admitted-commit>..<that-ref>` and the diff, and bring changes over only after that review, never into your working repository directly.
- **Other branches.** After a successful import, every other local branch the member committed on is stored as `refs/legion/kept/<dispatch-id>/<branch>`, never checked out. Collection prints one `kept: <ref> <commit>` line for each as it stores the ref: in the run log when the runner collects, on standard error when collecting through the shell bridge.
- **Settlement.** Worktree and output reservations last until settlement or owner-approved abandonment. Normal collection retains a valid tool session ID when available. For local Copilot, it retains the ID only after successful settlement, with no quota hit or stop and with any build import complete. Late collection leaves the session unavailable for resume. On Windows, collection can remove read-only files, directories and hardlinks in the private run folder. Existing names outside the run keep their attributes. Local run I/O errors include the affected path. Retry pending cleanup with `collect`.

Use `wait` and the `dispatch` tool's `progress`, `collect` and `close` actions across all placements. The exit codes for `wait` are 0 done, 1 failed, 2 unknown ID or usage error, 3 stopped, 4 lost and 5 pending or overdue.

### Member placement

Choose placement per account. A repository can use all three. Only local accounts can lead overseers or own channels. Foundry and custom programs use local placement. Copilot members use local or container placement.

```mermaid
flowchart TD
    A{"Requires a local-only feature?"}
    A -->|Yes| L["Local account"]
    A -->|No| B{"Where should the member run?"}
    B -->|Host login| L
    B -->|Dedicated local container| C["Container account"]
    B -->|Dedicated worker login| S["SSH account"]
```

| Placement | Account setting (`worker`) | Checked before member execution |
| --- | --- | --- |
| Host | Omit or use `local` | Installed account launcher, minimum CLI version when required and Foundry sign-in if applicable |
| Container | `container` (packaged) or `container:<name>` | Tool support, local engine, image version, dedicated account mount and member UID |
| [SSH worker](#remote-workers) | Worker alias, or `ssh:<alias>` for aliases named `local` or `container` | Tool support on the worker's operating system, enrollment, login identity, stock account, minimum CLI version when required and protocol |

Account setup and dispatch use the same placement rules. A packaged CLI starts with local placement and must explicitly support containers or the SSH worker's operating system to run there. Run `legion remote deploy <alias>` to record a missing worker system before dispatch.

Owner placement rules (for example "all Windows testing goes to this worker") are saved with `context_write` and win over default routing. Before each dispatch the overseer matches the task's system, hardware, driver, tool and service needs to the account's placement. A Legion container is Linux without access to a host GPU. An SSH worker uses its recorded system. The overseer [confirms the CLI version before dispatch](#confirm-worker-cli-version).

The overseer uses saved repository observations first and runs a short, authorized read-only check only for a capability that remains unknown. It saves verified findings from probes and capability failures as dated observations tied to the placement. If capability, consent or limits conflict with your placement rule, it pauses and asks you. It can route to another eligible placement when no rule binds the work.

#### Prepare a container account

1. Put `docker` and `devcontainer` on PATH. Select a local engine via `DOCKER_HOST` or the Docker context, using a Unix socket or named pipe on this machine. Legion uses that endpoint for every call. It supplies its own Dev Container definition and ignores the repository's configuration.
2. If the Dev Container CLI is missing, the account-add plan can install it with npm after approval. If npm is also missing, install Node.js and put npm on PATH, then retry. Complete any Docker steps shown in the plan. Native Linux requires a UID 1000 login owning its writable dedicated folder and an engine without user namespace remapping.
3. Use a dedicated Claude Code, Codex or Copilot subscription. For the packaged image run `legion account add <tool> --container default`. Run the printed `legion account signin <id>` yourself from any directory. Sign-in uses the default image and the dedicated folder mounted at `/member/account`. For Copilot, run sign-in in your own terminal and answer the device-code login's storage prompt. Legion verifies the saved Copilot login in a fresh container and checks the same identity before quota or dispatch. For Claude and Codex, the container sign-in result reports whether the expected login file is present.
4. For Codex, sign-in writes `cli_auth_credentials_store = "file"` in a missing or empty `config.toml`. If Legion reports that an existing profile lacks that exact top-level value, set it above the first table header in the file Legion names, then retry. Approve any named environment in each dispatch repository. [Named container base](#named-container-base)

Legion checks for Claude and Codex login files without opening them. It verifies Copilot's signed-in account before checking quota or staging a dispatch. Status displays `login checked at run` for a Copilot container account. It refuses links along the profile path and overlaps with the host checkout, worktree, Git directories, protected home data or other accounts. The account folder is the sole host mount. Sign-in, the dispatch quota check and the member use the tool's account folder variable to find that mount. Concurrent runs on separate targets use separate containers but share that folder and can reach the public network.

#### Prepare the image and inspect the container

At first sign-in or dispatch, Legion builds the selected tool's Dockerfile over the default or approved base, then its fixed Dockerfile. The tool layer installs the detected host tool's Linux release, or latest if absent on the host. Codex uses the official bundle with command helpers. HTTP 404 falls back to the standalone CLI. Other archive or download errors stop the build.

Copilot container members need CLI 1.0.125 or later. To resume a member, the session folder must still exist in the account mount. See the [Copilot member design](../DESIGN.md#copilot-members).

Legion reuses default bases and verified final images with matching labels and a Legion tag for their exact image ID. After a successful build, it asks Docker to remove older verified final images for the same tool and base family if they have only their Legion tag and no repository digests. Docker can retain images that a running or stopped container still uses.

The image includes skills, session-start hooks and their imports at `/opt/legion/plugin`. Legion requires an unprivileged member, `--cap-drop=ALL`, `--security-opt=no-new-privileges` and `--runtime=runc`. It refuses privileged mode, devices, ports, extra mounts, features, lifecycle commands, image volumes and an image entrypoint. Startup has 60 seconds. Inspection failure reports the reason and prevents the member from starting.

#### Stage inputs and check returned paths

Root protects the admitted commit and tree, brief, launch plan and optional read-only inbox. The guest owns its one-commit checkout and output. `LEGION_INBOX` points to supplied copies beside the checkout. Transfers are stoppable and fail after 30 seconds without read progress. After the last byte the guest has 900 seconds to finish staging.

A successful build can return checked commits from `legion-result`. Import refuses new ignored paths, changes under `.legion/`, added or changed symlinks, changed files with Git filters and paths with `~` followed by a digit in any component. [Private checkout inputs and outputs](../plugins/legion/skills/legion-member/references/task.md#private-checkout-members)

#### Recover a container result

1. After settlement Legion removes the stopped container. The account mount persists. If interrupted or Docker cannot confirm stop, reservations remain. Bring the recorded engine online and run `legion mcp dispatch -p action collect -p id <id>` from a Guardian session for the run's repository. A completed transfer can reuse the saved spool.
2. Retry unconfirmed removal with the same engine before updating or uninstalling. Repeating a dispatch ID and inputs returns the original receipt. The owner can approve `legion mcp dispatch -p action collect -p id <id> -p abandon true` for an indeterminate result. A later seal cannot revive it.
3. For permanent engine and container loss, confirm it from a host terminal with `legion forget-container <id> --engine-gone`. The runner must have exited and the startup or cleanup lock must be free. This clears physical cleanup. Settle any pending result from a spool with confirmed stop, or obtain owner approval to abandon it.

#### Named container base

To give a repository its own base, choose a name such as `analysis`. Start with a lowercase letter and use only lowercase letters, digits and hyphens. Windows device names such as `con` are reserved on every host. The name `default` selects Legion's packaged environment, recorded as `container` in account settings.

##### Review and lock the base

1. Use Docker in Linux container mode (switch Docker Desktop if needed). From the host repository, run `legion container lock <name>` in an interactive owner terminal. Running it approves the base. If `.legion/containers/<name>/` is absent, Legion shows the packaged base and copies it there as `Dockerfile`.
2. For a custom base, prepare the directory with a standard `Dockerfile` and build context, or put a pinned reference such as `registry.example/team/base@sha256:<64 lowercase hex digits>` in an `image` file. Review the context or verify the publisher and digest before locking. Build instructions and inherited `ONBUILD` actions can execute code, consume resources and reach services available to the builder.
3. Choose glibc Linux with Git, CA certificates, a POSIX shell, GNU timeout, useradd and UID 1000 available. Legion checks in a disposable container. A failed check names the missing prerequisite and keeps the previous approval. To change the base, edit the files and lock again.

Progress goes to stderr. The result is `Locked <name>: source sha256:<hash>, base sha256:<id>.` with complete digests. An unchanged, locally verified approval gives `skip: lock <name> (already done)`. If the approved base is missing locally, rerun the lock command to rebuild or resolve it.

##### Grant build and runtime variables

If your Dockerfile needs a host variable during the build, grant it by name with `--build-secret NAME`. For example, set `PACKAGE_TOKEN` on the host, run `legion container lock analysis --build-secret PACKAGE_TOKEN`, and use `RUN --mount=type=secret,id=PACKAGE_TOKEN,required=true` in the Dockerfile. Repeat the flag for each variable the build may read. Build code can read and copy any secret you grant it.

- **Runtime grants.** Repeat `--runtime-secret NAME` at lock time. Only names are needed then. Every lock replaces both grant lists. Include every grant you intend to keep. Omitting a flag clears its list.
- **Reserved names.** Legion refuses grants that conflict with image `ENV` or reserved launch controls. Both build and runtime checks ignore case and reserve names and grant prefixes declared by packaged CLI skills. Both lists reserve `PROGRAMFILES` because Docker receives the host variable on Windows for Buildx discovery. Individual names such as `GH_TOKEN` and `OPENAI_API_KEY` are eligible for grants.
- **Dispatch values.** Set each approved runtime variable in the dispatcher's environment. MCP must inherit them. Explicitly empty values are valid. The encoded map must fit in 64 KiB. Legion checks values before reservation and delivers them in memory at member start. Copilot's member environment drops names beginning with `COPILOT_`, `GH_` or `GITHUB_`. Collection after startup needs no values.
- **Exposure.** Build code can copy grants into files or logs. Members can read, copy or transmit runtime values. The base supplies binaries and environment variables. Legion checks keys against granted names and warns about potentially sensitive names.

##### Inspect approval and diagnose a refusal

Run `legion container info <name>` in the checkout to inspect without changing approval. For the packaged environment run `legion container info` or `legion container info default`. The report includes source, tool and fixed Dockerfile paths, current and recorded source hashes, approved base ID, current local images per tool and matching accounts.

- **Last line.** Look for `locked`, `changed` or `not locked`. An image marked `not built` has no current image to show. An entry marked `unavailable` means Legion could not read the source hash or check the image in Docker.
- **Missing source.** The review commit or lane supplies the member's code. The host repository supplies the environment definition. If missing, dispatch reports `This repository has no container environment <name>.`
- **Approval mismatch.** Before preparing the image Legion hashes the source and verifies the approved base ID on the selected engine. Changed source, missing approval or an unverifiable base gives `Review <name> and run legion container lock <name> again.` Changes to the packaged tool or Legion can rebuild the tool image from the same approved base.

##### Resume or collect on the recorded engine

Each dispatch uses the full image ID recorded at admission. If that image disappears before startup, start a fresh dispatch. On a fresh resume, Legion uses the recorded container selector and Docker destination, checks the current approval and reads the current runtime values. A changed account binding prevents resume. To collect a result, Legion uses the recorded engine and container even if the account settings or approval have since changed.

#### Contained risks

- **Account and network.** Use separate dedicated guest accounts for each repository and for reviews. Use their printed sign-in commands and revocable logins. Guest files can affect later runs, and links inside the folder are uninspected. Treat logs as sensitive. The guest can print or send credentials. Depending on host networking, the bridge can reach private services, the LAN, host gateway and metadata endpoints.
- **Builder and host.** Legion trusts host Git and Docker executables found by name. Host helpers inherit the runner's environment. Runtime software from the approved base can read the account login. The local daemon and host processes with your permissions can alter approvals or remove images.
- **Repeatability.** The lock records the source hash and full base ID on the selected engine. Relocking may resolve different downloads or packages. Pin dependencies when repeatability matters. A run already admitted stays bound to its full image ID.
- **Resource use.** Containers use Docker's standard `runc` runtime. Legion sets no container memory or process limits. Expanded bundles, logs and the output tar stream can exhaust host resources.
- **Returned code.** Review the imported diff before executing it on the host. Run member reviews in Contained. A refused import can leave unreferenced Git objects until Git prunes them. After settling a lost build, inspect the worktree before reuse because a runner can die mid-update.

## Remote workers

Use a dedicated, trusted standard login for Claude Code or Codex. One Legion host and one SSH alias manage each worker login. A remote member can reach the worker login's tools, files, keys, account folders and other runs. Send only code and attachments suitable for that login.

### Set up a worker

1. Prepare the worker once as its administrator. Create a dedicated standard login for Legion and enable SSH for it.
   - **Windows.** Run the administrator setup script using [Prepare a Windows PC as a remote worker](remote-windows.md).
   - **Linux.** Run the administrator setup script using [Prepare a Linux PC as a remote worker](remote-linux.md).
   - **macOS.** Prepare the worker manually using [Prepare a Mac as a remote worker](remote-macos.md).
2. Use an SSH key on this machine or create one with `ssh-keygen -t ed25519`. Authorize its public key in `.ssh/authorized_keys` under the worker login's home. Keep the private key on this machine. Keep SSH startup files silent for non-interactive connections. Linux and macOS need `bash` and `curl` available to the login.
3. On this machine, add a `Host build-box` entry to your OpenSSH config with the worker's `HostName` and the dedicated `User`. Set `IdentityFile` if you use a separate key. Connect yourself with `ssh build-box`. Compare the server's host key fingerprint with one you get directly from the worker or its administrator before accepting it. Make sure key authentication works without a password prompt for the worker login.
4. Continue with the [host checklist](#host-checklist).

Legion prepares the worker with the standard login's rights. It puts uv and the Legion command in `~/.local/bin` and uses uv to install Python if needed. On Windows it installs MinGit under `~/.legion/tools/git` if Git is missing. Legion uses the official Claude Code or Codex installer and puts the account profile and its Legion plugin under `~/.legion/agents/<id>`. The tools also write their own files elsewhere in the login's home.

Codex uses device authorization and stores its login in the worker profile. Legion configures a missing or empty Codex configuration for file storage. If the configuration already has content, set `cli_auth_credentials_store = "file"` at the top level before adding the account or signing in.

### Host checklist

1. Add a worker account with `legion account add <tool> --remote build-box`. Use `claude` or `codex` and your exact SSH alias. Review the read-only preview and answer `y` once, or decline to get the command for later approval.
2. Run the `legion account signin <id>` command printed under `Ready to sign in:`. It opens sign-in on the worker for that account.
3. <a id="confirm-worker-cli-version"></a>After sign-in, the overseer checks the worker's last approved deploy result for the tool version and asks you if neither the result nor your saved answer gives it, with any answer or override you supply for that worker and tool valid until that worker's next deploy. From a Legion session, dispatch the first task on that account, wait for it to finish and collect the result. For a read-only check that reports the Git version or its error and leaves the checkout unchanged, use the [worker check brief](../plugins/legion/skills/legion-personalisation/references/worker-check.md).
4. To prepare or update the worker later, settle its runs, then run `legion remote deploy build-box` and approve the plan. See [Update or retry](#update-or-retry).
5. To retire the worker, settle its runs, remove its accounts while it is reachable and forget the enrollment. Remove its SSH alias from the host's config if you no longer need it. Then use the guide for your system to retire the worker login. See [Remove an account or replace enrollment](#remove-an-account-or-replace-enrollment).

### Update or retry

Settle open and uncollected runs first. For an abandoned run, delete its folder under `~/.legion/run/remote` on the worker once nothing runs there. Run `legion remote deploy build-box` and approve its plan once. It refreshes Legion and the account plugins and reruns the installers for the tools used by this machine's accounts on the worker. Before it previews, deploy compares this machine's accounts with the worker's own list and stops, naming the account IDs that differ, so add or remove those first. The comparison runs only on a worker already prepared with this Legion protocol and covers only the accounts the worker lists as ready, so a first upgrade from an older protocol and accounts in a mismatched state are not compared. The result shows version changes, a plugin refresh even when the version number is unchanged, and each installer that ran with the version it returned, or reports that the worker is current; when an installer ran, the result names what was refreshed instead. Legion on the main track is compared by version only. Use the same command to prepare a worker ahead of time. The default track is release. Pass `--ref main` for the main track. Add `--tool claude`, `--tool codex` or `--tool copilot` to include an installer explicitly, in any combination and order. Deploy pauses new dispatches on this machine while it applies.

For Copilot CLI on Linux or macOS, the worker login needs Node.js 22 or later and npm on its SSH PATH. The global npm install folder must be writable and its `bin` folder must be on PATH. To use Legion's standard `~/.local/bin` location, the owner can run `npm config set prefix "$HOME/.local"` on the worker. If prerequisites are missing, deploy shows the setup hint before enrolling the worker or downloading anything there. On Windows, Legion uses the official MSI to install Copilot CLI under the worker login's local app data without administrator rights. Approve the deploy plan to install the CLI. Legion refuses Copilot account add and dispatch over SSH on Linux, macOS and Windows until it verifies that Copilot saves the login in the account folder and can reopen the exact session across fresh connections.

Normal SSH operations require Legion exchange protocol 5 on both machines. For a worker that reports an older Legion protocol, the approved preparation checks the worker identity before writing to the worker. If the worker reports a newer protocol, update Legion on this machine first.

If SSH reports a connection timeout, check network reachability, the firewall and the SSH service on the worker. For other connection failures, check the `Host` entry in your SSH config and make sure `ssh <alias>` connects without a prompt. If a worker step does not answer in time, run the same command again. If preparation timed out or was interrupted, the worker may still be finishing. Wait a few minutes, then run the same command to get a fresh plan and approve it again. A repeat of an add with no account ID looks for the account already registered on the worker. If its ID is available on this machine, the plan offers to finish the account or record it locally if it is ready. If only sign-in was interrupted, repeat `legion account signin <id>`. If the first task is still awaiting collection, use `legion mcp dispatch -p action collect -p id <id>` with the run ID.

#### Resolve an SSH configuration refusal

Legion checks effective configuration with `ssh -G` after applying its fixed options. Interactive sign-in uses the same checks. If Legion names a setting in a refusal, check both the host entry and the system-wide SSH config.

- Remove `SetEnv`, `LocalCommand`, and any local, remote or dynamic forwarding still listed after Legion applies its options.
- Keep the standard `SendEnv LANG LC_*` setting if present. Legion leaves those locale variables out of SSH's environment. Remove any other `SendEnv` patterns for the worker.

A first plugin install on the worker can take several minutes, so adding an account waits up to 15 minutes for the worker's answer. If the wait ends first, Legion names the account ID; run the same `legion account add` command with that ID to finish it.

#### Remove an account or replace enrollment

When you remove a remote account, settle its runs first, then run `legion account remove <id>`. Its folder stays on the worker. Legion clears a saved identity pin before contacting the worker and stops if the pin cannot be removed. If the worker refuses removal, Legion keeps the host record. If the connection fails or the host key is not trusted, Legion keeps the host record so a repeat can finish the removal once the worker answers. If removal fails during the worker step and Legion keeps the account, its next required login check reports a missing pin until you sign in again. If the worker was never fully prepared (for example after an interrupted deploy), removal asks you to run `legion remote deploy <alias>` first. For a worker that is lost for good, reinstalled, or otherwise refusing, `legion account remove <id> --forget` drops the host record and leaves the account set up on the worker; it still refuses while the account has unsettled runs. If the enrollment record is missing, Legion leaves any pin whose binding it cannot determine. To rename a remote account, remove it and add it with the desired ID.

After removing the accounts, run `legion remote remove build-box` to forget the enrollment on this machine. This leaves the worker files and identity in place. Before adding that login again, even from this machine with the same alias, delete `~/.legion/run/remote/identity` on the worker once no Legion host or alias is using it. If an alias reaches a different machine or login, settle its runs and replace the enrollment. Host setup and update skip remote accounts.

### Run and check progress

The worker starts from the admitted commit and tree on a fresh shallow `legion-result` branch. Supply needed history in the brief. The overseer, channels and journal stay on the host.

- **Start.** The host runner stages inputs and attempts start once. The worker supervisor advances a heartbeat counter about once a minute. After 15 consecutive minutes without advancement, the host marks the run `lost`. Reconciliation also detects a missing host runner independently.
- **Wait.** Estimates are optional and only affect the `overdue` label in `wait`. `legion wait` reads the host journal without contacting the worker.
- **Progress.** The `progress` action reads the latest available 64 KiB and reports skipped bytes while the worker still holds the run folder.

#### Confirm shutdown before sealing

- **Windows.** The job object must report zero active processes. An SSH job preventing breakaway causes a failed start.
- **Linux.** The supervisor adopts and reaps descendants.
- **macOS.** The supervisor checks the process group and looks for descendants on every shutdown step while it still tracks processes. A child leaving the group through a parent that exits between samples can escape detection.

The worker seals output only after its supervisor confirms shutdown. If the supervisor cannot confirm shutdown, including when a permission error prevents observing a tracked process, the result remains unsettled.

### Collect a remote result

The runner normally collects automatically. For an unsettled run, run `legion mcp dispatch -p action collect -p id <id>` from a Guardian session for the run's repository. Open that repository through Legion if you are in a plain shell.

On success, read `data.state` and `data.message` in the JSON reply.

| State | Meaning |
| --- | --- |
| `settled` | Settlement and cleanup are complete. |
| `abandoned` | The owner gave up the result and the reservations were released. |
| `unreachable` | The worker could not be reached or the Docker stop or cleanup could not be confirmed. Keep the reservations and retry after recovery. |
| `active` | The run is still active or another call is collecting it. Keep the reservations and wait before retrying. |

A refusal or publication failure returns exit 1 with the reason in `error.message`.

#### Settle the result and resume

- A lost run recovered later can become `done` or `failed`. `collected later` and any details from the result, including quota errors, replace the lost-run message. A stopped run keeps its state and reason. Late collection of either outcome leaves the session unavailable for resume.
- A stop observed before checkout write publishes available sealed diagnostics and preserves the branch, even for a successful sealed build. A normally collected session can resume on the same account, tool, worker identity and worker checkout path.
- SSH admission checks and reserves all output paths, including `<log>.member-stdout` and `<log>.member-stderr`. The reservations last through settlement. For Claude, collection also publishes the member stdout tail to the fallback path shown by `legion wait`.

#### Retry failed publication or import

1. Legion validates the sealed archive. It publishes output files by atomic hard link into absent destinations. Identical existing bytes can be reused. Move conflicting files aside and retry. Also move aside any unexpected files preserved in the publication staging directory.
2. Legion checks eligible build commits before import. If the admitted target is dirty, inspect the listed paths and preserve needed edits before restoring a clean checkout. A clean checkout already at the checked result tip is reused.
3. After the outcome is recorded, a cleanup retry only discards the worker's run folder and clears the remaining obligation.

#### Abandon an unrecoverable result

Obtain the owner's approval for `legion mcp dispatch -p action collect -p id <id> -p abandon true`. If stop reports a sealed result, Legion directs you to collect it. Otherwise it records the decision, releases worktree and outputs and attempts discard if stop answered.

Abandonment is final even if the worker later seals a result. If cleanup is unconfirmed, you may need to remove the named run's files on the worker. Close the dispatch with the `close` action.

## Files and folders

### Find a home setting or installed tool

These paths belong to the selected home and sit outside the code repository's history.

| Purpose | Location |
| --- | --- |
| Owner settings and notes | `~/.legion/configuration/` |
| Guardian profile | `~/.legion/guardians/<id>/profile.md` |
| Account profiles, including copies | `~/.legion/agents/<id>/` |
| Legion uv tool and command | `uv tool dir` and `uv tool dir --bin` |
| Portable prerequisites | `~/.legion/tools/<tool>/` |
| Optional llm-wiki hub | `~/.legion/knowledge/` |

### Find a session or local working file

| Purpose | Location outside repository history |
| --- | --- |
| Running sessions and stop file | `~/.legion/run/` |
| Windows command replacement or removal log | `~/.legion/temp/uv-tool.log` |
| Repository Guardian ID | `<repo>/.legion/guardian` |
| Product specs | The repository's design home, named by the Design choice in `workflow.md` |
| Local plans | `<repo>/.legion/docs/plans/` |
| Scratch files | `<repo>/.legion/temp/` |

### Locate tracked repository state

Private keeps these files in the inner `.legion/.git`, with an outer ignore local to Git and shared across worktrees. Shared uses the code repository's history, `.gitignore` and rules file. Dismiss takes the Guardian registration lock in the Legion home, then the repository guard in the code repository's Git directory, before removing files. [Repository layout](../plugins/legion/skills/legion-overseer/references/layout.md)

| Purpose | Location |
| --- | --- |
| Workflow settings | `<repo>/.legion/configuration/` (`project.json`, `workflow.md`) |
| Repository scripts and index | `<repo>/.legion/scripts/`, `index.md` |
| Overseer handoff, one per Guardian | `<repo>/.legion/state/handoff/<guardian>.md` |
| Strategy and receipts | `<repo>/.legion/state/goals/`, `backlog/`, `history/` |

Setup creates the `handoff/` folder; each Guardian creates its own file from the template. A handoff records branch and base, current activity, running workers, next action, decisions and evidence.

Each strategy item is a JSON file. Goals, milestones and backlog items have editable Markdown companions. Sibling order is in `order.json`. Closed work leaves a receipt in strategy history (`history/goals-<year>.md`, `history/backlog-<year>.md`). See [strategy commands and tools](#strategy-commands-and-tools) to find it.

## Knowledge baseline

### Enable knowledge and protect the hub

Choose knowledge during `legion setup` or run `legion setup --knowledge`. The choice is part of the setup plan. `--yes` applies an approved plan without prompting. An unchanged hub and accounts with the pinned llm-wiki plugin enabled show `already done`. Disabling after opt-in removes that plugin and marketplace from accounts and keeps the hub and pointer. Declining before any opt-in preserves manual installs.

- **Version control.** For a new hub or an existing non-repository, setup runs `git init`, ignores `.sessions/` in `.gitignore` and makes the first commit. An existing repository is preserved. A repeat prints `skip: knowledge hub git repository (already done)`.
- **Identity.** The commit uses your Git identity or a repository-only `legion` / `legion@localhost` fallback. With no Git, setup reports it and continues. Status identifies hubs outside Git.
- **Repair during update.** Update can finish the first commit and restore a missing llm-wiki pointer. It preserves a pointer to another hub. A failed Git step reports the operation, exit code and retry hint.

### Import the shipped checkpoint

1. With knowledge enabled, the overseer uses the wiki plugin to verify the public checkpoint. It skips checkpoints already active or failing verification. A blocked import remains pending.
2. Import and compile a verified new checkpoint into `legion-baseline-<12 hex>`, archive the previous active baseline if present, then record the new topic in `<hub>/.legion-baseline.json`. Codex and Copilot can read it as Markdown.

### Apply methods and contribute a lesson

The overseer consults the hub before planning and when a failure looks familiar. During planning, backlog entry and milestone naming or startup, it checks the method index, reads applicable methods and makes their instructions concrete. The baseline includes Milestone finalisation, Repository Topology, Documentation Stratification, Constructive Dissent and System Coherence.

- **Precedence.** Your notes and topics take priority within their stated scope. The baseline fills gaps. For conflicts the overseer cites both and identifies the applicable lesson.
- **Dissent.** The overseer places one `LEGION WARNING GATE - Constructive Dissent` at the start of its reply. Work continues and the owner decides. Members report material discoveries with evidence and consequence in ordinary prose.
- **Reflection.** At milestone close, the overseer proposes a lesson only when it would change work in any project. Most milestones yield none. It shows the knowledge gate separately and files the lesson only on approval. Skill rules and closing prompts also work with knowledge disabled.
- **Public contributions.** Review the public rewrite, exact diff and destination. With your approval, the overseer opens a pull request under `docs/knowledge-sources/legion-baseline/`. [Knowledge skill](../plugins/legion/skills/legion-knowledge/SKILL.md)

### Move knowledge

The overseer explains both ways when asked and acts only after the owner's yes.

- **Whole hub, same owner:** the hub is a git repository (setup creates it). Push it to a private remote and clone it as the hub on the other machine. Never push it to a public remote.
- **Checkpoint, another person or project:** the wiki's `checkpoint create` writes a sealed bundle into a repository after a mandatory privacy scan, with an audience of `private`, `team` or `public`. The other side runs `checkpoint import --wiki <name>` and receives it as source evidence; local articles are never overwritten.

## Skills

| Skill | Job |
| --- | --- |
| `legion-personalisation` | Owner-side settings for accounts, routing, channels and projects |
| `legion-overseer` | Owner-side orchestration, including setup and dismissal, repo layout, scripts index, rules-file block, takeover, milestone flow, task loop, reviews and handoff |
| `legion-member` | The working agent's brief, evidence and report |
| `legion-knowledge` | Consult and grow the cross-project wiki |
| `legion-telegram` | Set up Telegram and use it to send and receive messages |
| `legion-teams` | Set up or repair Teams and reply from a Claude or Codex Guardian |
| `legion-voice` | Recommend offline voice recognition and spoken replies |
| `legion-claude`, `legion-codex`, `legion-copilot` | Run each CLI, check its limits, add or rename accounts |

## Works with method skills

legion decides who does the work, where, and where the record lives. How one piece of work is done (brainstorming, planning, test-driven development, debugging, code review) comes from the method skills you have installed, such as superpowers. The repo rules block that repository setup adds sends tasks to your legion accounts and plans to the repo's configured paths.

To try Legion on Linux with real accounts without touching your own setup, use the [usage playground](../tests/playground/README.md#usage-run-with-real-accounts).

License: [MIT](../LICENSE).
