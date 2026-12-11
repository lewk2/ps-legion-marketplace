# Prepare a Linux PC as a remote worker

**HOST** runs Legion and the overseer. **REMOTE** is the Linux worker. The REMOTE administrator prepares a standard Linux user and starts SSH. On HOST, you set up and check the SSH connection, then approve Legion's plan to prepare the account on REMOTE.

## Prepare REMOTE and connect from HOST

1. On REMOTE, open a terminal as an administrator and run the setup command. If you are already root, use `sh` in place of `sudo sh`.

   ```sh
   curl -fsSL https://raw.githubusercontent.com/BlackGad/ps-legion-marketplace/main/remote.sh | sudo sh
   ```

2. Choose **Install** and enter a dedicated worker user name, or press Enter for `legion`. Setup marks new accounts with the comment `Legion worker`, gives the user a home and a Bash shell, and locks its password for key-only sign-in. If your chosen name belongs to another kind of account or a member of `sudo`, `wheel` or `admin`, choose a different name.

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

4. In the REMOTE setup prompt, paste the whole public key line starting with `ssh-ed25519` or `ssh-rsa`. Review and approve any commands setup shows to install missing packages or allow inbound SSH. Setup enables and starts SSH on systemd. If it prints commands to start SSH, run them on REMOTE. Record the IPv4 address that HOST can reach and the SSH host key fingerprint REMOTE prints. Keep REMOTE awake while it is plugged in.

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

7. On HOST, add the account using `claude` or `codex` in place of `<tool>`. Review the plan and approve it. Legion uses the standard Linux user to prepare the worker and prints the account ID.

   ```sh
   legion account add <tool> --remote build-box
   ```

8. On HOST, sign in with the ID Legion printed. This signs the account in on REMOTE.

   ```sh
   legion account signin <id>
   ```

To skip the Install or Uninstall menu and the user name prompt on REMOTE, pass the action and user name directly. Setup still asks for HOST's public key and any approvals it needs.

```sh
curl -fsSL https://raw.githubusercontent.com/BlackGad/ps-legion-marketplace/main/remote.sh | sudo sh -s -- --install --user legion
```

## Uninstall

1. On HOST, settle the worker's runs and remove each Legion account that uses the worker. Then forget the enrollment. You can remove the `Host build-box` entry from `~/.ssh/config` if you no longer use it.

   ```sh
   legion account remove <id>
   ```

   ```sh
   legion remote remove build-box
   ```

2. On REMOTE, sign out the worker user and stop its sessions. Run the command below and confirm the removal after checking the user and home path it shows. Uninstall removes the account and its home, including all its files. It accepts only standard accounts with the `Legion worker` comment and no running processes. To use the menu, run the setup command from step 1 above and choose **Uninstall**.

   ```sh
   curl -fsSL https://raw.githubusercontent.com/BlackGad/ps-legion-marketplace/main/remote.sh | sudo sh -s -- --uninstall --user legion
   ```

3. OpenSSH Server, its service, the installed packages and any SSH firewall rules stay in place.

## If something goes wrong

- **REMOTE has no `curl`.** Install `curl` with the REMOTE package manager to use the download command. If you already have a copy of `remote.sh` on REMOTE, use `sudo sh remote.sh` from a terminal.
- **Setup cannot install a package.** Check the package manager's error on REMOTE. Refresh its package lists or enable the repository that provides the missing package, then rerun setup.
- **A worker path already exists or points to a link.** For a new login, move any existing home folder out of the way so setup can create the home. For an existing worker, use an ordinary worker-owned home and `.ssh` directory and an ordinary `authorized_keys` file.
- **SSH times out.** Check the REMOTE address and whether the SSH service is running. If the REMOTE network interface uses a firewalld zone other than the one setup displayed, ask the REMOTE administrator to allow SSH in the zone that connects HOST and REMOTE. If the SSH service uses a custom port, have the administrator check the port and firewall rules.
- **SSH asks for a password or rejects the key.** Check that HOST uses the private key matching the key you pasted. Rerun setup on REMOTE to check `.ssh` and `authorized_keys`. If the server still rejects the key, have the REMOTE administrator check the worker's effective SSH settings and account status.
- **A preparation step failed.** Rerun the same command on the machine where it failed. REMOTE setup and Legion's account preparation check for work that is already complete.
