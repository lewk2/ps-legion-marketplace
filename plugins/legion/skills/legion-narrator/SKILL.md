---
name: legion-narrator
description: Use when the owner asks to watch a repository’s milestone or replay its committed work.
---

# Narrator

Start Narrator only when the owner asks, from the host repository they want to follow. Use the [run guide](references/run.md).

When the owner asks to watch, offer metrics only or narration. Metrics only shows the facts and needs no provider login. Choosing narration enables Claude Haiku on the selected local Claude account for newly settled work. Replaying earlier work uses no model calls in either mode.

Read a historical entry’s time as the time of its state commit. For live facts, check when the source was last observed. An unknown stage means the committed handoff has no usable stage line.

## Stop conditions

- Stop when the owner has not asked to watch or replay.
- Stop when the repository has no committed `.legion/state`.
- Stop when narration is chosen but the selected Claude account is missing or not signed in. Offer metrics only instead.
- Stop when the port is in use, and offer another port.

## Verification

After starting, confirm with the owner:

- [ ] The page loads at the printed address.
- [ ] The footer shows a health state for each source.
- [ ] With narration, the narration source shows current after the next settled outcome.
