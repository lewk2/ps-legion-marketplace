# Setup

Preserve unrelated orchestration files, including installed skills and plugins.

If install or update skips a tool, explain the printed reason. When the skill defines a version banner, the command on PATH must identify the expected CLI and meet any minimum version. With no usable CLI and no failed accounts, Legion installs or refreshes the `legion` command. If no CLI can host a Guardian, follow any PATH instructions first. In a new terminal, preview the suggested `legion tool install --tool <id>` or follow the platform guidance. Ask before installing. After installing the CLI, run `legion install` again.

## Choose where notes live
Offer these once for a fresh setup. Put Private first and recommend it:

- **Private (default):** Orchestration notes, the handoffs and history stay on this PC in `.legion/`, with their own Git history. Nothing appears in the repo or on GitHub. To keep them on other machines, you can later push `.legion/` to a private repo.
- **Shared:** Orchestration notes are committed with the code. Teammates and other machines see them. Use this for private or team repos.

For an existing or incomplete setup, follow [storage and ignores](layout.md#storage-and-ignores) for Git evidence and when to ask the owner again.

## Create or update
1. Check the layout and gate with the owner: the mode above, which rules file is authoritative if unclear, and the one command that gates a task, if any. If no Design choice is agreed yet, ask once where the repository keeps its design, for example `DESIGN.md` or `docs/design/` (System Coherence). Offer missing Git tools through [tools.md](tools.md).
2. Run the setup script once as below; it creates missing files and commits the setup.
3. Re-read the result. Record the agreed Design path under [Repository choices](workflow-template.md#repository-choices) in `workflow.md`. In Shared mode, commit that edit to the code repository. Confirm every configured step resolves to an indexed script and `project.json` validated.
4. If the owner wants project-specific tools for container members, guide them through [reviewing, approving and trying a named container environment](contained.md).

## Setup script
For tool operations, read `skills/legion-<agent.tool>/SKILL.md` using the selected account's `agent.tool`; stop if it is missing.

One run does the whole fresh setup, `--mode shared` for the other choice (Private is the default):

```text
legion repository setup --repo <repo> [--mode shared] [--gate '<command>'] [--rules-file <file>]
```

It creates `project.json`, `workflow.md` with the rules block (Private) or the rules file block (Shared), the script index, the handoff folder, history and local docs from the templates in this folder, applies the ignore rules in [layout.md](layout.md), and commits only the setup files it wrote or left pending, plus `.gitignore` and the rules file (Private in the inner repository); the owner's other files stay out. `--gate` also writes `check-task.ps1` and its index row. Existing files stay byte-identical; a partial setup prints a `skip:` line for each one it keeps. A setup path that has both staged and unstaged changes stops setup with a one-line message; it never commits the unstaged part, and the owner's untracked files stay out. It stops before any change when a file it must edit has uncommitted edits. It validates `project.json`; a repeat prints `skip: <Mode> orchestration (already done)`.

Setup checks the packaged tools' rules files and import syntax offline. With several known files, it uses the one all others import directly. Imports in prose and list items count. Pass `--rules-file` when the choice is ambiguous or the repository uses a different file.

Each Guardian creates its own `<guardian>.md` from the [handoff template](handoff-template.md) at its first takeover. The Design choice in `workflow.md` gives the home for product specs, and the plan path gives the home for local plans. Add strategy items through the [overseer's work cycle](roadmap.md). New scratch output belongs in `.legion/temp/`. Follow [takeover.md](takeover.md) for later state commits.

For container members that need custom repository tools, follow the [container environment setup and qualification guide](contained.md).

## Dismiss orchestration
Tell the owner the dismissal plan first, including that Private loses its local history unless `.legion/` was pushed. Use only `legion dismiss [--yes]` from inside the repository. It lists the changes under `Dismiss plan:` and asks `Apply? [y/N]` (closed input means no). It removes the legion orchestration section from the rules file even when setup did not write an edits record. It reverses external edits in `.legion/configuration/repository-edits.json` and lists unrecorded legion ignore lines left in `.gitignore` or the Git exclude file. Shared file changes stay uncommitted. It removes lane worktrees under `.legion/temp/` and then `.legion/`, and prints a results table followed by `Dismissed: legion is released from this repository.` Use a Guardian session for this repository or the owner's own shell. If dismiss names any awake Guardians, ask the owner to close those sessions before retrying. The calling Guardian can stay open. Without legion it prints `skip: legion in this repository (already dismissed)`.

## Update Legion
Tell the owner “Save your work, close Legion, run `legion update` in a terminal, check its result, then run `legion` in your repository.”
