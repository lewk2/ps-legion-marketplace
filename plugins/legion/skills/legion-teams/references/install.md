# Install Teams for Claude or Codex

Preview the optional dependencies with `legion setup --teams`. After the owner approves, answer `y` at the prompt or run `legion setup --teams --yes`. Windows Credential Locker and Linux Secret Service have unit-test coverage and are awaiting live verification. Live vault verification covers macOS Keychain.

Reuse your existing personal Teams app and socket-mode bot for either client. If you already paired the chat, keep the same binding when switching clients.

For Claude, use `legion account add claude` to create a separate local account for your Team or Enterprise seat. Follow the add plan to install Legion for that account with the owner's approval, then have the owner run the printed sign-in command.

An org Owner enables **Organization settings → Claude Code → Channels** so the effective setting is `channelsEnabled: true`. Under **Organization settings → Claude Code → Managed settings**, include Legion and every other desired entry in `allowedChannelPlugins`. The list replaces the default. The `settings.json` example `{"channelsEnabled": true, "allowedChannelPlugins": [{"marketplace":"ps-legion-marketplace","plugin":"legion"}, {"plugin": "telegram", "marketplace": "claude-plugins-official"}]}` approves Legion and keeps the official Telegram channel available. Restart the Claude session after changing the policy. [Claude's channel policy guide](https://code.claude.com/docs/en/channels#enterprise-controls)

In Claude's MCP log for the Legion Teams server, `Channel notifications skipped: channels not enabled by org policy` means an org Owner needs to enable channels. `Channel notifications skipped: plugin legion@ps-legion-marketplace is not on the approved channels allowlist`, or the variant `not on your org's approved channels list`, means the effective allowlist needs a Legion entry.

## Create the bot and set up its identity

1. Sign in to Teams Developer Portal with your Microsoft Entra work or school account in the tenant where you will use the bot. Under **Tools → Bot management → Teams-managed bots**, create a bot with its own Entra app registration and find the client ID on the bot's page. Ask your IT admin for any required admin consent. [Teams Developer Portal](https://dev.teams.microsoft.com/), [Microsoft's registration guide](https://learn.microsoft.com/en-us/microsoftteams/platform/agents-in-teams/registering-agent-teams-platform)
2. In **Bot management**, open the bot's **Configure** page. Under **Delivery method**, choose **Socket mode** and save. Microsoft offers socket mode in public preview for new bots. Legion uses it for this private deployment. [Microsoft's delivery guide](https://learn.microsoft.com/en-us/microsoftteams/platform/agents-in-teams/configure-delivery-methods-for-agents)

## Package and install the personal app

1. In Developer Portal, create an app under **Apps** and fill in **Basic information** and **Branding**. Under **App features → Bot**, select the bot you created and choose **Personal** as its only scope. The Teams app has its own app ID. In the manifest, `bots[].botId` is the bot's application client ID and `bots[].scopes` is `["personal"]`. [Developer Portal app configuration](https://learn.microsoft.com/en-us/microsoftteams/platform/concepts/build-and-test/manage-your-apps-in-developer-portal)
2. Download the app package from **Publish → App package**. The root of the ZIP contains `manifest.json` and the two PNG icons, one color and one outline. If you make the ZIP yourself, zip the files directly. Use **Publish → App validation** to validate the package and fix any errors before uploading. [App package requirements](https://learn.microsoft.com/en-us/microsoftteams/platform/concepts/build-and-test/apps-package)
3. In Teams, select **Apps → Manage your apps → Upload an app → Upload a custom app**. Select the ZIP, choose **Add**, then **Open** to reach the personal chat. If you see “Permissions needed. Ask your IT admin” or the upload option is missing, ask your tenant's Teams admin to allow custom app upload and installation for your account. Use Teams on the web if the desktop app install fails. With the personal chat open, follow the [connection guide](connect.md) to pair. [Custom app upload](https://learn.microsoft.com/en-us/microsoftteams/platform/concepts/deploy-and-publish/apps-upload)
