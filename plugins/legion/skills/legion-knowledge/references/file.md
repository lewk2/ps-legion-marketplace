# File a reusable lesson

Write the general problem, the cause or decision with its reason, the solution, and when to use it again. Tag it with the neutral knowledge label in repository workflow, never a client name. Apply the lesson criteria from the Reflect decision in [legion-overseer](../../legion-overseer/SKILL.md) and get the owner's yes before filing.

Before and after writing, check:

- [ ] No client names or identifying project names.
- [ ] No source code or proprietary snippets.
- [ ] No hosts, domains, URLs, IP addresses, or physical/email addresses that identify a client.
- [ ] No secrets, credentials, tokens, or credential file contents.
- [ ] The project tag is only the neutral `label`.

Replace specifics with roles such as “the service” or “the readiness signal.” If removing specifics destroys the lesson, drop it. A behavior-changing lesson also belongs in the [owner's notes](consult.md).

After the note passes the checks, commit it in the [configured hub](consult.md). Commit only if the hub is its own git repository, meaning `git -C <hub> rev-parse --show-toplevel` prints the hub itself; otherwise skip the commit and say so. Stage by path only the files this filing changed (the note, its indexes, the log) with `git -C <hub> add -- <paths>`, never `git add -A`, then `git -C <hub> commit -m "file: <note title>"`.

## Offer a lesson upstream

Members flag a general lesson in their report so the overseer can make the offer. Check the handoff for a previous offer for the filed note. Write a fresh Markdown lesson with a stable ID, the condition, the action, the reason and a public evidence path in the Legion repository. Leave out all personal details, private sources and local paths. Skip the offer if the lesson needs private evidence.

Show the full diff for the new file and name the destination, `docs/knowledge-sources/legion-baseline/<lesson-id>.md` in `BlackGad/ps-legion-marketplace` on `main`. Record the offer against the filed note in the handoff and ask for one yes using the owner communication rules. Open a normal pull request with the approved addition only after a yes. A decline or silence closes the offer and keeps the lesson local.

## Move knowledge

The hub is a git repository: the owner pushes it to a private remote with `git -C <hub> push`, and clones it as the hub on the other machine.

For a checkpoint, the wiki's `checkpoint create` writes a sealed bundle into a repository after a privacy scan, for an audience of private, team or public. The other side runs `checkpoint import --wiki <name>`; their own articles are never overwritten.
