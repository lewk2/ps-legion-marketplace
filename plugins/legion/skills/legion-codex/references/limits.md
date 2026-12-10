# Codex CLI limits

For a Codex subscription, this skill’s `limits.py` calls `account/rateLimits/read` through app-server. It reports the buckets, primary and secondary windows, and the available purchased credit balance from that check. An exhausted model window with a known future reset blocks only a dispatch whose model ID exactly matches its scope. API-key login or an unsupported client leaves current quota unknown. [Named limits check](../../legion-overseer/references/read-tools.md#account-limits)
