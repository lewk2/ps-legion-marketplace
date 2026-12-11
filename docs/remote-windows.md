# Prepare a Windows PC as a remote worker

**HOST** runs Legion and the overseer. **REMOTE** is the Windows worker. The REMOTE administrator prepares a standard Windows user and starts SSH. On HOST, you set up and check the SSH connection, then approve Legion's plan to prepare the account on REMOTE.

## Prepare REMOTE and connect from HOST

1. On REMOTE, open Start, type PowerShell, right-click PowerShell and choose **Run as administrator**. Windows may ask you to approve the elevation or enter the REMOTE administrator's password. Run the setup command.

   ```powershell
   & ([scriptblock]::Create((irm https://raw.githubusercontent.com/BlackGad/ps-legion-marketplace/main/remote.ps1)))
   ```

2. Choose **Install** and enter a dedicated worker user name, or press Enter for `legion`. Setup marks new accounts with the description `Legion worker`. If your chosen name belongs to another kind of account, choose a different name. When the script says **Type the password for legion**, type the worker user's password at the prompt. PowerShell masks it as you type. Windows password policy applies, and the password must exclude the worker user name. The script creates the Windows profile, installs and starts OpenSSH Server, and reports the active network category after checking the firewall. The optional feature download can take several minutes.

3. On HOST, use an existing SSH key or create one. For a new key, press Enter to accept the default path and leave the passphrase empty so Legion can sign in unattended. Keep the private key on HOST.

   ```sh
   ssh-keygen -t ed25519
   ```

   To display the public key on HOST, use the command for your shell. If you use an existing key, use its `.pub` file path.

   Use PowerShell for this command.

   ```powershell
   Get-Content ~/.ssh/id_ed25519.pub
   ```

   Use Command Prompt for this command.

   ```bat
   type %USERPROFILE%\.ssh\id_ed25519.pub
   ```

   On macOS or Linux, use this command.

   ```sh
   cat ~/.ssh/id_ed25519.pub
   ```

4. In the REMOTE setup prompt, paste the whole public key line starting with `ssh-ed25519` or `ssh-rsa`. Record the IPv4 address for the connected Wi-Fi or Ethernet adapter that HOST can reach, along with the SSH host key fingerprint REMOTE prints. Keep REMOTE awake while it is plugged in.

5. On HOST, add this entry to `~/.ssh/config`. Replace `<address>` with the REMOTE IPv4 address, set `User` to the worker user name, and set `IdentityFile` to the matching private key on HOST.

   ```sshconfig
   Host build-box
       HostName <address>
       User legion
       IdentityFile ~/.ssh/id_ed25519
   ```

6. On HOST, connect to REMOTE. Compare the fingerprint in the first SSH prompt with the fingerprint REMOTE printed. Accept it only if they match. Check that you reach the worker's shell without a password prompt, then close the SSH session.

   ```sh
   ssh build-box
   ```

7. On HOST, add the account using `claude` or `codex` in place of `<tool>`. Review the plan and approve it. Legion uses the standard Windows user to prepare the worker and prints the account ID.

   ```sh
   legion account add <tool> --remote build-box
   ```

8. On HOST, sign in with the ID Legion printed. This signs the account in on REMOTE.

   ```sh
   legion account signin <id>
   ```

To skip the Install or Uninstall menu and the user name prompt on REMOTE, pass the action and user name directly. The setup still prompts for any password it needs and for HOST's public key.

```powershell
& ([scriptblock]::Create((irm https://raw.githubusercontent.com/BlackGad/ps-legion-marketplace/main/remote.ps1))) -Install -UserName legion
```

## Uninstall

1. On HOST, settle the worker's runs and remove each Legion account that uses the worker. Then forget the enrollment. You can remove the `Host build-box` entry from `~/.ssh/config` if you no longer use it.

   ```sh
   legion account remove <id>
   ```

   ```sh
   legion remote remove build-box
   ```

2. On REMOTE, sign out the worker user and stop its sessions. Open PowerShell as administrator, run the command below and confirm the removal after checking the user and profile path it shows. Uninstall removes the Windows profile, including its files, and then the local user. It accepts only standard local accounts with the `Legion worker` description. To use the menu, run the setup command from step 1 above and choose **Uninstall**.

   ```powershell
   & ([scriptblock]::Create((irm https://raw.githubusercontent.com/BlackGad/ps-legion-marketplace/main/remote.ps1))) -Uninstall -UserName legion
   ```

3. OpenSSH Server, its service and its firewall rule stay in place. If you also want to remove OpenSSH Server, run the command on REMOTE that matches how it was installed.

   Use this command for the Windows optional feature.

   ```powershell
   Remove-WindowsCapability -Online -Name OpenSSH.Server~~~~0.0.1.0
   ```

   Use this command for the winget package.

   ```powershell
   winget uninstall --id Microsoft.OpenSSH.Preview
   ```

## If something goes wrong

- **Windows rejects the password.** Choose a password that excludes the worker user name and meets the REMOTE password policy. Check the policy in PowerShell on REMOTE.

  ```powershell
  net accounts
  ```

- **Windows cannot download OpenSSH Server.** From another administrator PowerShell window on REMOTE, you can check the optional feature. If it shows `NotPresent` with `DownloadSize` of `0`, or if the download fails, use the winget package. Setup does this automatically when it detects either condition. If you install the package yourself, rerun setup after winget finishes.

  ```powershell
  Get-WindowsCapability -Online -Name OpenSSH.Server~~~~0.0.1.0
  ```

  ```powershell
  winget install --id Microsoft.OpenSSH.Preview -e --source winget
  ```

- **Someone made the profile folder by hand.** Move any files you need out of the folder named by setup, then remove that folder. Rerun setup so Windows can create and register the profile before the script writes the key.
- **SSH times out and REMOTE reports a Public network.** If it is the trusted network that connects HOST and REMOTE, run the command setup prints to change that connection to Private. Rerun setup on REMOTE, then try SSH again from HOST.
- **SSH asks for a password.** Check that HOST uses the private key matching the public key you pasted. On REMOTE, check that `authorized_keys` is in the worker user's actual profile and that only the worker user, SYSTEM and Administrators have access. Rerun setup on REMOTE to fix the file permissions.
- **A preparation step failed.** Rerun the same command on the machine where it failed. REMOTE setup and Legion's account preparation check for work that is already complete.
