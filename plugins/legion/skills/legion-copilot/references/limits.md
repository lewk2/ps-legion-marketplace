# Copilot CLI limits

This skill’s `limits.py` refreshes the selected login's quota through `session.quota.refresh` in a session with zero messages. It reports budgets confirmed by that refresh. The paid row has no reset date and shows “no budget set” only when the provider reports a zero cap. A reported Session or Weekly window whose current capacity could not be confirmed appears as unknown. Empty-session cleanup is best effort. Unlimited entitlement and permission to continue after exhaustion are independent. A block requires zero remaining quota, an enforced entitlement and a confirmed future reset. A check that exceeds its deadline reports `check timed out`. Use [legion-overseer](../../legion-overseer/SKILL.md) for account limits checks and account selection.

Legion uses the host and login from `auth.getStatus` to recognize accounts sharing one subscription. For a verified worker sign-in, `limits.py` reports identity from `auth.getStatus` through a separate probe with the same filtered environment. Probes use the selected `COPILOT_HOME`, an empty GitHub CLI config directory and disabled GitHub CLI prompts. The check opens no quota session. The limits service compares a fingerprint of the returned host and login with the account's pin. Account removal clears the pin when the binding is known, and sign-in's quota pool cleanup preserves it.

The container image's `probe_guest` entry runs `copilot --headless --no-auto-update --stdio` for the host's login and quota requests. It ends the guest process at the deadline even if the Docker client has stopped.

For a run, the skill recognizes the terminal monthly quota error and unavailable-model errors in stderr.
