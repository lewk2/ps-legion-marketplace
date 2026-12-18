# Consult the knowledge hub

Setup checks that the knowledge plugin's marketplace resolves to the pinned repository and tag before reusing its registration.

For tool operations, read `skills/legion-<agent.tool>/SKILL.md` using the selected account's `agent.tool`. Stop if missing. Read the repository workflow for its neutral label. Resolve `~` in the following paths and the hub pointer against `LEGION_HOME` when set, otherwise the user's home. Use `~/.config/llm-wiki/config.json` (`hub_path`, then `resolved_path`), with `~/.legion/knowledge` as the default when neither is set. Use the hub path announced by the hook when available.

1. Read `~/.legion/configuration/notes.md` first, then pick matching owner topics from the session-start list or the hub's `_index.md`. Search within those topics for the symptom and related terms, using `rg` when available. Skip archives and `legion-baseline-<12 hex>` entries when selecting owner topics.
2. For baseline gaps, use only the topic named by a [valid hub record](baseline.md#completion-record) and ignore every other `legion-baseline-<12 hex>` entry regardless of registry status. If an owner's lesson conflicts with the baseline, follow the owner's lesson within its scope. Cite both exact paths and tell the owner in one line which lesson applies.
3. Open the source and verify its context and date if present. Cite its exact path and explain how it applies. If evidence is weak or no source matches, say so and continue ordinary investigation.

If the current session lacks the wiki plugin, use the [Markdown fallback](no-plugin.md). Otherwise query the selected topic with `--wiki <topic>` and use only evidence from it. Read Markdown directly if the plugin resolves a different path or the topic is unregistered.

When planning, when an item is added to the backlog, or when a milestone is named or started, the overseer reads the Method index in the completed baseline's imported `project-knowledge.md` to choose methods. Open a full method only when the task falls within its scope. Turn what applies into concrete instructions in the member's prompt. Members never open methods. The baked skill rules apply even without knowledge.
