# Codex CLI installation hint

When `codex` is missing, run `legion tool install --tool codex` to inspect status and the install method. Show commands when requested or when the owner needs to run them. Ask whether to install Codex CLI. After an explicit yes, run the same command with `--yes`. Legion checks for an existing CLI first. If the owner declines, stop the account flow for this session.

If installation reports a new terminal is needed for PATH, ask the owner to open one and recheck status. If an account setup is waiting, return to [legion-personalisation](../../legion-personalisation/SKILL.md) to finish it before the owner logs in. Never read credentials or tokens.

If winget is unavailable or fails, use [legion-personalisation](../../legion-personalisation/SKILL.md) for choosing, previewing and approving a Windows CLI retry.

Codex CLI supports local and container accounts and SSH accounts on Windows, Linux and macOS.

Legion reads installed plugin state with `codex plugin list --json --marketplace <marketplace>`. It uses `ps-legion-marketplace` for Legion and the pinned marketplace for the knowledge plugin. Legion checks the listed marketplace origin and reads its registered ref from `config.toml` when the listing omits it.

## Platform methods and integrity

On Windows, the default and `--method winget` use `OpenAI.Codex`. `--method msi` and `--method zip` both run the official PowerShell installer. Worker deploy uses that installer in the dedicated login. The installer manages `%LOCALAPPDATA%/Programs/OpenAI/Codex/bin` by default and adds it to the user's PATH. [Codex PowerShell installer](https://chatgpt.com/codex/install.ps1)

The official script verifies payload SHA-256 using release metadata asset `digest` and package checksums.

On macOS and Linux, Legion runs the official standalone installer with `curl -fsSL https://chatgpt.com/codex/install.sh | CODEX_NON_INTERACTIVE=1 sh`. This recipe needs Bash and curl. It runs under `bash -c` with empty terminal input and `pipefail` so download failures reach Legion. The installer runs without Node.js. [Codex installation guide](https://github.com/openai/codex#installing-and-running-codex-cli)

For a container account, the tool Dockerfile installs Codex from the official Linux musl release bundle for x86-64 or ARM64. It places `codex` and its code-mode host in `/usr/local/bin` alongside the exec server when the bundle declares one. An HTTP 404 for the bundle selects the standalone binary. Other download or archive errors stop the build.

The Dockerfile uses the `rust-v<version>` release tag when given the detected host version in `TOOL_VERSION` and checks it against the `codex-cli <version>` output line. If the host command is absent and no verified image matches, it uses GitHub's latest release. [Codex release assets](https://github.com/openai/codex/releases/latest)
