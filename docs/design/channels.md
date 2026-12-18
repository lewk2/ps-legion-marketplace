# Channel support by CLI

A Guardian owns a binding. The channel skill declares which tools can use that binding. The launcher checks ownership and tool support before starting a receiver. A bare launch skips unsupported bindings. An explicit request fails before launch. Status lists tool IDs for each binding, independently of account readiness.

## Files

`channel.json` names the kind and can provide a shared state folder, credential source and environment rules. Each `references/tools/<cli>.md` starts with a JSON block fenced by `~~~json` and `~~~`, followed by instructions for connecting, receiving and replying. The filename supplies the tool ID. The generator checks the references against packaged tools.

- `attach` lists literal arguments, possibly empty. A `promptSeparator` goes before the overseer prompt. A tool can specify its own `state` and readiness checks for a `command` and a `pluginFolder`. Only Telegram on Claude requires Bun.
- One reference can provide `pairing` with a menu label and setup steps. For file-backed pairing, the launcher and turn-end hook use that same tool. Teams uses its Claude reference for the menu and pairs directly in the console. Telegram requires the owner's approval in Claude and rechecks the single approved chat before saving.
- `receiverPidFile` identifies a receiver in the binding folder. Legion checks all such files before launch. Telegram and Teams set `bridge` to true for Codex. The launcher attaches all selected integrations and supervises the first. Claude uses the plugin's push delivery.
- The CLI skill’s `tool.json` supplies optional `inboxQueueArgs` for a best-effort notification independently of channel support. Legion replaces whole arguments `{session}` and `{pointer}` using the thread from the live Guardian launch. The same notification applies to ordinary inbox messages. Legion stores the message before attempting the notification.
- The session follows the reply instructions in the reference and verifies the Guardian and destination before sending.

## Telegram delivery

```mermaid
sequenceDiagram
    participant Owner
    participant Receiver
    participant Inbox
    participant Guardian
    Owner->>Receiver: Message the approved bot
    alt Claude plugin
        Receiver->>Guardian: Push approved message
    else Codex bridge
        Receiver->>Inbox: Save approved message
        opt Active thread
            Inbox-->>Guardian: Queue a pointer
        end
        Guardian->>Inbox: Read the message
    end
    Guardian->>Owner: Reply to the verified chat
```
