~~~json
{
  "attach": [
    "--channels",
    "plugin:telegram@claude-plugins-official"
  ],
  "receiverPidFile": "bot.pid",
  "pairing": {
    "label": "Pair a Telegram channel",
    "steps": [
      "Create a bot with BotFather using /newbot if you do not already have one for this channel.",
      "Save the token privately in {token_path} as TELEGRAM_BOT_TOKEN=<token from BotFather> (unquoted).",
      "In the same repository and Legion home, run {command} to open Claude for pairing.",
      "Message the bot privately and approve access in Claude with /telegram:access. Legion finishes pairing at the end of that turn."
    ]
  },
  "promptSeparator": "--",
  "command": "bun",
  "pluginFolder": "plugins/cache/claude-plugins-official/telegram"
}
~~~

# Telegram with Claude

Legion attaches the Telegram plugin to the Guardian's session. The plugin pushes approved messages directly into the session. Only the overseer may run the receiver. A second poller can take the owner's messages.

## Install and pair

Read the [Claude skill](../../../legion-claude/SKILL.md) and check [prerequisites](../install.md). With the owner's approval, install missing [Bun](https://bun.com/docs/installation) using `legion tool install --tool bun --yes`. Windows offers winget or the verified vendor installer. Never install a package manager implicitly. If uv is missing, ask before running the README bootstrap.

After approval, run `/plugin install telegram@claude-plugins-official` inside the chosen Claude account. The CLI manages [plugin](https://github.com/anthropics/claude-plugins-official/blob/main/external_plugins/telegram/README.md) updates.

Use an interactive local Claude subscription account for [pairing](../connect.md). The second launch holds `pairing.lock` until Claude exits. Follow the setup steps above. Only the owner approves access. [Telegram access commands](https://github.com/anthropics/claude-plugins-official/blob/main/external_plugins/telegram/skills/access/SKILL.md)

At turn end Legion checks that the same single chat remains approved in `allowFrom` in `access.json` before saving the binding. If several chats are approved, have the owner use `/telegram:access` to leave only the intended chat approved. This revokes access for the other chats. If Legion reports a retry, another turn will check access again.

## Receive and reply

The plugin answers `/start`, `/help` and `/status` itself. If the receiver fails to start within 60 seconds or the session stays open for three seconds after it exits, Legion warns once in the terminal and sends the warning to the connected chat. Close and reopen the session.

Follow [sending](../send.md). Inspect the connected tool definition before using `reply(chat_id, text, format, reply_to?, files?)`. Supply an explicit format. Use a message ID for replies and absolute paths for files up to 50 MB each. Images appear inline and other files arrive as documents. Use `react` for reactions. If the plugin is unavailable for the verified binding, use the [Legion sender](../send.md#legion-sender). Check returned message IDs.

For incoming audio pass `attachment_file_id` to `download_attachment` as `file_id` to obtain a local path. To send audio, include the absolute path in `files`. [Plugin tools](https://github.com/anthropics/claude-plugins-official/blob/main/external_plugins/telegram/server.ts)
