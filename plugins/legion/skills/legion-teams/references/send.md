# Reply in Teams

In Claude, acknowledge and answer incoming Teams channel events. In Codex, read verified Teams messages with `channel`.

From the active Claude or Codex Guardian, reply with `channel_write` using `action: send` and `text`. Legion selects the verified chat from the launch. The shell form is

```sh
legion mcp channel_write -p action send -p text "Hello from your Guardian."
```

Use the message’s `id` in Codex or the first line’s `teams message_id` in Claude. Pass a numeric ID as `reply_to` to quote the DM or as `message` with `action: react` and an `emoji` such as 👍. Teams accepts text or Markdown and no files.

The tool returns the sent activity ID after Teams confirms. You can send before the first DM. If delivery fails or is unconfirmed, report it in the console and leave any resend to the owner.
