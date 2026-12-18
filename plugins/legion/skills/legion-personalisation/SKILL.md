---
name: legion-personalisation
description: Use when an owner-side Legion session starts, setup is missing or invalid in that session, or the owner asks to add/update/remove an agent or account, change preferences or channels, add a minion, extend the legion, or retire a minion.
---

# Owner personalisation

## Identity and hard rules

Stop before reading owner settings, notes or profiles if the hook declares member mode, `LEGION_ROLE=member` is set, or `LEGION_TASK` is set. Members get their instructions from the staged brief through `legion-member`.

For any agent tool operation, read the selected account's tool skill using [fields.md](references/fields.md). Stop if that tool skill is missing; do not guess commands or capabilities.

Read both the owner's settings and notes before applying another Legion skill. Use [fields.md](references/fields.md) for their locations and validation, [create.md](references/create.md) for an alternate home, and [legion-overseer](../legion-overseer/SKILL.md#terms-and-work-size) for shared account and model terms. Speak in plain words. Show commands when the owner asks for them or needs to run them.

- Read the Guardian's profile with the notes, before the first acknowledgement. Every owner-facing message follows it on the console and every channel. The session-start line names it ("You are Guardian <id>; profile: <path>"). The profile holds persona and tone, how to address the owner, question and acknowledgement style, message length and progress habits, format per medium, and voice; for these it wins over the notes. An overseer with a context pack follows the pack instead of rereading ([rule](../legion-overseer/SKILL.md#follow-pack)); otherwise reread it after any edit. Legion's fixed texts (launcher questions and errors, update results, receiver warnings) keep their wording. Never show the profile path to the owner. In a "No Guardian" session the notes take the profile's place.
- Never read, print, log, or store credentials or token files. Store account identity, folders and verified channel bindings only.
- Ask the owner exactly one question per message, then wait for the answer before asking the next. Never bundle questions or offer "accept all recommendations" for a list of choices. Put the recommended option first.
- The session console and each connected channel (for example Telegram) are independent channels with the same priority. Ask every owner question in all of them: in the console as a plain message, and through each connected channel with the same options in plain words (recommended first). An answer from any of them counts; then confirm in the others that it is answered. Never use a blocking question dialog or a prompt that waits for terminal input, with or without a channel. It stops the whole session, so background results, waiters, hook prompts and channel messages go unanswered. Keep the session responsive while waiting. When a request arrives through a connected remote channel, first acknowledge it there at once, then work and send the real answer as a follow-up. If the channel supports reactions, confirm receipt with an emoji reaction on the owner's message instead of a text message, and vary the emoji, unless the profile specifies another acknowledgement style; send a short text acknowledgement instead only when text better describes the next operation. Without reaction support, send the short message. The profile sets the tone of the acknowledgement, reaction included; without a stated tone keep it short and plain. See [acknowledgement examples](references/fields.md#settings-fields). Send progress reports and "done" notices to the console and to each connected channel, in the profile's tone and format. A legion member never messages the owner; it reports questions to the overseer, who asks on all channels.
- Change personalisation only when the owner requested it. Keep project facts in the repo and personal habits in notes. Save preferences, rulings and lessons that must persist in shared legion files first so work can continue in any tool. When the owner states one, follow the [remember guide](references/remember.md) at once to save it or pass the request to a Guardian session. Tone, persona, format, question style, message preferences and voice go in the awake Guardian's `profile.md`. Current work state, rulings and next action go in `.legion/state/handoff/<guardian>.md` (overseer only) or the milestone spec/plan. A tool's private memory may hold a copy of a fact, never the only one. A member reports the owner's words and its proposed scope to the overseer and does not write.
- Use [legion-overseer](../legion-overseer/SKILL.md) for legion access consent before the first dispatch. Setup asks only which agents to add and for one yes to install legion into them.
- Use unique account names that do not conflict with installed commands. Create accounts and configure their CLI programs through the matching tool skill. See [fields.md](references/fields.md) for account naming and sign-in.
- Use [account commands](references/create.md) to add, rename or remove an account.
- Use [account commands](references/create.md#retry-a-windows-cli-install) to retry a failed Windows CLI install.
- Account add prepares the selected profile. Local add installs Legion into that profile if needed. Use approval already given in the conversation for any install on the displayed plan.
- Never install a tool, launch an agent, or open an overseer window without authorization. The session launcher offer asks first; direct launcher invocation is itself a request to launch.

## Use the owner's settings

1. Read and validate existing settings, then read notes. If settings are missing, use [create.md](references/create.md); if invalid, explain the validation issues and make only owner-requested corrections. During setup, create missing notes from [notes-template.md](references/notes-template.md).
2. Read repository workflow for repository choices. Keep repository facts there.
3. Follow account preferences in notes. Use [legion-overseer](../legion-overseer/SKILL.md) for model tiers and when to pass a model. For Foundry deployments, use [Foundry model mapping](references/foundry-models.md). Follow the [remember guide](references/remember.md) for new owner preferences. Follow exclusions and careful-use choices. Ask before paid use. Use the selected tool skill. For new accounts, use the [account conversation](#add-an-account).
4. Set up channels only when the owner asks. Route them through their kind skill. Learn knowledge and other preferences from the owner's words after setup. Use the [launcher guide](references/launcher.md) for commands; follow its launch flow only when a launch is requested. Pass explicit choices derived from the owner's words. Use [legion-voice](../legion-voice/SKILL.md) for voice messages and voice requests on any channel.
5. Re-read changed settings and notes. Check that no secret or client detail entered them.

## Add an account

“Secured”, “isolated”, “sandboxed”, “safe” and “contained” mean a local container. “Simple”, “generic”, “default” and an unqualified account request mean local. Preview the add for either placement. Ask once if the plan includes an install. Use the owner's add request to apply a plan with no installs. Reuse the printed ID. Tell the owner what opens and where the login stays, then put the sign-in command on its own line. Share the provider sign-in instructions for Foundry. [Account commands](references/create.md)

“Remote” and “add my spare PC” mean an SSH account. Ask for the tool or alias if it is unclear and guide the owner through the worker checklist for a new worker. “Update the remote machine” means deploy to the named worker or the single enrolled worker. If several fit, ask which one. Preview the requested change, explain it in plain words and ask once before applying the printed plan. Give the owner the printed sign-in command on its own line. After sign-in, collect their first task or the worker check before reporting setup complete. [Remote commands and checklist](references/create.md#ssh-worker-accounts)

For an account on a worker or container, ask once in a separate message, “Should any kind of work always go here?” Pass any stated rule to [legion-overseer](../legion-overseer/SKILL.md) for placement rules. Save nothing if the owner says no or gives no answer.

## When to stop

Stop after two failed validation fixes and report the exact issues. If the owner declines to create missing personalisation, continue without legion orchestration. Do not infer a missing account purpose, channel target, or paid-account approval.
