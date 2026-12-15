# Check a remote account

Run `git --version` and the version command for the tool running this task (`claude --version` or `codex --version`). Report both versions or the error that prevents a check in the assigned report. Leave the checkout unchanged.

Legion checks that the tool supports the worker's operating system before adding the account or dispatching work. If the system is missing, use `legion remote deploy <alias>` to record it before dispatch. Copilot can be installed on an SSH worker for owner checks. Copilot account setup and dispatch use local or container placement.
