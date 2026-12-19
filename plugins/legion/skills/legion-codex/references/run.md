# Run Codex CLI

Use [legion-overseer](../../legion-overseer/SKILL.md) for model tiers and Foundry deployment selection before passing `model` to `dispatch`.

## Local providers and reasoning effort

For the reported local Codex and vLLM setup using the `nemotron` parser, the worker's active Codex configuration needs both `model_reasoning_effort` set to the intended effort supported by the model and `model_supports_reasoning_summaries = true`. Without the pair, Codex sends no reasoning effort in this setup and the parser skips thinking. Both settings belong to the worker's Codex configuration. The launch model name selects the model, and the overseer's configuration applies to its own session.

## Member runs

Use [legion-overseer](../../legion-overseer/SKILL.md) for the dispatch request and collection, and [legion-member](../../legion-member/SKILL.md#host-safety) for host rights by placement. Stop if the selected placement cannot apply the required unsandboxed CLI profile. Do not substitute a sandbox or provision tools. Set `request.resume` to the settled dispatch ID on the same account and worktree. If the report is missing, `legion wait <id>` names the fallback.

Legion saves no quota from a run. At exit, the Codex skill checks the final nonempty stderr line for a terminal quota error or an unavailable-model error. Legion can report a quota hit without a session ID. A clock-only reset uses the next occurrence in the member process's time zone when it can be resolved. If the reported model is unsupported on a ChatGPT account, Legion suggests choosing another. Use [legion-overseer](../../legion-overseer/SKILL.md) for account limit handling and any replacement model.

For the Judge, read-only reviews and reviewer follow-ups, dispatch with `request.mode` set to `review` and use [legion-overseer](../../legion-overseer/SKILL.md) for the frozen review.

## Interactive launch

Use the launcher to open a Guardian session. Once you approve the Legion hooks in Codex with `/hooks`, the first `SessionStart` event with a `session_id` records the thread for that launch. At exit Legion saves it for that repository and Guardian if the history still points to the launch. With a valid saved ID, the launcher uses `codex resume <id>`. Otherwise it starts a fresh conversation. Without hook approval, the launch leaves no thread ID for the next bare launch or for message pointers. [Launch guidance](../../legion-personalisation/SKILL.md#use-the-owners-settings)

The Codex skill's `plan.py` declares interactive launch modes and the settings that carry the launch ID and Legion home to both shell commands and the Legion MCP server.

Context reads, the takeover brief, saved notes, dispatch, collect, abandon, close and strategy writes use the Guardian launch receipt for the repository.

Codex CLI has no launch option to name an overseer session.

## Keep the session responsive

<<<<<<< HEAD
Once the session hook has recorded the active thread, a queued inbox pointer can arrive there. [Inbox handling](../../legion-overseer/SKILL.md#take-over-and-advance) · [Teams bridge and replies](../../legion-teams/SKILL.md)
||||||| 5bcfea52
Once the session hook has recorded the active thread, a queued inbox pointer can arrive there. [Inbox handling](../../legion-overseer/SKILL.md#take-over-and-advance)
=======
Once the session hook records the active thread, a pointer can prompt you to read owner messages with `channel` or Guardian messages with `inbox`. Check both when connected to a channel. [Telegram guidance](../../legion-telegram/SKILL.md)
>>>>>>> upstream/main

Codex gets no completion notice. Use `legion wait <id> --timeout <seconds>` for dispatches in the overseer's bounded foreground cycle.

## Taking over as the overseer

Open the repository with `legion`, then follow [legion-overseer](../../legion-overseer/SKILL.md) for takeover. Legion reads the launch ID from the conversation's shell and MCP settings, including when shell commands run through a shared app server. Read the full launch context and the brief from the conversation that will oversee. Two conversations sharing a launch read the same launch context.
