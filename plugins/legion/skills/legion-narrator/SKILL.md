---
name: legion-narrator
description: Use when the owner asks to watch a repository’s milestone or see its recent closed dispatches.
---

# Narrator

When the owner asks to watch a repository, offer metrics only or a Claude Haiku summary of newly closed dispatches. Start the chosen mode on the host using the [run guide](references/run.md).

## Stop conditions

- The repository needs committed Legion state.
- If the selected Claude account is unavailable, offer metrics only.

## Verification

After starting, confirm with the owner:

- [ ] The page loads at the printed address.
- [ ] The footer shows a health state for each source.
- [ ] With narration, confirm the next successful summary appears.
