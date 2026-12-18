# Adding a CLI

This guide is the spec for adding a coding CLI to Legion. It uses a made-up client, Quill CLI (`quill`, ID `quill`), as the running example. Replace `quill` with your ID.

## What a CLI is to Legion

To Legion, a CLI is one skill folder, `plugins/legion/skills/legion-<id>/`, with five parts:

| Part | File | What it gives Legion |
| --- | --- | --- |
| Descriptor | `tool.json` | Static facts: executable, profile variable, sign-in, install recipe, native plugin commands, hook events. |
| Launch plan | `plan.py` | The arguments for an unattended run or a resume, plus allowed launch modes and optional profile edits. |
| Quota reader | `limits.py` | How to ask the client for its quota and turn the reply into rows. |
| Hook template | `hooks/<name>.json` | Optional native startup and turn-end hooks that point at Legion. |
| Instructions | `SKILL.md`, `references/` | Plain-words operations for the agent, with commands kept in the references. |

Legion core handles the catalog, account folders, installation, plugin lifecycle, worktree runs, conversation records, quota checks, startup context, turn-end reminders and repository rules.

Copy the offline [Sample Studio fixture](../tests/fixtures/tools/legion-fixture) as a starting point. Keep client-specific code in the skill and use the client's native marketplace and plugin protocol.

- [descriptor](../tests/fixtures/tools/legion-fixture/tool.json), [launch plan](../tests/fixtures/tools/legion-fixture/plan.py), [quota reader](../tests/fixtures/tools/legion-fixture/limits.py), [hook template](../tests/fixtures/tools/legion-fixture/hooks/sample-hooks.json) and recorded [client formats](../tests/fixtures/tools/legion-fixture/formats.json);
- [test_adding_cli.py](../tests/python/legion/test_adding_cli.py)

```mermaid
flowchart LR
    subgraph skill["skills/legion-quill/"]
        T["tool.json<br/>descriptor"]
        P["plan.py<br/>launch plan"]
        L["limits.py<br/>quota reader"]
        H["hooks/quill-hooks.json<br/>hook template"]
        R["SKILL.md and references/<br/>instructions"]
    end
    G["tools/generate.py"] -->|validates| T
    G --> C["plugins/legion/tools.json<br/>catalog"]
    H -->|copied by generator| N["plugins/legion/hooks/<br/>native hook files"]
    A["Accounts, install<br/>and plugin setup"] -->|reads| C
    A -->|imports modes and profile| P
    D["Dispatch and resume"] -->|runs over stdin| P
    Q["Limits"] -->|imports| L
    CLI["Quill CLI"] -->|loads hooks from| N
    CLI -->|startup| SS["session_start.py"]
    CLI -->|turn end| TE["legion _turn-end"]
    AG["Agent in Quill"] -->|reads| R
```

## How Legion uses the CLI

### Account, plugin and sign-in

```mermaid
sequenceDiagram
    participant O as Owner
    participant L as Legion
    participant Q as Quill CLI
    O->>L: legion account add quill
    L->>L: Read the entry in tools.json
    L->>Q: Run install.check
    Q-->>L: Reply checked against versionBanner
    L->>L: Create the profile folder, apply PROFILE from plan.py
    L->>Q: plugin.marketplaceAdd, then plugin.install (profile in configEnv)
    L->>Q: plugin.marketplaceList and plugin.list
    Q-->>L: JSON listings, legion row with its version
    L->>L: Check the installed manifest
    O->>Q: Sign in with signinArgs and configEnv
    L->>L: Check sign-in readiness
```

### Dispatch, turn end, collect and resume

A coordinating session runs in the client (started with `overseerArgs`). It asks Legion to run work in a worktree, and Legion starts a second, unattended run of the same or another client.

```mermaid
sequenceDiagram
    participant C as Coordinating session (Quill)
    participant L as Legion
    participant P as plan.py
    participant M as Unattended run (Quill)
    C->>L: Dispatch request (MCP, conversation key in threadMeta)
    L->>L: Check quota and admission
    L->>P: stdin {brief, report, worktree, run, model, resume}
    P-->>L: {args, stdin, fallback, session}
    L->>M: quill + args in the worktree, profile in configEnv
    M->>M: Startup hook runs session_start.py
    M-->>L: Writes the report (or fallback), exits, session ID recorded
    C->>L: Turn ends: hook pipes the stop event to legion _turn-end
    L->>L: Match the event and conversation, with stop_hook_active false and no agent_id
    L-->>C: {} or a block naming runs to wait for or collect
    C->>L: Collect the run
    C->>L: Later: dispatch with resume
    L->>P: stdin with resume set to the recorded session
    P-->>L: args that reopen that session
```

### Quota check

```mermaid
sequenceDiagram
    participant L as Legion limits
    participant R as limits.py
    participant Q as Quill CLI
    L->>R: Import ARGUMENTS, FRAMED
    L->>Q: quill + ARGUMENTS over stdio, profile in descriptor configEnv, identity prefixes cleared
    L->>R: read_pipe(pipe)
    R->>Q: send() requests, if it is a server
    Q-->>R: receive() JSON replies
    R-->>L: Measurement(rows, observed_at, blocks) or ProbeError
    L->>L: Deadlines, cleanup, admission, bars from BAR_WINDOWS and BAR_SCOPES
```

## Before you start: record the client

Record the client version, tested systems, arguments, exit codes and sanitized replies in `tests/fixtures/tools/legion-<id>/formats.json` with a short `README.md`:

- install and version commands, profile variable, sign-in arguments and file evidence, interactive and unattended arguments, fresh and resume IDs and arguments, and the quota command and wire format;
- marketplace and plugin commands, both listing shapes, cache and manifest paths, and the exported plugin root variable;
- native startup and stop event names, the stop event's payload key and value, `"stop_hook_active": false`, and the payload key for the conversation ID if present; the hook shell commands and output, the rules filename and the literal import prefix.

Start with a failing `tests/python/legion/test_<id>.py` and get it passing capability by capability.

## Functionality

- [ ] **Identity and naming.** One ID in the folder name, `tool.json` and the `name` in `SKILL.md`: lowercase letters, digits and hyphens, starting with a letter. Generation rejects duplicates and [helper recipe](../plugins/legion/helpers.json) IDs; check `command` and `configEnv` for case-insensitive duplicates in the [catalog](../plugins/legion/tools.json).
  *Test:* `test_catalog`, `test_eligibility`.
- [ ] **Tool roles.** Declare `roles` in `tool.json` and verify each declared role against the [feature tables in DESIGN.md](../DESIGN.md#tool-roles).
- [ ] **Install and version check.** Set `install` and any needed version fields.
  *Test:* `test_version_probe_uses_the_skills_defaults`, `test_eligibility`.
- [ ] **Launch modes.** In `plan.py` export `INTERACTIVE_MODES` (allowed first arguments or aliases) and `NONINTERACTIVE_MODES` (exact tokens checked before `--`). A bare invocation qualifies; either may be empty (`()` or `set()`). If `run --print` alone is unattended, put `run` in the tuple and `--print` in the set.
  *Test:* `test_modes` with a `shipped_tool` account and `run_account_result`.
- [ ] **Launch plan.** `plan.py` reads the stdin request (`brief`, `report`, `worktree`, `run`, `model`, `resume`; the last two may be `null`) and prints `args` without the executable, `stdin` (`"brief"` or `"none"`) and `fallback` (the report fallback path). It runs isolated: no sibling imports, no `PYTHONPATH`. See the [Codex plan](../plugins/legion/skills/legion-codex/plan.py) for brief input and the [Copilot plan](../plugins/legion/skills/legion-copilot/plan.py) for file input.
  *Test:* `test_fixture_prepares_local_member`, plus the process test `test_dispatch_plans.py`.
- [ ] **Conversation identity.** Configure `hooks.threadEnv`, `hooks.threadMeta` and `hooks.turnEnd` for the client's conversation ID.
  *Test:* `test_conversation`, `test_lease_uses_the_skill_environment`.
- [ ] **Launch thread evidence.** If the client reports its thread on session start, declare `hooks.threadEvidence` and verify a second event leaves the first ID intact. Use `inboxQueueArgs` if the tool can notify that thread.
- [ ] **Resume.** For resume, `plan.py` echoes the ID in `session` and passes it to the client. Supply a fresh `session` only for a client with caller-supplied UUIDs and set `memberResume`. A local interactive ID can be opaque. Set `overseerNameArgs` if supported.
  *Test:* `test_resume`, `test_member_resume_requires_a_settled_uuid_in_the_same_checkout`.
- [ ] **Sign-in readiness.** Set `signinArgs`, `loginFiles` and any `identityEnvironment` fields. When the quota reply shows sign-in, use `loginFiles: {}` and raise `ProbeError("not signed in")`. Test with `account_command`.
  *Test:* `test_identity`, `test_isolation`, `test_worker_signin_uses_only_the_selected_profile`.
- [ ] **Profile settings.** Export `PROFILE = None` from `plan.py` when setup needs no edit; otherwise follow the [Claude plan](../plugins/legion/skills/legion-claude/plan.py) or the fixture plan. Add `accountSettings` or `allowRules` only if the profile reader uses them.
  *Test:* `test_profile`, `test_refuses_unknown_profile_scope`.
- [ ] **Plugin install and discovery.** Fill `plugin`. For layouts the descriptor cannot express, export `installed_manifests` from `plan.py`.
  *Test:* `test_discovery`, `test_stale_skills_use_descriptor_root_and_manifest`.
- [ ] **Startup hook (optional).** If the tool supplies a startup hook, follow "Hook template" below and set `hooks.hint` to any required first-run approval step.
  *Test:* `test_fixture_generation_round_trip`, `test_conversation`, plus the process test `test_hook_commands.py`.
- [ ] **Turn-end hook.** Set `hooks.turnEnd`. Pipe the event to `legion _turn-end` and return `{}` if the command fails.
  *Test:* `test_conversation`, plus the process test `test_turn_end_hook.py`.
- [ ] **Quota.** `limits.py`; see "Quota reader" below. Use `check_account` from `legion.services.limits` and `probe` from `legion.services.limits.limit_probes`.
  *Test:* `test_limits`, `test_limit_probe_reports_why_it_could_not_run`, `test_limit_probe_uses_the_skills_defaults`.
- [ ] **Client-specific failures.** Add `stderr_hit` (a limit hit on stderr) or `unavailable_model` to `limits.py`.
  *Test:* `test_selected_skill_reads_terminal_failure`, `test_selected_skill_reads_model_failure_at_settlement`.
- [ ] **Rules file.** Set `hooks.rulesFile` and `hooks.importPrefix` where supported.
  *Test:* `test_rules_choice_from_descriptors`, `test_rules_choice_reads_changed_filename_and_prefix`.
- [ ] **Foundry (optional).** Set `foundry` and export `FOUNDRY` from `plan.py`.
  *Test:* `test_provider`, `test_foundry_descriptor_without_recipe_is_refused`.
- [ ] **Container and SSH placement (optional).** Start with local runs; see "Placement" below.
  *Test:* `test_container_admission_reads_packaged_placement`, `test_settings_intersect_ssh_evidence_with_the_protocol_roster`.
- [ ] **Instructions.** `SKILL.md` and its references; see "Instructions" below.
  *Test:* [test_manifests.py](../tests/python/repository/test_manifests.py).
- [ ] **Docs.** The client is named in `docs/reference.md`, `AI.md` and `DESIGN.md`; see "Docs to update" below.
  *Test:* review.

Not supported yet: sign-in verified only through a separate command such as `whoami --json`.

## Descriptor fields

Use the [descriptor schema](../plugins/legion/schemas/tool.schema.json) and the fixture descriptor as models.

| Field | Need | Meaning |
| --- | --- | --- |
| `schemaVersion`, `id`, `command`, `configEnv` | Required | Version `1`, the short ID, a bare executable name and the client's account-directory variable. The fixture uses `fixture`, `sample-cli` and `SAMPLE_HOME`. |
| `roles` | Required | A nonempty list of distinct roles, such as `["overseer", "member"]`. See the [role contract and feature tables](../DESIGN.md#tool-roles). |
| `signinArgs` | Required | Sign-in arguments such as `["connect"]`. An empty list starts the client directly. |
| `loginFiles`, `loginFiles.ready`, `loginFiles.link` | Required (`{}` if none) | Only two keys: `ready` names a sign-in file, for example `{"ready": "session.json"}`; `link` names a file Legion checks for filesystem links before reopening a run, such as Copilot's `config.json`. |
| `inboxQueueArgs` | Optional | Arguments for a Guardian inbox notification. Use whole arguments `{session}` and `{pointer}` for the active thread and the message pointer. Omit for clients without notifications. |
| `foundry` | Required | Use `null` without Foundry support. |
| `overseerArgs` | Required for `overseer` | Arguments for an interactive coordinating session, such as `["studio"]`. Use `[]` if the default invocation opens that session. |
| `install`, `install.check`, `install.hint`, `install.windows`, `install.macos`, `install.linux` | Required | A check beginning with the executable basename, such as `["sample-cli", "--version"]`, an install hint, and a recipe per system. `install.windows` is `null` without an automatic recipe. |
| `install.macos.needs`, `install.macos.commands`, `install.macos.docs`, `install.linux.needs`, `install.linux.commands`, `install.linux.docs` | Required | Helper IDs, commands as argument arrays, and the install documentation. Empty command arrays can accompany manual instructions. |
| `plugin`, `plugin.marketplaceAdd`, `plugin.marketplaceAddRef`, `plugin.marketplaceRemove`, `plugin.marketplaceUpdate`, `plugin.marketplaceList` | Required | The client's native marketplace arguments. The add commands use `{source}`; the pinned form also uses `{ref}`. |
| `plugin.install`, `plugin.uninstall`, `plugin.update`, `plugin.list`, `plugin.marketplaceListing`, `plugin.listing` | Required | Native plugin arguments and both JSON listings. The list command can use `{marketplace}`. Each installed row needs a literal `version` matching the manifest. |
| `plugin.marketplaceListing.format`, `plugin.marketplaceListing.nameField`, `plugin.listing.format`, `plugin.listing.idField`, `plugin.listing.enabledField` | Required | `json` and the keys observed in both replies. |
| `hooks`, `hooks.hint` | Required | The first-run hook approval step, or an empty hint if the client needs none. |
| `versionBanner`, `versionCheckArgs`, `minimumMemberVersion` | When the banner or flags differ | A regular expression containing `{version}`; flags needed before `--version`, such as Copilot's `--no-auto-update`; a minimum when older releases lack features a run needs. |
| `install.windows.wingetId`, `install.windows.portableCommand`, `install.windows.download`, `install.windows.npmWhenAvailable` | Windows recipe | The first three are required for a recipe; choose the supported download form per entry from the schema. Add the npm path when the client supports it. |
| `identityEnvironment.prefixes`, `identityEnvironment.configVariable`, `identityEnvironment.directory`, `identityEnvironment.reserved`, `identityEnvironment.clearOnLaunch` | Client reads identity from the environment | Names and directory the client uses for identity, plus names that need protection or clearing. The fixture declares `SAMPLE_LOGIN_`, `SAMPLE_LOGIN_DIR` and `sample-login`. |
| `identityEnvironment.grantPrefixes` | A prefix is reserved for launch controls | Case-insensitive prefixes that Legion reserves for both container build and runtime grants across all packaged tools. |
| `identityEnvironment.probeDefaults`, `identityEnvironment.guestDefaults`, `identityEnvironment.localPresenceOnly`, `identityEnvironment.requiresTerminal` | Probe or guest needs | Non-secret probe or guest defaults. `localPresenceOnly` with `loginFiles.ready` makes a file-presence check. `requiresTerminal` if sign-in needs a terminal. |
| `accountSettings`, `allowRules` | Profile reader uses them | Profile settings or permission rules. |
| `foundry.deploymentPrefix`, `foundry.aliases`, `foundry.preferredToken` | Foundry support | Deployment prefix and alias list; optionally prefer a token from a deployment name. |
| `overseerNameArgs.arguments`, `overseerNameArgs.onResume` | Session naming | An argument template such as `["--name", "{name}"]` and whether it applies on resume. |
| `memberResume.directory`, `memberResume.argumentPrefix` | Caller-supplied run IDs | The session directory and exact argument prefix, as Copilot does. |
| `plugin.defaultConfigDir`, `plugin.listingEnv` | Client needs them | The default profile and the environment for listings. |
| `plugin.installedRoot`, `plugin.manifestPath`, `plugin.rootEnv` | Versioned or nested cache | `installedRoot` is the cache path relative to the profile, for example `plugins/cache/marketplace/legion`. Each copy, including a version subfolder such as `1.2.3`, holds the manifest at `manifestPath` relative to that copy (`plugin.json` by default). `rootEnv` is the root variable the hook uses. |
| `plugin.marketplaceListing.collectionField`, `plugin.marketplaceListing.rootField`, `plugin.listing.collectionField`, `plugin.listing.marketplaceField` | Nested or split listings | Paths to nested arrays, such as `workspace.extensions`; the source root where reported; the marketplace column when plugin ID and marketplace come back separately. |
| `hooks.rulesFile`, `hooks.importPrefix` | Client reads a rules file | The rules filename and literal import prefix, including the trailing space. |
| `hooks.threadEnv`, `hooks.threadMeta`, `hooks.turnEnd` | Turn-end reminders | `threadEnv` and `threadMeta` name the shell variable and optional MCP metadata key for the conversation ID. `turnEnd` holds the event key, required value and conversation key. For example, `"threadEnv": "QUILL_THREAD_ID"` and `"turnEnd": ["hook_event_name", "Stop", "session_id"]` match `{"hook_event_name": "Stop", "session_id": "room-17", "stop_hook_active": false}` when the recorded conversation ID is `room-17`. |
| `hooks.threadEvidence` | Session-start hook supplies the thread ID | Give the event field, its required value and the field containing the thread ID, in that order. Legion records the first matching nonempty ID per Guardian launch for resume and live inbox nudges. Omit this when the launch plan supplies the ID up front. |
| `install.container`, `install.sshSystems` | Placement beyond local | Enable containers only after real guest checks pass. List only SSH systems with evidence. |

## Implementation notes

### Launch plan

The fixture shows the `__main__` entry point, the required `INTERACTIVE_MODES`, `NONINTERACTIVE_MODES` and `PROFILE`, and optional `overseer_session` and `FOUNDRY`. See the [Copilot plan](../plugins/legion/skills/legion-copilot/plan.py) for `reported_session_id` (read a session ID from output), `installed_manifests` (discover installed copies) and `marketplace_ref` (read a pinned ref). See the [Codex plan](../plugins/legion/skills/legion-codex/plan.py) for `LAUNCH_OVERRIDES` (prepend arguments to a coordinating or interactive launch) and `FALLBACK_MANIFEST` (check an alternate manifest during update).

### Quota reader

- List extra identity prefixes to clear during probes in `PROBE_IDENTITY_PREFIXES`. Legion uses the descriptor's `configEnv` to select the profile.
- Set `LABEL`, `TITLE`, `ICON` and `BAR_WINDOWS` (short window, week, month; each a tuple of accepted names or `None`). `BAR_SCOPES` maps limit IDs to allowed windows, or `None` for all windows; `{}` for bars from unscoped rows only.
- Set `ARGUMENTS` to the probe arguments. Inspect the raw wire output: an LSP-style `Content-Length` header and blank line mean `FRAMED = True`; one JSON object per line means `FRAMED = False`.
- A one-shot command can call `pipe.receive()` directly. A request/response server uses `Stdio.send()` and `receive()`, or `rpc(pipe, id, method, params)` from `legion.services.limits.limit_probes._shared`, which adds the `jsonrpc` envelope for framed pipes. See the [Codex reader](../plugins/legion/skills/legion-codex/limits.py).
- `read_pipe(pipe: Stdio)` returns `Measurement(rows, observed_at, blocks)`. Time is in Unix seconds. `blocks` maps `None` (account-wide) or a model ID to a reset `datetime`; `{}` without a known block. Pass verified `identity=` if available. Report unknown measurements as unknown; Legion owns deadlines, cleanup and admission.
- Import `LimitRow`, `Measurement` and `ProbeError` from `legion.services.limits.limit_probes` and `Stdio` from its `_stdio` module. Keep Legion imports inside skill functions to avoid import cycles; for annotation-only types use `TYPE_CHECKING` and postponed annotations.
- For a client whose quota comes from its own output, see the [Claude reader](../plugins/legion/skills/legion-claude/limits.py) for `probe_command` and the [Claude stream reader](../plugins/legion/skills/legion-claude/stream.py) for `OutputStream`.

### Hook template

Put the template in the skill's `hooks/` with a unique lowercase JSON filename that starts with a letter and uses letters, digits and hyphens. The generator copies it into [the plugin's hooks](../plugins/legion/hooks) and checks `plugin.rootEnv`. Use the event names and entry structure the client supports: Claude and Codex use `SessionStart` and `Stop`; Copilot uses `sessionStart` and `agentStop`.

Run `session_start.py` offline with `--format text` for plain text or `--format context-json` for an `additionalContext` object. This POSIX example uses Claude-style entries:

```json
{"hooks": {
  "SessionStart": [{"hooks": [{"type": "command", "command": "uv run --no-project --no-python-downloads --offline --quiet --python \">=3.12\" \"${QUILL_PLUGIN_ROOT}/hooks/session_start.py\" --format text"}]}],
  "Stop": [{"hooks": [{"type": "command", "command": "legion _turn-end || echo '{}'", "timeout": 5}]}]
}}
```

On Windows use the shell and keys the client supports, for example `commandWindows` with `"$env:QUILL_PLUGIN_ROOT\hooks\session_start.py"` in PowerShell (double the backslashes in JSON). See the [shared hooks](../plugins/legion/skills/legion-claude/hooks/hooks.json) for the Windows stop command and [Copilot's template](../plugins/legion/skills/legion-copilot/hooks/copilot-hooks.json) for `powershell` and `bash` keys. [test_manifests.py](../tests/python/repository/test_manifests.py) pins the existing hook command strings.

| Manifest | Existing paths and what to do for a new client |
| --- | --- |
| Marketplace | `.claude-plugin/marketplace.json` (Claude and Copilot), `.agents/plugins/marketplace.json` (Codex). Reuse the existing registration of `./plugins/legion` when the client accepts it. Add a repository-root marketplace manifest only if the client requires a different path or format. |
| Plugin | `plugins/legion/.claude-plugin/plugin.json`, `plugins/legion/.codex-plugin/plugin.json`, `plugins/legion/plugin.json` (Copilot). Add a native manifest under `plugins/legion/` only if the client requires one. Point it at `skills/` and the generated hook where required, and set `plugin.manifestPath`. |

### Instructions

The `SKILL.md` description starts with `Use when`, as [test_manifests.py](../tests/python/repository/test_manifests.py) checks. Keep commands, paths and flags in the references.

```markdown
---
name: legion-quill
description: Use when installing Quill CLI, signing in, checking quota, running a session or managing the plugin.
---
# Quill CLI tool
## Operations
- Install the CLI. See references/install.md.
- Sign in to an account. See references/accounts.md.
- Check quota. See references/limits.md.
- Run or resume a session. See references/run.md.
- Manage the plugin and hooks. See references/plugins.md.
```

| Reference | Contents |
| --- | --- |
| `references/accounts.md` | Profile path or variable, sign-in command and sign-in check. |
| `references/install.md` | Prerequisites, approved install and version-check commands per supported system, and any manual steps. |
| `references/limits.md` | Quota check command; the windows, resets, and signed-out or unavailable results. |
| `references/run.md` | Interactive and unattended invocations, where the report goes, and the same-account and checkout rules for resume. |
| `references/plugins.md` | Native marketplace and plugin list, install, update and remove commands. Hook approval steps or a note that no approval is needed. |

### Channels

For each supported channel add one `references/tools/<cli>.md` in that channel's skill. Use the exact CLI ID as the filename stem. Follow the [channel reference format](design/channels.md) and explain how the session connects, receives messages and replies. Leave the file absent for an unsupported pair. Keep channel instructions out of the CLI skill.

Test a request with and without the file. Verify that `legion status` lists the tool for the binding and that only an authorized Guardian can connect.

### Placement

Start with local runs. For container or SSH support, follow the [placement rules](reference.md#member-placement). Container support needs a skill `Dockerfile`, for example [Claude's image](../plugins/legion/skills/legion-claude/Dockerfile), and checks of the shared guest, dedicated account, version and member UID. Legion also checks the existing SSH protocol roster, which a descriptor cannot extend.

### Test kit

- Follow the [test style checks](../tests/python/test_style.py) and run them early. Use `pytest.MonkeyPatch.context()` for scoped patches, because `monkeypatch.undo()` lifts the test fence.
- For recorded CLI replies, use `write_shim(tmp_path / "bin", entry.command, Path(__file__).with_name("fake_cli.py"))` from [fake_cli.py](../tests/python/legion/fake_cli.py) and set `FAKE_CLI_LISTING_FORMATS` to your tool's `formats.json`. Under `listings`, key each JSON reply by its space-joined arguments without the executable, such as `"plugin list --json"`.

| Test | Fixture or recipe |
| --- | --- |
| Account, modes, plan and limits | `entry, account, plugin = shipped_tool("quill", tmp_path, monkeypatch)` from [launcher_fakes.py](../tests/python/legion/launcher_fakes.py) reads the generated catalog and stages the plugin, bootstraps and `tools/`. Its PATH stand-in prints the profile and arguments and exits 3. For quota replies, replace `_shared.open_stdio` with a context manager yielding a fake with `send`, `receive` and `framed`. |
| Plugin discovery | Copy `test_discovery`'s `_plugins.Source.resolve` and fake `_plugins.run_command` recipe using the shipped tool's account and staged plugin. Use `plugin.parents[1]` as the source checkout, including for updates. Fake install copies the plugin into the native cache, at `<installedRoot>/<version>` for a versioned cache. Match the installed manifest version in the listing. Assert install, skip, update and refusal through `_plugins.install`. |
| Hook and catalog round trip | Register `generator` from `test_tools_index` and request it as a fixture argument. Follow `test_fixture_generation_round_trip` for `generator.PLUGIN_ROOT`, `CliRunner`, byte comparisons, `--check` failure and hook removal. |
| Sample Studio rehearsal | Use `packaged_fixture` and `sample` for the Sample Studio fixture. Use `shipped_tool` for clients in the shipped catalog. |

## Docs to update

| File | Where to add the client |
| --- | --- |
| [docs/reference.md](reference.md) | Add install, account and plugin links under [Prerequisites and CLI guides](reference.md#prerequisites-and-cli-guides), and a row in the [Skills](reference.md#skills) table. Update the sentences with `can take over later`, `lists the supported coding CLIs` and `Outstanding waits or results`. Review Telegram and placement where they apply. |
| [AI.md](../AI.md) | Add the client to the `Register accounts for` bullet in Capabilities and add its event to the turn-end hook list alongside `agentStop`. |
| [DESIGN.md](../DESIGN.md) | Update `Legion turns several agent CLIs` and `Claude and Codex receive UTF-8 text`. Add the event to “Claude Code and Codex `Stop` and Copilot `agentStop` run the hidden `legion _turn-end` command”. In `The event must match the tool holding the lease`, describe the event key, value and conversation key using the descriptor table's example as a model. Review placement and skill references where they apply. |
| [README.md](../README.md) | Update if the quick start or what Legion offers changes. |

## Build and verify

Run from the repository root, in order.

1. Set an absolute `UV_PROJECT_ENVIRONMENT` outside the plugin in every shell that runs uv against `plugins/legion`:

   ```powershell
   $env:UV_PROJECT_ENVIRONMENT = Join-Path $PWD '.legion/temp/python/env'
   ```

   ```sh
   export UV_PROJECT_ENVIRONMENT="$PWD/.legion/temp/python/env"
   ```

2. Generate the catalog, hooks and editor schemas, then confirm the generated files are current. Adding a CLI changes `tools.json` and adds its generated hook. Review schema changes whenever you edit a descriptor model.

   ```sh
   uv run --project plugins/legion python tools/generate.py
   uv run --project plugins/legion python tools/generate.py --check
   ```

3. Run the new tool's tests with `--no-cov` for a short result:

   ```sh
   uv run --project plugins/legion --frozen --extra mcp --group dev pytest --no-cov tests/python/legion/test_quill.py
   ```

4. Run the gate:

   ```sh
   uv run --no-project python tools/check.py
   ```

5. Add the client's process cases and run all three files. Set `LEGION_TEST_PWSH` to the absolute path to `pwsh` for the PowerShell 7 cases (`$env:LEGION_TEST_PWSH = (Get-Command pwsh).Source` in PowerShell).

   | Process test | What to add |
   | --- | --- |
   | `test_hook_commands.py` | Load the client's generated startup command for each supported shell in `manifest_commands`. Add those cases to the POSIX or Windows parametrization with the client's root variable, startup output format and event payload. |
   | `test_turn_end_hook.py` | Add each generated stop command to `COMMANDS` and its tool ID and native payload to `TOOLS`. Select the shell in `run_command` and check the manifest's timeout in `test_manifests_stop_a_stalled_turn_end_command`. |
   | `test_dispatch_plans.py` | Shared cases use the packaged catalog. Add a client-specific test for the exact fresh and resume arguments, stdin mode and fallback path. |

   ```sh
   uv run --project plugins/legion --frozen --extra mcp --group dev pytest --no-cov -m integration tests/python/legion/test_hook_commands.py tests/python/legion/test_turn_end_hook.py tests/python/legion/test_dispatch_plans.py
   ```

6. Run the Sample Studio rehearsal; expect zero `XFAIL` or `XPASS`:

   ```sh
   uv run --project plugins/legion --frozen --extra mcp --group dev pytest -rxX tests/python/legion/test_adding_cli.py
   ```

7. Check the wheel:

   ```sh
   uv run --project plugins/legion --frozen --extra mcp --group dev pytest -m wheel tests/python/test_wheel.py
   ```

8. For a real client, add [installed-client cases](../tests/integration/run.py) and [CI matrix](../.github/workflows/integration.yml) entries for each supported system. Exercise the marketplace and plugin lifecycle, skill and hook discovery, root expansion and the supported run paths.

`test_quill.py` proves the new tool; the rehearsal proves the shared code against Sample Studio. [`legion-fourth`](../tests/fixtures/tools/legion-fourth) is a descriptor fixture for generator argument tests. Keep both fixtures out of the shipped catalog and wheel.
