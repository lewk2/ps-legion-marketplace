# Local Antigravity reviews

Choose a [registered account](accounts.md) for a fresh local review. Confirm the owner can share the commit, brief and attachments with Google. Keep confidential material out. The review runs with the owner's host rights. Personal hooks and plugins can run independently of the CLI permissions.

Use [dispatch](../../legion-overseer/references/task-loop.md#dispatch) with `mode` set to `review` and a pinned `commit`. Omit `resume`. Include any required history and strategy in the brief. Name attachments by inbox basename. Ask for Markdown findings with file and line references and any blocked reads. Legion supplies no skills, hooks or MCP to this reviewer.

Before checking limits or staging the private checkout, Legion runs `agy login --status` silently for up to five seconds. Exit 1 calls for the owner to run `legion account signin <id>`. Other failures leave login status unknown and stop the run.

Legion starts `agy` in the empty `out/` directory with a 30-minute print timeout. The session allows reads of the brief, checkout and supplied inbox. It denies writes, commands, MCP and URL access, disables slash commands and leaves paid credits off. Legion publishes the final Markdown answer only when `agy` exits successfully with empty stderr and returns one UTF-8 JSON object of at most 8 MiB with status `SUCCESS` and a nonblank `response` string. If you supply `model`, use a slug from `agy models`. Legion passes it unchanged and makes one attempt.
