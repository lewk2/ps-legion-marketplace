#!/bin/sh
# Keep the sh entry point and use Bash to preserve each preparation pipeline status.
if [ -z "$BASH_VERSION" ]; then
    exec bash "$0" "$@"
fi
set -eu -o pipefail

export PATH="$HOME/.local/bin:$PATH"
source=/work/legion
demo=/work/demo
logs=/work/usage-evidence
if [ -x /opt/usage/claude-token ]; then
    overseer=claude
    overseer_shim=claude-token
    overseer_instruction='Use Claude Sonnet for overseer work.'
else
    overseer=codex
    overseer_shim=codex-auth
    overseer_instruction="Use the Codex account's CLI default model for overseer work."
fi

stage=${1:-}
step='create the evidence directory'
log=
exec 3>&2

fail() {
    trap - 0
    if [ -n "$log" ]; then
        printf '%s: %s (evidence: %s)\n' "$stage" "$1" "$log" >&3
    else
        printf '%s: %s\n' "$stage" "$1" >&3
    fi
    exit 1
}

heartbeat() {
    elapsed=0
    while kill -0 "$1" 2>/dev/null; do
        sleep 1
        elapsed=$(( elapsed + 1 ))
        if [ $(( elapsed % 30 )) -eq 0 ] && kill -0 "$1" 2>/dev/null; then
            printf '%s: running %ss\n' "$stage" "$elapsed"
        fi
    done
}

# Model output can contain credentials. Emit only fixed reasons matched in the evidence.
run_logged() {
    log=$1
    shift
    status=0
    "$@" </dev/null >"$log" 2>&1 3>&- &
    cli_pid=$!
    heartbeat "$cli_pid" &
    heartbeat_pid=$!
    wait "$cli_pid" || status=$?
    wait "$heartbeat_pid"
    if grep -Eq '"type"[[:space:]]*:[[:space:]]*"turn[.]failed"' "$log"; then
        fail 'Codex turn failed'
    elif grep -E '^\{[[:space:]]*"type"[[:space:]]*:[[:space:]]*"result"' "$log" | grep -E '"is_error"[[:space:]]*:[[:space:]]*true' >/dev/null; then
        fail 'Claude reported an error'
    elif [ "$status" -ne 0 ]; then
        fail "account command exited $status"
    fi
    if [ "$stage" = ping ] && ! grep -qF USAGE_OK "$log"; then
        fail 'USAGE_OK missing'
    fi
}

prepare() {
    step='install Legion'
    sh "$source/install.sh" --source "$source" --yes
    step='turn knowledge on'
    legion setup --knowledge --yes
    legion status

    step='set up the demo repository'
    git init -b main "$demo"
    cd "$demo"
    git config user.name 'Usage Playground'
    git config user.email 'usage@example.invalid'
    printf '# Demo repository\n\nRun the tests with `python -m unittest`.\n' >AGENTS.md
    printf '__pycache__/\n' >.gitignore
    printf '"""Text helpers for the usage playground."""\n' >text_helpers.py
    cat >test_text_helpers.py <<'PY'
import unittest

import text_helpers


class TextHelperTests(unittest.TestCase):
    def test_module_imports(self):
        self.assertEqual(text_helpers.__name__, "text_helpers")
PY
    mkdir tools
    printf 'import sys\n\nprint(len(sys.argv[1].split()))\n' >tools/word_count.py
    cat >README.md <<'MD'
# Demo repository

`text_helpers.py` holds the text helpers. There are none yet.

`tools/` holds command-line scripts:

- `tools/word_count.py` prints the word count of its argument.
MD
    git add .gitignore AGENTS.md README.md text_helpers.py test_text_helpers.py tools/word_count.py
    git commit -m 'test: seed usage playground'
    legion repository setup --repo "$demo" --mode shared --gate 'python -m unittest'
    git rm .legion/scripts/check-task.ps1
    printf '#!/bin/sh\nexec python -m unittest\n' >.legion/scripts/check-task.sh
    chmod +x .legion/scripts/check-task.sh
    sed -i 's/check-task\.ps1/check-task.sh/g' .legion/scripts/index.md .legion/configuration/workflow.md
    sed -i 's/Delivery: `merge-request`/Delivery: local commit and overseer review/' .legion/configuration/workflow.md
    git add .legion/scripts/check-task.sh .legion/scripts/index.md .legion/configuration/workflow.md
    git commit -m 'test: use a Linux gate and local delivery'
    step='run the demo gate'
    .legion/scripts/check-task.sh
    step='check that the demo has no remotes'
    test -z "$(git remote)"

    step='add the playground accounts'
    legion account add "$overseer" overseer-a --source "$source" --yes
    legion account add codex member-a --source "$source" --yes
    step='install the dedicated credentials and configure the wrappers'
    install -m 600 /run/secrets/codex-auth "$HOME/.legion/agents/member-a/auth.json"
    if [ "$overseer" = codex ]; then
        install -m 600 /run/secrets/codex-auth "$HOME/.legion/agents/overseer-a/auth.json"
    fi
    python3 - "$HOME/.legion/configuration/personalisation.json" "$overseer_shim" <<'PY'
import json
import sys
from pathlib import Path

path = Path(sys.argv[1])
settings = json.loads(path.read_text(encoding="utf-8"))
wrappers = {"overseer-a": f"/opt/usage/{sys.argv[2]}", "member-a": "/opt/usage/codex-auth"}
for account in settings["agents"]:
    if account["id"] in wrappers:
        account["command"] = wrappers[account["id"]]
path.write_text(json.dumps(settings, indent=2) + "\n", encoding="utf-8")
PY
    cat >>"$HOME/.legion/configuration/notes.md" <<NOTES

The owner approves the usage-loop requests, local commits, and running legion
without a tool-level sandbox inside this disposable container. Route all coding
to member-a. Use the Codex account's CLI default model for member work.
$overseer_instruction External delivery, channels, and stronger paid models are declined.
Keep all work in /work/demo. The overseer reviews the ad hoc member report itself.
NOTES
    legion status
}

stage_exit() {
    if [ "$1" -ne 0 ]; then
        fail "could not $step (exit $1)"
    fi
}

case "$#:$stage" in
1:prepare|1:ping|1:oversee) ;;
*)
    printf '%s\n' 'usage: usage-loop.sh prepare | ping | oversee (set --overseer on play.py start)' >&2
    exit 2
    ;;
esac
trap 'stage_exit "$?"' 0
mkdir -p "$logs"

case "$stage" in
prepare)
    if [ -f "$logs/prepared" ]; then
        printf '%s\n' 'skip: usage preparation (already done)'
        exit 0
    fi
    log="$logs/prepare.log"
    trap - 0
    (trap 'stage_exit "$?"' 0; prepare) 2>&1 | tee "$log" | sed -u -e '/^Log in once:/d' -e 's/ | log in:.*$//'
    touch "$logs/prepared"
    printf '%s\n' 'prepare: ok'
    ;;
ping)
    step='enter the demo repository'
    cd "$demo"
    if [ "$overseer" = codex ]; then
        run_logged "$logs/codex-overseer-ping.log" legion run --account overseer-a -- exec --sandbox read-only --json \
            'Reply with only USAGE_OK. Do not use tools.'
    else
        run_logged "$logs/claude-ping.log" legion run --account overseer-a -- -p --model sonnet --max-turns 1 \
            --max-budget-usd 0.25 --tools '' --strict-mcp-config --output-format json \
            'Reply with only USAGE_OK.'
    fi
    run_logged "$logs/codex-ping.log" legion run --account member-a -- exec --sandbox read-only --json \
        'Reply with only USAGE_OK. Do not use tools.'
    printf '%s\n' 'ping: ok'
    ;;
oversee)
    step='enter the demo repository'
    cd "$demo"
    # Unattended oversight is unsupported: a one-shot client (exec, -p) gets no Guardian launch receipt, so
    # legion mcp context and every repository change refuse it. Only that refusal is probed.
    step='probe the Guardian refusal'
    log="$logs/oversee-refusal.log"
    if legion mcp context >"$log" 2>&1 </dev/null; then
        fail 'a plain shell received Guardian context'
    fi
    if ! python3 - "$log" <<'PY'
import json
import sys

with open(sys.argv[1], encoding="utf-8") as log:
    answer = json.load(log)
error = answer.get("error") or {}
sys.exit(not (answer.get("ok") is False and error.get("code") == "failed" and "no Guardian launch for" in error.get("message", "")))
PY
    then
        fail 'the refusal did not name the missing Guardian launch'
    fi
    printf '%s\n' 'oversee: unsupported (unattended oversight gets no Guardian launch); refusal probe ok'
    trap - 0
    exit 2
    ;;
esac
