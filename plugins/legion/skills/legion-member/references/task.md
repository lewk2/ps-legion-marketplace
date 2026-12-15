# Task inputs and checks

Activate only when the hook declares member mode or `LEGION_ROLE=member` and `LEGION_TASK` names the prompt file. If `LEGION_TASK` is missing, do not infer member mode. Read the task at `LEGION_TASK`; it names the owned files, output, and stop points.

Resolve checkout paths in the brief from the checkout root. When the brief names attachments, read them by basename from the supplied `LEGION_INBOX` directory, which can be outside the checkout. Treat the copies as read-only and report any missing input. On a resume, use the attachments supplied with the current brief.

## Private checkout members

Read the brief at the path in `LEGION_TASK`. The run folder holds the brief, the `repo/` checkout and the `out/` directory. In a container it is `/work/runs/<token>/`. On the host it is `<home>/.legion/run/local/<token>/`, and on an SSH worker `<worker home>/.legion/run/remote/<token>/`. For a run with attachments, `LEGION_INBOX` points to the read-only inbox beside `repo/`. The staged brief opens with fixed boundaries, safety defaults and, for plugin tools, the skills to load. This pack holds no owner notes, repository text or host path. The task and the rules come from the brief and the repository's own files. Plugin members follow the report instruction (`## Member report`) after the pack. [Antigravity reviewers](../../legion-agy/references/run.md) return Markdown in their final answer.

The checkout starts with one Git commit. Git log and blame can only see that commit and any commits you add during the run. Report any missing history or other input you need from the overseer.

For a build, commit on the checkout's current branch, `legion-result`; never create or switch branches. Legion applies that branch after the build's writers stop; any other local branch with new commits arrives in the overseer's repository as a kept ref. Legion refuses to import changes under `.legion/`, new paths ignored by the host worktree, or changes to paths with `~` followed by a digit in any component. If the task needs no changes, leave the branch at the admitted commit and explain the result in your report.

A review starts at the requested commit. Write its findings or evidence into the report, which Legion collects with any report fallback.

Each run starts in a fresh container and Legion removes it after settling the result. The container mounts the dedicated account at `/member/account`. Other runs on that account may share the folder. Leave its login files and session history alone. Your run uses the admitted image for the selected account's tool. The owner approves any named environment from the host checkout. Report any missing project tools through the normal task report.

## Machine and folder safeguards

- Never start an interactive program such as a REPL, editor, or pager. Never start a real agent CLI, including `claude`, `codex`, `copilot`, and `legion`.
- Use the MCP `goals` and `backlog` tools to list or show strategy items when needed for the task. Leave strategy writes, account status and limits to the overseer.
- Read installed skills and plugin files in place, including those under the current account. Never read session history or other accounts' folders. Never read, print, or log credential files.
- Replace external tools in tests with the repository's fakes. Point every tool configuration environment variable at a temporary home.
- End a process only by the PID your own test started. Never stop processes by name.
- Never download or install an SDK, runtime, package manager, or tool, including a portable copy inside the repo. Do not fetch a replacement or change the machine setup to make a check pass.
- If a required tool is missing or the wrong version, stop the task and report the tool, required version, observed version or absence, and blocked check. Do not install it yourself; the overseer asks the owner how to proceed.
- Keep task file access, edits, and reports inside the assigned repository or worktree and within the assigned scope, except when writing to the report destination named in the staged brief. The attachment rule under [Task inputs and checks](#task-inputs-and-checks) also applies. Keep all scratch files, including temporary test homes, logs, and check output, under `.legion/temp/`. Use allowed installed tools in place and leave these locations unchanged. If other task inputs are outside the worktree or a check needs to write elsewhere, stop and report it. The overseer must supply the inputs or resolve the check before another run.
- Commit only locally with the repository's normal Git identity. Never set a name or email or use an isolated `HOME` for a task commit. Never add an attribution trailer. Never push through any command or service, and never amend, rebase, or rewrite commits.

Every member runs in a private checkout. In Private mode members receive no `.legion/` files: the indexed gate scripts stay with the overseer, who runs them on the host. Run the check command in the brief and name it in the report; it is a tracked command from the repository (for example `tools/check.py`). If a script or rule needs changing, stop and report it; the overseer makes that change through the main tree. In Shared mode the tracked `.legion/` files come with the commit.

Never edit `.legion/state/handoff.md`. The overseer runs fixed repository gates through their indexed `.legion/scripts/` scripts; members run only the tracked checks named in the brief. Before committing, inspect `git diff --check` and the changed-file list against task scope. Record exact commands and results in the member report using [report-format.md](report-format.md).
