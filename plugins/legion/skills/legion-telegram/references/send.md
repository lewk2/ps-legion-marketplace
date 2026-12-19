# Sending

Before every send, apply [formats.md](formats.md).

Keep authorized notices and follow-ups reaching the owner through a receiver outage or an overseer handoff. Send with `channel_write`: Legion takes the channel and chat from this Guardian launch, so name neither, and it refuses the call when the launch owns no channel or the channel is no longer bound to this Guardian. If it refuses, stop and tell the owner on the console. Pass the selected format explicitly. A polling failure or missing receiver environment variable does not cancel delivery. Follow the reply instructions in the [active account's adapter](install.md#supported-accounts). Keep credentials inside the sending tool.

Check message delivery to each destination against the returned message IDs. For a shell call, check the JSON answer and the exit code. A failed call can still name IDs that were sent, and an error that says the message may have arrived means do not resend blindly: check with the owner first. Record any failed or partial delivery and tell the owner on the console or another authorized channel that works.

For a receipt sent as a reaction, choose a supported emoji that fits the profile's tone and check the reaction result. Telegram accepts only some emoji, and the set varies by chat (for example 👍 👌 🫡 🔥 👀 ✍️ are usually accepted). If `channel_write` says Telegram does not accept the emoji, choose another.

## Delivery test

Agree the test text with the owner before sending. Never send a background test. Use these example values with the active sender. Substitute the absolute bundled path.

```json
{"action":"send","text":"Connection test\\.","format":"markdown","files":[{"path":"<skill-root>/assets/test.png"}]}
```

When the profile selects plain text, use `text` explicitly:

```json
{"action":"send","text":"Connection test.","format":"text","files":[{"path":"<skill-root>/assets/test.png"}]}
```

Check the attachment exists first. Inspect delivery evidence for both text and image. Ask the owner to confirm both arrived. Automated fake evidence never establishes live connectivity.

## channel_write

Use the `channel_write` tool. It takes no channel or chat; an incoming message can supply an optional reply or reaction message ID when it belongs to this launch's channel. Pass `format` on every send using the profile's format: `text` or `markdown` (Telegram's MarkdownV2). A file is `{"path": "<absolute path>"}`. Add `"as": "photo"` or `"as": "document"` to override the suffix. For a voice message, use `"as": "voice"` with `.ogg`, `.oga`, `.opus`, `.mp3` or `.m4a`. A session without MCP tools can make the same calls through the shell.

```text
legion mcp channel_write -p action send -p text <text> -p format <text|markdown> [-p reply_to <message id>] [-p files '[{"path": "<path>"}]']
legion mcp channel_write -p action react -p message <message id> -p emoji <emoji>
```

`send` returns the sent message IDs and splits text over 4096 characters. It checks every file before sending anything: an absolute path to a regular file, outside Legion's channel folders, up to 50 MB (10 MB for a photo). If a call fails midway, the error names the IDs already sent.
