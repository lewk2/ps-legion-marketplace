"""
Check that every commit of a fork pull request carries its author's Signed-off-by line.

Reads the commits through `gh api` with the workflow's read-only token (`GH_TOKEN`). Nothing from
the pull request is run, and only commit ids are printed, so names and messages stay data.
"""

import json
import os
import re
import subprocess
import sys

MAX_COMMITS = 250  # the pull request commits API returns no more
SIGNED_OFF = re.compile(r"^Signed-off-by: .*<([^<>\s]+)>\s*$", re.IGNORECASE | re.MULTILINE)


def unsigned_commits(commits: list[dict], owner: str) -> list[str]:
    """Return the ids of commits that need a sign-off but lack one."""
    missing = []
    for commit in commits:
        author = commit["author"] or {}
        if len(commit["parents"]) > 1 or author.get("login") == owner:
            continue
        email = commit["commit"]["author"]["email"].lower()
        signed = {found.lower() for found in SIGNED_OFF.findall(commit["commit"]["message"])}
        if email not in signed:
            missing.append(commit["sha"][:12])
    return missing


def check_commits(commits: list[dict], owner: str) -> list[str]:
    """Return the lines to print; no lines means the check passes."""
    if len(commits) >= MAX_COMMITS:
        return [f"The API lists at most {MAX_COMMITS} commits, so this pull request cannot be checked. Split it or squash the branch."]
    lines = [f"missing Signed-off-by with the author's email: {sha}" for sha in unsigned_commits(commits, owner)]
    if lines:
        lines.append("See CONTRIBUTING.md: run `git commit -s` or add the sign-off to your branch.")
    return lines


def read_commits(repository: str, number: str) -> list[dict]:
    """List the pull request's commits; a failed `gh` call raises and fails the check."""
    command = ["gh", "api", "--paginate", f"repos/{repository}/pulls/{int(number)}/commits", "--jq", ".[]"]
    output = subprocess.run(command, capture_output=True, text=True, check=True).stdout  # noqa: S603 - fixed command, no shell
    return [json.loads(line) for line in output.splitlines()]


def main() -> int:
    repository, number, owner = (os.environ[name] for name in ("REPOSITORY", "PR_NUMBER", "OWNER"))
    lines = check_commits(read_commits(repository, number), owner)
    print("\n".join(lines))
    if lines:
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
