# The guest side of the fake Docker boundary runs Legion's real named-run supervisor.

from contextlib import suppress
import hashlib
import io
import json
import os
import shutil
import subprocess
import sys
import tarfile
import time
from datetime import UTC, datetime
from pathlib import Path
from uuid import UUID

from limits_fake_cli import metadata
from legion.core._exchange_archive import INPUT_LAUNCH, INPUT_PACK, unpack_input
from legion.core._run import hidden_creation_flags
from legion.core._runtime_grants import (
    RUNTIME_GRANT_LIMIT,
    START_GRANTS_REFUSED,
    SUPERVISOR_GRANTS,
    ContainerEnvironmentError,
    decode_runtime_grants,
)
from legion.services.runs._named_run import (
    Launch,
    MemberCommand,
    NamedRun,
    stage_checkout,
)
from waiting import WaitTimeoutError, eventually

SESSION = "13131313-1313-1313-1313-131313131313"
state = Path(os.environ["FAKE_STATE"])
name, *args = sys.argv[1:]
if args[:1] == ["--host"]:
    args = args[2:]


def value(flag: str) -> str:
    return args[args.index(flag) + 1]


def wait_for_release(marker: str) -> None:
    with suppress(WaitTimeoutError):
        eventually(lambda: not (state / marker).exists(), f"release of guest marker {marker}", timeout=45)


def guest_paths(id: str, token: str) -> Path:
    # Keep the fake's host Git paths short enough for Git for Windows.
    return state / id[:8] / token[:8]


def copy_result() -> None:
    _, source, destination = args
    id, _, path = source.partition(":")
    _, work, runs, token, result = path.split("/")
    assert (work, runs, result, destination) == ("work", "runs", "result", "-")
    record = json.loads((state / f"{id}.container").read_text(encoding="utf-8"))
    assert not record["State"]["Running"]
    (state / "result-entered").touch()
    wait_for_release("hold-result")
    root = guest_paths(id, token) / result
    with tarfile.open(fileobj=sys.stdout.buffer, mode="w|", dereference=False) as archive:
        archive.add(root, arcname=result)


def member(id: str, token: str, tool: str, *words: str) -> None:
    record = json.loads((state / f"{id}.container").read_text(encoding="utf-8"))
    mounts = {item["Destination"]: Path(item["Source"]) for item in record["Mounts"]}
    login = mounts["/member/account"] / ("auth.json" if tool == "codex" else ".credentials.json")
    assert json.loads(login.read_text(encoding="utf-8")) == {}
    root = guest_paths(id, token)
    repo, out, brief = root / "repo", root / "out", root / "brief.md"
    workdir = f"/work/runs/{token}/repo"
    stdin = sys.stdin.buffer.read()
    inbox = root / "inbox"
    inbox_env = f"/work/runs/{token}/inbox" if inbox.is_dir() else None
    if (state / "mark-private").exists():
        for folder in (repo, out, root / "home", root / "tmp"):
            folder.mkdir(exist_ok=True)
            assert not (folder / "private-marker").exists()
            (folder / "private-marker").write_text("private", encoding="utf-8")
        (login.parent / "account-marker").touch()
    details = {
        "argv": ["--user", "member", f"/usr/local/bin/{tool}", *words],
        "stdin": stdin.decode("utf-8"),
        "brief": brief.read_text(encoding="utf-8"),
        "mounts": record["Mounts"],
        "container": id,
        "workdir": workdir,
        "commit": git(repo, "rev-parse", "HEAD").strip(),
        "commits": git(repo, "rev-list", "HEAD").splitlines(),
        "dirty_paths": git(repo, "status", "--porcelain").splitlines(),
        "writable_inputs": [path.name for path in (brief, root / INPUT_LAUNCH, root / INPUT_PACK, *(inbox.iterdir() if inbox.is_dir() else ())) if path.stat().st_mode & 0o222],
        "inbox": inbox_env,
        "inbox_exists": inbox.is_dir(),
        "inbox_files": {file.name: file.read_bytes().hex() for file in inbox.iterdir()} if inbox_env else {},
    }
    if (state / "measure-grants").exists():
        assert SUPERVISOR_GRANTS not in os.environ
        details["grants"] = {name: hashlib.sha256(value.encode("utf-8")).hexdigest() for name, value in os.environ.items() if name.startswith("FIXTURE_GRANT_")}
    (state / f"{id}.member.json").write_text(json.dumps(details), encoding="utf-8")
    (state / "member.json").write_text(json.dumps(details), encoding="utf-8")
    invalid = state / "invalid-session"
    session = invalid.read_text(encoding="utf-8") if invalid.exists() else str(UUID(hex=token)) if (state / "separate-sessions").is_file() else SESSION
    print(json.dumps({"type": "result", "session_id": session, "result": "guest fallback"}) if tool == "claude" else "guest stdout", flush=True)
    print(f"session id: {session}", file=sys.stderr, flush=True)
    later = state / "later-session"
    if later.is_file():
        print(f"session id: {later.read_text(encoding='utf-8')}", file=sys.stderr, flush=True)
    for name, stream in (("emit-out", sys.stdout), ("emit-err", sys.stderr)):
        if (state / name).exists():
            stream.write((state / name).read_text(encoding="utf-8"))
            stream.flush()
    (state / "member-entered").touch()
    wait_for_release("hold-member")
    (out / "report.md").write_text("guest report\n", encoding="utf-8")
    if (state / "hardlink-report").exists():
        (out / "report-alias.md").hardlink_to(out / "report.md")
    if tool == "codex":
        (out / "report.md.last.md").write_text("guest fallback\n", encoding="utf-8")
        sessions = mounts["/member/account"] / "sessions"
        sessions.mkdir(exist_ok=True)
        metadata = {"type": "session_meta", "payload": {"id": session}}
        reading = {"timestamp": datetime.now(UTC).isoformat(), "payload": {"rate_limits": {"primary": {"used_percent": 12, "window_minutes": 300}}}}
        (sessions / f"rollout-0-{session}.jsonl").write_text(json.dumps(metadata) + "\n" + json.dumps(reading) + "\n", encoding="utf-8")
    if not (state / "no-commit").exists():
        if (state / "review-writes").exists():
            (repo / "review-commit.txt").touch()
            git(repo, "add", "review-commit.txt")
            (repo / "review-untracked.txt").touch()
            (out / "extra.txt").touch()
            (out / "result.bundle").write_text("unexpected review output\n", encoding="utf-8")
        git(repo, "commit", "--quiet", "--allow-empty", "-m", "guest result")
    if (state / "fail-member").exists():
        raise SystemExit(7)
    if (state / "detached-writer").is_file():
        writer(id, out / "report.md")
        if sys.platform == "darwin":
            # The fake runs on the host. Give the macOS supervisor time to observe
            # the detached writer before this parent exits and the writer is reparented.
            time.sleep(1)  # wait-ok: model a parent that lingers before reparenting its writer on macOS


def writer(id: str, report: Path) -> None:
    script = "import sys, time\nfrom pathlib import Path\nfor _ in range(300):\n Path(sys.argv[1]).touch()\n time.sleep(.1)"
    process = subprocess.Popen(
        [sys.executable, "-I", "-c", script, str(report)],
        stdin=subprocess.DEVNULL,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        creationflags=hidden_creation_flags(),
        start_new_session=True,
    )
    (state / f"{id}.writer").write_text(str(process.pid), encoding="ascii")


def forge(root: Path, id: str) -> None:
    result = root / "result"
    result.mkdir()
    content = b"forged report\n"
    (result / "report.md").write_bytes(content)
    artifacts = {"report.md": {"size": len(content), "sha256": hashlib.sha256(content).hexdigest()}}
    (result / "result.json").write_text(
        json.dumps({"exit": 0, "stopped": False, "session": None, "hit": None, "ended": datetime.now(UTC).isoformat(), "artifacts": artifacts}),
        encoding="utf-8",
    )
    writer(id, result / "report.md")


def git(repo: Path, *words: str) -> str:
    program = shutil.which("git")
    assert program is not None
    return subprocess.check_output([program, "-C", str(repo), "-c", "core.longpaths=true", *words], stdin=subprocess.DEVNULL, text=True, creationflags=hidden_creation_flags())


def unpack_stage(root: Path) -> None:
    source = io.BytesIO(sys.stdin.buffer.read())
    with tarfile.open(fileobj=source) as incoming:
        entries = [{key: getattr(entry, key) for key in ("name", "size", "mode", "uid", "gid", "uname", "gname", "pax_headers")} for entry in incoming]
    source.seek(0)
    unpack_input(root, source, launch=True)
    (state / "stage.json").write_text(json.dumps(entries), encoding="utf-8")


def named(id: str, token: str) -> NamedRun:
    root = guest_paths(id, token)
    return NamedRun(root, within=state)


def probe() -> int:
    fixture = state / "probe.json"
    if not fixture.is_file():
        return 1
    tool = args[-1].removeprefix("/usr/local/bin/")
    os.environ["LEGION_FAKE_LOG"] = str(state)
    return metadata(tool, str(fixture))


def helper() -> None:
    index = args.index("/opt/legion/guest.py")
    id = args[index - 4]
    action, token, *options = args[index + 1 :]
    root = guest_paths(id, token)
    run = named(id, token)
    record = json.loads((state / f"{id}.container").read_text(encoding="utf-8"))
    assert record["State"]["Running"]
    user = value("--user")
    assert not any(name.startswith("FIXTURE_GRANT_") for name in os.environ)
    if action == "stage-inputs":
        assert user == "root"
        assert not options
        (state / "stage-entered").touch()
        wait_for_release("hold-stage")
        root.mkdir(parents=True)
        unpack_stage(root)
        if (state / "fail-stage").exists():
            raise SystemExit((state / "fail-stage").read_text(encoding="utf-8"))
    elif action == "checkout":
        assert user == "member"
        (commit,) = options
        stage_checkout(root, commit)
    elif action == "start":
        assert user == "member"
        if (state / "forge-seal").is_file():
            forge(root, id)
            return
        env = os.environ.copy()
        payload = sys.stdin.buffer.read(RUNTIME_GRANT_LIMIT + 1) if "--interactive" in args else None
        if payload is not None:
            try:
                decode_runtime_grants(payload)
            except ContainerEnvironmentError:
                sys.stdout.buffer.write(START_GRANTS_REFUSED)
                return
            env[SUPERVISOR_GRANTS] = payload.decode("utf-8")
        run.start(lambda: ([sys.executable, __file__, "supervise", id, token, *options], env))
        if payload is not None and (state / "lose-start-reply").exists():
            sys.stderr.buffer.write(payload)
            raise SystemExit(1)
        sys.stdout.buffer.write(b"started\n")
    elif action == "state":
        print(run.state())
    elif action == "stop":
        print(run.stop())
    elif action == "progress":
        run.progress(sys.stdout.buffer)
    else:
        raise SystemExit(2)


def supervise(id: str, token: str, tool: str) -> None:
    payload = os.environ.pop(SUPERVISOR_GRANTS, None)
    grants = decode_runtime_grants(payload.encode("utf-8")) if payload is not None else {}

    def prepare(launch: Launch) -> MemberCommand:
        return MemberCommand(tool, [sys.executable, __file__, "member", id, token, tool, *launch.args], os.environ.copy() | grants)

    named(id, token).supervise(prepare)


if name == "supervise":
    supervise(*args)
    raise SystemExit
if name == "member":
    member(*args)
    raise SystemExit
