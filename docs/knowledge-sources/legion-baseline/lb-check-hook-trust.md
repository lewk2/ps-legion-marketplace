# Check hook trust after installation or update

**ID** `lb-check-hook-trust`

**When it applies:** A plugin installs or changes a hook the tool requires the owner to trust.

**Action:** Tell the owner in the install or update result when trust needs action. In Codex CLI, direct the owner to inspect `/hooks` in the affected account. Check the next session's startup if it depends on that hook.

**Reason:** A plugin can be installed and enabled before its hook is trusted. A change to the generated hook or the script it runs can require fresh trust.

**Public evidence:** [Codex plugins and hook trust](../../../plugins/legion/skills/legion-codex/references/plugins.md)
