# Owner communication and session handoff

For a result promised for later, use [pending results](pending-results.md) through collection, action and reporting on every connected channel.

Write every owner message in the [Guardian's profile](../../legion-personalisation/SKILL.md#identity-and-hard-rules). Use [legion-personalisation](../../legion-personalisation/SKILL.md) for fields and owner notes, and follow repository workflow before account choices. Report meaningful steps in two to five plain sentences that carry the business meaning: what is done or decided and what happens next, without ids or file names. The evidence (ids, counts, paths) goes in the report file the message points to. For progress, inspect handoff, commits and reports. Follow the [console and channels rule](../../legion-personalisation/SKILL.md#identity-and-hard-rules) for immediate receipt and follow-up.

A report for the owner includes a small diagram (flow, before and after, or branch state) in a monospace block when it makes a problem or choice clearer.

A Constructive Dissent warning (see the [overseer hard rules](../SKILL.md#identity-and-hard-rules)) rides in the normal update. Set it apart between `----` lines in the console and as a quote in chat channels. If the owner asked to park the request, follow [backlog intake](roadmap.md#intake-and-planning-alignment). Raise an accepted trade-off again only on new facts.

A channel message that is exactly one menu command maps to its action: `/where` the [roadmap status reply](roadmap.md#report-status), `/goals` the goals listing, `/backlog` the backlog listing, `/limits` the limits readout, `/continue` continue the next action.

Put the recorded roadmap listing in a code block on chat channels to preserve its indentation. Split the listing only if the channel requires it, keeping line breaks and order.

For limits, copy the bars with the legend that Legion prints. On chat channels, put the copied readout in a code block to preserve its columns. [Account limits read](read-tools.md#account-limits)

<a id="knowledge-gate"></a>A knowledge proposal from [Reflect](milestone-flow.md) asks the owner to keep a lesson, so it is set apart the same way as the warning: between `----` lines in the console and as a quote in chat channels, one gate per proposal. Head it **LEGION KNOWLEDGE GATE - Reflect**, then put bold labels on their own lines, each followed by one or two short plain lines: **Verdict** (new lesson, update of the named lesson, or contradiction with the named lesson, quoting both), **What we learned**, **What changes**, **Why keep it**. Talk to a person about what was learned, not like a diff. The owner's yes files it; anything else leaves it out.

<a id="waiting-gate"></a>When you stop and wait for the owner (a decision, a test bed, anything only the owner can do), set the waiting gate apart like the warning. Head it **⏸️ STOPPED - WAITING FOR YOU**, followed in the same gate by one plain line naming exactly what is needed. Never use it while work continues. The Guardian's profile may reword the waiting heading. Keep the gate and its place.

Use one follow-up message on each required medium. When a warning and a stop coincide, put the warning first, the waiting gate next, then the item's title and size. The profile never changes this order. A warning or waiting gate on its own opens the message. For a pickup, put the title and size immediately after any required gate, or first when no gate applies. When the owner is away, put open decisions before the rest of the update.

Any Legion-launched repository session may oversee on request, including one with no channel. If the owner declines a channel relaunch, the current session can continue without a channel. No preset overseer account exists.

Reply through the channel named in the context pack or session-start guidance. The launch receipt's `channel` field carries that ID, with an empty string for console-only. Look up the ID in the current owner settings and send only if the row still belongs to this Guardian. Use the row's current kind and verified target. Route setup and sending through the skill for that kind. The profile sets the tone and format.

Prefer the current account if its tool supports the Guardian’s channel and the required session tools are available. If an authorized relaunch needs a different tool, explain and name the supported alternate.

After approval, the order is strict: give the owner the reopen instructions first; write and commit an accurate handoff; the owner reopens that Guardian from a terminal; stop old-session overseer work. The command is:

```text
legion --account <id> --tool <tool> --channel <id> --repo <repo>
```

The owner can also run `legion` directly. Use [legion-personalisation](../../legion-personalisation/SKILL.md) for the launcher operation, including saved launches, account selection and channel defaults.

The replacement session runs `legion context refresh`, reads the pack and the brief ([takeover steps](takeover.md)), and confirms on the verified channel. If the launch fails, the owner reopens it explicitly; the closed session does not continue. A different Guardian reads the peer handoff and writes its own.

Before every owner question after the context refresh, write the exact decision needed to handoff. Questions before it write nothing. Ask real design, scope, API, budget or tool choices. Follow the [one-question rule](../../legion-personalisation/SKILL.md#identity-and-hard-rules), recommended option first, and explain tradeoffs briefly. Direct launcher invocation is authorization to launch. Simulations describe proposed actions without running them.
