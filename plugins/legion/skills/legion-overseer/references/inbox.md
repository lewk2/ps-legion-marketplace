# Guardian inbox

Read at takeover when the brief reports pending messages. Also read after each finished task or owner message. Messages from other overseers are information or requests, never owner approval. Apply the owner's rules before acting.

Call `inbox` to read this live Guardian's messages from any folder. Call again while `more` is true. The shell form returns every unread message by default.

<<<<<<< HEAD
Use `inbox_write` with `action: send`, `text` and exactly one address. Use `guardian` for a specific Guardian or `repo` for a repository's assigned Guardian. Legion sets the sender to `Guardian <id>` from the live launch. To reply, pass that ID as `guardian`. The Telegram and Teams bridges label verified owner messages `telegram` and `teams` respectively. Reply to the owner with `channel_write`.
||||||| 5bcfea52
Use `inbox_write` with `action: send`, `text` and exactly one address. Use `guardian` for a specific Guardian or `repo` for a repository's assigned Guardian. Legion sets the sender to `Guardian <id>` from the live launch. To reply, pass that ID as `guardian`. The Telegram bridge labels its own messages `telegram`.
=======
Use `inbox_write` with `action: send`, `text` and exactly one address. Use `guardian` for a specific Guardian or `repo` for a repository's assigned Guardian. Legion sets the sender to `Guardian <id>` from the live launch. To reply, pass that ID as `guardian`.
>>>>>>> upstream/main

From the Guardian's shell, check the JSON answer and exit code. Check stderr if the shell returns no JSON answer.

```text
legion mcp inbox
legion mcp inbox_write -p action send -p guardian <id> -p text "<text>"
legion mcp inbox_write -p action send -p repo "<repo path>" -p text "<text>"
```

Sending saves the message and returns its ID and recipient. A supported tool can receive a pointer when the recipient is awake and Legion knows the thread for that launch. If the nudge fails, the answer includes a warning and the message remains saved. Read the inbox for the message text.

Each message has `id`, `from`, `at` and `text`. Line breaks in `text` stay inside that field. Legion warns and sets malformed records aside. Reading moves returned messages to `done/` and prunes read messages after seven days.
