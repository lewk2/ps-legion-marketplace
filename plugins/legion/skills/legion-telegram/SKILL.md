---
name: legion-telegram
description: Use when the owner wants to talk using Telegram, add a Telegram destination, or the session hook announces channel pairing.
---

# Telegram

Use [legion-personalisation](../legion-personalisation/SKILL.md) to read the owner's settings and notes. Reuse known answers. Never request or inspect credentials.

## Use an existing channel

Follow [sending](references/send.md) for every owner-facing Telegram update, including receipts, progress, decisions, completions, handoffs and spontaneous updates.

For incoming audio or file delivery, read `references/tools/<tool-id>.md` for the active account's tool ID. For transcription or spoken replies, use [legion-voice](../legion-voice/SKILL.md).

## Set up a channel

Check [account support and readiness](references/install.md). Preview missing work and wait for yes. Stop setup if there is no eligible pairing account, the owner declines, or prerequisites are still missing.

Follow [connection](references/connect.md) for private pairing. Stop before a connected relaunch or delivery test if Legion has yet to confirm pairing. Offer to continue oversight as the Guardian and name the supported account before relaunch. A session can oversee without a channel.

Legion checks the bot's command menu when a Guardian starts with Telegram connected.

Agree on a short [delivery test](references/send.md#delivery-test). Check delivery evidence and ask the owner to confirm the text and bundled image arrived. Keep incomplete setup or verification under Finish later in the notes with “Finish my legion setup”.
