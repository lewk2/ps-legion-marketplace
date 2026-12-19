# Codex plugins

Install and update run `codex plugin marketplace upgrade` without a name, which refreshes the configured Git marketplaces in that account and skips marketplaces added from a local folder. Codex refuses to upgrade a local marketplace by name.

If the wiki plugin is absent, use [legion-knowledge](../../legion-knowledge/SKILL.md) for the Markdown fallback.

After the owner logs in to the selected account, use the account-specific [installer flow](accounts.md). For a manual install in that account, start each command with `legion run --account <id> --` in place of `codex`:

```text
codex plugin marketplace add BlackGad/ps-legion-marketplace --ref stable
codex plugin add legion@ps-legion-marketplace
```

Plugin hooks run only after trust. Start `legion run --account <id> --` and run `/hooks`. Repeated plugin installation preserves that trust. Codex records trust against the hook and the script it runs, so a legion update that changes either asks for trust again: run `/hooks` once more after such an update.

Codex discovers the generated `hooks/hooks.json` through its plugin manifest. The generator uses the native Claude hook template shared by both tools.
