import io
import json
import os
import re
import subprocess
import sys
import tarfile
from pathlib import Path

import pytest
from legion.core import _validate
from legion.core._plugin import PLUGIN_ROOT
from legion.core._run import (
    RunResult,
    run_command,
)
from legion.services.accounts._accounts import get_tool
from legion.services.dispatch import _tool_version
from legion.services.dispatch._security import SecurityError
from test_hook_commands import posix_shells


def test_packaged_image_definitions() -> None:
    base = (PLUGIN_ROOT / "containment/Dockerfile.base").read_text(encoding="utf-8")
    requirements, image, *_ = base.splitlines()
    for name in ("glibc Linux", "Git", "CA certificates", "POSIX shell", "GNU timeout", "useradd", "UID 1000"):
        assert name in requirements
    assert re.fullmatch(r"FROM [^@]+@sha256:[0-9a-f]{64}", image)
    installers = {
        "claude": ("https://claude.ai/install.sh", 'bash /tmp/install.sh "${TOOL_VERSION:-latest}"'),
        "codex": ("https://github.com/openai/codex/releases/", "download/rust-v${TOOL_VERSION}", "latest/download", "unknown-linux-musl", "aarch64", "x86_64"),
    }
    for tool, inputs in installers.items():
        definition = (PLUGIN_ROOT / f"skills/legion-{tool}/Dockerfile").read_text(encoding="utf-8")
        assert definition.startswith("ARG BASE_IMAGE\nFROM ${BASE_IMAGE}")
        assert "ARG TOOL_VERSION" in definition
        assert "${TOOL_VERSION:-latest}" in definition
        assert all(value in definition for value in inputs)
        assert "/opt/legion-tool/" in definition
    fixed = (PLUGIN_ROOT / "containment/Dockerfile").read_text(encoding="utf-8")
    assert "uv python install" in fixed
    assert "UV_PYTHON_INSTALL_DIR=/opt/legion/python" in fixed
    assert "--uid 1000 member" in fixed
    assert fixed.index("USER member") < fixed.index('"verify-tool"')


@pytest.mark.integration
@pytest.mark.parametrize(
    ("arch", "version", "bundle_status", "bundle_exit", "archive_kind", "expected"),
    [
        ("x86_64", "0.172.0", "200", 0, "package", "package"),
        ("aarch64", "", "200", 0, "package", "package"),
        ("x86_64", "0.160.0", "200", 0, "older package", "older package"),
        ("x86_64", "0.172.0", "404", 22, "package", "standalone"),
        ("x86_64", "0.172.0", "503", 22, "package", "failure"),
        ("x86_64", "0.172.0", "404", 18, "package", "failure"),
        ("x86_64", "0.172.0", "200", 0, "corrupt", "failure"),
        ("x86_64", "0.172.0", "200", 0, "missing helper", "failure"),
        ("x86_64", "0.171.0", "200", 0, "package", "failure"),
    ],
)
def test_codex_image_installs_release_executables(tmp_path: Path, arch: str, version: str, bundle_status: str, bundle_exit: int, archive_kind: str, expected: str) -> None:
    target = f"{arch}-unknown-linux-musl"
    executables = ("codex", "codex-code-mode-host", "codex-exec-server")
    bundle = f"codex-package-{target}.tar.gz"
    standalone = f"codex-{target}.tar.gz"
    installed_version = "0.160.0" if archive_kind == "older package" else "0.172.0"
    cli = f"#!/bin/sh\necho 'codex-cli {installed_version}'\n".encode()
    helper = b"#!/bin/sh\nexit 0\n"
    package = {"bin/codex": cli, "bin/codex-code-mode-host": helper, "bin/unrelated": helper}
    manifest = {"entrypoint": "bin/codex"}
    if archive_kind != "older package":
        manifest["execServer"] = "bin/codex-exec-server"
        if archive_kind != "missing helper":
            package["bin/codex-exec-server"] = helper
    package["codex-package.json"] = json.dumps(manifest).encode()
    for asset, entries in (
        (bundle, package),
        (standalone, {f"codex-{target}": cli}),
    ):
        with tarfile.open(tmp_path / asset, "w:gz") as archive:
            for name, contents in entries.items():
                entry = tarfile.TarInfo(name)
                entry.size = len(contents)
                archive.addfile(entry, io.BytesIO(contents))
    if archive_kind == "corrupt":
        (tmp_path / bundle).write_bytes(b"invalid gzip data")

    tools = tmp_path / "fake"
    tools.mkdir()
    commands = {
        "apt-get": "exit 0",
        "uname": 'echo "$TEST_ARCH"',
        "curl": r"""
write_out=""
while [ "$#" -gt 0 ]; do
    case "$1" in
        -o) shift; output="$1" ;;
        -w) shift; write_out="$1" ;;
        https://*) url="$1" ;;
    esac
    shift
done
printf '%s\n' "$url" >> downloads
case "$url" in
    */codex-package-*)
        [ "$write_out" != '%{http_code}' ] || printf '%s' "$BUNDLE_STATUS"
        [ "$BUNDLE_EXIT" = 0 ] || exit "$BUNDLE_EXIT"
        ;;
esac
cp "${url##*/}" "$output"
""",
    }
    for name, command in commands.items():
        path = tools / name
        path.write_text(f"#!/bin/sh\n{command}\n", encoding="utf-8", newline="\n")
        path.chmod(0o755)

    dockerfile = (PLUGIN_ROOT / "skills/legion-codex/Dockerfile").read_text(encoding="utf-8")
    installer = dockerfile.split("\nRUN ", 1)[1].split("\n\nFROM base", 1)[0]
    installer = installer.replace("/tool", "./tool").replace("python3 -c", '"$TEST_PYTHON" -c')
    shell = posix_shells()["sh"]
    env = dict(
        os.environ,
        HOME=".",
        CODEX_HOME="./codex-home",
        PATH="./fake:/usr/bin:/bin",
        TOOL_VERSION=version,
        TEST_ARCH=arch,
        BUNDLE_STATUS=bundle_status,
        BUNDLE_EXIT=str(bundle_exit),
        TEST_PYTHON=Path(sys.executable).as_posix(),
    )
    result = subprocess.run([str(shell), "-c", installer], cwd=tmp_path, env=env, capture_output=True, text=True, timeout=15, check=False)
    release = f"download/rust-v{version}" if version else "latest/download"
    prefix = f"https://github.com/openai/codex/releases/{release}"
    assets = (tmp_path / "downloads").read_text(encoding="utf-8").splitlines()
    if expected == "failure":
        assert result.returncode != 0
        assert assets == [f"{prefix}/{bundle}"]
        return
    assert result.returncode == 0, result.stderr
    assert assets == [f"{prefix}/{bundle}"] + ([f"{prefix}/{standalone}"] if expected == "standalone" else [])
    assert "COPY --from=installer /tool/bin/ /usr/local/bin/" in dockerfile
    installed = tmp_path / "tool/bin"
    counts = {"package": 3, "older package": 2, "standalone": 1}
    names = executables[: counts[expected]]
    assert sorted(path.name for path in installed.iterdir()) == sorted(names)
    executable_check = " && ".join(f"test -x ./tool/bin/{name}" for name in names)
    checked = subprocess.run([str(shell), "-c", executable_check], cwd=tmp_path, env=env, timeout=15, check=False)
    assert checked.returncode == 0
    assert (tmp_path / "tool/version").read_text(encoding="utf-8") == f"{installed_version}\n"
    assert (tmp_path / "tool/name").read_text(encoding="utf-8") == "codex\n"


@pytest.mark.integration
def test_posix_base_check_accepts_seven_prerequisites_and_reports_missing_names(tmp_path: Path) -> None:
    check = PLUGIN_ROOT / "containment/check.sh"
    (tmp_path / "check.sh").write_text(check.read_text(encoding="utf-8"), encoding="utf-8", newline="\n")
    (tmp_path / "certs.pem").write_text("-----BEGIN CERTIFICATE-----\n", encoding="utf-8", newline="\n")
    tools = tmp_path / "bin"
    tools.mkdir()
    commands = {
        "uname": "echo Linux",
        "getconf": "echo glibc 2.39",
        "git": "exit 0",
        "timeout": "echo 'timeout (GNU coreutils) 9'",
        "useradd": "exit 9",
        "getent": "exit 2",
    }
    for name, command in commands.items():
        path = tools / name
        path.write_text(f"#!/bin/sh\n{command}\n", encoding="utf-8", newline="\n")
        path.chmod(0o755)
    shell = posix_shells()["sh"]
    args = [str(shell), "-c", "PATH=./bin SSL_CERT_FILE=./certs.pem /bin/sh -e ./check.sh base"]
    success = subprocess.run(args, cwd=tmp_path, capture_output=True, text=True, timeout=15, check=False)
    assert (success.returncode, success.stdout, success.stderr) == (0, "", "")
    for name in ("git", "useradd"):
        (tools / name).unlink()
    (tools / "getent").write_text("#!/bin/sh\necho private; exit 0\n", encoding="utf-8", newline="\n")
    failure = subprocess.run(args, cwd=tmp_path, capture_output=True, text=True, timeout=15, check=False)
    assert (failure.returncode, failure.stdout.strip(), failure.stderr) == (1, "Git, useradd, free UID 1000", "")


@pytest.mark.integration
@pytest.mark.parametrize(
    ("tool", "banner", "accepted"),
    [
        ("claude", "1.2.3 (Claude Code)\n", True),
        ("codex", "codex-cli 1.2.3\n", True),
        ("copilot", "GitHub Copilot CLI 1.2.3.\n", True),
        ("copilot", "GitHub Copilot CLI 1.2.3.\nRun 'copilot update' to check for updates.\n", True),
        ("copilot", "GitHub Copilot CLI 1.2.3.\nunexpected hint\n", False),
        ("codex", "codex-cli 1.2\n", False),
    ],
)
def test_shell_image_version_check_matches_the_packaged_banner(tmp_path: Path, tool: str, banner: str, accepted: bool) -> None:
    check = (PLUGIN_ROOT / "containment/check.sh").read_text(encoding="utf-8")
    # Run the real banner check with fixture image paths and a canned CLI response.
    check = check.replace("    verify_member\n", "").replace("/opt/legion-tool/", "./").replace('timeout 10 "/usr/local/bin/$tool" --version', 'printf "%s" "$TEST_BANNER"')
    (tmp_path / "name").write_text(f"{tool}\n", encoding="ascii", newline="\n")
    (tmp_path / "version").write_text("1.2.3\n", encoding="ascii", newline="\n")
    shell = posix_shells()["sh"]
    checked = subprocess.run([str(shell), "-ec", check, "check.sh", "verify-tool"], cwd=tmp_path, env=os.environ | {"TEST_BANNER": banner}, timeout=10, check=False)
    parsed = _tool_version.reported_version(get_tool(tool), RunResult(exit_code=0, output=banner, error="", timed_out=False))
    assert (checked.returncode, parsed) == ((0, "1.2.3") if accepted else (1, None))


@pytest.mark.integration
def test_bounded_probe_stops_excess_output() -> None:
    script = "import sys; print('x' * 513, flush=True); sys.stderr.write('private')"
    result = run_command(sys.executable, ["-c", script], 5, stdout_limit=512)
    assert (result.exit_code, result.output, result.error, result.timed_out) == (-1, "", "", False)


@pytest.mark.parametrize(
    ("tool", "output", "version"),
    [
        ("claude", "2.1.89 (Claude Code)\n", "2.1.89"),
        ("codex", "codex-cli 0.175.0-alpha.2\n", "0.175.0-alpha.2"),
        ("copilot", "GitHub Copilot CLI 1.0.125.\nRun 'copilot update' to check for updates.\n", "1.0.125"),
    ],
)
def test_exact_native_version_is_cached_until_binary_changes(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, tool: str, output: str, version: str) -> None:
    program = tmp_path / (tool + (".exe" if os.name == "nt" else ""))
    program.write_bytes(b"MZ" + b"\0" * 2**20 if os.name == "nt" else b"\x7fELF" + b"\0" * 2**20)
    program.chmod(0o755)
    monkeypatch.setenv("PATH", str(tmp_path))
    monkeypatch.setenv("CODEX_HOME", str(tmp_path / "real-login"))
    monkeypatch.setenv("CLAUDE_CONFIG_DIR", str(tmp_path / "real-login"))
    calls = []

    def run(command: str, args: list[str], _timeout: float, env: dict[str, str], cwd: Path, *, stdout_limit: int) -> RunResult:
        assert Path(command) == program
        assert args == (["--no-auto-update", "--version"] if tool == "copilot" else ["--version"])
        assert 0 < stdout_limit <= 512
        config_vars = {"codex": "CODEX_HOME", "claude": "CLAUDE_CONFIG_DIR", "copilot": "COPILOT_HOME"}
        assert {key: env[key] for key in config_vars.values() if key in env} == {config_vars[tool]: str(cwd)}
        assert Path(env["HOME"]) == cwd
        assert cwd != tmp_path / "real-login"
        if tool == "copilot":
            assert Path(env["COPILOT_HOME"]) == Path(env["GH_CONFIG_DIR"]) == cwd
            assert not list(cwd.iterdir())
        calls.append(command)
        return RunResult(exit_code=0, output=output, error="", timed_out=False)

    monkeypatch.setattr(_tool_version, "run_command", run)
    assert _tool_version.host_tool_version(tool) == version
    assert _tool_version.host_tool_version(tool) == version
    assert len(calls) == 1
    with program.open("ab") as stream:
        stream.write(b"updated")
    assert _tool_version.host_tool_version(tool) == version
    assert len(calls) == 2


def test_host_version_allows_slow_first_start(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    program = tmp_path / "copilot"
    program.touch()

    def run(_program: str, _arguments: list[str], timeout: float, *_context: object, **_options: object) -> RunResult:
        assert timeout == 60
        return RunResult(exit_code=0, output="GitHub Copilot CLI 1.0.129.\n", error="", timed_out=False)

    monkeypatch.setattr(_tool_version, "run_command", run)
    assert _tool_version.host_tool_version("copilot", program) == "1.0.129"


def test_unchanged_shim_reads_the_new_backing_version(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    shim = tmp_path / ("codex.cmd" if os.name == "nt" else "codex")
    shim.write_text("shim", encoding="utf-8")
    shim.chmod(0o755)
    monkeypatch.setenv("PATH", str(tmp_path))
    target = tmp_path / "shim-target"
    target.write_text("codex-cli 1.2.3", encoding="utf-8")
    monkeypatch.setattr(
        _tool_version,
        "run_command",
        lambda *_args, **_kwargs: RunResult(exit_code=0, output=target.read_text(encoding="utf-8"), error="", timed_out=False),
    )
    assert _tool_version.host_tool_version("codex") == "1.2.3"
    target.write_text("codex-cli 1.2.4", encoding="utf-8")
    assert _tool_version.host_tool_version("codex") == "1.2.4"


@pytest.mark.parametrize(
    ("code", "output", "timed_out"),
    [(1, "codex-cli 1.2.3", False), (0, "codex-cli 1.2.3/other", False), (0, "codex-cli 1.2.3\nlogin", False), (0, " " * 4096 + "codex-cli 1.2.3", False), (-1, "", True)],
)
def test_present_broken_tool_refuses(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, code: int, output: str, timed_out: bool) -> None:
    monkeypatch.setenv("PATH", str(tmp_path))
    assert _tool_version.host_tool_version("codex") is None
    program = tmp_path / ("codex.exe" if os.name == "nt" else "codex")
    program.touch()
    program.chmod(0o755)
    monkeypatch.setattr(_tool_version, "run_command", lambda *_args, **_kwargs: RunResult(exit_code=code, output=output, error="private", timed_out=timed_out))
    with pytest.raises(SecurityError, match=r"^Could not read the installed codex version; check its local installation\.$"):
        _tool_version.host_tool_version("codex")


@pytest.mark.parametrize(
    ("banner", "refusal"),
    [
        ("", "cannot read the Copilot CLI version on local; check the installation and dispatch again"),
        ("GitHub Copilot CLI 1.0.124.", "Copilot CLI 1.0.124 is older than 1.0.125; update it and dispatch again"),
        ("GitHub Copilot CLI 1.0.125-2.", "Copilot CLI 1.0.125-2 is older than 1.0.125; update it and dispatch again"),
        ("GitHub Copilot CLI 1.0.125.", None),
        ("GitHub Copilot CLI 1.0.126.", None),
    ],
)
def test_local_copilot_version_requirement(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, banner: str, refusal: str | None) -> None:
    program = tmp_path / "copilot"
    program.touch()
    monkeypatch.setattr(_tool_version, "run_command", lambda *_args, **_kwargs: RunResult(exit_code=0, output=banner, error="", timed_out=False))
    if refusal is None:
        _tool_version.require_local_member_version(get_tool("copilot"), program)
    else:
        with pytest.raises(SecurityError, match=f"^{re.escape(refusal)}$"):
            _tool_version.require_local_member_version(get_tool("copilot"), program)


def test_local_copilot_version_uses_the_skill_banner_and_floor(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    relative = Path("skills/legion-copilot/tool.json")
    data = json.loads((PLUGIN_ROOT / relative).read_bytes())
    data.update(versionBanner=r"fixture copilot {version}\n", minimumMemberVersion="2.0.0")
    descriptor = tmp_path / relative
    descriptor.parent.mkdir(parents=True)
    descriptor.write_text(json.dumps(data), encoding="utf-8")
    (descriptor.parent / "SKILL.md").touch()
    (tmp_path / "tools.json").write_text('{"schemaVersion":1,"tools":[{"id":"copilot"}]}', encoding="utf-8")
    monkeypatch.setattr(_validate, "PLUGIN_ROOT", tmp_path)
    program = tmp_path / "copilot"
    program.touch()
    monkeypatch.setattr(_tool_version, "run_command", lambda *_args, **_kwargs: RunResult(exit_code=0, output="fixture copilot 1.9.0\n", error="", timed_out=False))

    assert _tool_version.host_tool_version("copilot", program) == "1.9.0"
    with pytest.raises(SecurityError, match=r"Copilot CLI 1\.9\.0 is older than 2\.0\.0"):
        _tool_version.require_local_member_version(get_tool("copilot"), program)


@pytest.mark.parametrize(
    ("version", "refusal"),
    [
        (None, "cannot read the Copilot CLI version on container; check the installation and dispatch again"),
        ("not a version", "cannot read the Copilot CLI version on container; check the installation and dispatch again"),
        ("1.0.124", "Copilot CLI 1.0.124 is older than 1.0.125; update it and dispatch again"),
        ("1.0.125", None),
    ],
)
def test_copilot_version_requirement_names_the_placement(version: str | None, refusal: str | None) -> None:
    if refusal is None:
        _tool_version.require_member_version(get_tool("copilot"), version, "container")
    else:
        with pytest.raises(SecurityError, match=f"^{re.escape(refusal)}$"):
            _tool_version.require_member_version(get_tool("copilot"), version, "container")
