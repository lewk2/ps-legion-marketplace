# Copilot CLI installation hint

Legion checks Copilot's marketplace and plugin listings. For a directory registration, it checks that the marketplace points to the Legion plugin in the expected checkout location. For a Git marketplace, it reads the registered ref from `settings.json` when the listing omits it.

Local member dispatch requires Copilot CLI 1.0.125 or later. If Legion cannot read the version, check the selected account's executable. If the version is too old, update the CLI with the owner's approval, then dispatch again.

The skill's `tool.json` supplies the minimum member version, banner pattern, and version check arguments for both local and container checks. Legion reads the environment prefixes and probe defaults from `identityEnvironment` and points version checks at a scratch profile and GitHub CLI config directory.

When `copilot` is missing, run `legion tool install --tool copilot` to inspect status and the platform-specific official install command internally. Show commands only when requested or when the owner must run them themselves. Ask the owner whether to install Copilot CLI; offer Node.js only where the platform recipe requires it. Only after an explicit yes, run the same command with `--yes`; it checks installed state before changing anything. If the owner declines, stop the account flow for this session.

If installation reports a new terminal is needed for PATH, ask the owner to open one and recheck status. If an account setup is waiting, return to [legion-personalisation](../../legion-personalisation/SKILL.md) to finish it before the owner logs in. Never read credentials or tokens.

If setup cannot install legion, after the owner's yes, run `legion run --account <id> -- plugin marketplace add BlackGad/ps-legion-marketplace#stable`, then `legion run --account <id> -- plugin install legion@ps-legion-marketplace`.

If winget is unavailable or fails, use [legion-personalisation](../../legion-personalisation/SKILL.md) for choosing, previewing and approving a Windows CLI retry. If the wiki plugin is absent, use [legion-knowledge](../../legion-knowledge/SKILL.md) for the Markdown fallback.

Legion reads installed plugin state with `copilot plugin list --json` and matches the plugin by name and marketplace. [Copilot plugin listing reference](https://docs.github.com/en/copilot/reference/copilot-cli-reference/cli-plugin-reference#copilot-plugin-list-options)

## Container image

The packaged tool Dockerfile installs the official `copilot-linux-x64.tar.gz` or `copilot-linux-arm64.tar.gz` release tarball, given the detected host version in `TOOL_VERSION` (latest when the host command is absent). It checks the tarball against the release's `SHA256SUMS.txt` before extracting, needs no Node.js, and checks the first `GitHub Copilot CLI <version>.` output line. An image older than 1.0.125 is refused before the run is reserved. The container uses `configEnv` from `tool.json` to set `COPILOT_HOME=/member/account`. Sign-in, probes and member launches share the image's empty GitHub CLI config directory.

## Platform methods and integrity

On Windows, when Node is already available, the recipe uses `npm install -g @github/copilot` before any explicit method, including `winget`, `msi` or `zip`. This route delegates package integrity to npm. Without Node, native Windows methods do not require it: winget uses `GitHub.Copilot`, `msi` downloads `copilot-x64.msi`, and `zip` downloads `copilot-win32-x64.zip`.

The native downloads use the [github/copilot-cli releases](https://github.com/github/copilot-cli/releases) latest API at `https://api.github.com/repos/github/copilot-cli/releases/latest`. Asset `browser_download_url` supplies the URL and `digest` supplies `sha256:<hex>`. A missing hash stops installation. A mismatch deletes the download before execution or extraction. The MSI uses `/qn /norestart ALLUSERS=""` to install into the user's local app data without elevation. The ZIP has `copilot.exe` at its root and is extracted to `~/.legion/tools/copilot/`. Legion adds that folder once to the user PATH. Open a new terminal afterwards.

On macOS and Linux the recipe needs Node.js and runs `npm install -g @github/copilot`. Ask before installing that prerequisite; failure stops the approved install.

## SSH worker CLI

Preview `legion remote deploy <alias> --tool copilot` and ask the owner to approve the plan before applying it. Other tools can be included with their own `--tool` flags. Windows workers use the MSI with the same per-user settings. Linux and macOS workers use npm and require Node.js 22 or later and npm on the SSH PATH, with a writable global install folder and its `bin` folder on PATH. If the check fails, ask the owner to set up the prerequisites for the worker login, then preview again. Copilot accounts and member runs use local or container placement.
