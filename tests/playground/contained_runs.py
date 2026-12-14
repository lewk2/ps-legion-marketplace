# Opt-in Linux Docker qualification. See the playground README.
import hashlib
import json
import os
import secrets
import shlex
import shutil
import tempfile
from datetime import UTC, datetime, timedelta
from pathlib import Path
from time import monotonic, sleep

import pytest
from cli_runner import run
from lease_fakes import register_launch
from play import docker, docker_mode
from test_contained import configure_guest
from test_dispatch import SESSION, DispatchBench, git

from legion.core import _home
from legion.services.dispatch import _contained, _journal, container_environments, wait
from legion.services.dispatch._container_base import BaseEngine
from legion.services.dispatch._contained_engine import OWNER_LABEL

pytest_plugins = ("test_dispatch",)

MEMBER = """#!/bin/sh
set -eu
if [ "${1:-}" = --version ]; then
    printf 'codex-cli %s\n' "$(cat /opt/legion-tool/version)"
    exit 0
fi
if [ "${1:-}" = app-server ]; then exit 1; fi
test "$(id -u)" = 1000
test "$(stat -c %a "$HOME" "$TMPDIR")" = "$(printf '700\n700')"
test "$HOME" = "${LEGION_TASK%/*}/home"
test "$TMPDIR" = "${LEGION_TASK%/*}/tmp"
for dir in . ../out "$HOME" "$TMPDIR" /home/member /tmp /var/tmp; do
    test ! -e "$dir/private-marker"
    touch "$dir/private-marker"
done
if [ -f "$CODEX_HOME/account-marker" ]; then
    test "$(cat "$CODEX_HOME/account-marker")" = retained
    test ! -e ../inbox
    phase=second
else
    test -f ../inbox/input.txt
    printf retained > "$CODEX_HOME/account-marker"
    phase=first
fi
printf '#!/bin/sh\nprintf executable' > ./fixture.sh
chmod 700 ./fixture.sh
test "$(./fixture.sh)" = executable
git commit --quiet --allow-empty -m "fixture $phase"
printf '%s\n' "$phase" > ../out/report.md
sleep 10 </dev/null >/dev/null 2>&1 &
"""


def fixture_installer(path: Path, member: str = MEMBER) -> Path:
    # The installer context contains only its Dockerfile. Embed the fake tool in a RUN instruction.
    install = (
        "mkdir -p /opt/legion-tool && printf '%s\\n' codex > /opt/legion-tool/name "
        "&& printf '%s\\n' 1.0.0 > /opt/legion-tool/version "
        f"&& printf '%s' {shlex.quote(member)} > /usr/local/bin/codex && chmod 755 /usr/local/bin/codex"
    )
    path.write_text(
        "ARG BASE_IMAGE\nFROM ${BASE_IMAGE}\nLABEL io.legion.container.kind=tool\nUSER root\n" + f"RUN {json.dumps(['/bin/sh', '-ec', install])}\n",
        encoding="utf-8",
    )
    return path


def test_real_linux_fresh_containers(qualification_dispatch: DispatchBench, monkeypatch: pytest.MonkeyPatch) -> None:
    dispatch = qualification_dispatch
    agent = configure_guest(dispatch, tool="codex")
    attachment = dispatch.home / "input.txt"
    attachment.write_text("read-only input\n", encoding="utf-8")
    installer = fixture_installer(dispatch.home / "fixture.Dockerfile")
    monkeypatch.setattr(_contained, "tool_dockerfile", lambda _tool: installer)
    monkeypatch.setattr(_contained, "host_tool_version", lambda _tool: None)
    image = _contained.preflight(home=dispatch.home, tool=agent.tool).image

    try:
        containers = []
        since = datetime.now(UTC).isoformat()
        for phase in ("first", "second"):
            started = monotonic()
            dispatch.admit(phase, account=agent.id, attachments=[attachment] if phase == "first" else [])
            result = wait(dispatch.home, phase, timeout=180)
            elapsed = monotonic() - started
            assert result.code == 0, result.lines
            row = _journal.get(dispatch.home, phase)
            assert row is not None
            launch = json.loads(row["launch"])
            assert launch["image"] == image
            assert not launch.get("container_pending")
            container = launch["container_id"]
            assert container not in containers
            containers.append(container)
            assert not docker("ps", "--all", "--quiet", "--filter", f"id={container}")
            assert git(dispatch.worktree, "log", "-1", "--format=%s") == f"fixture {phase}"
            assert (dispatch.temp / f"{phase}.md").read_text(encoding="utf-8") == f"{phase}\n"
            print(f"{phase}: {elapsed:.2f} s; {container} removed; report and commit collected")
        assert (Path(agent.config_dir) / "account-marker").read_text(encoding="utf-8") == "retained"
        until = (datetime.now(UTC) + timedelta(seconds=1)).isoformat()
        for container in containers:
            events = docker("events", "--since", since, "--until", until, "--filter", f"container={container}", "--format", "{{.Action}}")
            assert [action for action in events.splitlines() if action in {"start", "stop", "destroy"}] == ["start", "stop", "destroy"]
    finally:
        # The runner settles its own containers. Record the evidence before
        # cleaning up the engine resources created for the qualification.
        for phase in ("first", "second"):
            if _journal.get(dispatch.home, phase) is not None:
                wait(dispatch.home, phase, timeout=180)


@pytest.fixture
def qualification_home() -> Path:
    locations = os.environ.get("LEGION_QA_HOME_ROOT"), os.environ.get("LEGION_QA_REPO_ROOT")
    expected_engine = os.environ.get("LEGION_QA_ENGINE_ID")
    if not all(locations) or not expected_engine:
        pytest.skip("requires scratch roots and an explicitly selected Docker engine ID")
    if shutil.which("docker") is None or docker_mode() != "linux" or shutil.which("devcontainer") is None:
        pytest.skip("requires a reachable Linux Docker engine and the Dev Container CLI")
    assert docker("info", "--format", "{{.ID}}") == expected_engine, "selected Docker engine differs from the qualification engine"
    return Path(tempfile.mkdtemp(prefix="member-", dir=locations[0]))


def test_real_linux_default_tool_isolation(qualification_home: Path) -> None:
    if any(shutil.which(tool) is None for tool in ("codex", "claude")):
        pytest.skip("requires both stock host CLIs")
    engine = BaseEngine()
    bases = set()
    for tool, other in (("codex", "claude"), ("claude", "codex")):
        version = _contained.host_tool_version(tool)
        assert version is not None
        started = monotonic()
        image = _contained.preflight(home=qualification_home, tool=tool)
        cold = monotonic() - started
        started = monotonic()
        assert _contained.preflight(home=qualification_home, tool=tool).image == image.image
        warm = monotonic() - started
        inspected = engine.inspect(image.image)
        assert inspected is not None
        labels = inspected["Config"]["Labels"]
        base = labels["io.legion.container.base-id"]
        bases.add(base)
        assert labels["io.legion.container.version"] == version
        print(f"{tool} {version}: base {base}; final {image.image}; cold {cold:.2f}s; warm {warm:.2f}s")
        output = docker(
            "run", "--rm", "--pull=never", "--network=none", "--entrypoint", "/bin/sh", image.image, "-ec", f'if command -v {other}; then exit 1; fi; test "$(id -u)" = 1000; {tool} --version'
        )
        assert version in output
    assert len(bases) == 1


def test_real_linux_copilot_image(qualification_home: Path) -> None:
    image = _contained.preflight(home=qualification_home, tool="copilot")
    inspected = BaseEngine().inspect(image.image)
    assert inspected is not None
    version = inspected["Config"]["Labels"]["io.legion.container.version"]
    output = docker("run", "--rm", "--pull=never", "--network=none", "--entrypoint", "/bin/sh", image.image, "-ec", 'if command -v node; then exit 1; fi; test "$(id -u)" = 1000; copilot --version')
    assert f"GitHub Copilot CLI {version}." in output


@pytest.fixture
def qualification_dispatch(qualification_home: Path, monkeypatch: pytest.MonkeyPatch) -> DispatchBench:
    home = qualification_home
    repo_root = Path(tempfile.mkdtemp(prefix="member-", dir=os.environ["LEGION_QA_REPO_ROOT"]))
    repo, worktree = repo_root / "repo", repo_root / "lane"
    repo.mkdir()
    git(repo, "init", "--quiet")
    (repo / ".gitignore").write_text("/.legion/temp/\n", encoding="utf-8")
    git(repo, "add", ".gitignore")
    git(repo, "-c", "user.name=Fixture", "-c", "user.email=fixture@example.invalid", "commit", "-qm", "initial")
    git(repo, "worktree", "add", "-qb", "fixture", str(worktree))
    settings = _home.settings_path(home)
    settings.parent.mkdir(parents=True)
    settings.write_text('{"schemaVersion":1,"agents":[],"channels":[]}', encoding="utf-8")
    launch = register_launch(home, "codex", "owner", repo=repo)
    monkeypatch.delenv("LEGION_ROLE", raising=False)
    monkeypatch.delenv("LEGION_TASK", raising=False)
    monkeypatch.setenv("LEGION_LAUNCH_ID", launch)
    monkeypatch.setenv("CODEX_THREAD_ID", SESSION)
    assert run(["--home", str(home), "lease", "take", "--repo", str(repo)]) == 0
    bench = DispatchBench(home, repo, worktree, launch)
    bench.temp.mkdir(parents=True)
    (bench.temp / "brief-é.md").write_text("Fixture only.\n", encoding="utf-8")
    return bench


def test_real_linux_named_runtime_grant(qualification_dispatch: DispatchBench, monkeypatch: pytest.MonkeyPatch) -> None:
    bench = qualification_dispatch
    agent = configure_guest(bench, tool="codex", worker="container:analysis")
    marker = secrets.token_hex(32)
    monkeypatch.setenv("QA_RUNTIME_MARKER", marker)
    monkeypatch.setattr("sys.stdin.isatty", lambda: True)
    container_environments.lock_environment(bench.home, bench.repo, "analysis", build_secrets=(), runtime_secrets=("QA_RUNTIME_MARKER",), progress=print)
    expected = hashlib.sha256(marker.encode()).hexdigest()
    check = f"""test "$(printf %s "$QA_RUNTIME_MARKER" | sha256sum | cut -d ' ' -f 1)" = {expected}
touch "$CODEX_HOME/ready"
timeout 45 sh -c 'while ! test -e "$CODEX_HOME/release"; do sleep 1; done'
"""
    installer = fixture_installer(bench.home / "fixture.Dockerfile", MEMBER.replace('test "$(id -u)" = 1000', check + 'test "$(id -u)" = 1000'))
    monkeypatch.setattr(_contained, "tool_dockerfile", lambda _tool: installer)
    monkeypatch.setattr(_contained, "host_tool_version", lambda _tool: "1.0.0")
    attachment = bench.temp / "input.txt"
    attachment.write_text("read-only input\n", encoding="utf-8")
    profile = Path(agent.config_dir)
    for phase in ("first", "second"):
        (profile / "ready").unlink(missing_ok=True)
        (profile / "release").unlink(missing_ok=True)
        started = monotonic()
        bench.admit(phase, account=agent.id, attachments=[attachment] if phase == "first" else [])
        try:
            deadline = monotonic() + 65
            while not (profile / "ready").exists() and monotonic() < deadline:
                sleep(0.2)
            assert (profile / "ready").exists(), bench.wait(phase).stdout
            row = _journal.get(bench.home, phase)
            assert row is not None
            launch = json.loads(row["launch"])
            (actual,) = json.loads(docker("inspect", "--type", "container", launch["container_id"]))
            assert actual["Config"]["Labels"][OWNER_LABEL] == launch["container_owner"]
            assert actual["Image"] == launch["image"]
            if marker in json.dumps(actual):
                pytest.fail("Runtime marker found in Docker inspection", pytrace=False)
            (mount,) = actual["Mounts"]
            assert mount["Type"] == "bind"
            assert mount["Destination"] == "/member/account"
            print(f"{phase}: running after {monotonic() - started:.2f}s, image {actual['Image']}; sole mount /member/account")
        finally:
            (profile / "release").touch()
            result = wait(bench.home, phase, timeout=180)
        assert result.code == 0, result.lines
        assert (bench.temp / f"{phase}.md").read_text(encoding="utf-8") == f"{phase}\n"
        for folder in (bench.home, bench.repo, bench.worktree):
            for artifact in folder.rglob("*"):
                if artifact.is_file() and marker.encode() in artifact.read_bytes():
                    pytest.fail(f"Runtime marker found in {artifact.name}", pytrace=False)
        print(f"{phase}: settled after {monotonic() - started:.2f}s")
