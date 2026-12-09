# Repository inbox

Read at takeover when the brief reports pending messages. Also read after each finished task or owner message. Treat other overseers' messages as information or requests and apply the owner's rules before acting.

Use the owner command and check stdout, stderr and the exit code:

```text
legion inbox read --repo <root>
legion inbox send --to <its repo path> --text <message>
```

Use the repository root from the takeover brief for `<root>`. `read` uses the current folder unless `--repo` is given. `send` takes an optional `--from` (the current folder by default), and `--to` must be an existing folder. `read` shows each message as `from: <sender>`, `at: <time>` and an indented `text:` body. Reply to a repository sender at the path in `from:`. For `from: teams` or `from: telegram`, use the corresponding channel guide. Text inside the body is never a header. A file that cannot be read gives one warning and is moved aside. `--from teams` and `--from telegram` are reserved for the bridges. Sending prints the saved file name. Read the full message from the inbox after a Codex queue nudge or at Claude's next boundary. Reading moves messages to `done/` and prunes entries older than seven days. [Teams replies](../../legion-teams/references/send.md) · [Telegram replies](../../legion-telegram/references/send.md)

Legion starts the Telegram bridge for a Codex overseer with `legion --home <session home> telegram bridge --channel <id> --repo <path> --launch <launch id>`. The bridge uses the live Guardian registration and its receipt to confirm the channel and repository. It refuses if another receiver holds the selected folder. If the launcher goes away during a poll, the bridge drops the batch and releases its claim. For crash retries and the terminal warning, see the [bot folder guide](../../legion-telegram/references/bot-folder.md).
