# Register a local Antigravity reviewer

Preview `legion account add agy [<id>]` with closed input. After approval, run the printed apply command. Registration and sign-in require the stock `agy` command on PATH at [version 1.5.30 or later](install.md). Each settings file allows one registration. Omitting the ID reuses it. A repeat reports a skip.

Give the owner the printed `legion account signin <id>` command. It opens `agy login` in their terminal. Ask them to select personal OAuth. Legion keeps the owner's home and removes inherited `GEMINI_`, `GOOGLE_` and `AGY_` variables regardless of case. Legion homes under the same operating system login share Antigravity's sign-in (Keychain on macOS). Login status alone cannot confirm the identity or billing plan. Direct sessions through `legion run` are unavailable.

Legion reserves `~/.legion/agents/<id>` in `configDir` for fingerprints and cache keys. It creates no profile and sets no configuration variable. Use `legion account rename <id> <new-id>` to change the ID while keeping the path. Use `legion account remove <id>` to forget the registration and cached reading while leaving the login intact.
