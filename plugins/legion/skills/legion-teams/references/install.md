# Install Teams for Codex

Preview the optional dependencies with `legion setup --teams`. After the owner approves, answer `y` at the prompt or run `legion setup --teams --yes`. Windows Credential Locker and Linux Secret Service have unit-test coverage and are awaiting live verification. Live vault verification covers macOS Keychain.

## Create the bot and set up its identity

1. Sign in to Teams Developer Portal with your Microsoft Entra work or school account in the tenant where you will use the bot. Under **Tools → Bot management → Teams-managed bots**, create a bot with its own Entra app registration and find the client ID on the bot's page. Ask your IT admin for any required admin consent. [Teams Developer Portal](https://dev.teams.microsoft.com/), [Microsoft's registration guide](https://learn.microsoft.com/en-us/microsoftteams/platform/agents-in-teams/registering-agent-teams-platform)
2. In **Bot management**, open the bot's **Configure** page. Under **Delivery method**, choose **Socket mode** and save. Microsoft offers socket mode in public preview for new bots. Legion uses it for this private deployment. [Microsoft's delivery guide](https://learn.microsoft.com/en-us/microsoftteams/platform/agents-in-teams/configure-delivery-methods-for-agents)
3. When ready to pair, use **Tools → Bot management → your bot → Client secrets** in Developer Portal to create the secret. The [connection guide](connect.md) shows where to find the tenant ID and how to use the Entra admin center as an alternative.

## Package and install the personal app

1. In Developer Portal, create an app under **Apps** and fill in **Basic information** and **Branding**. Under **App features → Bot**, select the bot you created and choose **Personal** as its only scope. The Teams app has its own app ID. In the manifest, `bots[].botId` is the bot's application client ID and `bots[].scopes` is `["personal"]`. [Developer Portal app configuration](https://learn.microsoft.com/en-us/microsoftteams/platform/concepts/build-and-test/manage-your-apps-in-developer-portal)
2. Download the app package from **Publish → App package**. The root of the ZIP contains `manifest.json` and the two PNG icons, one color and one outline. If you make the ZIP yourself, zip the files directly. Use **Publish → App validation** to validate the package and fix any errors before uploading. [App package requirements](https://learn.microsoft.com/en-us/microsoftteams/platform/concepts/build-and-test/apps-package)
3. In Teams, select **Apps → Manage your apps → Upload an app → Upload a custom app**. Select the ZIP, choose **Add**, then **Open** to reach the personal chat. If you see “Permissions needed. Ask your IT admin” or the upload option is missing, ask your tenant's Teams admin to allow custom app upload and installation for your account. Use Teams on the web if the desktop app install fails. [Custom app upload](https://learn.microsoft.com/en-us/microsoftteams/platform/concepts/deploy-and-publish/apps-upload)

With the personal chat open, use the [connection guide](connect.md) to pair.
