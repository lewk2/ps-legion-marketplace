# Bot folder

Legion clears inherited channel state variables and token overrides before starting an account program. For an admitted Telegram channel, it sets `TELEGRAM_STATE_DIR` to `<session home>/.legion/channels/telegram/<channel id>` using `channel.json`. Console-only sessions, direct runs, members, probes and inbox nudges use the empty `<session home>/.legion/channels/telegram/.none` folder. Keep that folder empty.

A Guardian can own one Telegram channel. The first `legion --pair <id>` creates the folder and tells the owner where to save the token privately. The second opens Claude in that folder and holds its `pairing.lock` until Claude exits. At turn end, Legion reads the approved chat IDs from `allowFrom` in the folder's `access.json`. With one approved chat it checks that the approval is still current before saving the binding. Follow the [connection steps](connect.md) to approve access and relaunch. Use real folders and files for channel state.

Before starting Claude or Codex with an admitted channel, Legion checks that the folder has its `.env` and that neither `bot.pid` nor `bridge.pid` names a live receiver. If the token file is missing, the owner can restore the same bot's token privately. If a receiver is live, close it or remove the named PID file if no receiver runs. An admitted launch checks the bot's default and approved-chat menus and prints a warning if it cannot update them.

If a Codex bridge crashes, Legion retries it after five seconds, up to five restarts in any rolling ten minutes. If the retries run out, the terminal says `telegram: the bridge stopped 6 times in 10 minutes; close and reopen this session`. If the Claude receiver fails to start within 60 seconds or the session stays open for three seconds after the receiver exits, Legion warns once in the terminal and sends the warning to the connected chat. When a warning appears, close and reopen the session.

`legion status` flags token files in tool-default channel folders, such as `~/.claude/channels/telegram/.env`. A session outside Legion can use that token and take messages meant for the Guardian. Move the token into the Guardian's channel folder or delete the extra file.

`legion channel check --kind telegram --account <id>...` also prints `<channel>  bot folder: ready` or reports a missing token and how to set up the bot. It checks each Telegram row using the first requested account with a Telegram bot folder in the descriptor. It checks for the token file without opening it. A Guardian can own one channel per kind. Remove its current Telegram binding before adding another Telegram channel.

Foundry sessions are console-only.
