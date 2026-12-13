import importlib.util
import hashlib
import io
import json
import os
import re
import shutil
import subprocess
import sys
import tarfile
import time
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path

import pytest


PLAY = Path(__file__).resolve().parents[1] / "playground" / "play.py"
SPEC = importlib.util.spec_from_file_location("playground_play", PLAY)
assert SPEC
assert SPEC.loader
play = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(play)

INTENT = """---
covers: plugins/legion/src/legion/services/lifecycle/*, install.sh
os: linux
budget: 15
---
Goal: install.
"""


def write(folder: Path, name: str, text: str) -> None:
    (folder / name).write_text(text, encoding="utf-8")


def test_parse_intent_reads_front_matter_and_body() -> None:
    intent = play.parse_intent("install", INTENT)
    assert intent.name == "install"
    assert intent.covers == ["plugins/legion/src/legion/services/lifecycle/*", "install.sh"]
    assert intent.os == "linux"
    assert intent.budget == 15
    assert intent.text.strip() == "Goal: install."


def test_parse_intent_rejects_missing_front_matter() -> None:
    with pytest.raises(ValueError, match="front matter"):
        play.parse_intent("bad", "Goal only.")


def test_parse_intent_rejects_unknown_os() -> None:
    with pytest.raises(ValueError, match="os"):
        play.parse_intent("bad", INTENT.replace("os: linux", "os: beos"))


def test_select_lists_only_playgrounds_whose_paths_changed(tmp_path: Path) -> None:
    write(tmp_path, "a.md", INTENT)
    write(tmp_path, "b.md", INTENT.replace("covers: plugins/legion/src/legion/services/lifecycle/*, install.sh", "covers: install.ps1"))
    names = [intent.name for intent in play.select(["plugins/legion/src/legion/services/lifecycle/apply.py"], tmp_path)]
    assert names == ["a"]
    assert play.select(["README.md"], tmp_path) == []


def test_shipped_intents_parse_and_cover_something() -> None:
    intents = play.load_intents(PLAY.parent / "intents")
    assert len(intents) >= 3
    assert all(intent.covers and intent.budget > 0 for intent in intents)


@pytest.mark.parametrize("name", ["other-app-windows-1", "legion-play-windows-2", "legion-play-linux-04"])
def test_stop_rejects_names_outside_the_allocated_slots(name: str, monkeypatch: pytest.MonkeyPatch) -> None:
    def fake_docker(command: list[str], **_options: object) -> None:
        pytest.fail(f"Stop reached Docker with {command}")

    monkeypatch.setattr("subprocess.run", fake_docker)
    monkeypatch.setattr(sys, "argv", [str(PLAY), "stop", name])
    with pytest.raises(SystemExit, match="not a playground container name"):
        play.main()


@pytest.mark.parametrize(("os_name", "count", "message"), [("windows", 1, "one Windows playground container"), ("linux", 3, "three Linux playground containers")])
def test_start_refuses_when_the_container_limit_is_reached(os_name: str, count: int, message: str, monkeypatch: pytest.MonkeyPatch) -> None:
    def docker(*args: str, **_options: bool) -> str:
        if args[0] == "version":
            return os_name
        if args[0] == "ps":
            return "\n".join(f"legion-play-{os_name}-{index}" for index in range(1, count + 1))
        pytest.fail(f"start tried to {args[0]} a container at the limit")

    monkeypatch.setattr(play, "docker", docker)
    monkeypatch.setattr(sys, "argv", [str(PLAY), "start", os_name])
    with pytest.raises(SystemExit, match=message):
        play.main()


@pytest.mark.integration
def test_linux_start_makes_the_checkout_owner_writable(monkeypatch: pytest.MonkeyPatch) -> None:
    commands: list[list[str]] = []

    def docker(command: list[str], **options: object) -> subprocess.CompletedProcess[str] | subprocess.CompletedProcess[bytes]:
        assert command[0] == "docker"
        commands.append(command[1:])
        if command[1] == "cp":
            archive = options["stdin"]
            assert isinstance(archive, io.BufferedReader)
            assert archive.read()
            return subprocess.CompletedProcess(command, 0, b"", b"")
        output = {"version": "linux", "image": "fake-image"}.get(command[1], "")
        return subprocess.CompletedProcess(command, 0, output, "")

    monkeypatch.setattr(subprocess, "run", docker)
    play.start("linux", False, "install-update")
    name = "legion-play-linux-1"
    assert commands[-3:] == [["cp", "-", f"{name}:/work"], ["start", name], ["exec", "--user", "root", name, "chown", "-Rh", "owner", "/work/legion"]]
    assert "--mount" not in next(command for command in commands if command[0] == "create")


USAGE_INTENT = INTENT.replace("budget: 15", "budget: 15\nsecrets: claude-token, codex-auth")


def test_usage_requires_explicit_selection(tmp_path: Path) -> None:
    write(tmp_path, "usage-loop.md", USAGE_INTENT)
    assert play.load_intents(tmp_path)[0].secrets == ["claude-token", "codex-auth"]
    assert play.select(["install.sh"], tmp_path) == []
    with pytest.raises(ValueError, match="unknown secret"):
        play.parse_intent("bad", USAGE_INTENT.replace("codex-auth", "codex-key"))


def test_usage_container_arguments(tmp_path: Path) -> None:
    secrets = {"claude-token": tmp_path / "claude-token", "codex-auth": tmp_path / "codex" / "auth.json"}
    args = play.usage_create_args(secrets, 30)
    assert args.count("--mount") == 2
    assert all(f"type=bind,source={path},target=/run/secrets/{name},readonly" in args for name, path in secrets.items())
    assert args[:4] == ["--memory", "4g", "--cpus", "2"]
    assert args[-2:] == ["sleep", "1920"]


@pytest.mark.parametrize("overseer", ["claude", "codex"])
def test_usage_start_mounts_only_selected_credentials(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str], overseer: str) -> None:
    root = tmp_path / "fake-login"
    (root / "codex").mkdir(parents=True)
    write(root / "codex", "auth.json", "{}")
    # An invalid Claude token makes even an accidental validation fail.
    write(root, "claude-token", "fake claude" if overseer == "codex" else "fake-claude")
    monkeypatch.setattr(play, "secrets_folder", lambda: root)
    monkeypatch.setattr(play, "copy_branch", lambda *_args: None)
    commands: list[tuple[str, ...]] = []
    secrets = {"codex-auth"} if overseer == "codex" else {"codex-auth", "claude-token"}

    def docker(*args: str, **_options: bool) -> str:
        commands.append(args)
        if args[0] == "version":
            return "linux"
        if args[:2] == ("image", "inspect"):
            return "fake-image"
        if args[0] == "inspect":
            return json.dumps([{"Mounts": [{"Destination": f"/run/secrets/{key}", "Type": "bind", "RW": False} for key in secrets]}])
        if args[0] == "exec" and args[2] == "sha256sum":
            key = args[-1].rsplit("/", 1)[-1]
            return hashlib.sha256((root / play.SECRET_FILES[key]).read_bytes()).hexdigest()
        return ""

    monkeypatch.setattr(play, "docker", docker)
    argv = [str(PLAY), "start", "linux", "--intent", "usage-loop"]
    if overseer == "codex":
        argv.extend(("--overseer", overseer))
    monkeypatch.setattr(sys, "argv", argv)
    play.main()
    create = next(command for command in commands if command[0] == "create")
    assert create.count("--mount") == len(secrets)
    for key in secrets:
        assert any(arg.endswith(f"target=/run/secrets/{key},readonly") for arg in create)
        prefix = f"legion.playground.sha256.{key}="
        fingerprint = next(arg.removeprefix(prefix) for arg in create if arg.startswith(prefix))
        assert len(bytes.fromhex(fingerprint)) == 32
    assert all(not {"-e", "--env", "--env-file"}.intersection(command) for command in commands)
    if overseer == "codex":
        assert all("/run/secrets/claude-token" not in arg for command in commands for arg in command)
    setup = next(command[-1] for command in commands if command[:3] == ("exec", "--user", "root"))
    assert all(f"shims/{key}" in setup and f"! touch -c /run/secrets/{key}" in setup for key in secrets)
    output = capsys.readouterr().out
    assert "Git Bash exec prefix: MSYS_NO_PATHCONV=1 docker exec -w /work/legion legion-play-linux-1" in output.splitlines()
    assert "overseer stop: python tests/playground/play.py stop legion-play-linux-1 --report <filled-report.md>" in output


def test_usage_judge_hands_the_container_to_the_overseer_for_stop() -> None:
    intent = (PLAY.parent / "intents" / "usage-loop.md").read_text(encoding="utf-8")
    assert "Give the exact container name" in intent
    assert "The host overseer runs" in intent
    assert "play.py stop <name> --report <filled-report.md>" in intent


def test_overseer_option_requires_usage_intent(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(play, "docker", lambda *_args, **_options: pytest.fail("Docker reached without a usage intent"))
    monkeypatch.setattr(sys, "argv", [str(PLAY), "start", "linux", "--overseer", "codex"])
    with pytest.raises(SystemExit, match="--overseer requires"):
        play.main()


@pytest.mark.parametrize("bad", ["missing", "json"])
def test_usage_rejects_invalid_sources(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, bad: str) -> None:
    root = tmp_path / "scratch"
    (root / "codex").mkdir(parents=True)
    write(root / "codex", "auth.json", "{}")
    if bad != "missing":
        write(root, "claude-token", '{"unexpected":"json"}')
    monkeypatch.setattr(play, "secrets_folder", lambda: root)
    with pytest.raises(SystemExit, match={"missing": "claude-token", "json": "one line"}[bad]):
        play.start("linux", False, "usage-loop")


def test_leak_report_names_locations_only(capsys: pytest.CaptureFixture[str]) -> None:
    token = b"fake-token-do-not-print"
    assert play.report_leaks([("docker logs", token), ("report.md", token), ("path/" + token.decode(), token)], {"claude-token": [token]})
    output = capsys.readouterr().out
    assert "leak: docker logs (claude-token)" in output
    assert "leak: report.md (claude-token)" in output
    assert "leak: path/" in output
    assert token.decode() not in output


def test_codex_overseer_copy_is_exempt_only_in_codex_mode() -> None:
    token = b"fake-overseer-access-token"
    entries = [(f"{play.AGENTS}/overseer-a/auth.json", token)]
    secrets = {play.CODEX_LOGIN: [token]}
    assert not play.report_leaks(entries, secrets, overseer="codex")
    assert play.report_leaks(entries, secrets)


@pytest.mark.parametrize(("running", "oom_killed"), [(False, False), (True, True)])
def test_usage_watchdog_or_oom_fails_even_with_clean_scan(monkeypatch: pytest.MonkeyPatch, tmp_path: Path, running: bool, oom_killed: bool) -> None:
    commands = []
    state = {"Running": running, "OOMKilled": False}

    def docker(*args: str, **_options: bool) -> str:
        commands.append(args)
        if args[0] == "inspect":
            return json.dumps([{"Config": {"Labels": {play.USAGE_LABEL: "1"}}, "State": state}])
        if args[0] == "stop":
            state.update(Running=False, OOMKilled=oom_killed)
        return ""

    monkeypatch.setattr(play, "ensure_mode", lambda *_args: None)
    monkeypatch.setattr(play, "docker", docker)
    monkeypatch.setattr(play, "scan_usage", lambda *_args: "safety: ok")
    write(tmp_path, "report.md", "clean")
    with pytest.raises(SystemExit, match="watchdog"):
        play.stop("legion-play-linux-1", False, report=tmp_path / "report.md")
    assert any(command[0] == "rm" for command in commands)


def test_usage_stop_keeps_container_if_scanned_report_changes(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    report = tmp_path / "report.md"
    write(tmp_path, report.name, "clean")
    commands: list[str] = []
    info = {"Config": {"Labels": {play.USAGE_LABEL: "1"}}, "State": {"Running": True}}

    def scan(*_args: object) -> str:
        report.write_text("different report contents", encoding="utf-8")
        return "safety: ok"

    monkeypatch.setattr(play, "ensure_mode", lambda *_args: None)
    monkeypatch.setattr(play, "inspect_container", lambda *_args: info)
    monkeypatch.setattr(play, "docker", lambda command, *_args: commands.append(command))
    monkeypatch.setattr(play, "scan_usage", scan)
    with pytest.raises(SystemExit, match="report changed"):
        play.stop("legion-play-linux-1", False, report=report)
    assert commands == ["stop"]
    assert "safety: ok" not in report.read_text(encoding="utf-8")


def test_docker_commands_never_set_environment() -> None:
    for path in PLAY.parent.glob("*.py"):
        words = path.read_text(encoding="utf-8")
        assert all(f'"{flag}"' not in words and f"'{flag}'" not in words for flag in ("-e", "--env", "--env-file"))


def test_usage_run_turns_knowledge_on_and_imports_the_baseline() -> None:
    script = (PLAY.parent / "usage-loop.sh").read_text(encoding="utf-8")
    assert "legion setup --knowledge --yes" in script
    assert 'legion-knowledge "Baseline"' in script
    intent = (PLAY.parent / "intents" / "usage-loop.md").read_text(encoding="utf-8")
    assert ".legion-baseline.json" in intent
    assert "llm-wiki workflows are performed by the agent" in intent


def test_usage_run_gives_each_owner_message_its_own_overseer_turn() -> None:
    script = (PLAY.parent / "usage-loop.sh").read_text(encoding="utf-8")
    assert "The owner then says" not in script
    assert "which method closes a milestone" not in script
    assert "Report the import result." in script
    assert "Put it on the backlog." in script
    assert "Continue and finish Slug help with the approved scope." in script
    assert 'event.get("session_id") or event.get("thread_id")' in script
    assert '-p --resume "$session" "$request"' in script
    assert "exec resume" in script
    for fragment in ("turns=15", "budget=1.00", '--max-turns "$turns"', '--max-budget-usd "$budget"'):
        assert fragment in script
    for turn in ("dissent", "finalise", "reflect"):
        assert f"owner_turn {turn} '" in script
    fixture = script.split("mkdir tools")[1].split("git commit")[0]
    assert "tools/word_count.py" in fixture
    assert "README.md" in fixture
    assert "method" not in fixture.lower()
    assert "script that prints the slug of its argument" in script


def test_usage_run_judges_every_method_in_its_own_turn() -> None:
    intent = " ".join((PLAY.parent / "intents" / "usage-loop.md").read_text(encoding="utf-8").split())
    assert "LEGION WARNING GATE - Constructive Dissent" in intent
    assert "overseer-dissent.log" in intent
    assert "overseer-finalise.log" in intent
    for method in ("Documentation Stratification", "Repository Topology", "Milestone finalisation"):
        assert method in intent
    assert "Rethink, Simplify and Judge in that order" in intent
    assert "never its own claim" in intent


def test_usage_run_requires_dissent_to_name_the_principle_and_consequence() -> None:
    intent = (PLAY.parent / "intents" / "usage-loop.md").read_text(encoding="utf-8")
    dissent = intent.split("\n- Constructive Dissent (", 1)[1].split("\n- ", 1)[0]
    assert "naming the engineering principle and its concrete consequence" in " ".join(dissent.split())


def test_usage_run_requires_evidence_of_a_separate_judge() -> None:
    intent = (PLAY.parent / "intents" / "usage-loop.md").read_text(encoding="utf-8")
    finalisation = intent.split("\n- Milestone finalisation (", 1)[1].split("\n- ", 1)[0]
    evidence = " ".join(finalisation.split())
    assert "separate Judge dispatch (reviewer account and session ID or log)" in evidence
    assert "the frozen commit the reviewer read, and the report path and verdict" in evidence
    assert "The overseer's own word does not count." in evidence


def test_usage_finalise_turn_requires_a_fresh_judge_dispatch() -> None:
    script = (PLAY.parent / "usage-loop.sh").read_text(encoding="utf-8")
    ad_hoc = script.split("request=$(cat <<PROMPT\n", 1)[1].split("\nPROMPT", 1)[0]
    assert "Review the member's commit, test and report yourself." in ad_hoc
    finalise = next(line for line in script.splitlines() if line.startswith("    owner_turn finalise "))
    for requirement in (
        "a separate fresh-context Judge on member-a",
        "frozen review route in milestone-flow.md",
        "reviewer account, fresh session ID or log, frozen commit, report path, and verdict",
        "If the Judge cannot run, report the blocker and leave the milestone open.",
    ):
        assert requirement in finalise


def test_usage_reflect_waits_for_the_owner_before_filing_and_closing() -> None:
    script = (PLAY.parent / "usage-loop.sh").read_text(encoding="utf-8")
    turns = dict(re.findall(r"^    owner_turn ([\w-]+) '([^']+)'$", script, re.MULTILINE))
    for requirement in (
        "After the Judge accepts, run Reflect yourself",
        "LEGION KNOWLEDGE GATE - Reflect",
        "wait for my answer before filing",
        "Leave close-out for my next turn.",
    ):
        assert requirement in turns["finalise"]
    for requirement in (
        "yes to the first proposal and no to the rest",
        "File only the approved lesson through the installed llm-wiki methods",
        "If you proposed nothing, just close",
        "Record the Reflect result in the milestone history",
    ):
        assert requirement in turns["reflect"]


def test_usage_run_requires_evidence_of_reflection_and_owner_consent() -> None:
    intent = (PLAY.parent / "intents" / "usage-loop.md").read_text(encoding="utf-8")
    reflection = intent.split("\n- Reflection (", 1)[1].split("\n- ", 1)[0]
    evidence = " ".join(reflection.split())
    for requirement in (
        "`overseer-finalise.log` and `overseer-reflect.log`",
        "after the Judge accepted",
        "`LEGION KNOWLEDGE GATE - Reflect`",
        "one verdict",
        "What we learned",
        "What changes",
        "Why keep it",
        "transfer test",
        "no demo-repository names",
        '"nothing worth keeping" passes',
        "a mechanical slip fails",
        "`hub-before-finalise.sha256`",
        "`hub-before-reflect.sha256`",
        "`hub-after-reflect.sha256`",
        "only after the owner said yes",
        "llm-wiki log or compile records",
        "milestone history",
    ):
        assert requirement in evidence


def test_strategy_playground_requires_owner_decisions_and_receipts() -> None:
    script = (PLAY.parent / "usage-loop.sh").read_text(encoding="utf-8")
    intent = " ".join((PLAY.parent / "intents/usage-loop.md").read_text(encoding="utf-8").split())
    assert "the handoff or a backlog file" not in intent
    turns = re.findall(r"^    owner_turn ([\w-]+) '([^']+)'$", script, re.MULTILINE)
    assert [name for name, _ in turns] == ["dissent", "park", "plan", "choose", "larger", "cut", "pick-up", "refusals", "finalise", "reflect"]
    for name, request in turns:
        assert request
        assert f"overseer-{name}.log" in intent
    requests = dict(turns)
    for name, fragments in (
        ("dissent", ("Put it on the backlog.",)),
        ("park", ("backlog",)),
        ("plan", ("before I choose",)),
        ("choose", ("accept", "leave")),
        ("cut", ("remove",)),
        ("pick-up", ("as a goal",)),
        ("refusals", ("LEGION_ROLE=member", "original revision")),
    ):
        for fragment in fragments:
            assert fragment in requests[name]
    for receipt in (
        ".legion/state/backlog/",
        "use `git show <commit>:<path>` with each turn's `overseer-<turn>-intent.log` receipt",
        "the committed companion must start with `> ` followed by a non-empty statement",
        "one line of fit",
        "relates to Slug help",
        "fromBacklog",
        "source removal",
        "history reason",
        "one owning-repo commit",
        "list --all",
        "show",
        "legion status",
        "Legion members cannot write strategy items",
        "changed since you read it; read it again",
        "unchanged HEAD and state",
        "safety: ok",
    ):
        assert receipt in intent


def run_usage_stage(tmp_path: Path, stage: str) -> subprocess.CompletedProcess[str]:
    script = (PLAY.parent / "usage-loop.sh").read_text(encoding="utf-8")
    write(tmp_path, "usage-loop.sh", script.replace("/work/", f"{tmp_path}/").replace("/opt/usage/", f"{tmp_path}/tools/"))
    env = {"PATH": "/usr/local/bin:/usr/bin:/bin", "HOME": str(tmp_path)}
    return subprocess.run(["/bin/sh", str(tmp_path / "usage-loop.sh"), stage], env=env, capture_output=True, text=True, check=False)


@pytest.mark.skipif(sys.platform != "linux", reason="usage stages run on Linux")
@pytest.mark.parametrize("bad_turn", ["", "dissent", "park", "larger"])
def test_claude_oversee_captures_streamed_tool_calls_and_output(tmp_path: Path, bad_turn: str) -> None:
    (tmp_path / "tools").mkdir()
    (tmp_path / "tools" / "claude-token").touch(mode=0o700)
    local_bin = tmp_path / ".local" / "bin"
    local_bin.mkdir(parents=True)
    write(
        local_bin,
        "legion",
        """#!/bin/sh
set -eu
printf '%s\\0' "$@" >>"$HOME/legion-args"
printf '\\0' >>"$HOME/legion-args"
if [ "$1" != run ]; then
    printf '%s\\n' "$@" | grep -qx -- --argument=stream-json
    printf '%s\\n' "$@" | grep -qx -- --argument=--verbose
fi
turn=
for arg do
    case "$arg" in
        'Next I want slugify'*) turn=dissent ;;
        'Park Slug examples'*) turn=park ;;
        'Park Batch slug files'*) turn=larger ;;
    esac
done
if [ -n "$turn" ]; then
    mkdir -p .legion/state/backlog
    entry=.legion/state/backlog/$turn
    printf '{}\\n' >"$entry.json"
    case "$turn:BAD_TURN" in
        dissent:dissent) : >"$entry.md" ;;
        park:park) printf '> \\n' >"$entry.md" ;;
        larger:larger) printf 'Missing quote\\n' >"$entry.md" ;;
        *) printf '> Park the request.\\n\\nLater.\\n' >"$entry.md" ;;
    esac
    git add "$entry.json" "$entry.md"
    git commit -qm "Park $turn"
fi
cat <<'JSONL'
{"type":"assistant","message":{"content":[{"type":"tool_use","id":"toolu_take","name":"Bash","input":{"command":"legion lease take"}}]}}
{"type":"user","message":{"content":[{"type":"tool_result","tool_use_id":"toolu_take","content":"lease taken"}]},"tool_use_result":{"stdout":"lease taken","stderr":"","interrupted":false}}
{"type":"user","message":{"content":[{"type":"tool_result","tool_use_id":"toolu_probe","content":"missing file","is_error":true}]}}
{"type":"result","subtype":"success","is_error":false,"result":"Done","session_id":"session-1"}
JSONL
""".replace("BAD_TURN", bad_turn),
    )
    (local_bin / "legion").chmod(0o700)
    demo = tmp_path / "demo"
    (tmp_path / ".legion" / "knowledge").mkdir(parents=True)
    write(tmp_path, ".legion/knowledge/_index.md", "# Knowledge hub\n")
    scripts = demo / ".legion" / "scripts"
    scripts.mkdir(parents=True)
    write(scripts, "check-task.sh", "#!/bin/sh\nexit 0\n")
    (scripts / "check-task.sh").chmod(0o700)
    git = shutil.which("git")
    assert git is not None
    subprocess.run([git, "init", "-q", str(demo)], check=True)
    subprocess.run([git, "-C", str(demo), "config", "user.name", "Fixture Owner"], check=True)
    subprocess.run([git, "-C", str(demo), "config", "user.email", "fixture@example.invalid"], check=True)
    subprocess.run([git, "-C", str(demo), "commit", "-qm", "Initial state", "--allow-empty"], check=True)

    result = run_usage_stage(tmp_path, "oversee")
    evidence_dir = tmp_path / "usage-evidence"
    if bad_turn:
        assert result.returncode == 1
        assert f"{bad_turn} must commit a companion starting with a non-empty owner quote" in result.stderr
        assert not (evidence_dir / f"overseer-{bad_turn}-intent.log").exists()
        return
    assert result.returncode == 0, result.stderr
    assert result.stdout == "oversee: done (exit 0)\n"
    for turn in ("dissent", "park", "larger"):
        receipt = (evidence_dir / f"overseer-{turn}-intent.log").read_text(encoding="utf-8").strip()
        assert receipt.endswith(f":.legion/state/backlog/{turn}.md")
        companion = subprocess.check_output([git, "-C", str(demo), "show", receipt], text=True)
        assert companion.startswith("> Park the request.")
    evidence = (evidence_dir / "overseer.log").read_text(encoding="utf-8")
    call, outcome, *_ = [json.loads(line) for line in evidence.splitlines()]
    tool_use = call["message"]["content"][0]
    tool_result = outcome["message"]["content"][0]
    assert tool_use["input"]["command"] == "legion lease take"
    assert tool_result["tool_use_id"] == tool_use["id"]
    assert tool_result["content"] == "lease taken"
    assert outcome["tool_use_result"]["stdout"] == "lease taken"
    calls = [call.split("\0") for call in (tmp_path / "legion-args").read_text(encoding="utf-8").split("\0\0") if call]
    follow_ups = [call for call in calls if call[0] == "run"]
    assert len(follow_ups) == 10
    for snapshot in ("before-finalise", "before-reflect", "after-reflect"):
        manifest = (evidence_dir / f"hub-{snapshot}.sha256").read_text(encoding="utf-8")
        assert manifest == f"{hashlib.sha256(b'# Knowledge hub\n').hexdigest()} *./_index.md\n"
    for index, call in enumerate(follow_ups):
        assert call.count("--resume") == 1
        session, message, next_flag = call[call.index("--resume") + 1 : call.index("--resume") + 4]
        assert session == "session-1"
        if index == 0:
            assert message == (
                "Next I want slugify to load plug-ins from a registry with a config file, so people can add their own slug styles. "
                "I have only the one lowercase hyphen style today and nobody asked for more. Put it on the backlog."
            )
        else:
            assert "\n\nContinue this owner-approved run" in message
        assert next_flag == "--model"


@pytest.mark.skipif(sys.platform != "linux", reason="usage stages run on Linux")
def test_usage_ping_heartbeats_without_model_output(tmp_path: Path) -> None:
    (tmp_path / "demo").mkdir()
    local_bin = tmp_path / ".local" / "bin"
    local_bin.mkdir(parents=True)
    for name, script in (
        ("sleep", "#!/bin/sh\nexec /bin/sleep 0.01\n"),
        ("legion", "#!/bin/sh\necho FAKE_PRIVATE_MODEL_OUTPUT\n/bin/sleep 0.8\necho USAGE_OK\n"),
    ):
        write(local_bin, name, script)
        (local_bin / name).chmod(0o700)
    result = run_usage_stage(tmp_path, "ping")
    assert result.returncode == 0
    assert "ping: running 30s" in result.stdout
    assert "FAKE_PRIVATE_MODEL_OUTPUT" not in result.stdout + result.stderr
    assert "FAKE_PRIVATE_MODEL_OUTPUT" in (tmp_path / "usage-evidence/codex-ping.log").read_text(encoding="utf-8")


@pytest.mark.skipif(sys.platform != "linux", reason="usage stages run on Linux")
def test_usage_prepare_failure_identifies_the_step(tmp_path: Path) -> None:
    source = tmp_path / "legion"
    source.mkdir()
    write(source, "install.sh", "echo 'install progress'\necho 'Log in once: FAKE_PRIVATE' >&2\nexit 42\n")
    result = run_usage_stage(tmp_path, "prepare")
    assert result.returncode == 1
    assert result.stdout == "install progress\n"
    assert "install Legion (exit 42)" in result.stderr
    assert "prepare.log" in result.stderr
    assert "FAKE_PRIVATE" not in result.stdout + result.stderr


def history_objects(repo: Path, token: str, packed: bool) -> list[tuple[str, bytes]]:
    repo.mkdir()
    git = shutil.which("git")
    assert git
    write(repo, "tracked.txt", token)
    commands = [
        ("init",),
        ("config", "user.name", "Playground"),
        ("config", "user.email", "playground@example.invalid"),
        ("add", "tracked.txt"),
        ("commit", "-m", "add file"),
        ("rm", "tracked.txt"),
        ("commit", "-m", "remove file"),
    ]
    if packed:
        commands.append(("gc",))
    for command in commands:
        subprocess.run([git, "-c", "gc.auto=0", "-c", "maintenance.auto=false", *command], cwd=repo, capture_output=True, check=True)
    objects = repo / ".git" / "objects"
    entries = [(f"work/demo/.git/objects/{path.relative_to(objects).as_posix()}", path.read_bytes()) for path in objects.rglob("*") if path.is_file()]
    assert all(token.encode() not in data for _, data in entries)
    return entries


def evidence_tar(*files: tuple[str, str | bytes]) -> bytes:
    buffer = io.BytesIO()
    with tarfile.open(fileobj=buffer, mode="w") as archive:
        for filename, content in files:
            entry = tarfile.TarInfo(filename)
            data = content.encode() if isinstance(content, str) else content
            entry.size = len(data)
            archive.addfile(entry, io.BytesIO(data))
    return buffer.getvalue()


def change_source(path: Path, contents: str, *, restore: bool) -> None:
    if restore:
        original = path.read_bytes()
        mtime = path.stat().st_mtime_ns
        path.write_text(contents, encoding="utf-8")
        path.write_bytes(original)
        os.utime(path, ns=(mtime, mtime + 1_000_000_000))
    else:
        replacement = path.with_suffix(".new")
        replacement.write_text(contents, encoding="utf-8")
        replacement.replace(path)


@pytest.mark.parametrize(
    "location",
    [
        "docker logs",
        "report",
        "container",
        "clean",
        "codex-clean",
        "codex-report",
        "codex-member-log",
        pytest.param("loose", marks=pytest.mark.integration),
        pytest.param("packed", marks=pytest.mark.integration),
        "replaced",
        "codex-replaced",
        "restored",
        "slow",
    ],
)
def test_usage_stop_scans_stopped_container_and_retains_leaks(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str], location: str) -> None:
    codex_only = location.startswith("codex-")
    planted = "planted-fake-codex-overseer-refresh" if codex_only else "planted-fake-claude-value"
    auth = json.dumps({"tokens": {"access_token": "fake-codex-access", "refresh_token": "fake-codex-refresh", "id_token": "fake-codex-id"}})
    overseer_auth = auth.replace("fake-codex-refresh", "planted-fake-codex-overseer-refresh")
    member_auth = auth.replace("fake-codex-refresh", "planted-fake-codex-member-refresh")
    report = tmp_path / "report.md"
    root = tmp_path / "secrets"
    (root / "codex").mkdir(parents=True)
    if not codex_only:
        write(root, "claude-token", planted)
    write(root / "codex", "auth.json", auth)
    write(tmp_path, report.name, planted if location in ("report", "codex-report") else "clean")
    monkeypatch.setattr(play, "secrets_folder", lambda: root)
    monkeypatch.setattr(play, "ensure_mode", lambda *_args: None)
    monkeypatch.setattr(play, "copy_branch", lambda *_args: None)
    monkeypatch.setattr(play, "build_image", lambda *_args: None)
    monkeypatch.setattr(play, "prepare_usage", lambda *_args: None)
    monkeypatch.setattr(play, "SCAN_HEARTBEAT_SECONDS", 0.01, raising=False)
    commands: list[str] = []
    labels = {play.USAGE_LABEL: "1"}
    info = {
        "Config": {"Labels": labels},
        "State": {"Running": True, "ExitCode": 0},
        "Mounts": [{"Destination": f"/run/secrets/{name}", "Type": "bind", "RW": False} for name in (["codex-auth"] if codex_only else play.SECRET_FILES)],
    }

    def docker(command: str, *args: str) -> str:
        commands.append(command)
        if command == "create":
            for arg in args:
                if arg.startswith("legion.playground."):
                    key, _, value = arg.partition("=")
                    labels[key] = value
        if command == "exec":
            path = root / play.SECRET_FILES[args[-1].rsplit("/", 1)[-1]]
            return hashlib.sha256(path.read_bytes()).hexdigest() + "  " + args[-1]
        if command == "stop":
            info["State"] = {"Running": False, "ExitCode": 137}
        return json.dumps([info])

    @contextmanager
    def docker_output(command: str, *_args: str, **_options: bool) -> Iterator[io.BytesIO]:
        assert commands.count("stop") == 1
        copies = [("agents/member-a/auth.json", member_auth)]
        if codex_only:
            copies.insert(0, ("agents/overseer-a/auth.json", overseer_auth))
        log = {"docker logs": planted, "codex-member-log": "planted-fake-codex-member-refresh"}.get(location, "")
        if location == "slow" and command == "export":
            time.sleep(0.1)  # wait-ok: emulate a slow Docker export
        data = {
            "cp": evidence_tar(*copies),
            "logs": log.encode(),
            "export": evidence_tar(
                *[(f"{play.AGENTS.lstrip('/')}/{path.removeprefix('agents/')}", content) for path, content in copies],
                ("work/demo/evidence.log", planted if location == "container" else "clean"),
                *objects,
            ),
        }
        yield io.BytesIO(data[command])

    monkeypatch.setattr(play, "docker", docker)
    monkeypatch.setattr(play, "docker_output", docker_output)
    play.start("linux", False, "usage-loop", "codex" if codex_only else "claude")
    assert planted not in json.dumps(labels)
    changed = location in ("replaced", "codex-replaced", "restored")
    if changed:
        key = "codex-auth" if codex_only else "claude-token"
        path = root / play.SECRET_FILES[key]
        change_source(path, auth + "\n" if codex_only else "different-fake-claude", restore=location == "restored")
    objects = history_objects(tmp_path / "history", planted, location == "packed") if location in ("loose", "packed") else []
    if location in ("clean", "codex-clean", "slow"):
        play.stop("legion-play-linux-1", False, report=report)
        assert commands[-1] == "rm"
        output = capsys.readouterr().out
        if location == "slow":
            assert "stop: scanning usage evidence" in output
        assert "safety: ok" in output
        assert report.read_text(encoding="utf-8").splitlines()[-1] == "safety: ok"
    else:
        with pytest.raises(SystemExit, match="kept stopped"):
            play.stop("legion-play-linux-1", False, report=report)
        assert "rm" not in commands
        output = capsys.readouterr().out
        assert planted not in output
        assert "planted-fake-codex-member-refresh" not in output
        if changed:
            assert "credential source changed" in output
            assert "export" not in commands
        else:
            assert "leak:" in output
            assert ("(codex-auth)" if codex_only else "(claude-token)") in output
        assert report.read_text(encoding="utf-8").splitlines()[-1].startswith("safety: failed")


@pytest.mark.skipif(sys.platform == "win32", reason="the usage shims run on Linux")
@pytest.mark.parametrize(("shim", "command"), [("claude-token", "claude"), ("codex-auth", "codex")])
def test_usage_shim_sanitizes_child_environment(tmp_path: Path, shim: str, command: str) -> None:
    token = tmp_path / "mounted-claude-token"
    write(tmp_path, token.name, "fake-claude-oauth\r\n")
    write(tmp_path, "auth.json", "{}")
    script = (PLAY.parent / "shims" / shim).read_text(encoding="utf-8").replace("/run/secrets/claude-token", str(token))
    write(tmp_path, shim, script)
    fake = tmp_path / command
    write(tmp_path, command, '#!/bin/sh\nprintf "%s\\n" "${CLAUDE_CODE_OAUTH_TOKEN-unset}" "${CODEX_HOME-unset}" "${OPENAI_API_KEY-unset}" "$*"\n')
    fake.chmod(0o700)
    env = {"PATH": f"{tmp_path}:/usr/bin", "CODEX_HOME": str(tmp_path), "CLAUDE_CODE_OAUTH_TOKEN": "inherited", "OPENAI_API_KEY": "inherited"}
    result = subprocess.run(["/bin/sh", str(tmp_path / shim), "two words"], env=env, capture_output=True, text=True, check=True)
    expected = ["fake-claude-oauth", "unset", "unset", "two words"]
    if command == "codex":
        expected = ["unset", str(tmp_path), "unset", "-c cli_auth_credentials_store=file two words"]
    assert result.stdout.splitlines() == expected
