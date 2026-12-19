# Claude Code limits

For a Claude subscription, Legion asks Anthropic for the selected login's five-hour, seven-day and scoped windows and paid usage in one request. A paid percentage requires a reported spend percent on a 0 to 100 scale that agrees with the ratio of spend to cap within one percentage point. The skill’s `limits.py` reads the selected login on the host, SSH worker or Contained guest. The check connects directly over HTTPS without a proxy. Empty windows are omitted and repeated windows in the same scope appear once. Unreadable values in reported windows appear as unknown. When all windows are empty, the check reports unknown capacity with `no limit readout`. If the stored access token has expired, the check runs the selected Claude Code program once with `-p /usage --output-format json --no-session-persistence --strict-mcp-config` and empty stdin, so the account's own start hooks and plugins run. It discards the output and reads the login again after a successful exit. Claude Code alone writes the login. Use [legion-overseer](../../legion-overseer/SKILL.md) for account limits checks and account selection.

Legion uses the organization ID and email from `claude auth status` to recognize accounts sharing one subscription.

Claude's stream reader recognizes terminal usage errors. A rejected window event on its own leaves the run active.
