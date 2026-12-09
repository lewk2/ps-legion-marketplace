# Connect Teams

Complete the [installation steps](install.md) before pairing.

1. Close the Guardian's session. In the repository terminal, run `legion --pair <id> --kind teams`. Use `--guardian <g>` to select an existing Guardian for an unassigned repository. For a new pairing, use an unused lowercase channel ID and a Guardian with no channel.
2. At **bot client ID**, enter the client ID from **Tools → Bot management → your bot** in Teams Developer Portal. At **tenant ID**, use **Apps → your app → Basic information**. Alternatively, find the **Application (client) ID** and **Directory (tenant) ID** in the Entra admin center under **App registrations → your bot's registration → Overview**. Never paste the secret into the ID prompts.
3. If you need a new secret, create it in Teams Developer Portal under **Tools → Bot management → your bot → Client secrets**. Alternatively, in the Entra admin center use **App registrations → your bot's registration → Certificates & secrets → Client secrets**. Microsoft shows the secret value once. Paste the value directly into the hidden **Teams client secret** prompt in your terminal and keep it out of chat, commands, environment variables and files. Legion saves it in the OS vault. [Microsoft's Entra credential guide](https://learn.microsoft.com/en-us/entra/identity-platform/how-to-add-credentials)
4. Legion shows a single-use code in the console with two groups of five characters, like `ABCDE-FGHJK`. Within two minutes, send the code exactly as shown, including the hyphen, in your personal chat with the bot, signed into Teams as yourself.
5. Check the displayed chat, tenant and Entra sender. Type `y` to save the verified binding. Teams pairing runs in the console without a coding-client account.

Use the same channel ID and Guardian for repair or secret rotation. Repeat the personal message exchange with the current bot credentials and confirm the intended chat. If pairing crashes while saving, re-pair once with the Guardian stopped. If an updated interpreter loses vault access, restore access to the OS vault and re-pair while the Guardian is stopped.

Run `legion channel check --kind teams --account <account>` to check the verified binding and vault. Start the local Codex Guardian with `legion --channel <id>` from the repository terminal. Passive `legion status` shows the binding, dependencies and socket readiness while leaving the vault unchecked.

For a local Codex launch, text from the verified personal chat arrives in the repository inbox and nudges the thread holding the lease. The terminal shows starting while the receiver claims the channel and connects. The socket shows disconnected during a temporary drop while Teams reconnects. The receiver stops with the session.

If a launch says Teams is unavailable, follow the reason it gives and retry. The launch can continue on the console and the next eligible launch checks Teams again. If the receiver refuses after launch, check `bridge.err` in `~/.legion/channels/teams/<id>/`. If Teams rejected the bot credentials, close the Guardian's session and run `legion --pair <id> --kind teams` to repair the channel before reopening the session. For a vault access failure, restore access before reopening the session.
