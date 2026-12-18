# Claude Code installation hint

When `claude` is missing, run `legion tool install --tool claude` to inspect status and the install method. Show commands when requested or when the owner needs to run them. Ask whether to install Claude Code. After an explicit yes, run the same command with `--yes`. Legion checks for an existing CLI first. If the owner declines, stop the account flow for this session.

If installation reports a new terminal is needed for PATH, ask the owner to open one and recheck status. If an account setup is waiting, return to [legion-personalisation](../../legion-personalisation/SKILL.md) to finish it before the owner logs in. Never read credentials or tokens.

If winget is unavailable or fails, use [legion-personalisation](../../legion-personalisation/SKILL.md) for choosing, previewing and approving a Windows CLI retry.

Claude Code supports local and container accounts and SSH accounts on Windows, Linux and macOS.

For Teams, use the [Teams installation guide](../../legion-teams/SKILL.md) to prepare the Claude account and its organization policy.

## Platform methods and integrity

On Windows, the default and `--method winget` use `Anthropic.ClaudeCode`. `--method msi` and `--method zip` both run the official PowerShell installer. Worker deploy uses that installer in the dedicated login. It manages `~/.local/bin/claude.exe` as a user install. [Claude Code setup guide](https://code.claude.com/docs/en/setup#install-claude-code)

Payload SHA-256 verification belongs to the vendor script, which checks `https://downloads.claude.ai/claude-code-releases/<v>/manifest.json`, `platforms.win32-x64.checksum`; see [integrity docs](https://code.claude.com/docs/en/setup#binary-integrity-and-code-signing).

On macOS and Linux, Legion runs `curl -fsSL https://claude.ai/install.sh | bash`. The recipe uses `bash -c` with empty terminal input and `pipefail` so download failures reach Legion. The installer manages `~/.local/bin/claude`. [Claude Code setup guide](https://code.claude.com/docs/en/setup#install-claude-code)

For a container account, the tool Dockerfile uses Claude Code's native Linux installer. It installs the detected host Claude Code version, or resolves the latest release when the host command is absent and no verified image matches.

The packaged tool Dockerfile passes `TOOL_VERSION` to the native Linux installer and uses `latest` when the argument is omitted. The version probe reads the version from the `<version> (Claude Code)` output line. [Claude Code version installation](https://code.claude.com/docs/en/setup#install-a-specific-version)
