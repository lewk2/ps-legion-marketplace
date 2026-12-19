# Task inputs and checks

The member role is `LEGION_ROLE=member`. Read the staged prompt named by `LEGION_TASK` for the owned files, output and stop points. For `LEGION_PRIVATE_CHECKOUT=1`, use [Private checkout members](#private-checkout-members).

Resolve checkout paths in the brief from the checkout root. When the brief names attachments, read them by basename from the supplied `LEGION_INBOX` directory, which can be outside the checkout. Treat the copies as read-only and report any missing input. On a resume, use the attachments supplied with the current brief.

For strategy and other host records, use the attached whole JSON dumps. The brief names each file by inbox basename. Read it from `LEGION_INBOX`. If essential evidence is missing, stop the affected work and state in the report exactly what the overseer must supply. Leave MCP configuration unchanged.

## Private checkout members

Read the brief at the path in `LEGION_TASK`. The run folder holds the brief, the `repo/` checkout and the `out/` directory. In a container it is `/work/runs/<token>/`. On the host it is `<home>/.legion/run/local/<token>/`, and on an SSH worker `<worker home>/.legion/run/remote/<token>/`. For a run with attachments, `LEGION_INBOX` points to the read-only inbox beside `repo/`. The staged brief opens with the context pack: the fixed boundaries, safety defaults and the skills to load. It is the same for every placement and holds no owner notes, repository text or host path. The task and the rules come from the brief and the repository's own files. After the pack, follow the report instruction (`## Member report`).

The checkout starts with one Git commit. Git log and blame can only see that commit and any commits you add during the run. Report any missing history or other input you need from the overseer.

For a changed build, commit on the checkout's current branch, `legion-result`. Never create or switch branches. Legion applies that branch after the build's writers stop; any other local branch with new commits arrives in the overseer's repository as a kept ref. Legion refuses to import changes under `.legion/`, new paths ignored by the host worktree, or changes to paths with `~` followed by a digit in any component.

A review starts at the requested commit. Write its findings or evidence into the report, which Legion collects with any report fallback.

For a container placement, Legion starts a fresh container from the admitted image and removes it after settling the result. The container mounts the dedicated account at `/member/account`. Other runs on that account may share the folder.

## Machine and folder safeguards

- Read installed skills and plugin files in place, including those under the current account.
- Replace external tools in tests with the repository's fakes. Point every tool configuration environment variable at a temporary home.
- End a process only by the PID your own test started. Never stop processes by name.
- Never download or install an SDK, runtime, package manager, or tool, including a portable copy inside the repo. Do not fetch a replacement or change the machine setup to make a check pass.
- If a required tool is missing or the wrong version, stop the task and report the tool, required version, observed version or absence, and blocked check. Do not install it yourself; the overseer asks the owner how to proceed.
- Keep task file access, edits, and reports inside the assigned repository or worktree and within the assigned scope, except when writing to the report destination named in the staged brief. The attachment rule under [Task inputs and checks](#task-inputs-and-checks) also applies. Keep all scratch files, including temporary test homes, logs, and check output, under `.legion/temp/`. Use allowed installed tools in place and leave these locations unchanged. If other task inputs are outside the worktree or a check needs to write elsewhere, stop and report it. The overseer must supply the inputs or resolve the check before another run.
- Commit only locally with the repository's normal Git identity. Never set a name or email or use an isolated `HOME` for a task commit. Never add an attribution trailer. Never push through any command or service, and never amend, rebase, or rewrite commits.

Every member runs in a private checkout. In Private mode members receive no `.legion/` files. In Shared mode the tracked `.legion/` files come with the commit. In both modes the indexed gate scripts stay with the overseer, who runs them on the host. Member checks are tracked repository commands (for example `tools/check.py`). Follow [Task flow](../SKILL.md#task-flow) for which checks to run. If a script or rule needs changing, stop and report it; the overseer makes that change through the main tree.

Use `legion check push --repo . --base <ref>` to check commit attribution in your assigned checkout. Before committing, inspect `git diff --check` and the changed-file list against task scope. Record exact commands and results in the member report using [report-format.md](report-format.md).
