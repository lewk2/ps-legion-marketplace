# Reply in Teams

In Claude, acknowledge and answer incoming Teams channel events. In Codex, read the Guardian's messages with `inbox`. A message with `from: teams` came from the verified personal chat.

From the active Claude or Codex Guardian, reply with `channel_write` using `action: send` and `text`. Legion selects the verified chat from the launch. The shell form is

```sh
legion mcp channel_write -p action send -p text "Hello from your Guardian."
```

When the first line gives a numeric `teams message_id`, pass that ID as `reply_to` to quote the DM or as `message` with `action: react` and an `emoji` such as 👍. The inbox record's `id` belongs to Legion. Teams accepts text or Markdown and no files.

The tool returns the sent activity ID after Teams confirms. You can send before the first DM. If delivery fails or is unconfirmed, report it in the console and leave any resend to the owner.
