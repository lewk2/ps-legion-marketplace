# Contributing

Thank you for helping. The maintainer decides what is merged.

## Sign your commits

Contributions come under the project's [MIT license](LICENSE); copyright stays with its existing holders. Every commit needs a `Signed-off-by: Your Name <you@example.com>` line, which `git commit -s` adds. By signing off you certify the [Developer Certificate of Origin 1.1](https://developercertificate.org/). Make sure you have the right to submit the work, including work owned by an employer, copied from elsewhere or made with AI tools.

The email must match the commit's author email. Pull requests from forks are checked for this; merge commits and the maintainer's own commits are not.

Missing a sign-off? On your own topic branch, in a fork `origin` is your fork and may be behind, so pick one:

```sh
git commit --amend -s --no-edit                                                       # the last commit
git fetch https://github.com/BlackGad/ps-legion-marketplace.git main
git rebase --signoff FETCH_HEAD                                                       # every commit of the branch
```

Then push it:

```sh
git push --force-with-lease origin HEAD:<your-branch>
```

Rewriting your own branch and force-pushing it is fine.

## How to work

- For a large change, open an issue first and agree on the idea.
- Keep a pull request to one subject.
- Title it as a conventional commit, for example `fix(install): handle spaces in paths`.
- Before you push, run `uv run --no-project python tools/check.py` from the repository root.

[AGENTS.md](AGENTS.md) holds the rest of the repository rules.
