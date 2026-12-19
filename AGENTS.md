# Repository instructions

Shared instructions for every coding agent working in this repository (Claude Code reads them through `CLAUDE.md`). The user's explicit instructions take precedence.

## What this repository is

A plugin marketplace with one plugin, `legion`: orchestration as skills for Claude Code, Codex CLI and Copilot CLI.

| Path | Holds |
| --- | --- |
| `.claude-plugin/`, `.agents/plugins/` | Marketplace manifests (Claude Code and Copilot; Codex) |
| `plugins/legion/skills/` | Skills: `SKILL.md` plus `references/` per skill |
| `plugins/legion/src/legion/` | Python package: `core/`, `services/`, `cli/`, `hook/`; project and lockfile in `plugins/legion/` |
| `plugins/legion/hooks/` | Session-start hooks for all three tools |
| `plugins/legion/schemas/` | JSON schemas for personalisation and project files |
| `install.ps1`, `install.sh` | Root bootstraps: they only obtain uv, then run the Python `legion install` with the same options; `install.ps1` runs on Windows PowerShell 5.1 and 7 |
| `remote.ps1`, `remote.sh` | Root administrator tools for setting up or removing a Windows or Linux worker login |
| [DESIGN.md](DESIGN.md) | Architecture, state ownership and maintenance for developers |
| [AI.md](AI.md) | CLI, MCP and configuration contracts for AI agents using Legion |
| `docs/reference.md` | Installer options and CLI guides for power users |
| `docs/setups.md` | Working setups people share; cards fed by issue #251 |
| `docs/design/` | Design specs for larger parts: one living file per system, committed with the change it describes |
| `tests/python/` | Python tests, including repository checks and the `install.ps1` / `install.sh` bootstrap tests under `tests/python/repository/` |
| `pyproject.toml` | Repository settings for Ruff, Pyright, pytest and Coverage.py, outside the client plugin |
| `tools/` | Python maintenance scripts, including `generate.py` for the tools index and editor schemas |

## Rules

A settings field exists only if a script reads it, so every field has a runtime purpose. Everything else is a plain-words preference in the owner's `notes.md`, which agents read. Do not add a property for each decision.

- **Legion runs in Python.** `install.ps1` is its only PowerShell runtime script (5.1 and 7). The REMOTE administrator runs `remote.ps1` on Windows or `remote.sh` on Linux separately.
- **Safe to run again.** Every script checks before it acts; a repeat prints `skip: <what> (already done)` and changes nothing.
- **Ask before installing.** Install commands are shown as hints and run only after the owner's yes (`-Yes`).
- **No secrets, no personal data.** Never store or print tokens or keys. Never commit user names, host names, local paths, endpoints, chat ids or account names from a real setup; use neutral examples (`codex-a`, `my-project`, `https://<resource>.cognitiveservices.azure.com`).
- **Readable and simple code is a must (KISS).** Write code the next person can read without explanation: plain control flow, clear names, no clever tricks, no abstraction without a real second use.
- **DRY is desired.** Keep one home for each rule, format or list and reuse it, unless repeating it is simpler to read.
- **Minimal diff.** Change only what the task needs.
- **Docs always in sync.** Update the affected guidance in `docs/reference.md`, [DESIGN.md](DESIGN.md), [AI.md](AI.md), and the skills and their references in the same pull request when behavior, commands, files or settings change. `README.md` is a short plain pitch: change it only when what Legion offers or the quick start changes, never to record mechanism.
- README and docs/reference.md describe what legion does now: no history or migration notes.
- The README is for developers deciding to try Legion: the problem, the author's story, each feature as an outcome in plain words, a short quick start and what is coming. It is written for experienced developers who drive their product, does not tie the design to today's tools or channels, and makes no absolute promises ("never", "always"): it states the real behaviour and its conditions.
- Resolve paths with `resolve_directory` and compare them with `same_path` in `plugins/legion/src/legion/core/_home.py` so aliases for one folder compare equal. Keep deliberate link-refusal checks lexical so resolving a link cannot hide it.
- Skills talk to the owner in plain words. `SKILL.md` holds the flow and the conversation; commands, script paths and flags go in `references/`.
- For a new owner method, follow the [maintainer procedure](docs/knowledge-sources/legion-baseline/README.md#add-a-method).
- **Small app:** the Python app holds only what must be deterministic (setup, install, update, lifetime, status, legion's own MCP); workflows stay in skills and notes; prefer deleting code to adding it.
- Against an edge case, narrow the behaviour first (refuse, require a stopped session, one owner step) before adding locks, rechecks or retries.
- Client flow stays out of Legion: CI host, merge strategy, stacked pull requests, conflict handling and gates belong to each client repository's own configuration and scripts; this repository is not the template.
- **Progress and result:** a command that can take more than a few seconds shows what it is doing and ends with one plain result line.
- **Test at the boundary.** Unit tests call Legion's public Python functions directly and cover decision variants with input data and small fixtures. Replace external dependencies at their boundary. Keep one integration test per behavior that needs real subprocesses, Git, shell or protocol transport. Assert what the owner sees and leave private helpers unpatched.
- No shims or migration, so Legion maintains one current path through the code.

## Release

Versions and the changelog are made by the release workflow. Task branches and pull requests never change `version` in the three `plugin.json` files and never edit `CHANGELOG.md`. The release workflow keeps one release pull request open; the owner merges it to tag `vX.Y.Z` and publish the GitHub Release. The overseer adds a short "What is new" summary and any one-time upgrade steps to the GitHub Release notes once the tag is published, without being asked, and never edits the release pull request body.

## Tests

Unit tests and pytest cases marked `integration` use the fixture tools in `tests/` and replace download functions. They run without network access or real `az`, `claude`, `codex`, `copilot` or winget. The installed-client suite (`tests/integration/run.py`) and the opt-in playground deliberately use outside tools.

Wait with `eventually` from `tests/python/legion/waiting.py`. Give intentional fixed delays and already synchronized process-exit assertions a `# wait-ok: <reason>` comment. `LEGION_TEST_WAIT_FACTOR` overrides the CI doubling.

Python uses uv only (Python >=3.12.4). The root `pyproject.toml` holds the tool settings, including standard-mode Pyright. Run the gate from the repository root for lint, formatting checks, type checks and unit tests with the frozen `mcp` and `teams` extras. Extra arguments can narrow the unit selection by path, node ID or `-k` expression.

```powershell
uv run --no-project python tools/check.py
```

Run the process tests marked `integration` from the repository root with the same project environment. Set `LEGION_TEST_PWSH` to the absolute path to `pwsh`; without it the PowerShell 7 cases skip. On Windows the process tests also parse `install.ps1` and `remote.ps1` with Windows PowerShell 5.1.

```powershell
uv run --project plugins/legion --frozen --extra mcp --extra teams --group dev pytest -m integration
```

Parallel worktrees each need their own `UV_PROJECT_ENVIRONMENT` (for example `.legion/temp/python/env-<lane>`): a shared environment's editable install can point at another worktree.

Pytest uses `.legion/temp/pt` in each checkout, keeping test paths short and parallel worktrees separate.

PowerShell 7 is optional locally: without `pwsh` the gate prints one line and skips those cases (the `install.ps1` bootstrap tests still run under Windows PowerShell 5.1). CI (`CI` is set) fails instead of skipping, and runs both PowerShells.

The gate defaults `UV_PROJECT_ENVIRONMENT` to an absolute path under `.legion/temp/python/` outside the plugin cache and `LEGION_TEST_PWSH` to the absolute pwsh path. To override them, use absolute paths such as `(Join-Path $PWD '.legion/temp/python/env')` and `(Get-Command pwsh).Source`.

When investigating a flaky failure, start the `stress` workflow (`stress.yml`, input `repeats`, default 5) on demand. It repeats the process tests on Windows, macOS and Linux with six workers per system. Run `uv run --no-project python tools/flaky.py --workflow stress.yml --since <sha>` to review failures and JUnit coverage for runs created on or after that commit’s date.

CI runs the unit gate on Windows, macOS and Linux for ordinary pull requests. The marked process tests and the installed-client suite run on all three systems after each merge to main. Both integration suites must pass on the release pull request's head commit.

## Not committed

- Design specs, implementation plans and verification notes (`docs/specs/`, `docs/plans/`, `docs/superpowers/`, `docs/verification/`) are temporary working documents; they stay local and are ignored.
- Legion scratch, logs, reports and worktrees go in `.legion/temp/` (ignored).

## GitHub issues

An issue the owner takes into the roadmap stays visible to the people who asked, even before the design is known.

- When an issue becomes a goal, milestone, task or backlog item, write the issue number into that item and reply on the issue with the plan in plain words, without a date.
- Label it by kind (`bug`, `enhancement`, `documentation`, `security`) and add `in progress` once its work starts, research included.
- Pull requests for it say `Refs #<n>`; the pull request that delivers it says `Closes #<n>`.
- When the work is dropped or parked, remove `in progress` and say why on the issue.
- When someone shares a setup in #251 or through the "Share your setup" form, add it as a card in `docs/setups.md`. Use neutral names, with no host, user or account names, link the card to where the setup was shared, and thank the author there. A card marked pending is replaced by the author's own story when it arrives.

## Git

- Work on a feature branch; `main` changes only through a pull request the owner approves.
- Never force-push or amend.
- Commit messages and pull request titles are conventional commit subjects (`feat: ...`, `fix(install): ...`, `docs: ...`, `chore: ...`). The squash merge uses the pull request title as the commit on `main`, and the release workflow builds the changelog from it.
- Add no `Co-Authored-By` trailer for any agent or tool, and no "Generated with" footer in pull request descriptions.
