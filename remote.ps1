param(
    [switch]$Install,
    [switch]$Uninstall,
    [string]$UserName,
    [switch]$NoRun
)

# The REMOTE administrator runs this in Windows PowerShell 5.1 or PowerShell 7.
$remoteWorkerDescription = 'Legion worker'
$remoteOpenSshCapability = 'OpenSSH.Server~~~~0.0.1.0'
$remoteOpenSshPackage = 'Microsoft.OpenSSH.Preview'

function Test-RemoteAdministrator {
    $principal = [Security.Principal.WindowsPrincipal]::new([Security.Principal.WindowsIdentity]::GetCurrent())
    return $principal.IsInRole([Security.Principal.WindowsBuiltInRole]::Administrator)
}

function Test-RemoteKey {
    param([string]$Line)
    if ($Line -cnotmatch '\A(ssh-ed25519|ssh-rsa)[ \t]+([A-Za-z0-9+/]+={0,2})(?:[ \t]+[^\r\n]*)?\z') { return $false }
    $type = $Matches[1]
    try { $bytes = [Convert]::FromBase64String($Matches[2]) } catch [FormatException] { return $false }
    # An OpenSSH public key starts with a length and the key type, then contains the public key data.
    return $bytes.Length -gt (8 + $type.Length) -and $bytes[0] -eq 0 -and $bytes[1] -eq 0 -and
        $bytes[2] -eq 0 -and $bytes[3] -eq $type.Length -and
        [Text.Encoding]::ASCII.GetString($bytes, 4, $type.Length) -ceq $type
}

function Get-RemoteProfile {
    param($User)
    return Get-CimInstance -ClassName Win32_UserProfile -Filter "SID = '$($User.SID)'"
}

function Assert-RemoteProfileFolder {
    param([string]$Path, $WorkerProfile)
    if (-not $WorkerProfile -and (Get-Item -LiteralPath $Path -Force -ErrorAction SilentlyContinue)) {
        throw "Windows has no profile at $Path. Remove the folder after saving any files you need, then run setup again."
    }
}

function Assert-RemoteWorkerUser {
    param($User)
    if ([int](([string]$User.SID -split '-')[-1]) -lt 1000) {
        throw 'Choose the worker user. Windows built-in users cannot be used here.'
    }
    if ($User.Description -cne $remoteWorkerDescription) {
        throw "The local user $($User.Name) lacks the Legion worker description. Choose a different user name for setup or use the name of an existing Legion worker."
    }
    # The Administrators SID works on Windows in any display language.
    $administrators = Get-LocalGroupMember -SID 'S-1-5-32-544' -ErrorAction Stop
    if ($User.SID -in $administrators.SID) {
        throw "The local user $($User.Name) belongs to Administrators. Choose a standard Legion worker user."
    }
}

function Initialize-RemoteUser {
    param([string]$Name)
    $user = Get-LocalUser -Name $Name -ErrorAction SilentlyContinue
    $workerProfile = $null
    if ($user) {
        Assert-RemoteWorkerUser $user
        if (-not $user.Enabled) { throw "The Legion worker $Name is disabled. Enable it or choose a different user name for setup." }
        $workerProfile = Get-RemoteProfile $user
    }
    $profilesDirectory = (Get-ItemProperty 'HKLM:\SOFTWARE\Microsoft\Windows NT\CurrentVersion\ProfileList').ProfilesDirectory
    Assert-RemoteProfileFolder (Join-Path ([Environment]::ExpandEnvironmentVariables($profilesDirectory)) $Name) $workerProfile

    $password = $null
    if ($user) {
        Write-Host "skip: local user $Name (already done)"
        if ($user.PasswordExpires) {
            Write-Host "Setting the password for $Name to never expire."
            Set-LocalUser -SID $user.SID -PasswordNeverExpires $true
        } else {
            Write-Host 'skip: password expiration (already done)'
        }
    } else {
        Write-Host "Windows password policy applies. The password must not contain the user name $Name."
        while (-not $user) {
            $password = Read-Host "Type the password for $Name" -AsSecureString
            Write-Host "Creating the local user $Name."
            try {
                $user = New-LocalUser -Name $Name -Password $password -PasswordNeverExpires -Description $remoteWorkerDescription -ErrorAction Stop
            } catch {
                if ($_.CategoryInfo.Reason -ne 'InvalidPasswordException') { throw }
                Write-Host 'Windows rejected the password. Run net accounts to see the password policy, then try again.'
            }
        }
    }

    # Well-known group SIDs work on Windows in any display language.
    $users = Get-LocalGroupMember -SID 'S-1-5-32-545'
    if ($user.SID -in $users.SID) {
        Write-Host 'skip: Users group membership (already done)'
    } else {
        Write-Host "Adding $Name to the Users group."
        Add-LocalGroupMember -SID 'S-1-5-32-545' -Member $user
    }

    if ($workerProfile) {
        Write-Host 'skip: Windows user profile (already done)'
    } else {
        if (-not $password) { $password = Read-Host "Type the password for $Name" -AsSecureString }
        $credential = [pscredential]::new(".\$Name", $password)
        Write-Host "Creating the Windows profile for $Name."
        Start-Process (Join-Path $env:SystemRoot 'System32\cmd.exe') -ArgumentList '/c exit' -Credential $credential `
            -LoadUserProfile -WorkingDirectory $env:SystemRoot -Wait
        $workerProfile = Get-RemoteProfile $user
    }
    if (-not $workerProfile.LocalPath -or -not (Test-Path -LiteralPath $workerProfile.LocalPath -PathType Container)) {
        throw "Windows did not report a profile folder for $Name. Check the password and run setup again."
    }
    return @{ User = $user; Path = $workerProfile.LocalPath }
}

function Install-RemoteOpenSsh {
    $capabilityResult = $null
    Write-Host 'Checking the Windows OpenSSH Server optional feature.'
    try {
        $feature = Get-WindowsCapability -Online -Name $remoteOpenSshCapability -ErrorAction Stop
        if ($feature.State -eq 'NotPresent' -and $null -ne $feature.DownloadSize -and $feature.DownloadSize -eq 0) {
            Write-Host 'Windows reports an OpenSSH download size of zero.'
        } else {
            Write-Host 'Installing the Windows OpenSSH Server optional feature. This can take several minutes.'
            $capabilityResult = Add-WindowsCapability -Online -Name $remoteOpenSshCapability -ErrorAction Stop
            if ($null -ne $capabilityResult.DownloadSize -and $capabilityResult.DownloadSize -eq 0) {
                Write-Host 'Windows reports an OpenSSH download size of zero.'
            }
        }
    } catch {
        Write-Host "The OpenSSH optional feature failed. $($_.Exception.Message)"
    }
    if (Get-Service -Name sshd -ErrorAction SilentlyContinue) { return }
    if ($capabilityResult.RestartNeeded) { throw 'Restart REMOTE to finish installing OpenSSH Server, then run setup again.' }

    $winget = Get-Command winget.exe -ErrorAction SilentlyContinue
    if (-not $winget) { throw 'OpenSSH Server is unavailable. Make winget available, then run setup again.' }
    Write-Host 'Installing OpenSSH Server from the winget source.'
    & $winget.Source install --id $remoteOpenSshPackage -e --source winget | Out-Host
    if ($LASTEXITCODE -ne 0 -or -not (Get-Service -Name sshd -ErrorAction SilentlyContinue)) {
        throw 'Winget did not install the sshd service. Check the winget output and run setup again.'
    }
}

function Get-RemoteSshFirewallProfiles {
    $ports = Get-NetFirewallPortFilter -PolicyStore ActiveStore | Where-Object {
        $_.Protocol -in @('TCP', '6') -and $_.LocalPort -contains '22'
    }
    if (-not $ports) { return }
    $ports | Get-NetFirewallRule | Where-Object {
        $_.Enabled -eq 'True' -and $_.Direction -eq 'Inbound' -and $_.Action -eq 'Allow'
    } | ForEach-Object { ([string]$_.Profile) -split '\s*,\s*' }
}

function Enable-RemoteSsh {
    $service = Get-Service -Name sshd
    if ($service.Status -eq 'Running') {
        Write-Host 'skip: start sshd (already done)'
    } else {
        Write-Host 'Starting sshd.'
        Start-Service -Name sshd
    }
    if ($service.StartType -eq 'Automatic') {
        Write-Host 'skip: automatic start for sshd (already done)'
    } else {
        Write-Host 'Setting sshd to start automatically.'
        Set-Service -Name sshd -StartupType Automatic
    }
    Write-Host 'Checking the firewall for inbound TCP 22 rules.'
    $connections = @(Get-NetConnectionProfile)
    $activeProfiles = @(foreach ($connection in $connections) {
        if ($connection.NetworkCategory -eq 'DomainAuthenticated') { 'Domain' }
        else { [string]$connection.NetworkCategory }
    })
    $allowedProfiles = @(Get-RemoteSshFirewallProfiles)
    $missingProfiles = @($activeProfiles | Where-Object { $_ -notin $allowedProfiles -and 'Any' -notin $allowedProfiles })
    if ($activeProfiles.Count -and -not $missingProfiles.Count) {
        Write-Host 'skip: inbound firewall rule for TCP 22 on active profiles (already done)'
    } elseif ('Private' -notin $allowedProfiles -and 'Any' -notin $allowedProfiles) {
        Write-Host 'Allowing inbound TCP 22 on Private networks.'
        New-NetFirewallRule -DisplayName 'Legion OpenSSH Server (sshd)' -Enabled True -Direction Inbound `
            -Protocol TCP -LocalPort 22 -Action Allow -Profile Private | Out-Null
    }
    if (-not $connections.Count) { Write-Host 'REMOTE has no active network connection.' }
    foreach ($connection in $connections) {
        Write-Host "Active REMOTE network $($connection.InterfaceAlias) is $($connection.NetworkCategory)."
        if ($connection.NetworkCategory -eq 'Public') {
            Write-Host 'If this is the trusted network that connects HOST and REMOTE, set it to Private on REMOTE.'
            Write-Host "  Set-NetConnectionProfile -InterfaceIndex $($connection.InterfaceIndex) -NetworkCategory Private"
            Write-Host 'Run setup again after changing the network category to check the firewall.'
        }
    }
    if ('Domain' -in $missingProfiles) {
        Write-Host 'Ask the REMOTE network administrator to allow inbound SSH on the Domain profile if HOST uses that connection.'
    }
}

function Set-RemoteKeyPermissions {
    param([string]$Path, [string]$UserSid)
    $allowed = @($UserSid, 'S-1-5-18', 'S-1-5-32-544')
    $acl = Get-Acl -LiteralPath $Path
    $rules = $acl.GetAccessRules($true, $false, [Security.Principal.SecurityIdentifier])
    $extra = @($rules | Where-Object { $_.IdentityReference.Value -notin $allowed -or $_.AccessControlType -ne 'Allow' })
    $fullControl = @($rules | Where-Object { $_.FileSystemRights -eq 'FullControl' -and $_.AccessControlType -eq 'Allow' })
    $owner = $acl.GetOwner([Security.Principal.SecurityIdentifier]).Value
    if ($acl.AreAccessRulesProtected -and $rules.Count -eq 3 -and $extra.Count -eq 0 -and
            (@($fullControl.IdentityReference.Value | Select-Object -Unique).Count -eq 3) -and $owner -eq $UserSid) {
        Write-Host 'skip: authorized_keys permissions (already done)'
        return
    }
    Write-Host 'Locking authorized_keys to the worker user, SYSTEM and Administrators.'
    if ($extra.Count) {
        foreach ($rule in $extra) { $acl.RemoveAccessRuleSpecific($rule) }
        Set-Acl -LiteralPath $Path -AclObject $acl
    }
    $icacls = Join-Path $env:SystemRoot 'System32\icacls.exe'
    $grants = @($allowed | ForEach-Object { "*${_}:F" })
    & $icacls $Path /inheritance:r /grant:r @grants | Out-Host
    if ($LASTEXITCODE -ne 0) { throw 'Could not lock authorized_keys. Check its permissions and run setup again.' }
    if ($owner -ne $UserSid) {
        & $icacls $Path /setowner "*$UserSid" | Out-Host
        if ($LASTEXITCODE -ne 0) { throw 'Could not set the owner of authorized_keys. Check its permissions and run setup again.' }
    }
}

function Add-RemoteAuthorizedKey {
    param([string]$ProfilePath, [string]$UserSid)
    do {
        $key = (Read-Host 'Paste one HOST public key line from your .pub file').Trim()
        if (Test-RemoteKey $key) { break }
        Write-Host 'Use one public key line starting with ssh-ed25519 or ssh-rsa.'
    } while ($true)

    $ssh = Join-Path $ProfilePath '.ssh'
    $path = Join-Path $ssh 'authorized_keys'
    foreach ($location in @($ProfilePath, $ssh, $path)) {
        $item = Get-Item -LiteralPath $location -Force -ErrorAction SilentlyContinue
        if ($item -and (($item.Attributes -band [IO.FileAttributes]::ReparsePoint) -or $item.LinkType -eq 'HardLink')) {
            throw "Use an ordinary folder or file in place of the link at $location."
        }
    }
    if (-not (Test-Path -LiteralPath $ssh)) { New-Item -ItemType Directory -Path $ssh | Out-Null }
    if (-not (Test-Path -LiteralPath $path)) { New-Item -ItemType File -Path $path | Out-Null }
    $keyFields = $key -split '[ \t]+', 3
    $identity = [regex]::Escape($keyFields[0]) + '[ \t]+' + [regex]::Escape($keyFields[1]) + '(?:[ \t]|\z)'
    # The optional first field can contain quoted spaces and escaped quotes.
    $options = '(?:(?:[^" \t]|"(?:\\"|\\(?!")|[^"\\])*")+[ \t]+)?'
    if (@(Get-Content -LiteralPath $path) -cmatch ('\A[ \t]*(?!#)' + $options + $identity)) {
        Write-Host 'skip: authorized_keys (already done)'
    } else {
        Write-Host 'Saving the HOST public key in authorized_keys.'
        # Copy existing bytes before appending. Windows keeps the destination's ACL on replace.
        $temporary = Join-Path $ssh ([IO.Path]::GetRandomFileName())
        try {
            $existing = [IO.File]::ReadAllBytes($path)
            [IO.File]::WriteAllBytes($temporary, $existing)
            $newline = [Environment]::NewLine
            $entry = $key + $newline
            if ($existing.Length -gt 0 -and $existing[-1] -ne 10) { $entry = $newline + $entry }
            [IO.File]::AppendAllText($temporary, $entry)
            [IO.File]::Replace($temporary, $path, [NullString]::Value)
        } finally {
            if (Test-Path -LiteralPath $temporary) { Remove-Item -LiteralPath $temporary -Force }
        }
    }
    Set-RemoteKeyPermissions $path $UserSid
}

function Show-RemoteHostSteps {
    param([string]$Name)
    Write-Host 'REMOTE IPv4 addresses on connected physical adapters'
    $adapters = @(Get-NetAdapter -Physical | Where-Object Status -eq Up)
    $addresses = @(Get-NetIPAddress -AddressFamily IPv4 | Where-Object { $_.InterfaceIndex -in $adapters.ifIndex })
    foreach ($address in $addresses) { Write-Host "  $($address.InterfaceAlias)  $($address.IPAddress)" }
    if (-not $addresses) { Write-Host '  Connect REMOTE to a network to get an IPv4 address.' }

    $service = Get-CimInstance -ClassName Win32_Service -Filter "Name = 'sshd'"
    if ($service.PathName -notmatch '^"?(.+?sshd\.exe)(?:"|\s|$)') { throw 'Could not find the OpenSSH Server executable.' }
    $sshd = [Environment]::ExpandEnvironmentVariables($Matches[1])
    $keygen = Join-Path (Split-Path -Parent $sshd) 'ssh-keygen.exe'
    $hostKey = Join-Path $env:ProgramData 'ssh\ssh_host_ed25519_key.pub'
    Write-Host 'REMOTE SSH host key fingerprint'
    & $keygen -lf $hostKey | Out-Host
    if ($LASTEXITCODE -ne 0) { throw 'Could not read the REMOTE SSH host key fingerprint.' }

    Write-Host 'On HOST, put this in ~/.ssh/config. Use an IPv4 address shown above.'
    Write-Host 'Host build-box'
    Write-Host '    HostName <address>'
    Write-Host ('    User "{0}"' -f $Name)
    Write-Host '    IdentityFile ~/.ssh/id_ed25519'
    Write-Host 'Set IdentityFile to the matching private key on HOST if you used a different key.'
    Write-Host 'On HOST, connect and compare the fingerprint above before accepting it.'
    Write-Host '  ssh build-box'
    Write-Host 'After SSH works without a password prompt, run this on HOST with claude or codex in place of <tool>.'
    Write-Host '  legion account add <tool> --remote build-box'
    Write-Host 'Keep REMOTE awake while it is plugged in so HOST can reach it.'
}

function Get-RemoteUninstallPlan {
    param([string]$Name)
    $user = Get-LocalUser -Name $Name -ErrorAction SilentlyContinue
    if (-not $user) { return }
    Assert-RemoteWorkerUser $user
    $workerProfile = Get-RemoteProfile $user
    if ($workerProfile.Special) { throw 'Choose the worker user. Windows system profiles cannot be removed here.' }
    if ($workerProfile.Loaded) { throw "Sign out $Name and stop its sessions on REMOTE before running uninstall again." }
    return @{ User = $user; Profile = $workerProfile }
}

function Remove-RemoteWorker {
    param([string]$Name)
    $plan = Get-RemoteUninstallPlan $Name
    Write-Host 'On HOST, settle the worker runs and remove each Legion account that uses this worker. Then forget the enrollment.'
    Write-Host '  legion account remove <id>'
    Write-Host '  legion remote remove <alias>'
    if ($plan) {
        Write-Host "Uninstall will remove the local user $Name on REMOTE."
        if ($plan.Profile) { Write-Host "Uninstall will remove the profile and all its files at $($plan.Profile.LocalPath)." }
        if ((Read-Host 'Remove the worker user and its profile? [y/N]') -notmatch '\A(y|yes)\z') {
            return 'REMOTE uninstall cancelled.'
        }
        if ($plan.Profile) {
            Write-Host "Removing the Windows profile for $Name."
            Remove-CimInstance -InputObject $plan.Profile
        } else {
            Write-Host 'skip: Windows user profile (already done)'
        }
        Write-Host "Removing the local user $Name."
        Remove-LocalUser -SID $plan.User.SID
    } else {
        Write-Host "skip: local user and profile for $Name (already done)"
    }
    Write-Host 'OpenSSH Server stays available on REMOTE. To remove it yourself, use the command for how it was installed.'
    Write-Host "  Remove-WindowsCapability -Online -Name $remoteOpenSshCapability"
    Write-Host "  winget uninstall --id $remoteOpenSshPackage"
    return 'REMOTE uninstall complete.'
}

function Invoke-RemoteSetup {
    param([switch]$Install, [switch]$Uninstall, [string]$Name)
    $ErrorActionPreference = 'Stop'
    if (-not (Test-RemoteAdministrator)) {
        throw 'On REMOTE, open Start, type PowerShell, right-click PowerShell and choose Run as administrator.'
    }
    if ($Install -and $Uninstall) { throw 'Choose either -Install or -Uninstall.' }
    if (-not $Install -and -not $Uninstall) {
        Write-Host '1. Install'
        Write-Host '2. Uninstall'
        switch (Read-Host 'Choose 1 or 2') {
            '1' { $Install = $true }
            '2' { $Uninstall = $true }
            default { return 'REMOTE setup cancelled.' }
        }
    }
    if (-not $Name) { $Name = Read-Host 'Worker user name [legion]' }
    if (-not $Name) { $Name = 'legion' }
    if ($Name.Length -gt 20 -or $Name -match '["/\\\[\]:;|=,+*?<>@\p{C}]|[ .]\z') {
        throw 'Use a valid Windows user name of up to 20 characters that ends without a space or period.'
    }
    if ($Uninstall) { return Remove-RemoteWorker $Name }

    $installOpenSsh = -not (Get-Service -Name sshd -ErrorAction SilentlyContinue)
    if ($installOpenSsh) {
        Write-Host "Setup will try the Windows OpenSSH Server optional feature ($remoteOpenSshCapability)."
        Write-Host "If the feature cannot provide OpenSSH Server, setup will try the winget package $remoteOpenSshPackage."
        if ((Read-Host 'Install OpenSSH Server on REMOTE? [y/N]') -notmatch '\A(y|yes)\z') {
            return 'REMOTE setup cancelled.'
        }
    }
    $worker = Initialize-RemoteUser $Name
    if ($installOpenSsh) {
        Install-RemoteOpenSsh
    } else {
        Write-Host 'skip: OpenSSH Server (already done)'
    }
    Enable-RemoteSsh
    Add-RemoteAuthorizedKey $worker.Path ([string]$worker.User.SID)
    Show-RemoteHostSteps $Name
    return 'REMOTE setup complete.'
}

if (-not $NoRun) {
    try {
        $result = Invoke-RemoteSetup -Install:$Install -Uninstall:$Uninstall -Name $UserName
        Write-Host $result
        $global:LASTEXITCODE = 0
    } catch {
        Write-Host "REMOTE setup failed. $($_.Exception.Message)"
        $global:LASTEXITCODE = 1
        return
    }
}
