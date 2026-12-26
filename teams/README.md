# Test a personal Teams chat with Legion

Run one copy on the same computer and under the same login as Legion. **Use a spare bot.** Two programs on one bot take each other's messages.

## Prepare

- Use Linux, macOS or Windows with uv, Python 3.12.4 or later and an unlocked system keyring (Secret Service, Keychain or Windows Credential Manager). A headless Linux login may lack Secret Service.
- Get this branch. It holds Legion and the Teams program at matching versions.

  ```sh
  git clone --branch teams-program https://github.com/lewk2/ps-legion-marketplace.git legion-teams-test
  cd legion-teams-test
  ```

- Install Legion from it with the full path of that folder: `sh install.sh --source "$PWD"` on Linux or macOS, or `.\install.ps1 -Source $PWD` in PowerShell. Review the plan before you say yes. It replaces the Legion on that machine. Then check `legion service status` and have a Guardian ready in `legion`.
- Prepare the Teams program: `cd teams`, then `uv sync --locked`.

## Make a bot

1. Sign in to [Teams Developer Portal](https://dev.teams.microsoft.com/) with your work or school account in the tenant you'll use. Under **Tools → Bot management → Teams-managed bots**, create a bot with its own single-tenant Entra app registration. Find its application (client) ID and directory (tenant) ID. In the Entra app registration under **Certificates & secrets**, create a client secret and keep its **Value** for setup. Ask IT for any required consent.
2. Open the bot's **Configure → Delivery method**, select **Socket mode** and save. This preview needs an eligible new bot.
3. Under **Apps**, create an app. Fill in **Basic information** and **Branding**. Under **App features → Bot**, select the bot and choose **Personal** as its only scope. The Teams app has a different ID. Use the bot's client ID for setup.
4. Validate under **Publish → App validation** and download the ZIP from **Publish → App package**. In Teams choose **Apps → Manage your apps → Upload an app → Upload a custom app**, select the ZIP, then **Add → Open**. If upload is missing, ask your Teams admin to allow it.

## Connect and test

1. Run `uv run legion-teams setup`. Enter the bot credentials, then send just the six digits in the personal chat. Check the Entra object ID before typing `yes`. The display name is unverified.
2. **Now** open `legion` in another terminal. Choose **Channels → Connect a channel → Own program** and give it an ID such as `teams-test`. Select only **text** to Legion, **text** and optionally **emojis** from Legion, and **simple** mode. Turn off **files**. Choose **Make the key**.
3. Paste the **Address file** path and key into setup. The file follows port changes. A literal `127.0.0.1:port` also works until the port changes. An unused key expires in ten minutes. Use **Change the key** if it expires.
4. In Legion choose **Talk with a Guardian** and select the Guardian. Run `uv run legion-teams run` and leave it open. Try **Send a test message** on the channel page, then write a new plain message in Teams. Resend anything written during setup. Six digits alone are reserved for pairing.
5. Leave **Orders** off for the first tests. To enable them open the channel's **all messages → Orders**, check the Guardian and repository, and type `yes`. Anyone controlling the channel can approve dangerous work in your name. Wait until the time shown. Quotes, replies and uncertain authorship count as information.

Edits and attachments get a short reply. Guardian reactions support 👍 ❤️ 👀 ✅ 🚀 📌 on numeric message IDs. Check the chat before repeating a message marked **may have arrived**, especially after a restart.

## Remove

Stop with Ctrl+C. In Legion choose **Delete this channel**, then run `uv run legion-teams forget` and type `yes`. This removes one keyring entry and the private settings database, including pending send IDs. Revoke the spare secret in Entra and uninstall the Teams app when finished.

**Tested offline only.** Live sign-in, Socket Mode delivery and redelivery, actual chat fields, reactions and system keyrings need a machine test. macOS and Windows have not been exercised.

Please send back just the terminal reason lines from the test. Leave out the pairing code, account details and chat text.

- **Pairing code not accepted** explains why setup ignored a possible code. Each reason appears once per setup.
- **Brought as information** means Legion received the text but cannot treat it as your instruction.
- **Refused** means the message was not accepted. The line explains why.
