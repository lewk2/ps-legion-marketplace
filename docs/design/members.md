# The member boundary

Client launch options, Guardian launch ID checks and one refusal in the
`legion` command group enforce the member boundary.

## The rule

A member reaches no Legion tool. It makes no MCP call to the Legion
server and runs no `legion` command from its shell, not even to read goals
or backlog or to send a message.

The same rule applies to every member and every tool. A local member, a
member on an SSH worker and a member in a container are treated the same
way, and Claude Code, Codex and Copilot members are treated the same way.
There is no list of tools a member may use, and a new Legion tool
needs no member decision.

## Why one approach

Members on SSH workers and in containers have a private one-commit
checkout and no roadmap: the strategy state, handoff, inbox and owner
notes stay with the overseer's repository on the host. A read that works
for a local member would fail or show nothing for the others, so the
same task would behave differently depending on where it runs. One rule
for all placements keeps a brief valid everywhere and removes a choice
that every new tool would otherwise need.

## What a member gets

| Input | Holds |
| --- | --- |
| Staged brief | The member's context pack (fixed boundaries, safety defaults and the skills to load), the report destination, and the task with its plan and any owner rulings |
| Attachments | Read-only copies of files the overseer names in the dispatch, in the folder that `LEGION_INBOX` points to |
| Its checkout | The repository at the admitted commit, with the repository's own rules and design files |

When a member needs host facts such as the roadmap, the backlog or records
to check, the overseer writes JSON dumps directly from the shell and
attaches the files. Goal and backlog dumps carry the tags of individual
strategy files where available. Whole dumps, including status and
activity, carry no page tag. The filename may carry the read time.
Attachments reach members in every placement without using the overseer's
context.

The member's report goes back to the overseer, which saves any owner choice
the member quotes and makes any roadmap change. The context pack is the
same for every placement and is described in
[DESIGN.md](../../DESIGN.md#context-pack).

## How it is enforced

```mermaid
flowchart LR
    Owner <-->|asks and approves| Overseer
    Overseer -->|writes| Brief["Staged brief and attachments"]
    Brief --> Member
    Member -->|report and commits| Overseer
    Overseer --> Server["Legion MCP server"]
    Overseer --> Bridge["Shell bridge"]
    Bridge --> Server
    Member -. tool calls refused .-x Server
    Member -. refused .-x Bridge
```

Only the overseer talks to the owner and reaches Legion's tools. A member
works from its brief, attachments and checkout and answers through its report.

A member is recognised by its role marker or its task marker in the
environment, so either one alone is enough to apply the boundary.

- **Launch without the Legion server.** Claude members start with no MCP
  server. Codex members start with the Legion server disabled and Copilot
  members with it excluded, on fresh and resumed launches in every
  placement. Overseer launches keep the server.
- **Bridge.** `legion mcp` refuses member startup, help and tool calls
  before selecting a home, reading an input file or running a tool.
- **One refusal for every command.** The root `legion` group refuses a
  member with "Legion members cannot run legion commands" (the one JSON
  error object with `--json`) before Legion selects a home or reads a
  token. The bare launcher is refused too. `legion --help` and
  `legion --version` stay open.
- **Exceptions.** The turn-end hook, the runner Legion starts for the
  member, `mcp`, which keeps its own refusal, and `check push`, which the
  member skill tells a member to run. The worker entries are refused too,
  because the host starts them over a login that carries no marker.
- **What the markers are for.** They keep a member that follows its
  instructions from acting as the overseer by mistake. The placement and
  the account's own permissions limit what a process can reach.
- **Server checks.** The server checks every tool call before validating
  arguments, including calls on an existing connection.
- **No launch receipt.** Either member marker blocks issuing or using a
  Guardian launch ID, so a member can never pass as an overseer.

## Related designs

- [Commands and answers](commands.md) for the shell bridge and its answers.
- [Coordination between overseers](coordination.md) for what overseers
  share with each other.
