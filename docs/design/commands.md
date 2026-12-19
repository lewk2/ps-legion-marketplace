# Commands and answers

The answer format, shell bridge, JSON reads and [tools by noun](#tools-by-noun)
are available. [AI.md](../../AI.md) holds their contracts. Channels and
command forms are planned.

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
| `channel_write` | `send` takes `text` or `files` (`path`, optional `as`), with optional `format` (`text` or `markdown`) and `reply_to`. `react` takes `message` and `emoji`. The channel comes from the launch. |
| `inbox` | Optional `max_tokens`. Returns an unread batch for the calling Guardian and marks those messages read. |
| `inbox_write` | `send` takes nonempty `text` and exactly one of `guardian` or `repo`. The launch sets the sender. |

Client permissions work by tool name, so a noun's reads and its writes
are separate tools: `context` and `context_write`, `goals` and
`goals_write`, `backlog` and `backlog_write`, and `inbox` and
`inbox_write`. An owner can approve the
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

Owners use `status`, `limits`, `goals`, `backlog`, `wait` and the bootstrap
commands. Only the owner can run `forget-container` at the terminal.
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

## Channels and command forms

`channel_write`, `inbox` and `inbox_write` find the Guardian's channel or
inbox from the live launch, for every channel kind.

**Not built:** `channel`, which reads the channel the same way.
[Channels and Guardian messages](channels.md) holds the design.
