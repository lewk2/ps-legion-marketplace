~~~json
{
  "attach": [
    "--channels",
    "plugin:legion@ps-legion-marketplace"
  ],
  "receiverPidFile": "bot.pid",
  "promptSeparator": "--",
  "pairing": {
    "label": "Pair a Teams channel",
    "steps": [
      "Have the bot client ID, tenant ID and client secret ready for the private console prompts."
    ]
  }
}
~~~

# Teams with Claude

Follow the [installation guide](../install.md) for Claude's channel policy. [Pair in the console](../connect.md) and check registration before sending a DM. The Legion plugin delivers verified messages to Claude. Use the [reply tool](../send.md) in the same session.
