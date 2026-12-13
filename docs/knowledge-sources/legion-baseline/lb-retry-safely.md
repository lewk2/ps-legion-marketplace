# Make interrupted operations safe to retry

**ID** `lb-retry-safely`

**When it applies:** A task changes several files, registrations, or other pieces of state in one operation.

**Action:** Check which steps are already complete before writing. Keep completed steps intact, and decide how the next run will finish or recover incomplete steps. Verify a retry after an interruption and a repeat after success.

**Reason:** An interruption can leave a mix of old and new state. A retry can finish the work without replacing settings or duplicating completed changes.

**Public evidence:** [Repository setup](../../../plugins/legion/skills/legion-overseer/references/setup.md)
