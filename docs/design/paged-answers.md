# Paged answers

Legion pages long text or lists and returns batches for reads that mark messages read.

## Why pages

An agent reads a tool answer into its context, and agent clients cut or
refuse answers above their own output limits. Those limits differ by
client and change between versions. If Legion keeps every answer below one
budget it controls, a reader gets the whole answer in every client and
Legion need not check each client's limit.

## The budget

Legion measures a page in characters and counts two characters for each
token.

- An MCP call defaults to 20,000 tokens, which is 40,000 characters,
  because a model's context is limited.
- The shell bridge `legion mcp` defaults to the whole answer, because
  scripts and integrations read JSON and have no context limit.
- An explicit `max_tokens` overrides either default. The smallest positive
  budget is 1,000 tokens (2,000 characters). Legion rounds smaller positive
  values up to that minimum.
- `max_tokens: 0` returns the whole answer.

## The answer

Legion renders the whole answer once from one snapshot. Goals, backlog,
activity and status render indented JSON.
If the answer fits on one page, the tool returns its usual
[`data`](commands.md#the-answer).

For a longer answer, Legion splits the text only between lines. A line
longer than the budget gets a page of its own. Only `data.text` counts
toward the budget. Joining the pages' text in order gives the exact
rendered answer, including line breaks.

Each page has these fields in `data`.

| Field | Holds |
| --- | --- |
| `text` | This page's part of the rendered answer |
| `page` | This page's number, starting at 1 |
| `pages` | The number of pages in this version of the answer |
| `tag` | A hash of the complete rendered answer |
| `next` | A plain instruction for reading the next page, naming the tool, `page` and `tag`. Empty on the last page |

Legion keeps the rendered answer under its tag for ten minutes so every
page comes from the same snapshot as sources change. Each paged call removes
expired snapshots. Strategy answers retain their [per-file tags](coordination.md#tags)
inside the rendered JSON.
Context and takeover continuations check the Guardian receipt before loading the saved
rendering for that launch.

## Reading every page

```mermaid
sequenceDiagram
    participant Reader
    participant Tool as Read tool
    Reader->>Tool: page 1
    Tool->>Tool: Render once, hash and keep under tag A
    Tool-->>Reader: text, page 1 of 2, tag A, next
    Note over Tool: The source changes
    Reader->>Tool: page 2, tag A
    alt Answer A is still available
        Tool-->>Reader: text, page 2 of 2, tag A, next empty
    else Answer A has expired
        Tool-->>Reader: Read again from page 1
    end
```

Page 1 needs no tag and is the default when the reader omits `page`.
The reader follows `next` with the same tag, arguments and budget until the last page.
If the budget changes or the saved answer is unavailable, Legion tells
the reader to read again from page 1.

A whole context answer or its last page completes the read for that launch.
Completion records the tag of the full text the reader received. For a paged
answer this is the tag shared by every page of the saved snapshot.

## Where it applies

The [tools](commands.md#tools-by-noun) that page their answers are
`context`, `goals`, `backlog`, `activity` and both `status` views. Activity continuations use the same `since` log cursor and the snapshot `tag` from page 1.

`inbox` returns a batch with `more`. Call it again while `more` is true.
It uses the same character budget and includes the first message even if
it exceeds that budget.

The takeover brief returns up to 50 items per list with `partial` and
`full_read` and previews each file up to 16 KiB. The `dispatch` tool's `progress` action returns the
last 64 KiB of member output.

## Adding a paged tool

A read tool whose text or list can grow accepts optional `page`, `tag` and
`max_tokens`. A text tool supplies its text directly. A read that marks
messages read, such as `inbox`, accepts only `max_tokens` and returns a
batch with `more`. It marks only the returned messages read.

Its own design and the tool table in [AI.md](../../AI.md#mcp-tools) name
the tool's result fields; the paging fields and their meaning stay here.
