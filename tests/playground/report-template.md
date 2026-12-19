# Playground report: <intent name>, <linux|windows>

## What I did

Numbered list of the steps in order, with the exact commands.

## What I saw

Quote the real output for each step, trimmed to the lines that matter, and the exit code.

## Timings per step

| Step | Seconds | Silent longest (seconds) |
| --- | --- | --- |

## Not smooth

What an owner would find confusing, slow or hidden: a question not visible before input, a long silence, a result buried in a log, wording that needs explaining. Quote the line.

## Failed

What did not work or ended wrongly: command, output, exit code, files left. "None" if nothing.

## Suggested fixed tests

For each real fault, suggest one deterministic test with the command, answers,
and expected line or exit code. Lifecycle tests go in
`tests/python/legion/test_lifecycle.py` and playground tests in
`tests/python/test_playground.py`.

## Usage loop (usage runs only)

| Stage | Result | Evidence |
| --- | --- | --- |
| Install | | |
| Demo repository setup | | |
| Accounts | | |
| Account pings | | |
| Overseer launch | | |
| Handoff written and member dispatched | | |
| Member commit | | |
| Member report | | |
| Gate and empty remotes | | |
| Review verdict and running row cleared | | |

## Cost and safety (usage runs only)

Unattended oversight is unsupported. For a usage run record the refusal probe result (`oversee: unsupported ... refusal probe ok`, exit 2) instead of scoring the oversight stages above.

For the usage loop, record the token and cost fields printed by each CLI.
The judge records the exact container name and gives the host overseer the
saved report path. The host overseer runs `play.py stop --report` with the
container name and report path. The command appends the safety line here.
Mark the run green after the stop command succeeds and records `safety: ok`.
