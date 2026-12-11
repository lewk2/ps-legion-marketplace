#!/bin/sh
# The REMOTE administrator runs this on Linux.
export LC_ALL=C
worker_mark='Legion worker'
# An unusable password hash that also permits public-key login without PAM.
locked_password='*locked*'
host_key=/etc/ssh/ssh_host_ed25519_key.pub

say() { printf '%s\n' "$*"; }
skip() { say "skip: $* (already done)"; }
fail() { say "REMOTE setup failed. $*" >&2; exit 1; }
cancel() { say "REMOTE $action_label cancelled."; exit 0; }
have() { command -v "$1" >/dev/null 2>&1; }

ask() {
    say "$1"
    IFS= read -r answer <&3 || fail 'Run setup again from an interactive terminal and answer its prompts.'
}

confirm() {
    ask "$1 [y/N]"
    case $answer in [yY]|[yY][eE][sS]) ;; *) cancel ;; esac
}

lookup_worker() {
    have getent || fail 'Install getent using your distribution, then run setup again.'
    account=$(getent passwd "$name") || {
        [ "$?" -eq 2 ] || fail 'Check the REMOTE user database, then run setup again.'
        return
    }
    IFS=: read -r login _ worker_uid worker_gid comment worker_home login_shell <<EOF
$account
EOF
    [ "$login" = "$name" ] && [ "$worker_uid" -gt 0 ] || fail 'Choose a standard local worker user.'
    [ "$comment" = "$worker_mark" ] || fail "The user $name lacks the Legion worker comment. Choose a different user name for setup or use the name of an existing Legion worker."
    groups=$(id -Gn "$name") || fail "Check the group memberships for $name."
    case $worker_home in
        /|*/|*//*|*/../*|*/..|*/./*|*/.) fail "Set a dedicated home directory for $name, then run setup again." ;;
        /*) ;;
        *) fail "Set an absolute home directory for $name, then run setup again." ;;
    esac
}

check_admin_groups() {
    for group in sudo wheel admin; do
        case " $groups " in *" $group "*) fail "The user $name belongs to $group. Choose a standard Legion worker user." ;; esac
        # A group can already list a name before the corresponding login exists.
        group_entry=$(getent group "$group") || {
            [ "$?" -eq 2 ] || fail 'Check the REMOTE group database, then run setup again.'
            continue
        }
        group_id=${group_entry%:*}
        if [ "${group_id##*:}" = "$worker_gid" ]; then
            fail "The user $name belongs to $group. Choose a standard Legion worker user."
        fi
        case ",${group_entry##*:}," in *",$name,"*) fail "The user $name belongs to $group. Choose a standard Legion worker user." ;; esac
    done
}

read_public_key() {
    ask 'Paste one HOST public key line from your .pub file.'
    IFS=' 	' read -r key_type key_blob key_comment <<EOF
$answer
EOF
    bad_key='Use one public key line starting with ssh-ed25519 or ssh-rsa.'
    case $key_type in
        ssh-ed25519) type_length='\013' ;;
        ssh-rsa) type_length='\007' ;;
        *) fail "$bad_key" ;;
    esac
    case $answer in *"$(printf '\r')"*) fail "$bad_key" ;; esac
    [ "$((${#key_blob} % 4))" -eq 0 ] && printf '%s\n' "$key_blob" | grep -Eq '^[A-Za-z0-9+/]+={0,2}$' || fail "$bad_key"
    # An OpenSSH key starts with the length and name of its type, followed by key data.
    header=$(printf '\000\000\000%b%s' "$type_length" "$key_type" | od -An -tx1 | tr -d ' \n')
    decoded=$(printf '%s' "$key_blob" | base64 -d 2>/dev/null | od -An -v -tx1 | tr -d ' \n')
    case $decoded in "$header"*) ;; *) fail "$bad_key" ;; esac
    [ "${#decoded}" -gt "$((2 * (8 + ${#key_type})))" ] || fail "$bad_key"
    key="$key_type $key_blob${key_comment:+ $key_comment}"
}

manage_authorized_keys() {
    # The worker owns these paths. Do the file work with the worker's rights.
    su -s /bin/sh -c '
        home=$1
        action=$2
        type=$3
        blob=$4
        key=$5
        ssh=$home/.ssh
        keys=$ssh/authorized_keys
        uid=$(id -u) || exit 1
        for path in "$home" "$ssh" "$keys"; do
            if [ -L "$path" ] || { [ -f "$path" ] && [ "$(stat -c %h "$path")" != 1 ]; }; then
                printf "Use an ordinary folder or file in place of the link at %s.\n" "$path" >&2
                exit 1
            fi
        done
        if [ ! -d "$home" ] || { [ -e "$ssh" ] && [ ! -d "$ssh" ]; } || { [ -e "$keys" ] && [ ! -f "$keys" ]; }; then
            printf "Use an ordinary worker home and .ssh directory with an authorized_keys file.\n" >&2
            exit 1
        fi
        for path in "$home" "$ssh" "$keys"; do
            if [ -e "$path" ] && [ "$(stat -c %u "$path")" != "$uid" ]; then
                printf "Have the REMOTE administrator set the owner of %s to the worker user.\n" "$path" >&2
                exit 1
            fi
        done
        [ "$action" = save ] || exit 0

        umask 077
        if [ ! -d "$ssh" ]; then mkdir "$ssh" || exit 1; fi
        permissions_changed=no
        if [ "$(stat -c %a "$ssh")" != 700 ]; then
            chmod 700 "$ssh" || exit 1
            permissions_changed=yes
        fi
        if [ -f "$keys" ] && [ "$(stat -c %a "$keys")" != 600 ]; then
            chmod 600 "$keys" || exit 1
            permissions_changed=yes
        fi

        if [ -f "$keys" ] && awk -v type="$type" -v blob="$blob" '\''
            /^[[:space:]]*#/ {next}
            # A key can have options ahead of its type. Keep its existing restrictions.
            {for (i=1; i<NF; i++) if ($i == type && $(i+1) == blob) found=1}
            END {exit !found}
        '\'' "$keys"; then
            printf "skip: authorized_keys (already done)\n"
        else
            printf "Saving the HOST public key in authorized_keys.\n"
            temporary=$(mktemp "$ssh/.authorized_keys.XXXXXX") || exit 1
            trap '\''rm -f "$temporary"'\'' EXIT
            # Preserve existing lines, including a last line without a newline.
            if [ -f "$keys" ]; then awk 1 "$keys" >"$temporary" || exit 1; fi
            printf "%s\n" "$key" >>"$temporary" && mv -f "$temporary" "$keys" || exit 1
            permissions_changed=yes
        fi
        if [ "$permissions_changed" = no ]; then printf "skip: authorized_keys permissions (already done)\n"; fi
    ' "$name" sh "$worker_home" "$1" "$key_type" "$key_blob" "$key" 3<&- || fail "Check the SSH files for $name, then run setup again."
}

plan_packages() {
    packages=
    if have sshd; then skip 'OpenSSH Server'; else packages='openssh-server'; fi
    if have git; then skip Git; else packages="$packages git"; fi
    if have curl; then skip curl; else packages="$packages curl"; fi
    if have apk; then
        if ! have useradd || ! have userdel || ! have usermod; then packages="$packages shadow"; fi
        if [ ! -x /bin/bash ]; then packages="$packages bash"; fi
    elif ! have useradd || ! have userdel || ! have usermod || [ ! -x /bin/bash ]; then
        fail 'Install the system user management tools and /bin/bash, then run setup again.'
    fi
    package_manager=
    [ -n "$packages" ] || return 0
    for manager in apt-get apt dnf yum zypper apk; do
        if have "$manager"; then package_manager=$manager; break; fi
    done
    case $package_manager in
        apt-get|apt|dnf|yum) package_options='install -y' ;;
        zypper) package_options='--non-interactive install' ;;
        apk) package_options=add ;;
        *) fail "Install the missing packages ($packages) with your package manager, then run setup again." ;;
    esac
    say "  $package_manager $package_options ${packages# }"
    confirm 'Install the missing packages on REMOTE?'
}

plan_firewall() {
    allow_ufw=no
    allow_firewalld_runtime=no
    allow_firewalld_permanent=no
    if have ufw; then
        ufw_status=$(ufw status) || fail 'Check ufw on REMOTE, then run setup again.'
        if printf '%s\n' "$ufw_status" | grep -qx 'Status: active'; then
            if printf '%s\n' "$ufw_status" | grep -Eq '^(22(/tcp)?|OpenSSH)[[:blank:]]+ALLOW([[:blank:]]+IN)?[[:blank:]]+Anywhere[[:blank:]]*$'; then
                skip 'ufw SSH rule'
            else
                say '  ufw allow 22/tcp'
                confirm 'Allow inbound SSH through ufw on REMOTE?'
                allow_ufw=yes
            fi
        fi
    fi
    if have firewall-cmd && firewall-cmd --state >/dev/null 2>&1; then
        firewall_zone=$(firewall-cmd --get-default-zone) || fail 'Check firewalld on REMOTE, then run setup again.'
        if ! firewall-cmd --zone="$firewall_zone" --query-service=ssh >/dev/null; then
            allow_firewalld_runtime=yes
            say "  firewall-cmd --zone=$firewall_zone --add-service=ssh"
        fi
        if ! firewall-cmd --zone="$firewall_zone" --permanent --query-service=ssh >/dev/null; then
            allow_firewalld_permanent=yes
            say "  firewall-cmd --zone=$firewall_zone --permanent --add-service=ssh"
        fi
        if [ "$allow_firewalld_runtime:$allow_firewalld_permanent" = no:no ]; then
            skip 'firewalld SSH rule'
        else
            confirm "Allow inbound SSH in the firewalld zone $firewall_zone?"
        fi
    fi
}

enable_ssh() {
    if have systemctl && systemctl show --property=Version >/dev/null 2>&1; then
        unit=sshd.service
        if systemctl is-enabled --quiet ssh.socket || systemctl is-active --quiet ssh.socket; then
            unit=ssh.socket
        elif [ "$(systemctl show --property=LoadState ssh.service)" = LoadState=loaded ]; then
            unit=ssh.service
        fi
        if systemctl is-enabled --quiet "$unit"; then
            skip 'SSH service enabled'
        else
            say "Enabling $unit on REMOTE."
            systemctl enable "$unit" || fail "Check systemctl status $unit, then run setup again."
        fi
        if systemctl is-active --quiet "$unit"; then
            skip 'SSH service running'
        else
            say "Starting $unit on REMOTE."
            systemctl start "$unit" || fail "Check systemctl status $unit, then run setup again."
        fi
    elif have rc-service && have rc-update; then
        say 'On REMOTE, enable and start SSH with OpenRC.'
        say '  rc-update add sshd default'
        say '  rc-service sshd start'
    else
        # Debian and Ubuntu name the service ssh; other systems use sshd.
        if [ -e /etc/init.d/ssh ]; then service_name=ssh; else service_name=sshd; fi
        say 'On REMOTE, enable SSH at boot with your service manager and start it.'
        say "  service $service_name start"
    fi
}

show_host_steps() {
    say 'REMOTE IPv4 addresses'
    addresses=
    if interfaces=$(ip -4 addr show scope global 2>/dev/null); then
        addresses=$(printf '%s\n' "$interfaces" | awk '$1 == "inet" {sub(/\/.*/, "", $2); print "  " $2}')
    elif interfaces=$(hostname -I 2>/dev/null); then
        addresses=$(printf '%s\n' "$interfaces" | awk '{for (i=1; i<=NF; i++) if ($i ~ /^[0-9.]+$/) print "  " $i}')
    fi
    say "${addresses:-  Connect REMOTE to a network to get an IPv4 address.}"
    if ! fingerprint=$(ssh-keygen -lf "$host_key" 2>/dev/null); then
        say 'Generating missing SSH host keys on REMOTE.'
        ssh-keygen -A || fail 'Check the OpenSSH host keys on REMOTE, then run setup again.'
        fingerprint=$(ssh-keygen -lf "$host_key") || fail 'Check the OpenSSH ed25519 host key on REMOTE, then run setup again.'
    fi
    say 'REMOTE SSH host key fingerprint'
    say "$fingerprint"
    say 'On HOST, put this in ~/.ssh/config. Use an IPv4 address shown above.'
    say 'Host build-box'
    say '    HostName <address>'
    say "    User $name"
    say '    IdentityFile ~/.ssh/id_ed25519'
    say 'Set IdentityFile to the matching private key on HOST if you used a different key.'
    say 'On HOST, connect and compare the fingerprint above before accepting it.'
    say '  ssh build-box'
    say 'After SSH works without a password prompt, run this on HOST with claude or codex in place of <tool>.'
    say '  legion account add <tool> --remote build-box'
    say 'Keep REMOTE awake while it is plugged in so HOST can reach it.'
}

install_worker() {
    read_public_key
    if [ -n "$account" ]; then
        [ "$login_shell" = /bin/bash ] || fail "Set the login shell for $name to /bin/bash, then run setup again."
        manage_authorized_keys check
        password_status=$(passwd -S "$name") || fail "Check the password status for $name, then run setup again."
        IFS=' ' read -r login password_status details <<EOF
$password_status
EOF
    else
        home_base=/home
        if have useradd; then
            defaults=$(useradd -D) || fail 'Check the useradd defaults, then run setup again.'
            home_base=$(printf '%s\n' "$defaults" | sed -n 's/^HOME=//p')
        fi
        case $home_base in /*) ;; *) fail 'Set an absolute home base in the useradd defaults, then run setup again.' ;; esac
        [ -d "$home_base" ] || fail "Create the home base directory $home_base, then run setup again."
        worker_home=${home_base%/}/$name
        if [ -e "$worker_home" ] || [ -L "$worker_home" ]; then
            fail "There is no worker account for $worker_home. Move the existing folder or choose a different user name."
        fi
    fi
    plan_packages
    plan_firewall

    if [ -n "$package_manager" ]; then
        say 'Installing the missing packages on REMOTE.'
        # The options and package names come only from the fixed lists above.
        "$package_manager" $package_options $packages || fail 'Check the package manager output, then run setup again.'
    fi
    if [ -n "$account" ]; then
        skip "local user $name"
        case $password_status in
            L|LK) skip 'worker password' ;;
            *)
                say "Locking the password for $name."
                usermod -p "$locked_password" "$name" || fail "Check the password settings for $name, then run setup again." ;;
        esac
    else
        say "Creating the local user $name."
        # Use a private primary group and override any default supplementary groups.
        useradd -m -U -G '' -d "$worker_home" -s /bin/bash -c "$worker_mark" -p "$locked_password" "$name" || fail 'Check the useradd output, then run setup again.'
    fi
    manage_authorized_keys save
    enable_ssh
    if [ "$allow_ufw" = yes ]; then
        say 'Allowing inbound SSH through ufw on REMOTE.'
        ufw allow 22/tcp || fail 'Check ufw on REMOTE, then run setup again.'
    fi
    if [ "$allow_firewalld_permanent:$allow_firewalld_runtime" != no:no ]; then
        say "Allowing inbound SSH in the firewalld zone $firewall_zone."
        if [ "$allow_firewalld_permanent" = yes ]; then
            firewall-cmd --zone="$firewall_zone" --permanent --add-service=ssh || fail 'Check firewalld on REMOTE, then run setup again.'
        fi
        if [ "$allow_firewalld_runtime" = yes ]; then
            firewall-cmd --zone="$firewall_zone" --add-service=ssh || fail 'Check firewalld on REMOTE, then run setup again.'
        fi
    fi
    show_host_steps
    say 'REMOTE setup complete.'
}

uninstall_worker() {
    if [ -n "$account" ]; then
        have userdel || fail 'Install the system user management tools, then run uninstall again.'
        [ ! -L "$worker_home" ] || fail "Use an ordinary folder in place of the link at $worker_home."
        # Wide headings keep BusyBox ps from truncating user names. Zombies (state Z) cannot be stopped, so they do not block.
        heading=________________________________
        processes=$(ps -e -o "user=$heading" -o "ruser=$heading" -o "stat=$heading") || fail "Check the running processes for $name, then run uninstall again."
        if printf '%s\n' "$processes" | awk -v name="$name" -v uid="$worker_uid" 'NR > 1 && $3 !~ /^Z/ && ($1 == name || $2 == name || $1 == uid || $2 == uid) {found=1} END {exit !found}'; then
            fail "Sign out $name and stop its sessions on REMOTE before running uninstall again."
        fi
        say "Uninstall will remove the local user $name and all its files in $worker_home."
        confirm 'Remove the worker user and its home?'
        approved_account=$account
        lookup_worker
        [ "$account" = "$approved_account" ] || fail 'The worker account changed. Check it and run uninstall again.'
        check_admin_groups
        say "Removing the local user $name and its home."
        userdel -r "$name" || fail 'Check the userdel output, then run uninstall again.'
    else
        skip "local user and home for $name"
    fi
    say 'OpenSSH Server and installed packages stay available on REMOTE.'
    say 'On HOST, remove the Legion account first, then forget the enrollment. Use your account ID and SSH alias.'
    say '  legion account remove <id>'
    say '  legion remote remove <alias>'
    say 'REMOTE uninstall complete.'
}

main() {
    action=
    name=
    while [ "$#" -gt 0 ]; do
        case $1 in
            --install|--uninstall)
                [ -z "$action" ] || fail 'Choose either --install or --uninstall.'
                action=${1#--} ;;
            --user)
                [ "$#" -gt 1 ] && [ -n "$2" ] || fail 'Supply a worker user name after --user.'
                name=$2
                shift ;;
            *) fail 'Use --install or --uninstall and optionally --user <name>.' ;;
        esac
        shift
    done
    [ "$(id -u)" = 0 ] || fail 'On REMOTE, run setup with sudo sh from an administrator account.'
    ( : </dev/tty ) 2>/dev/null || fail 'Run setup from an interactive terminal on REMOTE.'
    exec 3</dev/tty
    action_label=setup
    if [ -z "$action" ]; then
        say '1. Install'
        say '2. Uninstall'
        ask 'Choose 1 or 2.'
        case $answer in 1) action=install ;; 2) action=uninstall ;; *) cancel ;; esac
    fi
    if [ "$action" = uninstall ]; then action_label=uninstall; fi
    if [ -z "$name" ]; then
        ask 'Worker user name [legion]'
        name=${answer:-legion}
    fi
    case $name in
        root|sudo|wheel|admin) fail 'Choose a standard worker user name.' ;;
        [a-z_]*) ;;
        *) fail 'Start the worker user name with a lowercase letter or underscore.' ;;
    esac
    case $name in *[!a-z0-9_-]*) fail 'Use lowercase letters, digits, underscores or hyphens in the worker user name.' ;; esac
    [ "${#name}" -le 32 ] || fail 'Use a worker user name of up to 32 characters.'
    account=
    groups=
    worker_gid=
    lookup_worker
    check_admin_groups
    case $action in install) install_worker ;; uninstall) uninstall_worker ;; esac
}

main "$@" </dev/null
