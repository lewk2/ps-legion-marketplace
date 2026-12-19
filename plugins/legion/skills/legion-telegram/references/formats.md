# Formats

Use the tone and format in the [Guardian's profile](../../legion-personalisation/SKILL.md#identity-and-hard-rules). Default each independently: when the profile leaves the tone unspecified, use a brief businesslike tone; when it leaves the format unspecified, use `markdown`. A format the profile names stays as named. Say what happened and the actual outcome; for pending work, say what happens next. Always pass the selected format explicitly. Supported formats are `text` and `markdown`, which is Telegram's MarkdownV2. HTML is unsupported. Explain and obtain a supported choice before sending.

When using `markdown`, use short paragraphs, bullets or bold labels where they help the owner scan the update. Escape literal reserved characters outside code with a backslash: `` _ * [ ] ( ) ~ ` > # + - = | { } . ! \ ``. Escape backslash and backtick inside code, and backslash and closing parenthesis in a link URL. If the message is hard to escape, simplify the markup and keep the chosen format. Example JSON text: `"Connection test\\."`.

Keep each formatted chunk independently valid and within Telegram's 4096-character message limit. Keep test text short.
