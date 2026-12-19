~~~json
{
  "attach": [],
  "receiverPidFile": "listener.pid",
  "listener": true
}
~~~

# Teams with Codex

[Pair in the console](../connect.md) and open the channel with a local subscription account. The listener queues verified messages for the channel. Call `channel` when a pointer arrives, at takeover if owner messages are pending and after each task. Read again while `more` is true and reply with [`channel_write`](../send.md).
