# Reply in Teams

Read Teams messages with `legion inbox read --repo <root>`. A message headed `from: teams` came from the verified personal chat.

From the active Codex Guardian in that repository, run `legion teams send --channel <id>` with the connected ID from the hook. Pipe the plain UTF-8 message on standard input. The command gives a usage error if standard input is a terminal.

```sh
printf '%s\n' 'Hello from Codex.' | legion teams send --channel my-teams
```

In PowerShell, set `$OutputEncoding` to UTF-8 for the text pipe.

```powershell
& {
    $OutputEncoding = [System.Text.UTF8Encoding]::new($false)
    'Hello from Codex.' | legion teams send --channel my-teams
}
```

The command uses the verified personal chat and succeeds only after Teams confirms. You can send before a new DM arrives. If delivery fails, report it in the console.
