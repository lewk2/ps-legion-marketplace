# Repository layout

```
<repo>/.legion/
  guardian
  configuration/project.json
  configuration/workflow.md
  scripts/index.md
  scripts/<fixed-step>.ps1
  state/handoff/<guardian>.md
  state/goals/
  state/backlog/
  state/history/
  docs/plans/
  temp/
```

`configuration/project.json` records repository setup. The selected account's worker determines where the member runs.

## Storage and ignores

Use the [setup choice](setup.md#choose-where-notes-live). In the main tree, a `.legion/.git` folder or file means Private. Otherwise, files under `.legion/` tracked by the code repo (`git ls-files .legion`) mean Shared. If neither is true, setup is not finished: ask the owner the setup choice again, with Private as the default, and complete it. Save no mode setting.

These are the authoritative ignore rules for setup and verification:

| Mode | Outer repository | Inside `.legion/` | Rules block | Commit destination |
| --- | --- | --- | --- | --- |
| Private | Add `.legion/` to `.git/info/exclude`; never edit `.gitignore` | Initialize Git; write `.gitignore` with `temp/` and `docs/` | `configuration/workflow.md` | Inner repository |
| Shared | Add `.legion/temp/` and `.legion/docs/` to `.gitignore` | No inner Git repository | Named repo rules file | Code repository |

Preserve unrelated ignore rules. Git shares `.git/info/exclude` across worktrees. Private worktrees therefore ignore their own `.legion/` scratch too. Never change tracked repo files during Private setup.

`guardian` holds one Guardian ID. Keep it local in both modes. In Private mode the inner repository's Git exclude uses `/guardian`. In Shared mode the code repository's Git exclude uses `.legion/guardian` and covers all its worktrees. Launch refuses a tracked assignment file. Dismissing Shared orchestration leaves that exclude entry in place. Moving or copying the folder retains the file. A fresh clone starts without it.

Specs are product documents. Commit them in the product repository where it keeps its design. Keep plans local in `docs/`, and briefs and reports local in `temp/`. Clean `temp/` at milestone close-out after archiving needed evidence. Commit `configuration/`, `scripts/`, and `state/` in the repository named above. Keep unrelated `.agents/skills` and `.agents/plugins` intact. Git cannot track an empty directory; use a `.gitkeep` in `history/` when needed. Create `temp/` locally; it stays untracked.

`state/goals/` and `state/backlog/` can start empty or missing. Strategy tools write their records and order files as items are added. See [strategy tools](read-tools.md#strategy) and [work cycle](roadmap.md).

Project JSON contains only schemaVersion and optional editor schema metadata. Workflow records the Design choice, plan path, rules file, gates, delivery, routing and neutral knowledge label. Only fixed repo steps belong in `scripts/`; one-off exploration does not need a script.
