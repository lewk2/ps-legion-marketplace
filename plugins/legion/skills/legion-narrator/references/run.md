# Watch a repository

From the host repository root, run the installed skill with Python 3.12. Replace `<skill>` with the installed Narrator folder.

```sh
uv run --no-project --python 3.12 <skill>/watch.py
```

Open the printed loopback address in a browser. The watcher uses port 8765 by default. To select another port, set `port` in `.legion/temp/narrator/config.json`, for example `{"provider":"none","port":8766}`. Press Ctrl+C in the watcher's terminal to stop it.

With no configuration, the watcher starts in metrics-only mode. To enable narration, save the provider selection before starting the watcher, for example `{"provider":"claude","account":"claude-a","model":"haiku"}`. Setting an account or model also selects Claude when `provider` is omitted. Narration requires a local Claude account in `account`. The model defaults to `haiku`. Set `provider` to `none` for metrics only. Restart after changing the configuration.

The watcher takes the selected local Claude account’s login directory from `legion status --json` and passes it as `CLAUDE_CONFIG_DIR`. Each call starts in a fresh empty directory with an allowlisted environment and this command:

```sh
claude -p --model haiku --tools "" --strict-mcp-config --mcp-config '{"mcpServers":{}}' --no-session-persistence --setting-sources "" --verbose --output-format stream-json
```

The client’s init event must report both `tools: []` and `mcp_servers: []`. The client can still inject system reminders and list skills and slash commands. The listed skills and commands have no tools to use. If the account is unavailable or the client fails the isolation check, the terminal gives a diagnostic and the dashboard shows metrics only. After an isolation failure, restart to enable narration again.

The page shows the current stage and activity, with dated transitions and outcomes from committed history. The [handoff template](../../legion-repository/references/handoff-template.md) defines the lines the overseer records. Check the header for the age of the snapshot and the footer for each source's health. A stale source retains its last healthy reading. Dispatches that pass between polls appear only if there is committed evidence.

The watcher serves the page at `/` and the snapshot at `/data.json`. It keeps the snapshot and its private restart checkpoint, `state.json`, beside the configuration.
