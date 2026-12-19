# Codex CLI limits

For a Codex subscription, this skill’s `limits.py` calls `account/rateLimits/read` through app-server. It reports the buckets, primary and secondary windows, and the available purchased credit balance from that check. An exhausted model window with a known future reset blocks only a dispatch whose model ID exactly matches its scope. API-key login or an unsupported client leaves current quota unknown. Use [legion-overseer](../../legion-overseer/SKILL.md) for account limits checks and account selection.

A self-hosted provider with a base URL and no configured credential sources reports `unlimited`.
A built-in local provider such as `ollama` or `lmstudio` selected by name alone, without a `[model_providers.X]` block, reports unknown quota.

Legion uses the email, plan and workspace account ID from `account/read` to recognize accounts that may share one subscription. When the workspace account ID is unavailable, grouping uses the email and plan.

For a run, the skill reads quota hits and unavailable-model errors from the final nonempty stderr line. Legion reports the reset in UTC when the skill can resolve the emitting process's clock.
