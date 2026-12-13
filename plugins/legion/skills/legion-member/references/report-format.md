# Legion report

Write this report to the report destination in the staged brief, even when stopping for a question. Start every published report and supported final-answer fallback with `## Summary` followed by one or two factual lines. Keep a heading even when its answer is "None". Give evidence, not only a PASS label.

```markdown
## Summary

- Scope completed or stop reason; files changed.

## Tests added

- Test name and behavior it proves; failing result before implementation and passing result after.

## Checks run

| Command | Result |
| --- | --- |
| `<exact command>` | PASS/FAIL and decisive output |

## Change size

- Lines added and removed, split into code, tests and docs.

## Commits

- `<hash>` — `<subject>`; or "None — stopped before commit".

## Open questions

- The precise scope, API, or plan question; or "None".

## Owner choices to remember

- The owner's words and the scope you propose (repository, personal or lesson); or "None". The overseer saves them.
```

Never include credentials, token contents, or sensitive logs. The overseer reviews this report and updates the handoff.
