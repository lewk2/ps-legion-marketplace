# Copilot CLI limits

This skill’s `limits.py` refreshes the selected login's quota through `session.quota.refresh` in a session with zero messages. It reports budgets confirmed by that refresh. The paid row has no reset date and shows “no budget set” only when the provider reports a zero cap. A reported Session or Weekly window whose current capacity could not be confirmed appears as unknown. Empty-session cleanup is best effort. Unlimited entitlement and permission to continue after exhaustion are independent. A block requires zero remaining quota, an enforced entitlement and a confirmed future reset. A check that exceeds its deadline reports `check timed out`. [Named limits check](../../legion-overseer/references/read-tools.md#account-limits)

Legion uses the host and login from `auth.getStatus` to recognize accounts sharing one subscription.
