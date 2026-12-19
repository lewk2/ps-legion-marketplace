---
name: legion-knowledge
description: Use when the session says the Legion baseline is not imported, the owner asks about the baseline or lessons learned elsewhere, the overseer researches or plans work, two attempts fail, or a failure looks familiar.
---

# Cross-project knowledge

## Identity and hard rules

Members read only notes whose titles match their task from the hub index supplied at session start, plus material supplied in their authorised task inputs. Leave the owner's personal notes, hub methods and personalisation to the overseer. Report missing evidence to the overseer. The member lookup ends there.

For other roles, check `knowledgeEnabled` in personalisation before opening notes or the hub. If it is missing or false, stop. Then load `legion-personalisation` and follow its notes. Use [consult.md](references/consult.md) for the neutral label and the selected account's tool skill before any agent tool operation. Speak to the owner in plain words. Show commands only when asked or when they must run them themselves.

- The session start lists the hub (topics and note titles) when knowledge is on. Consult from that list.
- Consult during research and planning, after two failed attempts at one problem, or when a failure looks familiar.
- **Closing decision.** Use [legion-overseer](../legion-overseer/SKILL.md) for Reflect, where milestone lessons are considered and proposed. A hard problem just solved may yield a lesson under the same criteria. Use [legion-personalisation](../legion-personalisation/SKILL.md#identity-and-hard-rules) to save a lesson the owner states in passing as a knowledge candidate for that decision. Leave slips and facts out. File only an idea that changes future work in any project, with the owner's yes.
- Before filing, generalise and remove client names, source code, hosts, addresses, and secrets. Tag the entry with the project's neutral label. Rewrite an unsafe example or drop it.
- A lesson that changes future behavior also goes into the owner's notes using [file.md](references/file.md); no workflow rule may depend only on the wiki.
- Only the overseer imports the baseline or offers a lesson upstream. Import leaves the owner's topics untouched and asks only before clearing a stale claim.
- Never install llm-wiki or dependencies yourself.
- When moving knowledge, do nothing until the owner says yes to the exact step. Never push the hub or create a checkpoint without that yes, and never publish private knowledge.

## Baseline

When the hook says the baseline is not imported or the owner asks to import it, the overseer follows [baseline.md](references/baseline.md) and records the result.

## Consult or file

Use these steps for ordinary lookup and filing a lesson from a hard problem just solved. For milestone lessons, follow the closing decision above.

1. Confirm the configured hub exists. For a missing hub, follow the [pending guidance](references/baseline.md#report-the-result).
2. Follow [consult.md](references/consult.md) for lessons and for selecting methods when planning.
3. File new lessons in an owner topic using [file.md](references/file.md) and the installed wiki skill, or use [no-plugin.md](references/no-plugin.md). Re-read the stored note and fix or remove unsafe content before reporting completion.
4. When a filed lesson applies generally, the overseer prepares a fresh public rewrite, shows the exact diff and destination, and asks once. A yes authorizes a normal pull request. A decline or silence keeps the lesson local. Follow [file.md](references/file.md#offer-a-lesson-upstream).

## Move knowledge

When the owner asks to take knowledge elsewhere, explain the two ways and follow [file.md](references/file.md#move-knowledge).

- **The whole hub, same owner, another machine.** The owner pushes the hub to a private remote and clones it there.
- **A checkpoint, another person or project.** A sealed bundle, privacy-scanned for a private, team or public audience, that the other side imports as source evidence without overwriting their own articles.

## Stop conditions

Stop a lookup or filing if the hub is missing. If the lesson cannot be expressed without client details, do not file it.
Stop the import when the verified checkpoint is already active, another claim remains, ownership is unclear, or an import step fails. Record any pending import and continue consulting. Stop the upstream offer if the rewrite lacks public evidence or owner approval.

## Verification

- [ ] Lookup cites the note actually read, or accurately reports no match.
- [ ] Filed lesson is general, tagged with the neutral label, and re-read for sensitive details.
- [ ] Behavior-changing lessons are also in the owner's notes.
- [ ] The completion record names the new baseline only after compilation and any predecessor archive. The owner's topics stayed untouched.
- [ ] An upstream pull request matches the public diff the owner approved.
- [ ] For import or lookup maintenance, use the [guided baseline switch](references/baseline.md#guided-baseline-switch).
