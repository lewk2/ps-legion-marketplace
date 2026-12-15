# Local Antigravity reviews

Choose a [registered account](accounts.md) for a fresh local review. Even a local review sends material to Google. Confirm the owner may share the commit, brief and attachments. Keep confidential material out. The review runs with the owner's host rights and no operating system isolation. Personal hooks and plugins can run independently of the CLI permissions.

Follow the overseer’s frozen review route. Use `dispatch` with `mode` set to `review` and a pinned `commit`. Omit `resume`. Include any required history and strategy in the brief. Name attachments by inbox basename. Ask for findings with file and line references and any blocked reads. Request only a Markdown final answer. Legion supplies no skills, hooks or MCP to this reviewer.

Admission checks the [CLI version](install.md) before reservation. The runner then checks sign-in before quota or staging. It runs `agy login --status` silently for up to five seconds. Only exit 0 proceeds. For exit 1, ask the owner to [sign in](accounts.md). Other failures leave login status unknown and stop the run.

Legion starts `agy` in the empty `out/` directory with a 30-minute print timeout. The session allows reads of the brief, checkout and supplied inbox. It denies writes, commands, MCP and URL access, disables slash commands and leaves paid credits off. Legion publishes the final Markdown answer only when `agy` exits successfully with empty stderr and returns one UTF-8 JSON object of at most 8 MiB with status `SUCCESS` and a nonblank `response` string. A denial or warning on stderr fails the review. A valid report can still describe blocked operations.

If you supply `model`, use a slug from `agy models`. Legion passes it unchanged and makes one attempt.
