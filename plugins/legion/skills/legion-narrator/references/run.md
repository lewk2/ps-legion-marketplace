# Replay committed work

From the host repository root, run the installed skill with Python 3.12. Replace `<skill>` with the installed Narrator folder.

```sh
uv run --no-project --python 3.12 <skill>/watch.py
```

The replay lists dated transitions and outcomes in commit order, then prints the stage and activity at the commit it read. The [handoff template](../../legion-repository/references/handoff-template.md) defines the lines the overseer records.
