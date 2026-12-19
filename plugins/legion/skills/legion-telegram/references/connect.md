# Connection

Use a separate bot for each channel. Only the owner enters the token and approves access. Never ask for, read, print, store or forward tokens, pairing codes or credential files. Check [pairing eligibility and prerequisites](install.md#supported-accounts) before closing the session and explain the sequence to the owner in plain words.

1. Close the Guardian's running session. From the repository's terminal, run `legion --guardian <g> --pair <id>` with an unbound lowercase channel ID. The Guardian must have no Telegram binding. Use `--account <account>` to choose an eligible pairing account and put `--home <session home>` before the launch options for an alternate home. If fast start offers `Pair a Telegram channel`, choose it, then pick an available ID or `Create a new channel`. Bound channels are marked `(occupied by <Guardian name>)`.
2. If Legion asks for the token, have the owner save it privately in the file Legion names, then repeat the pairing command in the same repository and Legion home, including `--home <session home>` if used on the first run. In the pairing session, ask the owner to message the bot privately and approve access using the pairing adapter's instructions. Legion finishes pairing at turn end and tells the owner when to relaunch.
3. When Legion confirms pairing, close the session and launch with `--channel <id>` on a supported account. Legion checks the command menu on connected launches and starts the session even if the menu check reports a warning.

To bind an already verified Telegram chat, use `legion channel add --id <id> --kind telegram --target <chat> --guardian <guardian>`. Before removing a binding with `legion --home <session home> channel remove --id <id>`, close the Guardian's session. Keep existing destination data.
