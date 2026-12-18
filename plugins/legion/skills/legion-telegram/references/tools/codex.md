~~~json
{
  "attach": [],
  "receiverPidFile": "bridge.pid",
  "bridge": true
}
~~~

# Telegram with Codex

For a connected launch, check [bot folder readiness](../bot-folder.md) for a bot already paired through the [pairing account](../connect.md). Codex needs no channel plugin and cannot pair a bot. Close any session polling this bot before launching.

Legion starts the Telegram bridge to save approved messages in the Guardian's inbox. If the previous overseer is still polling the same bot, the new bridge receives messages after the previous poller stops. If the terminal reports that the bridge stopped, close and reopen the session.

A queued pointer can appear in the active Codex thread after the bridge saves a message. Follow [legion-overseer](../../../legion-overseer/SKILL.md) for the inbox and [legion-codex](../../../legion-codex/SKILL.md) for how its session stays responsive. Send channel replies through the verified binding below.

The inbox receives text and captions only, with no audio or attachment IDs.

Use the [Legion sender](../send.md#legion-sender) for the verified binding and check the returned message IDs. Send audio as a document with `--file` and the absolute audio file path.
