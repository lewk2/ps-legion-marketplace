#!/bin/sh
# POSIX entry point: obtain uv, then call the selected Python legion command.
# Hand-built, reason: this runs before uv and Python exist, so it cannot use any Python library; it stays small on purpose.
fail() { printf '%s\n' "$*" >&2; exit 1; }

step() { printf 'legion-step %s %s\n' "$1" "$2"; }

# Read exactly the format used by Legion, including the final newline.
matching_identity() {
    [ ! -L "$identity_file" ] && [ -f "$identity_file" ] &&
        [ "$(wc -c < "$identity_file")" -eq 33 ] &&
        IFS= read -r existing < "$identity_file" && [ "$existing" = "$identity" ]
}

check_worker_identity() {
    if [ -e "$identity_file" ] || [ -L "$identity_file" ]; then
        matching_identity || return 1
    else
        [ "$intent" = enroll ] || return 1
    fi
}

copilot_prerequisites() {
    node_version=$(node --version 2>/dev/null) || return 1
    node_major=${node_version#v}
    node_major=${node_major%%.*}
    case "$node_major" in ''|*[!0-9]*) return 1 ;; esac
    [ "$node_major" -ge 22 ] || return 1
    prefix=$(npm prefix -g 2>/dev/null) || return 1
    case "$prefix" in /*) ;; *) return 1 ;; esac
    # The bootstrap pins uv to ~/.local/bin and prepends that folder before worker apply.
    case ":$HOME/.local/bin:$PATH:" in *":$prefix/bin:"*) ;; *) return 1 ;; esac
    for folder in "$prefix/bin" "$prefix/lib/node_modules"; do
        # npm may create either folder on its first install.
        while [ ! -e "$folder" ] && [ ! -L "$folder" ]; do
            folder=${folder%/*}
            [ -n "$folder" ] || folder=/
        done
        [ -d "$folder" ] && [ -w "$folder" ] && [ -x "$folder" ] || return 1
    done
}

prepare_worker() {
    case "$identity" in *[!0123456789abcdef]*) step guard refused; return 1 ;; esac
    [ "${#identity}" -eq 32 ] || { step guard refused; return 1; }
    [ "$(id -u)" -gt 0 ] || { step admin refused; return 1; }
    case "$intent" in enroll|verify) ;; *) step guard refused; return 1 ;; esac
    git --version >/dev/null 2>&1 || { step git missing; return 1; }
    step git ready
    remote=$HOME/.legion/run/remote
    identity_file=$remote/identity
    check_worker_identity || { step identity refused; return 1; }
    if [ -d "$remote" ] && { [ ! -r "$remote" ] || [ ! -x "$remote" ]; }; then
        step runs refused
        return 1
    fi
    for folder in "$remote"/*; do
        [ -d "$folder" ] || continue
        name=${folder##*/}
        [ "${#name}" -eq 32 ] || continue
        case "$name" in *[!0123456789abcdefABCDEF]*) continue ;; esac
        step runs refused
        return 1
    done
    command -v curl >/dev/null 2>&1 || { step curl missing; fail 'curl is required.'; }
    case " $tools " in
        *' copilot '*)
            if ! copilot_prerequisites; then
                step copilot-prerequisites missing
                fail 'Copilot CLI requires Node.js 22 or later and npm on PATH, with a writable npm global install folder and its bin folder on PATH. Set these up for the worker login, for example with npm config set prefix "$HOME/.local", then run deploy again.'
            fi ;;
    esac
    if [ "$intent" = enroll ] && [ ! -e "$identity_file" ]; then
        if ! (umask 077; mkdir -p "$remote" && set -C && printf '%s\n' "$identity" > "$identity_file") 2>/dev/null; then
            matching_identity || { step identity refused; return 1; }
        fi
    fi
    step guard ready
}

finish_install() {
    status=$?
    if [ -n "$temporary" ]; then rm -rf "$temporary"; fi
    if [ "$status" -ne 0 ] && [ -n "$worker_step" ]; then step "$worker_step" failed; fi
}

# Every download, and every redirect it follows, must be HTTPS.
fetch() { curl --proto '=https' --proto-redir '=https' -fsSL "$@"; }

# Asks the owner in the terminal; --yes answers for them.
confirm() {
    [ "$yes" = 1 ] && return 0
    answer=
    # The one-line command consumes stdin; consent comes from the terminal.
    if ( : </dev/tty ) 2>/dev/null; then
        printf '%s' "$1 [y/N] " >/dev/tty
        read -r answer </dev/tty || :
    fi
    case "$answer" in y|Y|yes|YES|Yes) return 0 ;; esac
    printf '%s\n' 'Nothing changed. Run again with --yes to apply.'
    return 1
}

# uv is found on PATH, or in the folder its own installer uses.
find_uv() {
    if [ "$worker" = 1 ]; then
        uv=
        if [ -x "$UV_INSTALL_DIR/uv" ]; then uv=$UV_INSTALL_DIR/uv; fi
        [ -n "$uv" ]
        return
    fi
    uv=$(command -v uv || :)
    if [ -z "$uv" ]; then
        for folder in "${UV_INSTALL_DIR:-}" "${XDG_BIN_HOME:-}" "$HOME/.local/bin"; do
            if [ -n "$folder" ] && [ -x "$folder/uv" ]; then uv=$folder/uv; break; fi
        done
    fi
    [ -n "$uv" ]
}

# Downloads and verifies uv, then puts it in the home for install or a temporary folder for cleanup.
install_uv() {
    case "$(uname -s)-$(uname -m)" in
        Darwin-arm64) triple=aarch64-apple-darwin ;;
        Darwin-x86_64) triple=x86_64-apple-darwin ;;
        Linux-aarch64|Linux-arm64) triple=aarch64-unknown-linux-gnu ;;
        Linux-x86_64) triple=x86_64-unknown-linux-gnu ;;
        *) fail "No uv release is known for $(uname -s) $(uname -m)." ;;
    esac
    asset="uv-$triple.tar.gz"
    url="https://github.com/astral-sh/uv/releases/latest/download/$asset"
    fetch "$url.sha256" -o "$temporary/uv.tar.gz.sha256"
    read -r expected filename < "$temporary/uv.tar.gz.sha256" || :
    case "$expected" in *[!0-9a-fA-F]*|'') fail 'The uv asset or its SHA-256 digest is missing from the official release.' ;; esac
    [ "${#expected}" -eq 64 ] && [ "$filename" = "$asset" ] || fail 'The uv asset or its SHA-256 digest is missing from the official release.'
    fetch "$url" -o "$temporary/uv.tar.gz"
    if command -v sha256sum >/dev/null 2>&1; then actual=$(sha256sum "$temporary/uv.tar.gz")
    elif command -v shasum >/dev/null 2>&1; then actual=$(shasum -a 256 "$temporary/uv.tar.gz")
    else fail 'sha256sum or shasum is required.'; fi
    actual=${actual%% *}
    expected=$(printf '%s' "$expected" | tr 'A-F' 'a-f')
    if [ "$actual" != "$expected" ]; then
        rm -f "$temporary/uv.tar.gz"
        fail 'uv SHA-256 digest mismatch; download deleted.'
    fi
    mkdir "$temporary/uv"
    tar -xzf "$temporary/uv.tar.gz" -C "$temporary/uv" --strip-components=1
    "$temporary/uv/uv" --version >/dev/null 2>&1 || fail 'The downloaded uv does not run; nothing was installed.'
    if [ "$cleanup" = 1 ]; then
        # The detached uninstall may start after the bootstrap exits. Leave this copy to the system temp cleaner.
        uv_folder=$(mktemp -d "${TMPDIR:-/tmp}/legion-uv.XXXXXX")
        uv=$uv_folder/uv
        mv "$temporary/uv/uv" "$uv"
        return
    fi
    # uv's default folder, where its installer puts it and `uv tool` puts commands.
    target=${UV_INSTALL_DIR:-${XDG_BIN_HOME:-$HOME/.local/bin}}
    mkdir -p "$target"
    # Copy beside the target, then rename: an interrupted run never leaves a partial uv.
    cp "$temporary/uv/uv" "$target/uv.new"
    mv -f "$target/uv.new" "$target/uv"
}

run_legion() {
    set -- "$uv" run --project "$project" --frozen --quiet legion --home "$HOME" "$@"
    if [ "$worker$cleanup" = 00 ]; then
        LEGION_BOOTSTRAP_PATH=$original_path "$@"
    else
        "$@"
    fi
}

main() {
    unset LEGION_BOOTSTRAP_PATH original_path
    yes=0; dry_run=0; cleanup=0; update=0; purge=0; ref=stable; source=
    worker=0; identity=; intent=; tools=; temporary=; worker_step=
    while [ "$#" -gt 0 ]; do
        option=$1
        shift
        case "$option" in
            -y|--yes) yes=1 ;;
            --dry-run) dry_run=1 ;;
            --main) ref=main ;;
            --source)
                [ "$#" -gt 0 ] && [ -n "$1" ] || fail 'Missing value for --source.'
                source=$1
                shift ;;
            --update) update=1 ;;
            --identity) worker=1; identity=${1-}; [ "$#" = 0 ] || shift ;;
            --intent) intent=${1-}; [ "$#" = 0 ] || shift ;;
            --tool)
                case "${1-}" in
                    claude|codex|copilot) tools="$tools $1"; shift ;;
                    *) step guard refused; return 1 ;;
                esac ;;
            --uninstall) cleanup=1 ;;
            --purge) cleanup=1; purge=1 ;;
            *) fail "Unknown option: $option" ;;
        esac
    done

    if [ "$worker" = 1 ]; then
        case "$HOME" in /*) ;; *) step guard refused; return 1 ;; esac
        [ "$cleanup$update$dry_run" = 000 ] && [ -z "$source" ] || { step guard refused; return 1; }
        prepare_worker
        UV_INSTALL_DIR=$HOME/.local/bin; UV_TOOL_BIN_DIR=$UV_INSTALL_DIR
        export UV_INSTALL_DIR UV_TOOL_BIN_DIR
        unset XDG_BIN_HOME
        # Tool values were checked above and contain no shell metacharacters or spaces.
        set -- _worker-apply $tools
        [ "$ref" = stable ] || set -- "$@" --ref main
        worker_step=uv
        trap finish_install 0
    elif [ -n "$intent$tools" ]; then
        fail 'Worker options require --identity.'
    elif [ "$cleanup" = 1 ]; then
        [ "$update" = 0 ] || fail 'Choose either --update or --uninstall/--purge.'
        set -- uninstall
        [ "$purge" = 0 ] || set -- "$@" --purge
    else
        if [ "$update" = 1 ]; then set -- update
        else set -- install; fi
        [ "$ref" = stable ] || set -- "$@" --ref main
        [ -z "$source" ] || set -- "$@" --source "$source"
    fi
    if [ "$worker" = 0 ]; then
        [ "$dry_run" = 0 ] || set -- "$@" --dry-run
        [ "$yes" = 0 ] || set -- "$@" --yes
    fi

    if [ "$worker" = 0 ]; then
        command -v curl >/dev/null 2>&1 || fail 'curl is required.'
        case "$HOME" in /*) ;; *) fail 'HOME must be an absolute path.' ;; esac
    fi

    if find_uv; then
        if [ "$worker" = 1 ]; then step uv skip
        else printf '%s\n' 'skip: uv (already done)'; fi
    elif [ "$worker" = 0 ]; then
        printf '%s\n' 'uv is missing.'
        if [ "$cleanup" = 1 ]; then
            printf '%s\n' 'Use temporary uv: download the latest official uv release, verified with its SHA-256 digest, outside the home for cleanup.'
        else
            printf '%s\n' 'Install uv: download the latest official uv release, verified with its SHA-256 digest, to the default uv folder (~/.local/bin); legion install then puts it on your PATH with uv.'
        fi
        [ "$dry_run" = 0 ] || return 0
        confirm 'Install uv now?' || return 0
    fi

    # In the system temp folder, outside .legion, so a purge can delete .legion while this is in use.
    temporary=$(mktemp -d "${TMPDIR:-/tmp}/legion-install.XXXXXX")
    # mktemp supplies the exact directory; never delete a caller path.
    trap finish_install 0
    trap 'exit 1' 1 2 3 15

    if [ -z "$uv" ]; then
        install_uv
        [ "$cleanup" = 1 ] || find_uv || fail 'uv was installed but could not be found; open a new terminal and run the bootstrap again.'
        [ "$worker" = 0 ] || step uv installed
    fi
    original_path=${PATH-}
    PATH=$(dirname "$uv")${PATH:+:$PATH}
    export PATH

    # Previews never let uv download Python; an ordinary run asks first.
    if [ "$worker" = 1 ]; then
        worker_step=python
        if ! "$uv" python find '>=3.12.4' </dev/null >/dev/null 2>&1; then
            "$uv" python install '>=3.12.4' </dev/null
        fi
        step python ready
        worker_step=legion
    elif ! "$uv" python find '>=3.12.4' >/dev/null 2>&1; then
        printf '%s\n' 'Legion needs Python 3.12.4 or newer. uv can download it.'
        [ "$dry_run" = 0 ] || return 0
        confirm 'Download Python with uv now?' || return 0
    fi

    [ "$worker$dry_run" != 00 ] || printf '%s\n' 'Preparing legion (first run can take a minute)...'
    # The plugin folder that holds the Python project: this checkout, or the archive from the fixed legion repository.
    project=
    if [ "$worker" = 0 ] && [ -f "$0" ]; then
        folder=$(CDPATH= cd -P "$(dirname "$0")" && pwd)
        if [ -f "$folder/plugins/legion/pyproject.toml" ]; then project=$folder/plugins/legion; fi
    fi
    if [ -z "$project" ]; then
        mkdir "$temporary/source"
        if ! fetch "https://github.com/BlackGad/ps-legion-marketplace/archive/refs/heads/$ref.tar.gz" -o "$temporary/legion.tar.gz"; then
            [ "$ref" != stable ] || fail 'could not find the latest release; try again or run with --main'
            fail "could not download the $ref code"
        fi
        tar -xzf "$temporary/legion.tar.gz" -C "$temporary/source" --strip-components=1
        project=$temporary/source/plugins/legion
        [ -f "$project/pyproject.toml" ] || fail 'Plugin archive is missing the legion project.'
    fi

    # The project environment lives beside the downloaded copy and goes with it.
    UV_PROJECT_ENVIRONMENT=$temporary/env
    export UV_PROJECT_ENVIRONMENT
    # The one-line command consumes stdin; the installer's questions come from the terminal.
    status=0
    if [ "$worker" = 1 ]; then
        run_legion "$@" </dev/null
        step legion installed
        printf 'legion-deploy done\n'
    elif ( : </dev/tty ) 2>/dev/null; then
        run_legion "$@" </dev/tty || status=$?
    else run_legion "$@" || status=$?; fi
    return "$status"
}

# Keep the final brace as the last byte so a partial payload cannot call main.
{
    set -eu
    main "$@"
}