# Watch a repository

From the host repository root, run the installed skill with Python 3.12. Replace `<skill>` with the installed Narrator folder.

```sh
uv run --no-project --python 3.12 <skill>/watch.py
```

Open the printed loopback address in a browser. The watcher uses port 8765 by default. To select another port, set `port` in `.legion/temp/narrator/config.json`, for example `{"provider":"none","port":8766}`. Press Ctrl+C in the watcher's terminal to stop it.

The page shows the current stage and activity, with dated transitions and outcomes from committed history. The [handoff template](../../legion-repository/references/handoff-template.md) defines the lines the overseer records. Check the header for the age of the snapshot and the footer for each source's health. A stale source retains its last healthy reading. Dispatches that pass between polls appear only if there is committed evidence.

The watcher serves the page at `/` and the snapshot at `/data.json`. It keeps the snapshot and its private restart checkpoint, `state.json`, beside the configuration.
