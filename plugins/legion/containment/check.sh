mode=$1

fail() {
    echo "Legion image requires $1. Check the base requirements." >&2
    exit 1
}

missing() {
    missing_checks="${missing_checks:+$missing_checks, }$1"
}

has_ca_bundle() {
    for bundle in "${SSL_CERT_FILE:-/etc/ssl/certs/ca-certificates.crt}" \
        /etc/pki/tls/certs/ca-bundle.crt /etc/ssl/cert.pem /etc/ssl/ca-bundle.pem; do
        [ -f "$bundle" ] && [ -r "$bundle" ] || continue
        while IFS= read -r line; do
            [ "$line" != '-----BEGIN CERTIFICATE-----' ] || return 0
        done < "$bundle"
    done
    return 1
}

check_base() {
    missing_checks=
    case "$(uname -s 2>/dev/null):$(getconf GNU_LIBC_VERSION 2>/dev/null)" in
        'Linux:glibc '*) ;;
        *) missing 'glibc Linux' ;;
    esac
    git --version >/dev/null 2>&1 || missing Git
    has_ca_bundle || missing 'CA certificates'
    /bin/sh -c ':' >/dev/null 2>&1 || missing 'POSIX shell'
    case "$(timeout --version 2>/dev/null)" in
        *'GNU coreutils'*) ;;
        *) missing 'GNU timeout' ;;
    esac
    command -v useradd >/dev/null 2>&1 || missing useradd
    if command -v getent >/dev/null 2>&1; then
        if getent passwd 1000 >/dev/null 2>&1; then
            missing 'free UID 1000'
        else
            [ "$?" -eq 2 ] || missing 'free UID 1000'
        fi
    elif [ -r /etc/passwd ]; then
        while IFS=: read -r name password uid rest; do
            if [ "$uid" = 1000 ]; then
                missing 'free UID 1000'
                break
            fi
        done < /etc/passwd
    else
        missing 'free UID 1000'
    fi
    if [ -n "$missing_checks" ]; then
        printf '%s\n' "$missing_checks"
        exit 1
    fi
}

verify_member() {
    python3 -c 'import sys; sys.exit(sys.version_info < (3, 12))' || fail 'Python 3.12 or newer on the guest PATH'
    python3 -c 'import os, pwd, sys; user = pwd.getpwuid(os.getuid()); sys.exit((user.pw_name, user.pw_uid, user.pw_dir) != ("member", 1000, "/home/member"))' \
        && [ -w /home/member ] || fail 'member at UID 1000 with a writable /home/member'
    git --version || fail 'Git on the guest PATH'
    /usr/local/bin/uv --version || fail /usr/local/bin/uv
    /opt/legion/uv/bin/python -I -B /opt/legion/guest.py check || fail 'the Legion supervisor under the member UID'
}

if [ "$mode" = base ]; then
    check_base
elif [ "$mode" = verify-tool ]; then
    verify_member
    IFS= read -r tool < /opt/legion-tool/name
    IFS= read -r version < /opt/legion-tool/version
    case "$tool" in
        claude) expected="$version (Claude Code)" ;;
        codex) expected="codex-cli $version" ;;
        copilot) expected="GitHub Copilot CLI $version." ;;
        *) exit 1 ;;
    esac
    output="$(timeout 10 "/usr/local/bin/$tool" --version)" || exit 1
    # Copilot may follow its banner with one fixed update hint; nothing else is accepted.
    hinted="$expected
Run 'copilot update' to check for updates."
    [ "$output" = "$expected" ] || { [ "$tool" = copilot ] && [ "$output" = "$hinted" ]; }
else
    exit 1
fi
