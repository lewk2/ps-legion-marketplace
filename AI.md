# Legion AI consumer contract

## Capabilities

- Overseer sessions coordinate work and hold the repository lease. Member sessions run one assigned task.
- Register accounts for Claude Code (`claude`), Codex CLI (`codex`) and Copilot CLI (`copilot`).
- Track goals, milestones, tasks and backlog items with revision checks and Git history.
- Read account quota metadata without a model turn and show live member counts.
- Bind Telegram channels to Guardians and optionally enable the llm-wiki knowledge hub.

## Install and initialise

Use the approved form after the owner consents. To preview instead, replace `-Yes` with `-DryRun` or `--yes` with `--dry-run`. A bootstrap preview can stop early if uv or Python is missing.

```powershell
& ([scriptblock]::Create((irm https://raw.githubusercontent.com/BlackGad/ps-legion-marketplace/main/install.ps1))) -Yes
```

```sh
curl -fsSL https://raw.githubusercontent.com/BlackGad/ps-legion-marketplace/main/install.sh | sh -s -- --yes
```

| Setting | Windows bootstrap | POSIX bootstrap |
| --- | --- | --- |
| Marketplace repository or checkout | `-Source <source>` | `--source <source>` |
| Track | `-Ref <release-or-main>` | `--main` selects main |
| Home folder | `-HomeRoot <home>` | Uses shell `HOME` |

The release track uses `stable`. For an installed CLI, put `--home <home>` before the verb. Use `legion account add <tool> [<id>] [--remote <alias>] [--container <name>] [--yes]` to prepare the selected account, then have the owner sign in using the printed login command. Use `legion setup [--knowledge/--no-knowledge] [--yes]` to finish setup and optionally set the knowledge choice. When setup refreshes the command and creates the run directory, it records the home version in that run. [Installer options](docs/reference.md)

The lifecycle plan prints `Apply? [y/N]` when approval is needed. Success, a no-work plan, a successful preview and a declined plan exit 0. A failed lifecycle step exits 1. A plan with no work reports `Nothing to do.` or a more specific line beginning with that text. A completed preview reports `Nothing changed (dry run).` Skipped work can print `skip: <what> (already done)`.

In tool descriptors, `plugin.list` returns JSON and can use `{marketplace}` from the plugin ID. Set `plugin.listing.collectionField` to name an array inside the response. When `marketplaceField` is set, Legion compares `idField` with the plugin name and `marketplaceField` with the marketplace.

## CLI

Run repository-scoped commands from the repository unless the command accepts `--repo`. Use `legion help` for command discovery. The first table lists commands with JSON output.

| Command | JSON output and schema |
| --- | --- |
| `legion status [--json]` | Object with `settings`, `accounts`, `outlanders`, `channels`, `guardians`, `repository`, `knowledge`, `strategy`, `dispatches`, `recent_dispatches` and `warnings`. `settings.state` is `ok`, `missing`, `unreadable`, `invalid` or `outdated`. A removed `guest` key adds a fixed `settings.diagnostic` to an invalid settings report. A removed `securityLevel` key adds a fixed project warning. An account's `placement` is `local`, `container` or `ssh`. Account rows include the SSH alias in `worker` for SSH or null for built-in workers. SSH rows have null `config_dir` and `legion_version`. Container rows have a boolean `login_file_present` and null `legion_version`. Each channel has an `id`, `kind` and `guardian`. Each Guardian has an `id`, a repository path in `awake_in` or null when asleep, and the admitted channel ID in `channel`. An empty string means the launch has no admitted channel, including during pairing. Null means there is no matching awake launch receipt. `repository.guardian` is the assigned ID or null. `repository.lease` is `free`, `yours`, `other`, `unreadable` or null. `dispatches` lists this repository's active dispatches and finished dispatches that are still open. Each has `id`, `task` (title or null), `intent` (string or null for older rows), `account`, `mode`, `state`, `started` (UTC timestamp or null before claim), and `report` (path). `recent_dispatches` lists up to 20 closed dispatches for this repository that ended in the last 24 hours, newest end time first. Each has the same fields plus `ended`, a UTC timestamp in the same format as `started`. Defined by the [status model](plugins/legion/src/legion/services/status/__init__.py). |
| `legion takeover-brief --json [--repo <path>]` | Read-only context for the launch holding the repository's overseer lease. See the fields below. |
| `legion remember TEXT [--scope repo\|global\|knowledge] [--repo <path>] --json` | Save one owner choice or lesson. Returns `status` (`saved` or `skipped`), `scope` and the destination `path`. |
| `legion limits [--id <id>]... [--json]` | One metadata check per selected account, over SSH for remote accounts, and an array of snapshots with `account`, `tool` and `running`. JSON requires explicit IDs and preserves exact ISO reset timestamps. Bare text selects all configured accounts. The text table rounds resets to the nearest minute in UTC. Defined by the [limits model](plugins/legion/src/legion/services/limits/__init__.py). |
| `legion goals list [--all] [--json]` | [Goal list](plugins/legion/schemas/goal-list.schema.json) |
| `legion goals show <id-or-unique-title-part> [--all] [--json]` | [Goal detail](plugins/legion/schemas/goal-show.schema.json) |
| `legion backlog list [--all] [--json]` | [Backlog list](plugins/legion/schemas/backlog-list.schema.json) |
| `legion backlog show <id> [--all] [--json]` | Same schema as backlog list. The response carries the match in `items` or `closed`. |

`--all` includes closed summaries from history. Status and limits have no standalone schema files. Use JSON status for the read contract. Text status can finish setup steps after a version change.

Claude reads subscription usage over direct HTTPS without a proxy and includes scoped windows. Claude Code interprets `limits[].percent` as percent used. Legion omits empty windows and combines `session` with `five_hour` and `weekly` or `weekly_all` with `seven_day` when the scopes match. If no window has data, the check reports unknown capacity with `no limit readout`. When Claude Code cannot renew an expired access token, the check returns `account login expired`. Codex reads each app-server bucket. Copilot accepts authoritative account budgets acquired during the empty-session refresh. For all three tools, a check that times out returns `reason` equal to `check timed out`.

Limits validates the full selection before opening a client. It attempts each selected subscription account once, with a 30-second budget including cleanup. Each call returns its own result or unknown with a short reason. A saved provider retry deadline suppresses attempts until it passes and reports `check throttled`. Foundry reports pay per use with unknown deployment headroom. An explicit Contained check reports `guest check unavailable` without starting a container. `running` counts live members on the account across repositories in the Legion home.

A limit snapshot has `state` (`current` or `unknown`), `observed_at` (check time in Unix seconds or null), `rows`, `reset_at` (UTC timestamp for an active account block or null), and `reason` (short check failure or null). Each row has `window`, `used`, `left`, `resets`, `status`, and nullable `reset_at`, `limit_id`, `window_role`, `window_minutes`, `unit`, `used_amount`, `limit_amount` and `left_amount`. The three amount fields are exact plain decimal strings in `unit` and represent the amount used, the cap and the amount remaining, respectively. A row without a status message has `status: "-"`. Codex supplies a bucket label, primary or secondary window role, and duration when available. Unrecognized labels are numbered and the output omits raw provider diagnostics. Dispatch receipts use `guest_check_pending` for quota status.

| Command | Contract |
| --- | --- |
| `legion [--guardian <id>] [--repo <path>]` | Starts an overseer for the repository's assigned Guardian. `--guardian` can assign an existing Guardian to an unassigned repository and must match an existing assignment. Close the live session before starting the same Guardian again or another Guardian in that repository. |
| `legion --guardian <g> --pair <id> [--kind <kind>]` | Begins or resumes two-step pairing in an interactive Claude subscription session. The kind defaults to `telegram` and needs descriptor state for Claude. Requires an unused channel ID and a Guardian without a binding of that kind. Excludes `--channel` and `--no-channel`. The owner privately supplies the token in the file named by the first run. The verified chat is saved through ordinary `channel add`. |
| `legion lease status [--repo <path>]` | Prints `yours`, `free`, `unreadable`, or a message naming the other holder. Follow the [overseer lease checks](plugins/legion/skills/legion-overseer/references/takeover.md#lease-checks). |
| `legion lease take [--repo <path>]` | Repeating from the holder skips. A new take requires a Guardian launch receipt for the target repository. |
| `legion lease release [--repo <path>]` | Releases the calling session's lease. |
| `legion wait <id> [--timeout <seconds>]` | Reads the journaled result of a dispatch by ID, including after an overseer restart or closure. Reports its state, evidence paths, and session ID when known. Use `--timeout 0` to poll. Exit codes are 0 done, 1 failed, 2 unknown ID or bad usage, 3 stopped, 4 lost, and 5 pending or overdue. |
| `legion account remove <id>` | Removes the account record and keeps the profile. |
| `legion account rename <id> <new-id>` | Renames an eligible account and keeps the profile. |
| `legion remote deploy <alias> [--tool claude\|codex] [--ref main] [--yes]` | Previews and applies worker preparation or update. |
| `legion remote remove <alias>` | Removes the local enrollment once its accounts are removed. |
| `legion account signin <id>` | Opens interactive sign-in using the saved placement. |
| `legion run --account <id> -- <tool arguments>` | Runs the account's tool with its folder in this terminal and returns its exit code. Without arguments it starts the tool interactively. Refuses SSH and container accounts. Owner command for changes inside one account, such as installing a plugin. |
| `legion container lock <name> [--build-secret NAME]... [--runtime-secret NAME]...` | Owner-only approval of a named base from an interactive terminal in the host repository. The name `default` is reserved. |
| `legion container info [<name>]` | Read source paths, approval evidence, current full image IDs by tool and matching accounts. Omit the name or pass `default` for the same packaged environment. |
| `legion account add <tool> [<id>] [--remote <alias>] [--container <name>] [--yes]` | Previews and applies account-scoped setup. First-use SSH enrollment and missing container prerequisites appear in the same plan. An occupied container folder yields a single retry command with the selected home and environment and no ID. |
| `legion collect <id> [--abandon]` | Requires the dispatch repository's lease. Exit 0 settled or abandoned, 1 refused, 4 placement unreachable or Docker stop unconfirmed, 5 still active. Codex CLI uses `CODEX_THREAD_ID`. Ask the owner before abandoning. Recorded abandonment releases the reservations and forgoes later results, even if placement cleanup is unconfirmed. |
| `legion progress <id>` | Reads the available tail of a dispatched member's output. |
| `legion forget-container <id> --engine-gone` | Owner command for a permanently lost Docker engine and its containers. Clears the named terminal dispatch's container cleanup obligation after its runner exits and its startup or cleanup lock is free. |
| `legion check push --repo <path> --base <ref> [--body <file>]` | Checks commits after the base and optionally the proposed PR body. Requires Git `user.email`. |
| `legion install [--source <source>] [--ref <release-or-main>] [--dry-run] [--yes]` | Installs for available targets. |
| `legion update [--source <source>] [--ref <release-or-main>] [--dry-run] [--yes]` | Owner command for registered accounts and stock CLI folders. Prints each applicable stage before it starts, lists affected dispatches and pending knowledge hub setup in the plan, and ends with one result line. Prompts once when applying a plan that needs approval. Failures give a cause and a nonzero exit. Failed knowledge hub Git steps report the operation, exit code and a retry hint. If Windows schedules command replacement after exit, the result names the log for verifying installation. |
| `legion update --check [--force]` | Reports the installed and available release versions or a check failure. `--force` refreshes the cached result. |
| `legion uninstall [--purge] [--dry-run] [--yes]` | Removes Legion. Uninstall, purge and their previews refuse and list active dispatch IDs after reconciliation. Purge removes Legion-owned home data and asks separately about deleting a knowledge hub. |
| `legion repository setup [--repo <path>] [--mode <private-or-shared>] [--gate <command>] [--rules-file <file>]` | Sets up repository orchestration. Defaults to Private mode. |
| `legion [--home <folder>] validate` | Checks home settings, Guardian profiles, channel owners in that home, and the current Git repository's `.legion/configuration/project.json` when present. Home selection uses `--home`, `LEGION_HOME`, then the login home. |
| `legion dismiss [--yes]` | Removes orchestration from the current repository. If a lease exists, dismissal requires its holder. Private state history is removed with the repository's orchestration files. |
| `legion tool install --tool <id> [--method <winget-msi-or-zip>] [--yes]` | Shows the tool install plan. `--yes` applies it. The method override is Windows only. |

With knowledge enabled, update reports a planning failure for each host account whose tool is absent from the selected catalog and continues independent checks. The CLI also reports unexpected update errors in the final result.

## MCP tools

| Tool | Inputs | Result |
| --- | --- | --- |
| `status` | Optional `repo` | Same object as CLI JSON status. |
| `takeover_brief` | Optional `repo` | Same object as `legion takeover-brief --json`. A Codex caller supplies `_meta.threadId`. |
| `remember` | Required `text`, optional `scope` (`repo` by default, `global` or `knowledge`) and `repo`. A Codex caller supplies `_meta.threadId`. | Same receipt as `legion remember`. |
| `limits` | `accounts`, a nonempty array of account IDs | Same live check as CLI JSON limits. The array appears in `structuredContent.result`. |
| `goals`, `backlog` | `action` is `list` or `show`. `id` is required for show and omitted for list. Optional `all` (default false) and `repo`. | Same JSON as the corresponding CLI command. |
| `goals_write`, `backlog_write` | `action` is `add`, `set`, `move`, `reorder` or `close`. Backlog also accepts `pick_up`. Other parameters are `item`, `repo`, `why`, `target` and `intent`. | Object with the resulting `item`, `order` or closure `id` and `outcome`. A no-op can include `"skip": "already done"`. |
| `dispatch` | One required `request` object. It requires `id` (Legion name, up to 64 characters), `account`, `mode` (`build` or `review`), `brief`, `report`, `repo`, `worktree`, and `intent`. Give `intent` as one or two plain sentences explaining why the run is needed and what it changes, with 1–200 characters on one line. Legion keeps it in the journal for status. The member receives its instructions from the brief. Optional fields inside it are `model`, `commit` (required for review, refused for build), `resume` (prior dispatch ID), `expected_minutes` (positive integer), `task` (one-line title), and `attachments` (array of absolute host file paths, default `[]`). | Receipt with `id`, `state`, `runner_pid` (or null), `account`, `tool`, `model`, `report`, `fallback`, `stdout`, `log`, and booleans `guest_check_pending` and `skip`, `attention`, and nullable `warning`. A true `guest_check_pending` means live quota is checked after reservation, on the host, inside the Contained guest or over SSH. The detached runner does the work after admission. |
| `progress` | `id` of a dispatch | Reads the last 64 KiB of available member output, with a skipped-byte count. The named run must still be available. |
| `dispatch_close` | `id` of a finished dispatch | Reconciles the journal and records `closed_at`. Returns `closed: dispatch <id>` or `skip: dispatch <id> (already closed)`. Closing removes the run from the open `dispatches` list. Its evidence and result remain available through `wait`. |

For status, takeover, memory and strategy tools, `repo` defaults to the server's working directory. Use `target.kind` (`goal`, `milestone`, `task`) for goal writes and backlog pick-up. Strategy item shapes are published in the [schema directory](plugins/legion/schemas).

Goal reads include the optional `stage` on each milestone. Use `goals_write` with action `set`, `target.kind: milestone` and the full item at its read revision to record a stage. Waiting and paused milestones retain it. Planned, done and dropped milestones have no stage. [Stage names](plugins/legion/skills/legion-overseer/references/milestone-flow.md)

Every placement checks the selected account live in the runner before staging inputs, including on resume. A spent account-wide window with a known future reset blocks every dispatch on that account. A spent model-specific window with a known future reset blocks only a dispatch whose model ID matches the window's scope exactly. Unknown capacity or an unknown reset permits ordinary admission. A live block fails the reserved run before staging. The `wait` result shows `limit reached on <account>, resets <time>`. Repeating the dispatch ID with the same inputs returns the pending flag from admission. A terminal limit hit is recorded only on the run that reported it. Each new run probes the account again.

`wait` can include the run's quota hit while pending and after the run ends, including a lost runner or a stop by `legion update`. The text is `limit reached on <account>, resets <time>` with a UTC date and offset when resolved, or `limit reached on <account>, resets unknown`. The reset suggests when to check again. The exit code reflects the run state.

### Takeover brief

Run `legion lease take` at every takeover, then read the brief once. After context compaction, run `legion lease take` again before resuming overseer work. The brief requires a launch receipt matching the repository and its current lease. For Codex the CLI uses `CODEX_THREAD_ID` and MCP uses `_meta.threadId` from the request. Either member marker blocks both entry points. A refusal is an MCP error or CLI exit 1 with a message on stderr.

- `repository` has `root` and `mode`. `launch` has `guardian`, `account`, `tool` and the admitted `channel`, which is empty for console-only or pairing. `settings` has the same state and path as status. `accounts` contains routing IDs and tools.
- `files` contains `notes`, `profile`, `handoff`, `project`, `workflow`, `scripts` and `knowledge_candidates`. Each has `path`, `state`, `text` and `truncated`. `text` is null for a missing or unreadable file. The Guardian profile's `path` is null if the path check refuses it. An oversized file includes its first 16 KiB up to a complete UTF-8 character and has `truncated: true`. Read its `path` for the full text.
- `dispatches` contains active and unclosed dispatches in the status row format. `strategy` has the status strategy summary. `warnings` contains dispatch read errors when present.
- Accounts and dispatches have `items`, `partial` and `full_read`. Strategy task IDs and waiting reasons use the same `partial` and `full_read` fields. Each of those lists returns up to 50 items. When partial, run `full_read` from the reported repository and use the session's explicit home if needed. `knowledge` is null without an enabled, available hub. Otherwise it has the hook's bounded block in `text`, the `index` path and `partial` to indicate more at that path.
- `inbox_pending` tells whether the reported repository's inbox has pending files. Use `legion inbox read --repo <root>` with the reported root to collect them. Git history, detailed strategy reads and dispatch reconciliation have their own commands. [Takeover workflow](plugins/legion/skills/legion-overseer/references/takeover.md)

### Shared memory

Send one non-empty line in the owner's words. Legion trims surrounding whitespace and saves `- YYYY-MM-DD — <text>` using the UTC date. An exact text repeat in the destination section returns `skipped` and keeps the original entry. Linked destinations are refused.

| Scope | Destination |
| --- | --- |
| `repo` | `Repository choices` in `.legion/configuration/workflow.md` |
| `global` | `Working preferences and lessons` in `<home>/.legion/configuration/notes.md` |
| `knowledge` | `<home>/.legion/knowledge-candidates.md`, returned in `files.knowledge_candidates` for Reflect |

Legion adds a missing section to an existing workflow or notes file. It creates the candidates file on first save, outside the configured knowledge hub. A candidate reaches the hub only after owner approval during Reflect. Reflect reads the current candidates file and removes each handled line after the owner answers.

All scopes require the current overseer lease and its matching launch receipt for `repo`, which defaults to the working directory. For Codex, the CLI uses `CODEX_THREAD_ID` and MCP requires `_meta.threadId` on the call. Either member marker blocks the write. A refusal is an MCP error or CLI exit 1 with a message on stderr.

### Dispatch and strategy

`dispatch` and `dispatch_close` require the repository's current overseer lease. Close uses the repository recorded in the dispatch. A Codex lease requires `_meta.threadId` on the call. Members cannot dispatch or close runs. An interrupted dispatch call can be retried with the same ID and inputs. The existing receipt returns with `skip: true`. Different inputs return `dispatch <id> exists with other inputs; choose a new id`. A repeat or resume without a worker in the earlier record returns `dispatch <id> has no recorded worker. Start a fresh dispatch with a new id.` Any outstanding settlement on that record still uses `legion collect <id>`. Close refuses with `unknown dispatch <id>` or `dispatch <id> is still <state>` for a run that is starting or running. An unsettled dispatch reserves its worktree and outputs until settlement clears. Close directs the caller to `legion collect <id>` while settlement is pending.

If close reports a leftover attachment, the owner can find the run folder under `<home>/.legion/run/` using `attachment_directory` from the dispatch's launch record in `<home>/.legion/dispatch.sqlite3`. Remove the leftover entries there, then call `dispatch_close` again.

A new dispatch returns a `starting` receipt after the spawner responds. A repeat reports the journaled state. Both receipts include a snapshot of the repository's runs in `attention`. The `wait` array names active IDs without a matching live wait for this journal. The `collect` array names finished IDs awaiting closure. When the check cannot determine the result, both arrays are empty and `error` explains why. For reviews, Legion resolves `commit` to a full hash and uses that hash to check the snapshot before and after the run. You can supply an unambiguous abbreviated hash.

Admission resolves the account's optional `worker` setting. Omit it or set it to `local` to use the host launcher. Use `container` to use the approved local image, or an enrolled SSH alias (`ssh:<alias>` when the alias is `local` or `container`) to use that SSH identity. Each launch records the canonical worker selector and the enrolled identity for SSH. Repeat and resume check the recorded binding. Each placement uses a private one-commit checkout. A build needs a clean, attached linked worktree and a review a clean detached one. A dirty target is refused at admission and again at import, naming the paths.

For a new remote dispatch, the lease and update checks precede SSH. Worker identity and the account's tool are checked through `hello` and `account` within one 30-second budget that includes the effective-config checks. A matching repeat returns its receipt without SSH. The runner probes limits, stages the inputs and attempts start once. An advancing heartbeat renews the 15-minute silence deadline. `expected_minutes` is optional and only affects the overdue label. `wait` reads the host journal.

All three placements follow one lifecycle; the per-placement differences are in the [reference](docs/reference.md#one-run-lifecycle). Admission checks that the output paths, including both member stream tails, are free and reserves them through settlement. Each placement configures the private build checkout with the admitted target's Git author name and email. Collection checks the sealed result before publication and import. The staged brief starts with the member's report destination, `../out/report.md`, and collection publishes the report to `request.report`. For Claude Code, it publishes the member stdout tail to the fallback path returned by `dispatch` and `wait`. A retry after the outcome write only performs placement cleanup. A lost run collected later becomes `done` or `failed`. A stopped run preserves its state and reason. Late collection yields no resumable session in any placement. A stop observed before the checkout write allows publication of sealed diagnostics and prevents import. Failed or stopped builds preserve the target branch and save any sealed commits at `<report>.<id>.unimported.bundle` (the dispatch ID keeps one run from showing another run's bundle), which `wait` reports on a `bundle:` line. Ordinary remote resume requires a collected UUID-shaped session on the same worker identity, account, tool and destination checkout path. [Remote collection](docs/reference.md#collect-a-remote-result)

For all dispatch placements, Legion copies the regular files in `attachments` by basename into a private snapshot before reservation. Use absolute host paths without links and distinct portable basenames. Omitting the field or passing `[]` leaves `LEGION_INBOX` unset. A repeat with the same ID and inputs compares the attachment paths in any order and reuses the recorded run even if a source was edited or removed. A resume receives only the files listed in its new request. Clients that supply an MCP progress token receive copy progress notifications. The receipt carries a `warning` when the total exceeds 1 GiB. File count and size are uncapped. Attachment source paths, names and contents stay out of the journal, receipts, status, progress and Legion's attachment refusals. Malformed requests receive the MCP SDK's schema errors.

For example, add `"attachments": ["/home/owner/inputs/sample.csv"]` inside the `request` object and write “Read `sample.csv` from `LEGION_INBOX`” in the brief.

For a write-ahead retry, save the exact arguments in ignored local scratch and record the scratch reference in the handoff.

For `container:<name>`, builds, reviews and fresh resumes resolve the source in the host repository supplied as `repo`. Legion checks the source, runtime grant availability and the locked base on the local engine before preparing the tool image or reserving the dispatch. Bare `container` uses the packaged default. A repeat with the same inputs reuses the receipt without checking or preparing images. A fresh resume requires the same account selector and uses its recorded Docker destination with the current lock and environment values. [Named container bases](docs/reference.md#named-container-base)

Named selectors use lowercase letters, digits and hyphens, starting with a letter. Settings reject Windows device names on every host and require `container` for the packaged default.

Container sign-in and dispatch share first-use image preparation. Sign-in selects the default base from any directory. The selected tool version follows the host install, or resolves to the latest version on a cold need when the host tool is absent. Reusing a default base or final image requires matching Docker labels and the Legion tag for that exact image ID. The runtime uses the full image ID. `legion update` leaves image preparation and image collection to first use.

The Codex image installs the CLI and command helpers from the official Linux bundle into `/usr/local/bin`. It selects the standalone CLI only when the bundle request returns HTTP 404. [Codex image installation](plugins/legion/skills/legion-codex/references/install.md#platform-methods-and-integrity)

The owner approves a named base through `container lock`. It writes the source hash, full base image ID, engine, platform and grant names under the effective home's `.legion/configuration/containers/<repo-key>/<name>.json`. Lock is a CLI-only owner operation. Follow the [owner-only approval rule](plugins/legion/skills/legion-repository/references/contained.md).

For a run with runtime grants, the host journal carries the approved names in `runtime_secrets`. The detached runner reads the values from its inherited environment and delivers them to the selected tool during start. Use `runtime_grant_payload` with `member_environment(...)` to check the prospective detached environment and the 64 KiB encoded limit. A fresh resume reads fresh values. Recovery after an interrupted start uses the recorded container and its state.

Admission needs `docker` and `devcontainer` on PATH and one local Docker endpoint (`unix:///` or this machine's `npipe:////./pipe/`). Setting both `DOCKER_HOST` and `DOCKER_CONTEXT` is refused. On a cold build, preflight verifies the full image ID returned through `--iidfile`. On later requests it checks the selection labels, concrete version and full ID on the same engine. The definition requires the non-root member, `--cap-drop=ALL`, `--security-opt=no-new-privileges` and `--runtime=runc`. The image passes a closed-profile check of its metadata.

A container account uses the standard Claude Code or Codex subscription program with `"worker": "container"` or `"worker": "container:<name>"`, a file-backed login (`.credentials.json` or `auth.json`), and a dedicated folder without linked components from the filesystem root. Add displays prerequisite hints and exits with a retry command if owner-only work is pending. After approval, Legion checks the prerequisites again and applies approved installers before preparing the folder. `legion account signin <id>` opens the tool's normal sign-in in its default image and checks login-file presence after the tool exits. Container accounts are excluded from host launch and plugin maintenance. Overlaps with active checkouts, Git directories, other profiles or protected home paths are refused. Concurrent members on the same account use separate containers and share its writable files.

For container Codex profiles, Legion initializes a missing or empty `config.toml` with `cli_auth_credentials_store = "file"`. Sign-in validates existing non-empty files and reports the required top-level setting and retry command when the value is missing or differs.

The request and receipt paths stay on the host. Each run builds a fresh one-commit checkout in `/work/runs/<token>/repo`. All placements derive the run folder token from the normalized host worktree path. In a newly created container, Docker's private `stage-inputs` call creates a sticky run folder and unpacks the read-only brief, launch plan, input pack and any inbox as root. The separate `checkout` and `supervise` calls run as UID 1000, which owns the checkout, output, home and temp folders under the run root. The container's sole host bind mount is the selected account at `/member/account`. Startup checks the container ID, image, user, labels, exact mount and closed profile. The host stops the writers once and confirms the stop on the recorded engine before copying or validating the sealed result.

For Contained and SSH dispatches, the runner includes attachments by basename in the input archive, which stays in the private host staging folder until transfer ends. A stop request ends the transfer as stopped. Thirty seconds without read progress fails the transfer. After the last byte, the receiver has 900 seconds to finish staging. The helper accepts regular attachments with distinct portable names and places them in `inbox/` beside the checkout.

A review returns its report and any report fallback. After the build's writers stop, Legion packages changed `refs/heads/legion-result` commits into `result/result.bundle`, excluding objects reachable from the admitted commit. The sealed output stays in the container until the host confirms the stop and copies it for verification and import. Import requires a successful build and the admitted clean target and refuses new ignored paths, changes under `.legion/`, changed files with Git filters, and changes to paths with `~` followed by a digit in any component. Exchange diagnostics go to the run log and the journal records a fixed reason. Legion takes the first reported Codex session ID and reads Claude Code session IDs from the JSON stream. Guest session IDs must have UUID format. Existing fallback and resume fields keep their meanings.

The journal records the exact selector, endpoint, engine, full admitted image ID and runtime grant names. The runner verifies the account binding before starting the member. Startup has a 60-second limit and refuses if the admitted ID is unavailable. The journal records a cleanup obligation before startup. After settling its result, Legion removes that container by recorded engine, ID and dispatch owner label. Failed or unconfirmed removal leaves the obligation on the dispatch. Update and uninstall require pending container cleanup to finish. A lost host runner or unconfirmed Docker stop keeps collection pending. Use `legion collect <id>` with the repository lease to retry settlement. After confirmed permanent engine loss, `legion forget-container <id> --engine-gone` clears the physical cleanup obligation. Collect a previously confirmed spool or ask the owner to approve `legion collect <id> --abandon`.

See [Contained risks](docs/reference.md#contained-risks) in the reference.

The journal at `<home>/.legion/dispatch.sqlite3` keeps one row per reservation, including startup failures. The MCP call returns refusal reasons to the caller.

| Action | Required payload and effect |
| --- | --- |
| `add` | Send a new `item` with its `title`. Backlog also needs `origin` and `reason`. For a backlog item, goal or milestone, pass the [owner's shaped words](plugins/legion/skills/legion-overseer/references/read-tools.md#owner-intent) as `intent`. A goal or milestone accepts an optional reason in `why`. The service commits the item and quoted companion together and returns the `markdown` path. Supply `target.goalId` for a milestone or task. A task also needs `target.milestoneId` and `target.number` (a string). The service assigns IDs and revisions. |
| `set`, `move` | Start from the full item as read and preserve its revision. `set` edits fields such as title. `move` changes status, or re-parents a milestone with destination `target.goalId` and its current parent in `item.goalId`. Supply `waitingOn` when moving to `waiting` and `why` when dropping. Moving a goal or milestone to `dropped` archives it at once: the writer removes its folder and writes the closure receipt in the same operation, so capture the milestone detail first. A dropped task stays open for `close`. |
| `reorder` | Omit `item`. Send the full desired order in `target.order` and any parent IDs. Include every task number when reordering tasks. |
| `close` | Send the full item and `why`. Goals, milestones and tasks must be `done` or `dropped`. A goal or milestone also requires `target.historyFile` naming an existing file in state history. Closure archives and removes the open item. A dropped goal or milestone is already archived, so in practice close serves a `done` goal or milestone and a `done` or `dropped` task. |
| `pick_up` | Send the full backlog item, destination kind and the same parent IDs and task number required for creation. Optionally supply `target.title` and `why`. Creates linked work, carries parked Markdown into a goal or milestone, and archives the backlog item in one commit. Returns the new `item` and the backlog ID in `taken`. |

`set`, `move`, `close` and `pick_up` check the read `revision`. Every effective write creates one Git commit scoped to its own paths in the repository that owns state.

## Narrator snapshot

The watcher atomically publishes `.legion/temp/narrator/data.json` on change and at least every five seconds. Version 1 uses UTC timestamps and `null` for unknown scalars.

| Fields | Meaning |
| --- | --- |
| `schemaVersion`, `updatedAt`, `mode` | Version number, publication time and operating mode. |
| `sourceHealth` | Each of `git`, `status`, `goals`, `backlog`, `usage`, `github` and `narrator` has a `state` and `observedAt`. A successful read is `current`. A failed read keeps the last healthy value and time as `stale`, or reports `unavailable` before the first success. An empty set of PRs or accounts is `idle` for that source. In `metrics-only` mode, `narrator` is `idle` when narration was left off and `unavailable` when the account or isolation check failed. For `narrator`, `observedAt` dates the last validated prose. |
| `identity`, `work`, `roadmap` | Repository and Guardian names. The current committed handoff supplies `activity`, `nextAction` and `openDecision`. The goals list supplies `milestoneId` and its optional `stage` from the first active or waiting milestone under the first active or waiting goal in Legion's list order. Ordered goals contain milestones and tasks with IDs, titles, status and `waitingOn`. |
| `runs`, `counts`, `usage` | Open dispatches carry `id`, `task`, `intent`, `account`, `mode`, `state`, `startedAt` and `elapsedSeconds`. Counts are `activeRuns`, `finishedOpen`, `openGoals` and `backlog`. Account readings give availability, observation time and windows with `usedPercent` and `resetAt`. |
| `pr` | Each named PR has a number, title, state, `headRefOid` and a `checks` list. Check names and states come from the same observation as the head. |
| `recent` | Closed dispatches in status order, newest end time first. When a dispatch appears in both status lists, the open row takes precedence for that snapshot. Each closed row has `id`, `task`, `intent`, `account`, `mode`, `state`, `endedAt` and a redacted `summary` when the exact report has a readable leading one- or two-line Summary. Otherwise `summary` is null and the task, intent and outcome provide the context. |
| `narrative`, `narratedThrough`, `narratedAt` | The reply has one field, `whatHappened`, containing a sentence of up to 240 characters or `null`. The other fields give the newest dispatch ID in the batch and when narration finished. |

## Configuration and guarantees

- `<home>/.legion/configuration/personalisation.json` holds account, worker and channel settings and the knowledge choice. Each channel row names its owner in `channels[].guardian`. A Guardian can own one row per kind. `notes.md` in the same folder holds owner preferences in plain words. The default home is the login home. [Personalisation schema](plugins/legion/schemas/personalisation.schema.json)
- `workers[].id` is an OpenSSH alias and `workers[].identity` is the 32-hex enrollment identity checked on authenticated calls. `workers[].os` records the detected system (`windows`, `linux` or `macos`) and selects the fixed SSH program path. Only SSH accounts use these records. Their account records name the worker, omit `configDir`, `provider` and `command`, and use the same ID as on the worker. Omit `agents[].worker` or set it to `local` for local placement. Bare `local` and `container` select built-ins. The selector `container:<name>` retains the named environment and still requires `configDir`. Qualify colliding aliases as `ssh:local` or `ssh:container`. An ordinary qualified alias such as `ssh:build-box` resolves to `build-box`. The exchange requires protocol 4 on both sides. Explicit CLI and MCP limits return unknown with `worker unreachable` if the connection fails.
- `<home>/.legion/guardians/<id>/profile.md` holds a Guardian profile. The local `<repo>/.legion/guardian` file holds one Guardian ID and stays out of Git in both repository modes. An ID whose profile is missing counts as an empty assignment.
- Repository `.legion/` contains `configuration/`, `scripts/`, `state/`, and local `docs/` and `temp/`. Private is the default and keeps its own Git history inside `.legion/`. Shared tracks configuration, scripts and state in the code repository. [Project schema](plugins/legion/schemas/project.schema.json)
- `LEGION_LAUNCH_ID` is issued for overseer launches and supported [interactive account runs](docs/reference.md#modes). Start or resume through Legion to obtain a launch ID. The lease checks this ID. For Codex strategy writes, it checks the call's `threadId` or falls back to `CODEX_THREAD_ID` when available. With neither, a matching launch ID suffices for the write. An explicit take from a different Codex thread in the same launch transfers the lease to that thread.
- Goals and backlog writes allow a free lease. They refuse an unreadable lease or a caller other than its holder. [Overseer lease checks](plugins/legion/skills/legion-overseer/references/takeover.md#lease-checks)
- `LEGION_HOME` is a home path supplied to launched sessions. The hook uses it for home lookup. Lease identity, `takeover-brief`, `remember`, `validate`, `container lock` and member `status`, `wait`, `collect` and `progress` accept it as a fallback to explicit `--home`. Member status bypasses first-run setup. For other CLI commands against an alternate home, pass `--home` explicitly.
- The session hook reads the Guardian, repository and `channel` from `<home>/.legion/run/<LEGION_LAUNCH_ID>.launch`. A Guardian receipt records the admitted channel ID in `channel`, with an empty string for console-only and pairing. A pairing launch supplies `LEGION_PAIRING=<id>` to Claude and leaves saved launch history intact. The account command strips inherited values of `LEGION_PAIRING`. In an orchestrated repository the hook reports the Guardian, profile path and connected channel or pairing ID when the receipt matches the repository. The pairing notice directs the agent to use `legion-telegram` to save the verified chat. Without a matching receipt the hook reports `No Guardian: this session was not started by legion here.`
- A bare launch uses the Guardian's current channels supported by the selected tool while replaying the saved account, arguments and session. `--no-channel` makes that invocation console-only.
- A failed Claude receiver prints one stderr warning and sends one plain message to the admitted Telegram target while the overseer session is running. An exhausted Codex bridge retry budget prints one stderr warning. Close and reopen the session to reconnect.
- The status `warnings` list includes token files found in descriptor-defined tool-default channel folders under account and outlander config directories. It reports one warning per folder based on file existence. `legion validate` prints the same warnings after its issues and does not count them in its exit result.
- The turn-end hooks (Claude Code and Codex `Stop`, Copilot `agentStop`) run the hidden `legion _turn-end`. It reads the hook JSON on stdin and prints one JSON object: `{}` to let the turn end, or `{"decision":"block","reason":"Wait on run <id> and collect run <id>."}` while a run of the repository needs a wait or collection. It blocks only the lease-holding overseer of the launched repository on the first stop of a turn (`stop_hook_active` false, event `Stop` or Copilot `agentStop`) and never a member, a subagent or a launch marked for shutdown. Any error or a spent three-second budget allows the stop, so under heavy load, or when a missing receipt or lease alias hides a run, you may get no reminder: still wait on and collect your runs yourself. An alias in a wait's home can name a run that already has a wait; one redundant wait is harmless. On a block, start the named waits or collect the named runs as the tool's wait recipe says.
- `LEGION_ROLE=member` with `LEGION_TASK` naming the task file marks a member for the startup hook. Either marker alone blocks launch ID issuance and use and blocks MCP account status, limits and strategy writes. Members can read goals and backlog. Member processes receive the empty `.none` state folder for each channel kind supported by their tool.
- `LEGION_PRIVATE_CHECKOUT=1` identifies a local, container or SSH member with a staged brief and a one-commit checkout on `legion-result`. Read the brief via `LEGION_TASK`. On Windows, SSH members also receive `TEMP`, `TMP`, `PATHEXT`, `COMSPEC`, `APPDATA` and `LOCALAPPDATA` when set in the worker environment.
- `LEGION_INBOX` names the run's read-only copies using an absolute path on the machine running the member. Join it with the basename in the brief. With no attachments, the variable is unset.
- Local members run with the owner's host rights in a private checkout. Contained members use a private checkout and dedicated account. SSH members use a private checkout with the rights of the worker login. Resume on the original account, worktree and worker binding. Repeatable setup and installation steps skip work that is already done.

### SSH worker protocol

Windows and Linux SSH workers require a standard local login with SSH access before Legion enrolls them. The REMOTE administrator prepares the login using the [Windows worker guide](docs/remote-windows.md) or the [Linux worker guide](docs/remote-linux.md).

Remote add and deploy print a read-only plan. With closed input, use the printed `Apply with:` command after approval. Its `--approval` fingerprint binds the target, plan and command, including the resolved account ID for add. A changed plan requires a new approval. Use the printed `Ready to sign in:` command for the owner after add. [Remote worker setup](docs/reference.md#remote-workers)

The SSH worker entry is `_remote <verb> <protocol> …`. `hello` returns the system, run root, identity, Legion version and program availability. Read-only `versions` probes tool versions during add and deploy. `accounts` lists candidates for interrupted adds, and `account` checks readiness and tool. `account-add`, `account-remove`, `signin` and `probe` prepare profiles, remove account records, open sign-in and check limits. The run verbs are `stage`, `start`, `state`, `progress`, `stop`, `result` and `discard`. Each verb except `hello` takes the worker identity. Before enrollment, `account`, `accounts` and `versions` accept the all-zero identity. [Verb operands](plugins/legion/src/legion/core/_exchange_archive.py)

The packaged bootstrap runs `legion --home <home> _worker-apply [claude] [codex] [--ref main]` after its guard checks. Both emit `legion-step <part> <status> [<version>]` lines. An `updated` step carries the current version when reported. The host validates full lines against the parser and renders its own progress. It requires `legion-deploy done`, a successful exit and a fresh matching `hello` before saving `workers[].os`. A recognized guard refusal before the first worker write restores the previous record or removes a new one. A cut or incomplete reply leaves the pending record with its identity and without `os`. Dispatch refuses that record until preparation succeeds. [Step parser](plugins/legion/src/legion/services/workers/_deploy.py)

## Errors and handling

| Exact message or result | Handling |
| --- | --- |
| `changed since you read it; read it again` | Re-read the item and retry against the fresh revision if the change still applies. |
| `this repository is not orchestrated` | Select an orchestrated repository or arrange setup with the owner. |
| `Legion members cannot write strategy items` | Route the write to the overseer. |
| `goal <title> has unclosed milestones; close or drop them first` | Close or drop the remaining milestones before retrying. |
| ``Close this Legion session, run `legion update` from a terminal, then reopen Legion.`` | A Windows update from a registered session exits 1. Follow the message. |
| `Replace accounts in each channel row with its guardian in personalisation.json, then run legion validate.` | Launch, setup and update exit 1 and leave owner data unchanged. Edit the rows by hand and run `legion validate`. It prints the same line first and also reports unrelated schema, Guardian profile and project file issues. |
| `Guardian <g> is awake in <repo>; close that session first` | Close that Guardian's session, then retry. |
| `Error: <source> points to the .legion folder "<folder>". Use its parent "<parent>" instead.` | Exit 1 for a recognised Legion data directory used as home. Pass its parent. `<source>` is `--home` or `LEGION_HOME`. |
| `<path> contains a link; use a real path` during local run admission | The proposed run path has a linked component below the Legion home. Ask the owner to correct the path before retrying. |
| `dispatch <id> still has a result to settle on worker <w>; run legion collect <id>.` | Settle the remote run while holding the repository lease, then close it. |
| `worker <w> cannot be reached; try again later.` | Collection exit 4. Retry once the worker is reachable. |
| `dispatch <id> is still running on worker <w>; try again later.` | Collection exit 5. Wait before retrying. |
| `the outcome of dispatch <id> on worker <w> cannot be known; legion collect <id> --abandon gives it up.` | Collection exit 1. Ask the owner before giving up the result. |
| `push check: ok` or one line per finding | A clean check exits 0. Findings exit 1. Resolve them before pushing. |

This file is available from the repository root. Installed agents load their workflow guidance from the plugin skills.
