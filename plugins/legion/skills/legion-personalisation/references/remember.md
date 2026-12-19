# Remember a durable choice

Only an overseer launched as a Guardian for the repository saves. Without that launch, pass the owner's words and the proposed scope to a Guardian session. A member reports them to the overseer and does not write.

Save with the plugin's `context_write` tool using action `add`. It accepts `text`, `scope`, `repo` and `override`. When the tool is unavailable, run the same writer from the repository.

```text
legion mcp context_write -p action add -p text "<line>" -p scope repo
```

Add `-p override true` for an explicit owner override or `-p repo <repo>` to select a repository.

| Scope | Lands in | Use for |
| --- | --- | --- |
| `repo` (default) | "Repository choices" in `<home>/.legion/repos/<repo-key>/notes.md` in Shared mode, or in the inner `.legion/configuration/workflow.md` in Private mode | Personal routing, models and workflow choices for this repository |
| `global` | the owner's `notes.md`, "Working preferences and lessons" | Personal choices that apply in every repository |
| `team` | tracked `.legion/configuration/workflow.md`, "Repository choices". Shared mode only | Choices shared with the repository team |
| `knowledge` | the lesson-candidates list the context pack names | A lesson that might help any project; the next Reflect proposes it |

- Put task requirements for members in the brief.
- Use `override: true` for an explicit ruling the owner gave in their channel. It goes under `## Overrides` in `repo` or `global`. Legion refuses overrides for `team` and `knowledge`.
- Besides the owner's words, the overseer may save a machine fact it verified (a probe or a failed run) in `repo` scope, as a dated observation with its source, for example `Observed 2026-12-11 (probe): worker <x> has no GPU`. Keep it apart from owner rules; it never overrides one.
- One line in the owner's words is saved as `- YYYY-MM-DD — <text>`. Repeating the same line in the same section returns `skipped` and keeps the first date.
- The result says `saved` or `skipped`, the scope and the file. With the CLI fallback, check `ok`, read the receipt in `data` and report any `warnings`. Use `error.message` if the save fails. Report the outcome to the owner in plain words.
- A refusal (no Guardian launch for this repository, a member session, a changed launch receipt) stops the save. The overseer follows the takeover checks in [legion-overseer](../../legion-overseer/SKILL.md) before retrying. Use that skill's Reflect flow to remove handled candidates.
- Nothing reaches the knowledge hub from `knowledge` without the owner's yes at Reflect.
- Tone, persona and message format stay in the Guardian's `profile.md`, not here. Handoff state stays in the handoff.
