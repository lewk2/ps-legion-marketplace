# Reply in Teams

In Claude, acknowledge and answer incoming Teams channel events with the `reply` tool, passing only `text`. The tool sends to the verified chat and quotes the latest accepted DM when available. In Codex, read the repository inbox with `legion inbox read --repo <root>` and reply with the shell command below. A message headed `from: teams` came from the verified personal chat.

From the repository of the active Claude or Codex Guardian, run `legion teams send --channel <id>` with the connected ID from the hook. Pipe the plain UTF-8 message on standard input.

```sh
printf '%s\n' 'Hello from your Guardian.' | legion teams send --channel my-teams
```

In PowerShell, set `$OutputEncoding` to UTF-8 for the text pipe.

```powershell
& {
    $OutputEncoding = [System.Text.UTF8Encoding]::new($false)
    'Hello from your Guardian.' | legion teams send --channel my-teams
}
```

Both paths report `Teams confirmed delivery.` only after Teams confirms. You can send before the first DM once the tool is ready or the shell sender is authorized. If delivery fails or is unconfirmed, report it in the console and leave any resend to the owner.
