# Channels and Guardian messages

The owner talks to each Guardian through a channel such as Telegram, and
Guardians leave messages for each other. One set of Legion tools carries
both, for every channel kind and every CLI that has a channel.

## Intent

- **The caller names no channel and no chat.** Legion finds the channel from
  the launch: launch, Guardian, the channel it admitted, the kind, the
  provider. A session cannot send to a chat the owner did not bind.
- **Two nouns, because authority differs.** `channel` carries the owner's
  words, which carry the owner's authority. `inbox` carries a Guardian's
  words, which never approve anything.
- **Reads apart from writes.** The owner can allow reading and keep
  sending on ask, as for goals and backlog.
- **Same short forms for everyone.** Skills call the MCP tools. A shell
  without MCP calls the same tools through `legion mcp`.

## The tools

| Tool | What it does |
| --- | --- |
| `channel` | Returns the launch's channel (ID, kind, whether its receiver runs) and a batch of unread owner messages, then marks the returned messages read. Call again while `more` is true. |
| `channel_write` | `action` is `send` (`text`, optional `format`, `reply_to` and `files`) or `react` (`message`, `emoji`). Returns the sent message IDs. |
| `inbox` | Returns an oldest-first batch of the calling Guardian's unread messages and marks the returned messages read. Call again while `more` is true. |
| `inbox_write` | `action` is `send`, with nonempty `text` and exactly one of `guardian` or `repo`. Returns the message ID and recipient Guardian. |

From a session's shell the same calls read:

```sh
legion mcp channel
legion mcp channel_write -p action send -p text "Tests pass. Merge?"
legion mcp channel_write -p action react -p message 812 -p emoji "👍"
legion mcp inbox
legion mcp inbox_write -p action send -p guardian guardian-b -p text "Release is out"
```

Four tools rather than one `channel` and one `inbox` tool with actions.
Client permissions work by tool name. With one tool, allowing the read
also allows a message to the owner's phone or into another Guardian's
work. Both are outward-facing, so they stay on ask while reads run
freely. `dispatch` keeps its exception because all its actions belong to
one decision. Reading your own messages and speaking to someone are two
decisions. The cost is four tool names in every session's tool list.

The bot's command menu is not an action. The launcher sets it for each
connected launch from one Legion list of owner commands, rendered per kind.

## How a message comes in

```mermaid
flowchart LR
    Owner -->|message, voice, file| Bot["Bot of the channel kind"]
    subgraph Claude
        Plugin["Claude channel plugin"] -->|push into the session| CG["Claude Guardian"]
    end
    subgraph Codex
        Listener["Legion listener"] -->|messages and files| Queue["Channel queue"]
        Listener -.->|wake pointer| XG["Codex Guardian"]
        XG -->|channel| Queue
    end
    Bot --> Plugin
    Bot --> Listener
    GA["Guardian A"] -->|inbox_write| Inbox["Inbox of Guardian B"]
    GB["Guardian B"] -->|inbox| Inbox
```

- **Claude Code** receives through its own channel plugin. The plugin pushes
  approved messages into the live turn and downloads attachments and voice
  on request. Legion only watches that the plugin's receiver stays alive.
- **Codex** receives through the Legion listener, which the launcher starts
  and supervises for the launch. The listener writes each approved message
  to `<home>/.legion/messages/<guardian>/<channel>/`. Each
  record uses the Telegram update ID as its filename. The listener saves
  attachments before publishing the record. It names them with the record
  stem, an index and a checked suffix. The offset advances after saving
  the batch. A wake pointer prompts the Codex Guardian to read with `channel`.
  Any launch for that Guardian and channel can read the queue. Binding the
  channel to another Guardian leaves the first Guardian's messages in its
  own queue.
- **Copilot** has no channel. A bare launch skips Copilot's bindings and an
  explicit `--channel` request fails before launch.
- **Guardian messages** go to the recipient's inbox. The recipient can be asleep when the
  message is saved. Codex gets a wake pointer for a live thread. Every
<<<<<<< HEAD
  Guardian checks its inbox at takeover and after each task. The Telegram and Teams
  bridges deliver owner text to this queue with `from: telegram` or `from: teams`.
||||||| 5bcfea52
  Guardian checks its inbox at takeover and after each task. The Telegram
  bridge delivers owner text to this queue with `from: telegram`.
=======
  Guardian checks its inbox at takeover and after each task.
>>>>>>> upstream/main

## How a reply goes out

```mermaid
sequenceDiagram
    participant Guardian as Guardian (Claude or Codex)
    participant Server as Legion MCP server
    participant Bot
    participant Owner
    Guardian->>Server: channel_write send (text, files)
    Server->>Server: launch, Guardian, channel, kind
    Server->>Server: check owner and file sizes
    Server->>Bot: send with the bot token
    Bot->>Owner: message
    Server-->>Guardian: message IDs
```

All sending goes through `channel_write`, Claude included.
Claude's Telegram plugin also offers its own reply tools; the Claude channel
reference tells the session to leave them unused. The launcher's warnings
about a stopped Telegram receiver use the same sender.

Teams accepts text and Markdown. It refuses files before sending. The
Claude push and Codex inbox include a numeric Teams activity ID when
available. Pass it as `reply_to` to quote that DM or as `message` to react.

## Rules and what they protect

| Rule | Protects |
| --- | --- |
| The server resolves the channel from the launch receipt; no tool takes a channel or chat. | A message reaches only the chat the owner bound, whatever text the session reads. |
| A call needs a live Guardian launch that owns and admitted the channel. A shell without that launch is refused. | Another terminal or another Guardian cannot speak with this Guardian's bot. |
<<<<<<< HEAD
| Owner messages arrive only through the channel (or the Claude push); Guardian messages only through the inbox. **Not built:** until the channel queue is built, the Telegram and Teams bridges save owner text in the inbox as `telegram` or `teams`. | A peer's message can never pass as the owner's approval. |
||||||| 5bcfea52
| Owner messages arrive only through the channel (or the Claude push); Guardian messages only through the inbox. **Not built:** until the channel queue is built, the Telegram bridge saves owner text in the inbox as `telegram`. | A peer's message can never pass as the owner's approval. |
=======
| Owner messages arrive only through the channel (or the Claude push); Guardian messages only through the inbox. | A peer's message can never pass as the owner's approval. |
>>>>>>> upstream/main
| The server sets the sender of an inbox message from the launch. | A Guardian cannot sign as someone else. |
| Message text is a field, never a header line. | Text cannot fake a sender or a second message. |
| Reading marks a message read; nothing unread expires. | The owner's words are not lost while a session is busy. |
| Read messages and their files are deleted after seven days. | The queue does not grow without end. |
| One receiver per bot. Launch admission refuses a bot whose receiver is alive. A receiver whose process details cannot be read counts as alive. | Two pollers would split the owner's messages between them. |

## What a message looks like

`channel` returns the channel, receiver state and a batch of messages.

```json
{
  "channel": "my-telegram",
  "kind": "telegram",
  "receiver": "running",
  "messages": [
    {
      "id": "812",
      "from": "owner-name",
      "at": "2026-12-19T08:30:00+00:00",
      "text": "Ship it after the review",
      "reply_to": null,
      "files": []
    }
  ],
  "more": false
}
```

- `id` is the kind's own message ID as text. Pass it as `reply_to` or as
  `message` in `react`.
- `files[].kind` is `voice`, `audio`, `photo`, `video` or `document`.
  `name` is the original name when supplied, with the bot token hidden.
  `size` is the byte count saved or, for a skipped file, the count announced
  with the message if supplied. A saved file has a `path`. A file Legion
  could not fetch has `skipped` with the reason. A file-only message has
  empty `text`.
- The session transcribes a voice file offline with the voice skill. A
  file in `files` of `channel_write` can ask to go `as` `voice`, `photo` or
  `document`. By default the suffix decides. Voice accepts `.ogg`, `.oga`,
  `.opus`, `.mp3` and `.m4a`.
- `format` is `text` or `markdown`. `markdown` is the kind's own markup
  (MarkdownV2 for Telegram); Legion converts nothing.

An inbox message has `id`, `from`, `at` and `text`. Both queues use the file
name for records without an `id`. Both inbox tools require a live Guardian launch.

## When something goes wrong

| Case | What happens |
| --- | --- |
| The provider cannot be reached | The listener waits and retries with growing pauses. Messages wait at the provider. `channel_write` fails with a plain message, and the session tells the owner at the console. Legion does not resend later, so an answer never arrives late and out of place. |
| The listener crashes | The launcher restarts it up to five times in ten minutes, then warns once on the console and tries once to warn the bound chat. If that send fails, the console shows the reason. A Claude receiver that stops gets the same warning without an automatic restart. Close and reopen the session. |
| The listener refuses the channel, the bot token is rejected, or another program polls the bot | The listener stops without restarting. If the same launch is still registered and no stop was requested, the launcher says why on the console and tries once to warn the bound chat. If that send fails, the console still has the warning. A normal listener exit stays silent. |
| A message stays unread | It stays in the queue. The takeover brief reports pending channel and inbox messages. |
| A queue write or file save fails, the queue is busy or the access file cannot be read | The listener keeps its offset and retries with growing pauses. A redelivered update is saved once. |
| Settings cannot be read or are invalid | At startup the listener can refuse. During polling it waits and retries with growing pauses. It keeps its offset and saves nothing from the current poll until it can prove ownership. |
| A wake pointer fails | The message is already saved; the session finds it at its next read. |
| An incoming file is too large | The message still arrives, with the file marked `skipped`. The 20 MB limit applies to the bytes received even if Telegram reports a smaller size. The session asks the owner for a smaller file or another route. |
| Downloading a file fails or takes too long | Each file has one 60-second budget for the lookup and the transfer. The remaining budget sets the network timeout when each request starts. The listener checks the clock between blocks, so a network wait already underway can end after the deadline by up to its timeout. The message still arrives with the reason the file was skipped. |
| An outgoing file is too large | `channel_write` checks every file before sending anything and refuses the call, naming the file and the kind's limit (50 MB for Telegram, 10 MB for a photo). |
| A send takes long | One 25 second budget covers all provider calls of a `channel_write`. It is checked before each call and caps each network wait, so a transfer that keeps moving can finish after it. When a request went out and no valid answer came back, the error says the message may have arrived and names the IDs already sent. This is a best-effort hint because Legion can misread an unusual proxy answer. Ask the owner before sending again. |
| An emoji the kind does not accept | `react` passes the kind's rejection back as a plain error, since the accepted set varies by chat and kind. |

A session that closes after saving a batch and before Telegram confirms its offset can receive those messages again through the Claude plugin when it reopens. A cancelled read can mark its batch read before the answer reaches the caller.

## Security

- **Token.** Only the Legion process that sends or listens reads the bot
  token, and for Claude only its plugin. No answer, message, log or error
  holds it. Every session starts with the token variable removed, and the
  queue and files live outside the folder that holds the token. Members,
  console-only sessions and probes get an empty state folder for file-backed
  credentials. Teams keeps the bot secret in the OS vault and leaves its
  state variable unset.
- **Allowed chats.** Incoming messages count only from a private chat that
  is the binding's target, with a sender still approved in the bot's allowlist
  and direct messages enabled.
  Telegram accepts string and integer IDs in the allowlist. Pairing needs
  exactly one approved chat and shows the reason if the access file cannot
  be read. Replies go only to the binding's target.
- **Member boundary.** A member reaches no channel and no inbox. The MCP
  server, the shell bridge and the `legion` command group refuse it, as the
  [member boundary](members.md) describes.
- **Outgoing files.** A session never sends a file from Legion's channel
  folders, links followed, or a file named like a channel's token file,
  wherever it lies. Each file is opened once before the first send, and the
  checked handle is the one uploaded.
- **Saved files are untrusted data.** The session reads them and never runs
  them.

## Owner commands

Setup stays with the owner: `legion channel list`, `add`, `remove` and
`check`, and pairing with `legion --guardian <g> --pair <id>`. The
launcher starts the listener through a hidden `legion channel listen`.
**Not built:** `channel list`.

## Channel skill files

Each channel kind is a skill. `channel.json` names the kind and can
provide a shared state folder, credential source and environment rules.
Each `references/tools/<cli>.md` starts with a JSON block fenced by
`~~~json` and `~~~`, followed by instructions for connecting, receiving
and replying. The filename supplies the tool ID. The generator checks the
references against packaged tools.

- `attach` lists literal arguments, possibly empty. A `promptSeparator`
  goes before the overseer prompt. A tool can specify its own `state` and
  readiness checks for a `command` and a `pluginFolder`. Only Telegram on
  Claude requires Bun.
- One reference can provide `pairing` with a menu label and setup steps.
  For file-backed pairing, the launcher and turn-end hook use that same
  tool. Telegram requires the owner's approval in Claude and rechecks the
  single approved chat before saving. Teams uses its Claude reference for
  the menu and pairs in the console.
- `receiverPidFile` identifies a receiver in the binding folder. Legion
<<<<<<< HEAD
  checks all such files before launch. Telegram and Teams set `bridge` to
  true for Codex. Claude uses the plugin's push delivery.
||||||| 5bcfea52
  checks all such files before launch. Only Telegram may set `bridge` to
  true to start the Legion receiver. Claude uses the plugin's push
  delivery.
=======
  checks all such files before launch. Only Telegram may set `listener` to
  true to start the Legion receiver. Claude uses the plugin's push
  delivery.
>>>>>>> upstream/main
- The CLI skill's `tool.json` supplies optional `inboxQueueArgs` for the
  wake pointer. Legion substitutes whole arguments `{session}` and `{pointer}`
  using the thread from the live Guardian launch. Legion stores the
  message before it tries the pointer.

## Adding a kind or a CLI

- **A channel kind:** add the skill with `channel.json` and one reference
  per supported CLI, and a provider in Legion with five parts: listen
  (poll and write queue records with saved files), send, react (reporting
  the kind's own rejection), the command menu, and its size limits. Test it with the
  fixture channel. The tools and the queue stay the same.
- **A CLI:** add one `references/tools/<cli>.md` to each channel skill it
  supports. It says whether the CLI receives by its own push (with
  `attach`) or reads the queue, and the CLI skill's `tool.json` says how a
  wake pointer reaches a running session. Leave the file absent for an
  unsupported pair, as for Copilot.

## Related designs

- [Commands and answers](commands.md) for the shell bridge, the answer
  shape and tools by noun.
- [The member boundary](members.md) for who may call Legion's tools.
- [Coordination between overseers](coordination.md) for inbox storage
  between Guardians.
