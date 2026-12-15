# Register a local Antigravity reviewer

Preview `legion account add agy [<id>]` with closed input. Use the stock `agy` command on PATH. After approval, run the printed apply command. Each settings file allows one registration. Omitting the ID reuses it. A repeat reports a skip.

Legion homes under the same operating system login share Antigravity's sign-in (Keychain on macOS). Leave sign-in to the owner. Use personal OAuth. Login status alone cannot confirm the identity or billing plan.

Legion reserves `~/.legion/agents/<id>` in `configDir` for fingerprints and cache keys. It creates no profile and sets no configuration variable. Use `legion account rename <id> <new-id>` to change the ID while keeping the path. Use `legion account remove <id>` to forget the registration and cached reading while leaving the login intact.
