# Commands and answers

The answer format, shell bridge, JSON reads and [tools by noun](#tools-by-noun)
are available. [AI.md](../../AI.md) holds their contracts. Channels and
command forms are planned. [Owner commands](#owner-commands) describes the
short list a person types and the one look every command shares.

## Why one shape

A script that lists goals and checks account limits needs to know whether
each call worked before it can use the result. A list can be empty, a
successful call can carry a warning, and a failed call needs a reason.

The design gives scripts one way to read all three cases. It also gives a
shell without an MCP client access to every Legion MCP tool. The tools
define the operations, their arguments and their results. The shell bridge
uses those definitions so a new tool is available through both routes.

## The answer

In JSON mode, Legion writes exactly one object to standard output on
success or failure. Progress goes to standard error, so a script can read
the entire output as JSON. Every answer has all four fields.
If Legion cannot parse the command line, it prints usage text on standard
error and exits 2, so scripts can detect usage errors even without JSON.

```json
{"ok":true,"data":[],"warnings":[],"error":null}
```

```json
{
  "ok": false,
  "data": null,
  "warnings": [],
  "error": {
    "code": "refused",
    "message": "The Legion bridge refuses member sessions"
  }
}
```

- `ok` says whether the operation succeeded, so a reader checks it first.
- `data` holds the result. An empty list `[]`, empty object `{}` or empty
  string `""` is a value. `data` is `null` when there is no result,
  including on failure.
- `warnings` lists messages about the call. It is `[]` when there are none.
  A warning alone leaves `ok` true. For example, saving a note can succeed
  even if Legion warns about recording the activity.
- `error` is `null` on success. On failure, `code` is for scripts to act
  on and `message` holds plain words for the person.

| Exit | Error code | Meaning |
| --- | --- | --- |
| 0 | None | The operation succeeded. |
| 1 | `refused` | The bridge refused a member session. |
| 1 | `failed` | Any other failure, including a tool error or missing MCP dependencies. |
| 2 | `usage` | The caller needs to correct the command, tool name or arguments. |

A refusal inside a command or tool, such as a missing Guardian launch,
arrives as `failed` with the original refusal message.

`wait` prints plain text and returns 0 for done, 1 for failed, 2 for an
unknown ID or bad usage, 3 for stopped, 4 for lost and 5 for pending or overdue.

## Which commands answer in JSON

| Command after `legion` | How to request the answer |
| --- | --- |
| `status`, `limits` | Add `--json`. For `limits`, name at least one account with `--id`. |
| `goals list`, `goals show <id>`, `backlog list`, `backlog show <id>` | Add `--json`. |
| `update --check` | Add `--json` for a `data` object with `installed`, `available` and `newer`. |
| `container info`, `channel check` | Add `--json` for an array in `data` with one string per line of the usual text output, in order. |
| `account list`, `channel list` | Add `--json` for the same rows as `accounts` and `channels` in the status report. **Not built.** |
| `mcp <tool>` | Calling a tool returns JSON automatically. Help is plain text. |

For a whole response, `data` matches the MCP tool result for the same operation and inputs.
For example, `legion goals list --json` and `legion mcp goals -p action list`
put the same goal list in `data`. Field names keep their spelling and case.
Warnings that belong to a status report or takeover brief stay in
`data.warnings` so readers get the complete report.

`data` is the tool's own result, never a protocol wrapper around it, so
`status` gives the selected report object or a page, `limits` gives an
array, and dispatch gives a receipt for start, a state and message for
collect, or a string for progress and close.
When a tool runs a CLI command in turn, the caller still gets only one
answer: the command's `data` on success or its `error.message` on
failure.

## Reaching tools from a shell

```mermaid
flowchart LR
    Shell -->|legion mcp tool| Bridge["Shell bridge"]
    Bridge --> Server["Legion MCP server"]
    Client["MCP client"] --> Server
    Server --> Tool["Legion tool"]
```

The bridge runs the same MCP server in memory and learns the tool names
and input schemas from it, so each call gets the usual validation,
request context and time limits. Dispatch and takeover limit-check
progress go to standard error.

```text
legion mcp
legion mcp --help
legion mcp <tool> --help
legion mcp <tool> [-p <path> <value>]...
legion mcp <tool> --input <file|->
```

Bare `legion mcp` starts the server on standard input and output.
`legion mcp --help` lists tool names. `legion mcp <tool> --help` shows the
tool's description and input schema. Both print plain text.
Name a tool without `--help` to call it once.

### Set one value at a time

```sh
legion mcp goals -p action list -p all true
legion mcp limits -p 'accounts[0]' codex-a -p 'accounts[1]' codex-b
```

Each `-p` assigns one value in the argument object. Use dotted names for
nested fields. The root `$` is optional, so `target.kind` and `$.target.kind`
mean the same thing. Use `[0]` for the first array element. Quote a key
inside brackets to keep punctuation in its name. For example, the following
fragment sets one entry in a strategy write's tag map.

```sh
-p "tags['goals/x.json']" hp5ydxf1da
```

Assignments run in order and create missing objects and arrays. An index
can append one element at the end. Skipping an index or setting the same
field twice is a usage error. Empty paths, negative indexes, wildcards,
recursive searches (`..`), filters and slices are also usage errors.

### How values get their types

The bridge follows the tool's input schema through fields, map keys and
array items. It follows schema references and uses the non-null type of
an optional field.

- Strings and enum values keep the supplied text.
- Integers and numbers become numeric values. Booleans take `true` or `false`.
- Objects and arrays take JSON, as in `-p accounts '["codex-a"]'`.
- If the schema gives no single type, the value stays text. For example,
  `-p item.revision 3` sends `"3"` because the tool leaves that field
  untyped. To send the number `3`, supply the whole `item` as JSON or use
  `--input`.

### Supply the whole request

Use `--input args.json` to read one JSON object from a file or `--input -`
to read it from standard input. For example, this asks for all goals.

```sh
echo '{"action":"list","all":true}' | legion mcp goals --input -
```

Choose either `--input` or `-p`. Mixing them gives `usage` and exit 2.
The same applies if a value cannot be parsed as the field's type, the JSON
is invalid, the `--input` file is unreadable or the input is anything
other than one JSON object.

The bridge checks the complete object against the tool's input schema
before calling the tool. Invalid input gives the validation message with
`usage` and exit 2.

## Who may call what

The session's shell passes on its Guardian launch ID (`LEGION_LAUNCH_ID`),
Legion home (`LEGION_HOME`) and member markers (`LEGION_ROLE` and `LEGION_TASK`).
The bridge uses the same checks as MCP. A write needs a Guardian launch
receipt for the target repository. A separate terminal without that launch
cannot write, even from the same directory. Setting `--home` before `mcp`
selects a home and grants no permission.

Either member marker blocks bridge calls before home selection, argument
loading or tool validation. Bridge calls return exit 1 and `refused`.
Stdio startup and bridge help fail with a plain error.
The [member boundary](members.md) describes the access rules and their enforcement.

## Tools by noun

Each tool is named after the thing it works with. `view` selects a
status report and `action` selects what to do. `context`, `limits` and
`activity` take no action because each has one job.

| Tool | Actions and inputs |
| --- | --- |
| `status` | `view` is `overview` (default) or `takeover`, with optional `repo`. Takeover requires a Guardian launch receipt for the repository. |
| `limits` | `accounts` lists the accounts to check. |
| `context` | Takes paging inputs only and returns the calling Guardian's merged context. |
| `context_write` | `add` saves one durable line of `text` in one `scope` (`repo` by default, `global`, `team` or `knowledge`), with optional `repo` and `override`. |
| `goals`, `backlog` | `list` accepts `all`, `show` takes `id`. Both accept `repo`. |
| `goals_write`, `backlog_write` | `add`, `set`, `move`, `reorder`, `close` and, for backlog, `pick_up` take `tags` plus `item`, `repo`, `why`, `target` and `intent` as needed. |
| `activity` | `since` gives the starting tag, with optional `repo`. |
| `dispatch` | `start` takes `request`. `progress`, `collect` and `close` take `id`. Only `collect` accepts optional `abandon`. |
| `channel` | Returns the launch's channel, receiver state and a batch of unread owner messages. Marks the returned messages read. Read again while `more` is true. |
| `channel_write` | `send` takes `text` or `files` (`path`, optional `as` of `photo`, `document` or `voice`), with optional `format` (`text` or `markdown`) and `reply_to`. `react` takes `message` and `emoji`. The channel comes from the launch. |
| `inbox` | Optional `max_tokens`. Returns an unread batch for the calling Guardian and marks those messages read. |
| `inbox_write` | `send` takes nonempty `text` and exactly one of `guardian` or `repo`. The launch sets the sender. |

Client permissions work by tool name, so a noun's reads and its writes
are separate tools: `context` and `context_write`, `goals` and
`goals_write`, `backlog` and `backlog_write`, `channel` and
`channel_write`, and `inbox` and `inbox_write`. An owner can approve the
reads automatically and keep the writes on ask. `context` runs at every
session start and reread, while `context_write` changes the owner's
notes. `dispatch` is the one exception: its actions, including the
progress read, belong to one decision, whether the overseer may run
members. Approving `dispatch` automatically covers all its actions.

The `collect` action returns `data.state` (`settled`, `abandoned`,
`unreachable` or `active`) and `data.message`. The `unreachable` and
`active` states leave the reservations in place. Only an explicit
`abandon: true` gives up a result. Collection uses the placement's
operation deadlines, including up to 900 seconds for a result transfer.

### Context

The overseer reads its context with `context` at session start and on reread. Both context tools require a Guardian launch receipt for the repository. Every page is checked against the caller's launch. The answer follows the
[context precedence rules](../../DESIGN.md#context-pack).
Fixed boundaries come first, then personal Overrides, Safety defaults,
Owner notes, Guardian profile, Repository rules, State and Skills.
Repository notes and Overrides outrank their global counterparts.
The Guardian profile decides tone and message format.

A whole answer or the final page completes a read for the calling launch.
The server records the tag of the full text served and the completion time.
Saving a choice leaves the read record alone. Edits during paging make the next
stop request a reread after the reader finishes its saved answer.

The turn-end hook requests a reread when the record is missing or invalid,
the context changes or the `reread_hours` interval elapses.
Zero disables only the timer. When the context changes, the stop reason asks the
overseer to read it again and tell the owner in one line if it affects work in progress.

### Paged reads

`context`, `goals`, `backlog`, `activity` and both `status` views follow the
[paged answers](paged-answers.md) rule.
MCP calls default to 20,000 tokens per page. `legion mcp` defaults to the
whole answer. An explicit `max_tokens` overrides either default.

### Shell commands

[Owner commands](#owner-commands) lists what a person types. Only the
owner can run the hidden `forget-container` at the terminal.
It has no MCP action because only someone at the machine can confirm
that the engine is gone.

Read the takeover brief through `status` with `view=takeover` using MCP
or `legion mcp status -p view takeover` from a Guardian shell.

Read the activity log through MCP or `legion mcp activity -p since <tag>`.

Start a member with the `dispatch` tool. Use `collect` for manual
settlement. Printed recovery hints include the action and dispatch ID.

```sh
legion mcp dispatch --input start.json
legion mcp dispatch -p action progress -p id <id>
legion mcp dispatch -p action collect -p id <id>
legion mcp dispatch -p action close -p id <id>
```

Context reads and saved notes are tool calls only. If the MCP server is
unreachable, use `legion mcp <tool>` to run the same tool in memory.

```sh
legion mcp context
```

## Owner commands

People should not have to remember Legion. `legion --help` lists only the
commands a person types, in groups that match what they want to do.
Commands that skills, hooks, other machines or Legion itself call stay
callable but out of that list. Every command looks and answers the same
way, so learning one teaches the rest.

**Not built:** the list below is the intended `legion --help`. Today it
also shows `help`, `check`, `validate`, `setup`, `tool`, `wait`,
`forget-container`, `repository`, `dismiss` and `repair`.

### What a person sees

| Group | Commands | For |
| --- | --- | --- |
| Start work | `legion`, `pick`, `run` | Open the overseer, choose which account leads it, or run an account's own CLI. |
| See how things are | `status`, `limits`, `goals`, `backlog` | Everything about this machine and repository, account quota, the roadmap and parked requests. |
| Keep Legion installed | `install`, `update`, `uninstall` | Set up, refresh or remove Legion. |
| Accounts and machines | `account`, `remote`, `container` | Add, list, sign in to, rename or remove accounts; prepare SSH workers; approve container environments. |
| Talking to the overseer | `channel` | List, add, remove or check the owner's chat bindings. |
| Tools from a shell | `mcp` | Call any Legion tool, as described above. |

`--help`, `--version` and `--home` work before any command. `legion
<command> --help` explains one command, hidden or not.

`account list` and `channel list` show what `status` already knows: the
registered accounts with tool, placement and plugin version, and the
channel bindings with kind, Guardian and supported tools. They start no
CLI, open no SSH connection and read no quota or sign-in state; `limits`,
`account signin` and `channel check` do that. **Not built:** both lists.

### What is hidden and why it still exists

Hidden commands run exactly as before. Docs for people name one only where
it is the answer, such as a printed recovery hint.

| Command | Who calls it | Why it stays |
| --- | --- | --- |
| `wait` | CLI skills and the overseer while a member runs | Waiting for a member is the overseer's job. Its exit codes above are a contract. |
| `repository setup`, `dismiss` | The overseer's setup skill, at the owner's request | The owner asks in words; the skill runs the plan. |
| `repair` | The overseer, after an interrupted strategy write | Error messages print it as the fix. |
| `forget-container` | The owner at the terminal, led by the printed recovery hint | Only a person at the machine can confirm the Docker engine is gone. The name stays. |
| `tool install` | Skills, after the owner's yes | Installs helper tools such as Git, Bun and the Azure CLI. |
| `channel listen`, `_dispatch-run`, `_turn-end`, `_remote`, `_worker-apply` | The launcher, the dispatch runner, client hooks, the SSH host and the installer script | Another program spells these. They never change, so an older Legion, a cached hook or a worker on another version keeps working. |

The installer scripts keep calling `install`, `update` and `uninstall` with
`--source`, `--ref`, `--dry-run` and `--yes`, and `update` keeps `--check`
and `--json`. Those spellings do not change either.

Four commands go away because a visible one covers them. **Not built.**

| Gone | Covered by |
| --- | --- |
| `help` | `legion --help`. |
| `validate` | `status`, which shows every problem it found with the fix. |
| `setup` | `install`, which finishes setup in the same plan. |
| `check push` | A plain Git step in the skills that commit or push. |

No program calls these four. Older Legion output and cached skills can
still mention them as words for a person or agent; after an update the new
hints and skills replace them, and an old spelling gets the usual unknown
command error with exit 2.

Public hints point to a command the owner types. A missing coding CLI
points to `legion account add <tool>`, which offers to install it. A
missing helper tool is named in plain words with "open `legion` and ask to
install it"; the skill then previews the hidden `tool install` and runs it
after the owner's yes. **Not built:** today these hints print
`legion tool install --tool <id>`.

### One look

| Rule | Example |
| --- | --- |
| Results go to standard output. Progress, warnings and errors go to standard error, in text and JSON mode alike. | `Checking limits for codex-a...` |
| A list is a section name on its own line, then rows indented two spaces with columns aligned. | See below. |
| An empty list says so and names the next step. | `No accounts yet. Add one: legion account add <tool>` |
| A step already done is skipped in the same words everywhere. | `skip: channel my-telegram (already done)` |
| A problem names what is wrong, then one fix. | `Guardian guardian-b has no profile.md. Fix: run legion install.` |
| Anything that takes more than a few seconds shows each step and ends with one plain result line. | `Install completed.` |
| An error is one line, then the exit code says it failed. | `Error: account codex-z does not exist.` |

**Not built:** today some progress goes to standard output in text mode,
lists use single spaces, and error lines have no common prefix.

```text
$ legion status
accounts
  codex-a   codex   local      ~/.codex-a  legion 0.48.1
  claude-b  claude  container  login file present
channels
  my-telegram  telegram  guardian-a  supports: claude, codex
guardians
  guardian-a  asleep
knowledge: on
repo private   newest tag: none   handoff: yes
problems
  Guardian guardian-b has no profile.md. Fix: run legion install.
1 problem found.
```

```text
$ legion account list
accounts
  codex-a   codex   local      legion 0.48.1
  claude-b  claude  container  login file present
  codex-w   codex   ssh        worker build-box
```

```text
$ legion install
Install plan:
  Source: stable release
  Install the legion plugin for codex in ~/.codex
  Create notes.md
  Add the uv tool folder to your PATH
Apply? [y/N]
y
...
Install completed.
```

### Questions and approvals

A command that changes the machine shows one plan and asks one question,
`Apply? [y/N]`. Only `y` or `yes` approves; closed input, an empty line or
anything else changes nothing and prints `Nothing changed. Run again with
--yes to apply.` (`-Yes` from the PowerShell installer). `--yes` approves
without asking and `--dry-run` shows the plan only. Running a command
again is safe: finished steps print `skip:` and change nothing.

Other questions exist only where a person must choose: the account picker
of `legion` and `pick`, and whether `uninstall --purge` also deletes the
knowledge hub. A member gets no question; Legion refuses it first.

### Install finishes setup

`install` is the one way to set Legion up and to repair it. Its plan covers
the plugin for each eligible CLI and each registered local account, the
first settings and notes when missing, the knowledge choice
(`--knowledge` or `--no-knowledge`), the `legion` command and its PATH
entry, and the home's version record. One plan, one yes, safe to run again.

The bare launcher and text `status` keep finishing the steps that need no
yes, such as restoring missing notes, then say `Some steps need approval.
Run legion install.` when more remains. **Not built:** today `setup` holds
this plan and `install` covers only the plugins and the command.

### Status shows problems

`status` checks everything `validate` checks: the settings file and what it
refers to, each Guardian's folder and profile, the Guardians that channels
name, and this repository's project file. Each problem is one plain line
with its fix, and the last line says how many were found. A problem never
quotes a value from the settings file, so a mistyped token cannot leak.

A script runs `legion status --json` and reads `data.problems`: a list of
`{"problem": ..., "fix": ...}` objects, empty when everything is valid.
`data.warnings` keeps things worth knowing that do not make setup invalid,
such as a stray bot token file. `status` exits 0 whenever it could build
the report, problems or not, because the call itself worked. **Not built:**
`problems` and the checks status does not yet run.

### Push and author check in skills

The skills that commit or push run a plain Git step before publishing:
compare every commit author in `<base>..HEAD` with `git config user.email`,
look for `Co-Authored-By` trailers with Git's own trailer reading, and
search the commits and the pull request body for a `Generated with`
footer. Git runs the same way in every shell, so the step needs no Legion
command and a member reaches no Legion command at all. The exact commands
live in the skills' references. **Not built:** today the skills run
`legion check push`.

The agent reads Git's output and judges it; no program compares the
addresses or stops a push. A repository that needs a hard stop adds a check
to its own CI.

### JSON and exit codes

`--json` exists only on reads; it gives [the answer](#the-answer). Commands
that change things print text only. Every command uses the same exit codes.

| Exit | Meaning |
| --- | --- |
| 0 | Done, nothing to do, or the owner declined the plan. `status` with problems is still 0. |
| 1 | Failed, including any failed plan step. The last line or `error.message` says why. |
| 2 | The command line was wrong. Usage goes to standard error. |

`wait` keeps its own codes, listed under [the answer](#the-answer).

### When something goes wrong

| Case | What happens |
| --- | --- |
| A plan step fails | Later steps run unless the failed one stops the plan. A `Results:` table shows each step, the last line is `<Plan> failed.` and the exit is 1. Run the command again to finish. |
| Settings are missing, unreadable or invalid | `status` shows it as a problem with the fix. Other commands stop with the same line and exit 1. |
| A tool is missing | The line names the tool and the owner command or request that installs it. |
| A member calls a command | Legion refuses it before reading anything, except the hook, the runner and `mcp`, which keeps its own refusal. |
| JSON was asked for | Failure is still one answer object on standard output. |

### Adding a command

1. Decide who types it. A person: add it to a group above and give it a
   one-line help. A skill, hook or program: mark it hidden and add it to
   the hidden table with its caller.
2. Prefer a new subcommand under an existing noun to a new top-level word.
3. Changes go through one plan with one yes, safe to run again. Reads may
   add `--json` and return the same data as the matching MCP tool.
4. Use the shared plan, list and answer output so the command looks like
   the rest.
5. Update [AI.md](../../AI.md) and `docs/reference.md` in the same pull
   request. Never rename a spelling another program calls.

## Channels and command forms

`channel` and `channel_write` find the channel from the live Guardian launch.
`inbox` and `inbox_write` use the same launch check for Guardian messages.
[Channels and Guardian messages](channels.md) holds the design.
