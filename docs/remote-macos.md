# Prepare a Mac as a remote worker

**HOST** runs Legion and the overseer. **REMOTE** is the Mac. The REMOTE administrator prepares a dedicated standard login and enables SSH for it.

## Prepare REMOTE and connect from HOST

1. On REMOTE, open **System Settings → Users & Groups**, choose **Add User**, and create a **Standard** user such as `legion`. Make sure Git is available. If needed, run `xcode-select --install` on REMOTE and complete the installation. [Apple's Command Line Tools guide](https://developer.apple.com/documentation/xcode/installing-the-command-line-tools/)
2. In **System Settings → General → Sharing**, turn on **Remote Login**. Open its details, set **Allow access for** to **Only these users**, and add the worker user. Note the address shown in the SSH command. [Apple's Remote Login guide](https://support.apple.com/guide/mac-help/allow-a-remote-computer-to-access-your-mac-mchlp1066/mac)
3. On HOST, use an existing SSH key or create one with `ssh-keygen -t ed25519`. For a new key, accept the default path and leave the passphrase empty so Legion can connect unattended. Keep the private key on HOST. Show the public key with `cat ~/.ssh/id_ed25519.pub` on macOS and Linux (`Get-Content ~/.ssh/id_ed25519.pub` in PowerShell on Windows). For an existing key, use its `.pub` file path.
4. Sign in locally as the worker user on REMOTE and run these commands from that login so it owns the directory and file. Add the entire public key as its own line in `~/.ssh/authorized_keys`, preserving any existing entries. If either path already exists, check that the worker user owns it.

   ```sh
   mkdir -p ~/.ssh
   chmod 700 ~/.ssh
   touch ~/.ssh/authorized_keys
   chmod 600 ~/.ssh/authorized_keys
   ```

5. Back in the administrator's terminal on REMOTE, read the SSH host key fingerprint. If the host key file is missing, run `sudo ssh-keygen -A` to generate missing host keys, then read the fingerprint.

   ```sh
   sudo ssh-keygen -lf /etc/ssh/ssh_host_ed25519_key.pub
   ```

6. On HOST, set up the `build-box` SSH alias with the address, worker username and matching private key. Run `ssh build-box` and accept the ED25519 fingerprint in the first prompt only if it matches the one from REMOTE. Check that SSH opens the worker's shell without a password prompt, then close the session. [Set up a worker](reference.md#set-up-a-worker)
7. If the Mac will sleep, test `ssh build-box` from HOST after it sleeps. Enable **Wake for network access** if available and test again. If HOST still cannot reach it, keep the Mac awake while it serves as a worker. [Apple's sleep and wake settings](https://support.apple.com/en-ie/guide/mac-help/mchle41a6ccd/mac)

## Remove the worker login

After [retiring the worker on HOST](reference.md#host-checklist), stop the worker user's sessions and sign it out on REMOTE. Remove it from the Remote Login allowlist, or turn off Remote Login if nothing else uses it. In **System Settings → Users & Groups**, delete the worker user and choose whether to archive, keep or delete its home folder. [Apple's account removal guide](https://support.apple.com/en-tm/guide/mac-help/mchlp1557/mac)

## On HOST

Once SSH works, follow the [host checklist](reference.md#host-checklist) to add the account, sign in, collect the first task, deploy updates and retire the worker.
