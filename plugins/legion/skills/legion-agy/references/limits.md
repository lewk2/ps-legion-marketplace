# Antigravity quota by model group

Use `legion limits --id <id> --details` to see the percentage left in each model group's five-hour and weekly windows. Models in a group share those limits. Missing reset times leave the percentages visible.

The compact view shows both windows for the group with the lowest percentage left in either window. A tie goes to the first group in the reply. For example, with 97% and 96% left for Gemini Models and 100% in both windows for Claude and GPT models, the bars show 97 and 96. A depleted group does not block dispatch.

Legion checks the [local CLI version](install.md) and runs `agy usage --json` once within the same 30-second budget. A failed check leaves capacity unknown. The check supplies no account identity or billing plan.
