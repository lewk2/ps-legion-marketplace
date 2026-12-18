# Claude plugins

For an existing install, Legion checks the marketplace listing and reads Claude's user-scope installation records for candidate copies in its plugin cache.

After the owner logs in to the selected account, use the account-specific [installer flow](accounts.md). For a manual install in that account, start each command with `legion run --account <id> --` in place of `claude`:

```text
claude plugin marketplace add BlackGad/ps-legion-marketplace#stable
claude plugin install legion@ps-legion-marketplace
```
