# Watch a repository

From the host repository root, run the installed skill with Python 3.12. Replace `<skill>` with the installed Narrator folder.

```sh
uv run --no-project --python 3.12 <skill>/watch.py
```

Open the printed loopback address for the page or append `data.json` for the snapshot. The default port is 8765. Pass `--port 8766` to select a port or `--port 0` to use a free one. If the port is busy, choose another. Each watcher follows the repository it starts in, so run one per repository on its own port. Press Ctrl+C in the watcher's terminal to stop it.

The default is metrics only. Pass `--account claude-a` at startup to use a local Claude account for Haiku narration.

The watcher takes the selected local Claude account’s login directory from `legion status --json` and passes it as `CLAUDE_CONFIG_DIR`. Each call starts in a fresh empty directory with an allowlisted environment and this command:

```sh
claude -p --model haiku --tools "" --strict-mcp-config --mcp-config '{"mcpServers":{}}' --no-session-persistence --setting-sources "" --verbose --output-format stream-json
```

The client’s init event must report both `tools: []` and `mcp_servers: []`. The client can still inject system reminders and list skills and slash commands. The listed skills and commands have no tools to use. If the account is unavailable or the client fails the isolation check, the terminal gives a diagnostic and the dashboard shows metrics only. After an isolation failure, restart to enable narration again.

If a narration call fails, the terminal reports the reason once per distinct failure during that watch. The dashboard keeps the last successful narration and its timestamp.

Check the header for the age of the snapshot and the footer for each source’s health. A stale source keeps its last healthy reading. The stage comes from the first active or waiting milestone under the first active or waiting goal in Legion’s list order. It is unknown when that selection has no milestone or recorded stage. Activity shows the recent closed dispatches available at startup. Narration starts after a new dispatch appears there.
