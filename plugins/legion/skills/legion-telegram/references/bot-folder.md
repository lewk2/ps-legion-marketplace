# Bot folder

Legion clears inherited channel state variables and token overrides before starting an account program. For an admitted Telegram channel, it sets `TELEGRAM_STATE_DIR` to `<session home>/.legion/channels/telegram/<channel id>` using `channel.json`. Console-only sessions, direct runs, members, probes and message nudges use the empty `<session home>/.legion/channels/telegram/.none` folder. Keep that folder empty.

Follow the [connection steps](connect.md) to prepare the folder, pair and relaunch. Use real folders and files for channel state.

Before starting a connected session, Legion checks for the folder's `.env` and any live receiver. If the token file is missing, have the owner restore the same bot's token privately. If a receiver is live, close it or remove the named PID file if no receiver runs. An admitted launch checks the bot's default and approved-chat menus and prints a warning if it cannot update them.

`legion status` flags token files in tool-default channel folders. A session outside Legion can use that token and take messages meant for the Guardian. Only the owner may move the token into the Guardian's channel folder or delete the extra file.

`legion channel check --kind telegram --account <id>...` also prints `<channel>  bot folder: ready` or reports a missing token and how to set up the bot. It checks each Telegram row using the first requested account with a Telegram bot folder in the descriptor. It checks for the token file without opening it.
