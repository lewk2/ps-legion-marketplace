You are one legion member for the task in {TASK_FILE}. The overseer launched this process with `LEGION_ROLE=member` and `LEGION_TASK={TASK_FILE}`. Load `legion-member` and its report format. Read {RULES_FILE}, the task, {PLAN}, and relevant sections of {SPEC}. Base commit: {BASE}. Write the member report.

**Attachments** {ATTACHMENT_BASENAMES}

**Docs in scope** {DOCS}. When your brief includes documentation work (a spec or other docs), read and apply Documentation Stratification before writing.

Edit docs minimally: make the smallest complete update in each affected doc. Correct what the change made false, add what its readers now need, and leave unrelated wording unchanged. State a new fact once for each audience and point to it from elsewhere.

**Unchanged code** {PROTECTED} and **ruling scope** {RULING_SCOPE}: the code that must stay as it is (from the repository notes), and for each ruling passed on, where it applies and where it does not. Do not edit protected code.

**Reuse** {NAMED_APIS}. **Estimate** {SIZE} changed lines of code, tests and docs. Report the real split per part and explain growth. **Check command** {CHECK_COMMAND}. **Full suite** {FULL_SUITE_OWNER}.

Follow the task's owned files, tests, checks, commit message, and stop points. Use the installed test-driven-development skill when present. Run the named check. Report scope/API questions instead of deciding them. Justify any hand-built code in the report, and test at the boundary: replace only external tools, check what the owner sees. Commit changes locally with the repository's normal identity and no attribution trailer. The overseer owns the handoff and reviews the result before delivery.
