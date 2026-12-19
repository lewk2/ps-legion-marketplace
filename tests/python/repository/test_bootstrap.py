# Root bootstrap (install.ps1 and install.sh): it only obtains uv, then runs `legion install` through uv.
#
# install.ps1 runs in a disposable folder in pwsh and, on Windows, in Windows PowerShell 5.1 (powershell.exe),
# with fake downloads and a fake uv. Nothing touches the real PATH, the registry or the network.

import fnmatch
import hashlib
import os
import platform
import queue
import re
import shutil
import signal
import subprocess
import sys
import threading
import zipfile
from typing import IO
from pathlib import Path

import pytest
from bootstrap_harness import HARNESS
from conftest import REPO, Fence

BOOTSTRAP = REPO / "install.ps1"
SHELL_BOOTSTRAP = REPO / "install.sh"
ON_WINDOWS = sys.platform == "win32"
REPO_URL = "https://github.com/BlackGad/ps-legion-marketplace/archive/refs/heads"
UV_URL = "https://github.com/astral-sh/uv/releases/latest/download"
TIMEOUT = 120
WAIT = 10

WINDOWS_ONLY = pytest.mark.skipif(not ON_WINDOWS, reason="Windows PowerShell 5.1 and the console code page exist only on Windows")
POSIX_ONLY = pytest.mark.skipif(ON_WINDOWS, reason="install.sh runs on macOS and Linux")


@pytest.fixture(autouse=True)
def confine_powershell_cache(fence: Fence, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("PSModuleAnalysisCachePath", str(fence.home / "module-cache"))


@pytest.fixture(params=["pwsh", pytest.param("powershell", marks=WINDOWS_ONLY)])
def runtime(request: pytest.FixtureRequest) -> str:
    if request.param == "pwsh":
        return str(request.getfixturevalue("pwsh_path"))
    legacy = shutil.which("powershell.exe")
    assert legacy, "Windows PowerShell 5.1 (powershell.exe) is required for bootstrap tests"
    return legacy


def windows_powershell_environment() -> dict[str, str]:
    # Supplies the stock module folder, so an inherited or per-user module path does not change what 5.1 loads.
    # It does not control every folder 5.1 searches.
    modules = Path(os.environ["SYSTEMROOT"]) / "System32/WindowsPowerShell/v1.0/Modules"
    return {**os.environ, "PSModulePath": str(modules)}


class Scratch:
    def __init__(self, root: Path) -> None:
        self.root = root
        self.tmp = root / "tmp"
        self.log = root / "uv-log.txt"
        self.zip = root / "plugin.zip"
        self.harness = root / "harness.ps1"
        self.uv_name = "uv.cmd" if ON_WINDOWS else "uv"
        self.bin = root / "bin"
        self.bin.mkdir(parents=True)
        (root / "fake-uv-source").mkdir()
        self.fake_uv_source = root / "fake-uv-source" / self.uv_name
        self.write_fake_uv(self.fake_uv_source)
        shutil.copy(self.fake_uv_source, self.bin / self.uv_name)
        for project in ("checkout/plugins/legion", "archive/ps-legion-marketplace-stable/plugins/legion"):
            (root / project).mkdir(parents=True)
            (root / project / "pyproject.toml").write_text("[project]\n", encoding="utf-8")
        with zipfile.ZipFile(self.zip, "w") as archive:
            archive.write(root / "archive/ps-legion-marketplace-stable/plugins/legion/pyproject.toml", "ps-legion-marketplace-stable/plugins/legion/pyproject.toml")
        self.harness.write_text(HARNESS, encoding="utf-8")

    @staticmethod
    def write_fake_uv(path: Path) -> None:
        # A fake uv logs one argument per line, then the project environment, and exits with FAKE_UV_EXIT.
        if ON_WINDOWS:
            lines = [
                "@echo off",
                'if defined FAKE_UV_FIND_EXIT if "%~1 %~2"=="python find" (',
                "  echo error: No interpreter found 1>&2",
                "  exit /b %FAKE_UV_FIND_EXIT%",
                ")",
                'if defined FAKE_UV_FIND_EXIT if "%~1 %~2"=="python install" echo fake uv installed Python',
                'if "%~1"=="python" exit /b %FAKE_UV_EXIT%',
                'del "%FAKE_UV_LOG%" 2>nul',
                ":loop",
                'if "%~1"=="" goto done',
                '>> "%FAKE_UV_LOG%" echo %~1',
                "shift",
                "goto loop",
                ":done",
                '>> "%FAKE_UV_LOG%" echo env=%UV_PROJECT_ENVIRONMENT%',
                "if not defined FAKE_UV_SAY goto finish",
                "echo fake uv diagnostic 1>&2",
                'set /p "answer=fake uv prompt [y/N] "',
                "echo answer=%answer%",
                "echo bootstrap=%LEGION_BOOTSTRAP_POWERSHELL%",
                "echo cwd=%CD%",
                'type "%FAKE_UV_UTF8%"',
                ":finish",
                "exit /b %FAKE_UV_EXIT%",
            ]
        else:
            lines = [
                "#!/bin/sh",
                ': > "$FAKE_UV_LOG"',
                'for word in "$@"; do echo "$word" >> "$FAKE_UV_LOG"; done',
                'echo "env=$UV_PROJECT_ENVIRONMENT" >> "$FAKE_UV_LOG"',
                'if [ -n "$FAKE_UV_SAY" ]; then',
                '  echo "fake uv diagnostic" >&2',
                '  printf "%s" "fake uv prompt [y/N] "',
                "  read -r answer",
                '  echo "answer=$answer"',
                '  echo "bootstrap=$LEGION_BOOTSTRAP_POWERSHELL"',
                '  echo "cwd=$(pwd)"',
                '  cat "$FAKE_UV_UTF8"',
                "fi",
                'exit "$FAKE_UV_EXIT"',
            ]
        path.write_text("\n".join(lines) + "\n", encoding="utf-8", newline="\r\n" if ON_WINDOWS else "\n")
        path.chmod(0o755)

    def command(self, runtime: str, mode: str) -> list[str]:
        return [runtime, "-NoProfile", "-File", str(self.harness), "-Installer", str(BOOTSTRAP), "-Mode", mode, "-Scratch", str(self.root), "-Archive", str(self.zip)]

    def run(self, runtime: str, mode: str, *, uv_on_path: bool = True) -> "Result":
        env = windows_powershell_environment() if runtime.lower().endswith("powershell.exe") else dict(os.environ)
        if uv_on_path:
            env["PATH"] = str(self.bin) + os.pathsep + env["PATH"]
        # Closed standard input: the bootstrap must never wait on it.
        done = subprocess.run(self.command(runtime, mode), cwd=self.root, env=env, input="", capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=TIMEOUT, check=False)
        return Result(done.returncode, (done.stdout + done.stderr).splitlines())


class Result:
    def __init__(self, exit_code: int, lines: list[str]) -> None:
        self.exit_code = exit_code
        self.lines = lines
        self.text = "\n".join(lines)

    def like(self, pattern: str) -> list[str]:
        # PowerShell -like: wildcards, ignoring case.
        return [line for line in self.lines if fnmatch.fnmatchcase(line.lower(), pattern.lower())]

    def value(self, name: str) -> str:
        found = [line[len(name) + 1 :] for line in self.lines if line.startswith(name + "=")]
        assert len(found) == 1, self.text
        return found[0]


@pytest.fixture
def scratch(fence: Fence) -> Scratch:
    # The runner's linked temp path, so every OS exercises linked ancestors.
    return Scratch(fence.home / "bootstrap")


def uv_words(result: Result) -> list[str]:
    return [line[3:] for line in result.lines if line.startswith("uv:")]


WORKER_ID = "0123456789abcdef0123456789abcdef"
IDENTITY_STATES = [
    pytest.param(None, id="missing"),
    pytest.param(f"{WORKER_ID}\n", id="matching"),
    pytest.param(f"{'f' * 32}\n", id="different"),
    pytest.param(f"{WORKER_ID}\nextra\n", id="malformed"),
]


def seed_identity(home: Path, contents: str | None) -> Path:
    path = home / ".legion/run/remote/identity"
    if contents is not None:
        path.parent.mkdir(parents=True)
        path.write_bytes(contents.encode("ascii"))
    return path


@pytest.mark.parametrize("contents", IDENTITY_STATES)
@pytest.mark.parametrize("intent", ["enroll", "verify"])
@pytest.mark.integration
def test_windows_worker_identity_and_handoff(runtime: str, scratch: Scratch, intent: str, contents: str | None) -> None:
    identity = seed_identity(scratch.root, contents)
    result = scratch.run(runtime, f"worker-{intent}")
    if contents != f"{WORKER_ID}\n" and (contents is not None or intent == "verify"):
        assert "legion-step identity refused" in result.lines, result.text
        assert result.exit_code != 0 or result.value("exit") != "0", result.text
        assert result.value("downloads") == ""
        assert not scratch.log.exists()
        assert not (scratch.root / ".local").exists()
        assert not identity.exists() if contents is None else identity.read_bytes() == contents.encode("ascii")
        return

    assert result.exit_code == 0, result.text
    assert result.lines[:5] == ["legion-step guard ready", "legion-step uv installed", "legion-step python ready", "legion-step legion installed", "legion-deploy done"]
    assert identity.read_bytes() == f"{WORKER_ID}\n".encode("ascii")
    assert Path(result.value("uvUsed")) == scratch.root / ".local/bin/uv.exe"
    assert result.value("downloads").endswith(f"{REPO_URL}/main.zip")
    assert uv_words(result)[5:14] == ["legion", "--home", str(scratch.root), "_worker-apply", "claude", "codex", "copilot", "--ref", "main"]


@WINDOWS_ONLY
@pytest.mark.parametrize("find_exit", [2, 0])
@pytest.mark.integration
def test_windows_worker_installs_python_after_probe_stderr(runtime: str, scratch: Scratch, monkeypatch: pytest.MonkeyPatch, find_exit: int) -> None:
    uv = scratch.root / ".local/bin/uv.exe"
    uv.parent.mkdir(parents=True)
    uv.touch()
    monkeypatch.setenv("FAKE_UV_FIND_EXIT", str(find_exit))

    result = scratch.run(runtime, "worker-enroll")

    assert "legion-step uv skip" in result.lines, result.text
    assert "legion-step python ready" in result.lines, result.text
    assert "fake uv installed Python" in result.lines, result.text
    assert "legion-deploy done" in result.lines, result.text
    assert result.value("exit") == "0", result.text


@pytest.mark.parametrize("fault", ["admin", "runs", "intent", "uv", "python", "archive", "apply"])
@pytest.mark.integration
def test_windows_worker_reports_failed_stage(runtime: str, scratch: Scratch, monkeypatch: pytest.MonkeyPatch, fault: str) -> None:
    outcomes = {
        "admin": "admin refused",
        "runs": "runs refused",
        "intent": "guard refused",
        "uv": "uv failed",
        "python": "python failed",
        "archive": "legion failed",
        "apply": "legion failed",
    }
    remote = scratch.root / ".legion/run/remote"
    if fault == "runs":
        (remote / ("F" * 32)).mkdir(parents=True)
    monkeypatch.setenv("FAKE_WORKER_FAULT", fault)
    result = scratch.run(runtime, "worker-unknown" if fault == "intent" else "worker-enroll")
    assert f"legion-step {outcomes[fault]}" in result.lines, result.text
    assert result.value("exit") != "0"
    assert "legion-deploy done" not in result.lines
    if fault in {"admin", "runs", "intent"}:
        assert not (remote / "identity").exists()
        assert result.value("downloads") == ""


def test_packaged_bootstraps_match_root() -> None:
    for path in (BOOTSTRAP, SHELL_BOOTSTRAP):
        copy = REPO / "plugins/legion/bootstrap" / path.name
        assert copy.read_text(encoding="utf-8") == path.read_text(encoding="utf-8")


@pytest.mark.integration
def test_windows_worker_truncated_script_does_not_enter_guard(runtime: str, scratch: Scratch) -> None:
    text = BOOTSTRAP.read_text(encoding="utf-8")
    script = scratch.root / "payload.ps1"
    for end in (len(text), len(text) // 2, len(text) - 2, len(text) - 1):
        script.write_text(text[:end], encoding="utf-8")
        done = subprocess.run(
            [runtime, "-NoProfile", "-NonInteractive", "-File", str(script), "-HomeRoot", str(scratch.root), "-Identity", WORKER_ID, "-Intent", "verify", "-DryRun"],
            cwd=scratch.root,
            env={**os.environ, "PATH": str(scratch.tmp), "UV_INSTALL_DIR": str(scratch.tmp), "XDG_BIN_HOME": str(scratch.tmp)},
            input="",
            capture_output=True,
            text=True,
            timeout=TIMEOUT,
            check=False,
        )
        if end == len(text):
            assert done.returncode != 0
            assert "legion-step guard refused" in done.stdout.splitlines(), done.stdout + done.stderr
        else:
            assert "legion-step " not in done.stdout
        assert not (scratch.root / ".legion").exists()


@pytest.mark.integration
def test_bootstrap_parses_and_stays_plain(runtime: str) -> None:
    # Parsed by each PowerShell: Windows PowerShell 5.1 must accept install.ps1 as written.
    command = "$e = $null; $null = [Management.Automation.Language.Parser]::ParseFile($env:BOOTSTRAP, [ref]$null, [ref]$e); $e.Count"
    done = subprocess.run([runtime, "-NoProfile", "-Command", command], env={**os.environ, "BOOTSTRAP": str(BOOTSTRAP)}, capture_output=True, text=True, timeout=TIMEOUT, check=False)
    assert done.stdout.strip() == "0", done.stdout + done.stderr
    shell = SHELL_BOOTSTRAP.read_text(encoding="utf-8")
    assert not re.search("pwsh|PowerShell", shell, re.IGNORECASE), "install.sh never mentions PowerShell"
    text = BOOTSTRAP.read_text(encoding="utf-8")
    assert "pwsh" not in text.lower(), "install.ps1 never asks for pwsh"
    assert not re.search(r"\?\?|\?\.|\s\?\s", text), "install.ps1 uses no PowerShell 7 syntax"


@pytest.mark.integration
def test_bootstrap_arguments(pwsh_path: Path, scratch: Scratch) -> None:
    result = scratch.run(str(pwsh_path), "arguments")
    assert result.exit_code == 0, result.text
    assert result.value("install") == r"--home|C:\h|install|--source|owner/repo|--ref|main|--dry-run|--yes"
    assert result.value("update") == r"--home|C:\h|update|--source|owner/repo|--ref|main|--dry-run|--yes"
    assert result.value("uninstall") == r"--home|C:\h|uninstall|--dry-run|--yes"
    assert result.value("purge") == r"--home|C:\h|uninstall|--purge|--dry-run|--yes"
    # Without -HomeRoot the effective home is still handed over.
    assert result.value("default") == f"--home|{result.value('home')}|install"


@pytest.mark.integration
def test_bootstrap_hands_over_to_uv(runtime: str, scratch: Scratch) -> None:
    result = scratch.run(runtime, "checkout")
    assert result.exit_code == 0, result.text
    assert "skip: uv (already done)" in result.lines, "Present uv is reused"
    assert "downloads=" in result.lines, f"A checkout downloads nothing: {result.text}"
    assert f"uv:{scratch.root / 'checkout/plugins/legion'}" in result.lines, f"uv runs the checkout project: {result.text}"
    for word in ("run", "--project", "--frozen", "--quiet", "legion", "install", "--yes", "--home", str(scratch.root)):
        assert f"uv:{word}" in result.lines, f"uv gets {word}"
    assert len(result.like("uv:env=*temp*env")) == 1, f"uv gets its own project environment: {result.text}"
    assert "tempLeft=0" in result.lines, "The temporary folder is gone afterwards"
    assert "exit=0" in result.lines, result.text

    result = scratch.run(runtime, "exit-code")
    assert "exit=3" in result.lines, f"uv's exit code is the bootstrap's: {result.text}"


@pytest.mark.integration
def test_bootstrap_downloads_the_right_branch(pwsh_path: Path, scratch: Scratch) -> None:
    runtime = str(pwsh_path)
    for mode, branch in (("remote", "stable"), ("remote-main", "main")):
        result = scratch.run(runtime, mode)
        assert result.exit_code == 0, f"{mode}: {result.text}"
        assert f"downloads={REPO_URL}/{branch}.zip" in result.lines, f"{mode} downloads the {branch} code: {result.text}"
        assert "tempLeft=0" in result.lines, f"{mode} removes its download"
        assert len(result.like("uv:*expanded*legion")) == 1, f"{mode} runs the downloaded project: {result.text}"
    assert "uv:--ref" in scratch.run(runtime, "remote-main").lines, "main reaches legion install as --ref main"
    result = scratch.run(runtime, "no-release")
    assert "could not find the latest release; try again or run with main" in " ".join(result.lines), "The failure says what to do"
    assert not result.like("uv:run"), "uv never runs after a failed download"


@pytest.mark.integration
def test_remote_bootstrap_dry_run(runtime: str, scratch: Scratch) -> None:
    result = scratch.run(runtime, "remote-dry-run", uv_on_path=False)
    assert result.exit_code == 0, result.text
    assert "exit=0" in result.lines, f"The handoff succeeds: {result.text}"
    assert f"downloads={REPO_URL}/main.zip" in result.lines, f"Only the source archive is downloaded: {result.text}"
    assert "prompts=0" in result.lines, "A dry run never asks"
    words = uv_words(result)
    assert fnmatch.fnmatchcase(words[2].lower(), str(scratch.root / "tmp/*/expanded/*/plugins/legion").lower()), f"uv runs the downloaded project: {result.text}"
    expected = ["run", "--project", words[2], "--frozen", "--quiet", "legion", "--home", str(scratch.root), "update", "--ref", "main", "--dry-run", "--yes"]
    assert words[:-1] == expected, f"uv gets the complete dry-run command: {result.text}"
    temporary = Path(words[2]).parents[3]
    assert words[-1] == f"env={temporary / 'env'}", "uv uses a disposable project environment"
    assert "tempLeft=0" in result.lines, "Temporary files are removed"
    assert not (scratch.root / ".legion").exists(), "The dry run leaves the Legion home absent"


def kill_tree(process: subprocess.Popen[bytes]) -> None:
    # Ends the bootstrap and any child it started, so a failed test leaves nothing running.
    if sys.platform == "win32":
        subprocess.run([str(Path(os.environ["SYSTEMROOT"]) / "System32/taskkill.exe"), "/T", "/F", "/PID", str(process.pid)], capture_output=True, timeout=TIMEOUT, check=False)
    else:
        os.killpg(process.pid, signal.SIGKILL)
    process.kill()


class Console:
    # A running bootstrap whose output is read as it arrives, so a prompt without a newline can be seen.

    def __init__(self, process: subprocess.Popen[bytes]) -> None:
        self.process = process
        self.chunks: queue.Queue[bytes] = queue.Queue()
        self.pending = b""
        self.errors = b""
        assert process.stdout is not None
        assert process.stderr is not None
        threading.Thread(target=self.pump, args=(process.stdout,), daemon=True).start()
        self.errors_done = threading.Thread(target=self.collect_errors, args=(process.stderr,), daemon=True)
        self.errors_done.start()

    def pump(self, stream: IO[bytes]) -> None:
        # Unbuffered, so a read returns what has arrived, such as a prompt without a newline.
        while chunk := stream.read(4096):
            self.chunks.put(chunk)
        self.chunks.put(b"")

    def collect_errors(self, stream: IO[bytes]) -> None:
        self.errors = stream.read()

    def fill(self) -> bool:
        try:
            chunk = self.chunks.get(timeout=WAIT)
        except queue.Empty:
            return False
        self.pending += chunk
        return bool(chunk)

    def read_line(self) -> str:
        while b"\n" not in self.pending:
            assert self.fill(), f"No line arrived; got {self.pending!r}"
        line, self.pending = self.pending.split(b"\n", 1)
        return line.decode("utf-8").rstrip("\r")

    def read_text(self, length: int) -> str:
        while len(self.pending.decode("utf-8", errors="ignore")) < length:
            assert self.fill(), f"The text did not arrive; got {self.pending!r}"
        text = self.pending.decode("utf-8")
        self.pending = text[length:].encode("utf-8")
        return text[:length]

    def read_rest(self) -> list[str]:
        while self.fill():
            pass
        return self.pending.decode("utf-8").splitlines()


@pytest.mark.integration
def test_bootstrap_uv_output_and_exit_code(runtime: str, scratch: Scratch) -> None:
    unicode_text = "Updating… ✔ →"
    unicode_file = scratch.root / "utf8.txt"
    unicode_file.write_text(unicode_text + "\n", encoding="utf-8", newline="\n")
    env = {**os.environ, "PATH": str(scratch.bin) + os.pathsep + os.environ["PATH"], "FAKE_UV_UTF8": str(unicode_file)}
    process = subprocess.Popen(scratch.command(runtime, "uv-call"), env=env, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE, bufsize=0, start_new_session=not ON_WINDOWS)
    console = Console(process)
    try:
        for expected in ("skip: uv (already done)", "Preparing legion (first run can take a minute)..."):
            assert console.read_line() == expected, f"Bootstrap progress before the prompt in {runtime}"
        code_page = console.read_line()
        if ON_WINDOWS:
            assert code_page == "uvCodePage=65001", "uv writes to a UTF-8 console"
        prompt = "fake uv prompt [y/N] "
        assert console.read_text(len(prompt)) == prompt, "uv passes through a prompt without a newline"
        assert process.stdin is not None
        process.stdin.write(b"y\n")
        process.stdin.close()
        process.wait(timeout=WAIT)
        lines = console.read_rest()
        console.errors_done.join(timeout=WAIT)
        assert "answer=y" in lines, "uv gets the answer"
        assert unicode_text in lines, "UTF-8 progress reaches the caller intact"
        assert "bootstrap=1" in lines, "The installer gets the bootstrap context"
        assert "bootstrapAfter=original" in lines, "The flag context is scoped to uv"
        if ON_WINDOWS:
            assert "codePageAfter=437" in lines, "The bootstrap restores the console code page"
        cwd = [line for line in lines if line.startswith("cwd=")]
        assert cwd, "uv reports its working directory"
        assert os.path.normcase(Path(cwd[0][4:]).resolve()) == os.path.normcase((scratch.root / "checkout").resolve()), "Relative arguments use the current PowerShell location"
        assert "exit=3" in lines, "The hand-over preserves the exit code"
        assert "lastExit=3" in lines, "The exit code reaches the PowerShell caller"
        assert "resultCount=0" in lines, "uv output bypasses the output pipeline"
        assert console.errors.decode("utf-8").strip() == "fake uv diagnostic", "uv stderr reaches the owner"
    finally:
        if process.poll() is None:
            kill_tree(process)
        process.wait()
        for stream in (process.stdin, process.stdout, process.stderr):
            if stream:
                stream.close()


@pytest.mark.integration
@WINDOWS_ONLY
@pytest.mark.parametrize(("mode", "writes"), [("encoding-set-error", 1), ("encoding-restore-error", 2)])
def test_bootstrap_tolerates_unavailable_console_encoding(runtime: str, scratch: Scratch, mode: str, writes: int) -> None:
    result = scratch.run(runtime, mode)
    assert f"encodingWrites={writes}" in result.lines, f"Expected encoding failure in {mode}: {result.text}"
    assert "lastExit=3" in result.lines, "uv still runs and passes its status to the caller"
    assert "tempLeft=0" in result.lines, "Cleanup still runs"


@pytest.mark.integration
def test_bootstrap_downloads_only_over_https(pwsh_path: Path, scratch: Scratch) -> None:
    result = scratch.run(str(pwsh_path), "http-refused")
    assert "refused=True" in result.lines, f"A plain HTTP address is refused: {result.text}"


@pytest.mark.integration
def test_bootstrap_home_and_purge(pwsh_path: Path, scratch: Scratch) -> None:
    runtime = str(pwsh_path)
    result = scratch.run(runtime, "default-home")
    assert f"uv:--home\nuv:{scratch.root}\nuv:install" in result.text, f"The redirected HOME is handed over as --home: {result.text}"

    # Purge deletes .legion, so uv and the project environment must be outside it.
    result = scratch.run(runtime, "purge")
    legion = str(scratch.root / ".legion")
    assert "uv:--purge" in result.lines, f"Purge reaches legion install: {result.text}"
    assert "downloads=" in result.lines, f"The existing uv is reused: {result.text}"
    assert len([line for line in result.like("uv:env=*") if legion not in line]) == 1, f"The environment is outside .legion: {result.text}"
    assert "tempLeft=0" in result.lines, f"The project environment is removed afterwards: {result.text}"


@pytest.mark.integration
def test_bootstrap_python_prerequisite(pwsh_path: Path, scratch: Scratch) -> None:
    runtime = str(pwsh_path)
    result = scratch.run(runtime, "no-python-dry")
    assert "Legion needs Python 3.12.4 or newer" in result.text, f"A preview reports the prerequisite: {result.text}"
    assert "prompts=0" in result.lines, "A preview never asks"
    assert not result.like("uv:run"), f"A preview never lets uv fetch Python: {result.text}"

    result = scratch.run(runtime, "no-python-declined")
    assert "prompts=1" in result.lines, "An ordinary run asks before fetching Python"
    assert not result.like("uv:run"), "A no never lets uv fetch Python"

    result = scratch.run(runtime, "no-python-yes")
    assert "uv:run" in result.lines, f"A yes lets uv fetch Python and run: {result.text}"
    assert "prompts=0" in result.lines, "-Yes never asks"
    assert "lastExit=0" in result.lines, "Successful hand-over clears a preceding failure code"


@pytest.mark.integration
def test_bootstrap_obtains_uv_first(pwsh_path: Path, scratch: Scratch) -> None:
    runtime = str(pwsh_path)
    result = scratch.run(runtime, "uv-missing-dry", uv_on_path=False)
    assert result.exit_code == 0, f"Remote dry run without uv: {result.text}"
    assert "uv is missing." in result.lines, f"Missing uv is reported: {result.text}"
    assert "downloads=" in result.lines, "A dry run downloads nothing"
    assert "uvInstalled=False" in result.lines, "A dry run installs no uv"
    assert "prompts=0" in result.lines, "A dry run never asks"
    assert not result.like("uv:run"), "A dry run never reaches legion"
    assert "tempLeft=0" in result.lines, "The dry run leaves no temporary files"
    assert not (scratch.root / ".legion").exists(), "The dry run leaves the Legion home absent"

    result = scratch.run(runtime, "uv-missing-declined", uv_on_path=False)
    assert "prompts=1" in result.lines, "Without -Yes it asks once"
    assert "downloads=" in result.lines, "A no downloads nothing"
    assert "Nothing changed. Run again with -Yes to apply." in " ".join(result.lines), "A no says how to apply"

    result = scratch.run(runtime, "uv-missing-yes", uv_on_path=False)
    assert result.exit_code == 0, f"uv-missing-yes: {result.text}"
    assert "prompts=0" in result.lines, "-Yes never asks"
    assert "uvInstalled=True" in result.lines, "The verified uv release is published to the default uv folder"
    asset = "uv-aarch64-pc-windows-msvc.zip" if os.environ.get("PROCESSOR_ARCHITECTURE") == "ARM64" else "uv-x86_64-pc-windows-msvc.zip"
    url = f"{UV_URL}/{asset}"
    assert f"downloads={url}.sha256,{url}" in result.lines, f"Only the uv release and its checksum are downloaded for a checkout: {result.text}"
    assert "uv:install" in result.lines, "Then legion install runs through the new uv"
    assert "tempLeft=0" in result.lines, "The temporary folder is gone afterwards"

    shutil.rmtree(scratch.root / ".local/bin")
    for mode in ("uv-bad-digest", "uv-no-digest", "uv-broken"):
        result = scratch.run(runtime, mode, uv_on_path=False)
        assert result.exit_code != 0, f"{mode} fails: {result.text}"
        assert "digest" in result.text or "does not run" in result.text, f"{mode} says why: {result.text}"
        assert not (scratch.root / ".local/bin/uv.exe").exists(), f"{mode} publishes nothing"
        assert list(scratch.tmp.iterdir()) == [], f"{mode} deletes the download"
        assert not result.like("uv:run"), f"{mode} never reaches legion"

    result = scratch.run(runtime, "find-folder", uv_on_path=False)
    assert len(result.like("found=*uv*")) == 1, f"uv is found in its own folder: {result.text}"


@pytest.mark.integration
def test_bootstrap_cleanup_with_missing_uv_keeps_home_clean(pwsh_path: Path, scratch: Scratch) -> None:
    retained = 0
    for mode in ("uv-missing-uninstall", "uv-missing-purge"):
        for invocation in (1, 2):
            where = f"{mode} invocation {invocation}"
            result = scratch.run(str(pwsh_path), mode, uv_on_path=False)
            assert result.exit_code == 0, f"{where}: {result.text}"
            assert "temporary" in result.text, f"Cleanup explains temporary uv on {where}: {result.text}"
            assert "uv:uninstall" in result.lines, f"Cleanup reaches Python on {where}: {result.text}"
            assert "uvInstalled=False" in result.lines, f"Cleanup leaves no uv in the home on {where}: {result.text}"
            assert not (scratch.root / ".legion").exists(), f"Cleanup leaves a clean home on {where}: {result.text}"
            used = [line for line in result.lines if line.startswith("uvUsed=") and str(scratch.tmp) in line]
            assert len(used) == 1, f"Cleanup runs temporary uv on {where}: {result.text}"
            assert Path(used[0][7:]).is_file(), f"Temporary uv is available to the helper after bootstrap exit: {result.text}"
            retained += 1
            assert f"tempLeft={retained}" in result.lines, f"Only the temporary uv folders remain: {result.text}"


class Shell:
    # install.sh run with a fake uv, a fake curl and only the system utilities it needs on PATH.

    def __init__(self, root: Path) -> None:
        self.root = root
        self.home = root / "home"
        self.bin = root / "bin"
        self.temp = root / "tmp"
        self.log = root / "uv-log.txt"
        self.curl_log = root / "curl-log.txt"
        self.curl_args = root / "curl-args.txt"
        self.installed_uv = self.home / ".local/bin/uv"
        self.checkout_script = self.home / "checkout/install.sh"
        self.script = SHELL_BOOTSTRAP.read_text(encoding="utf-8")
        self.shell = shutil.which("sh")
        assert self.shell, "sh is required for the install.sh tests"
        self.setsid = shutil.which("setsid")
        self.extra: dict[str, str] = {}
        for folder in (self.home / "checkout/plugins/legion", self.bin, self.temp):
            folder.mkdir(parents=True)
        (self.home / "checkout/plugins/legion/pyproject.toml").write_text("[project]\n", encoding="utf-8")
        uv = (
            '#!/bin/sh\n[ "$1" != --version ] || exit 0\n'
            '[ "$1" != python ] || [ -z "${LEGION_BOOTSTRAP_PATH+x}" ] || exit 1\n'
            '[ "$1:$2" != python:find ] || exit "${FAKE_UV_PYTHON:-0}"\n: > "$FAKE_UV_LOG"\n'
            'for word in "$@"; do echo "$word" >> "$FAKE_UV_LOG"; done\n'
            'echo "env=$UV_PROJECT_ENVIRONMENT" >> "$FAKE_UV_LOG"\necho "uv=$(command -v uv)" >> "$FAKE_UV_LOG"\n'
            'echo "bootstrap_path=${LEGION_BOOTSTRAP_PATH-unset}" >> "$FAKE_UV_LOG"\nexit "${FAKE_UV_EXIT:-0}"\n'
        )
        self.write_tool(self.bin / "uv", uv)
        self.write_tool(self.bin / "id", '#!/bin/sh\nprintf "%s\\n" "${FAKE_WORKER_UID:-1000}"\n')
        self.write_tool(self.bin / "git", '#!/bin/sh\n[ -z "$FAKE_GIT_MISSING" ] && echo "git version 2.43.0"\n')
        # A fake curl serves the source archive, uv release and checksum, and logs the URLs.
        source = root / "archive/legion-stable/plugins/legion"
        source.mkdir(parents=True)
        (source / "pyproject.toml").write_text("[project]\n", encoding="utf-8")
        self.archive = root / "plugin.tar.gz"
        self.tar(self.archive, root / "archive", "legion-stable")
        curl = (
            "#!/bin/sh\n"
            'printf \'%s\\n\' "$*" >> "$FAKE_CURL_ARGS"\n'
            "out=; url=\n"
            'while [ $# -gt 0 ]; do case "$1" in -o) out=$2; shift ;; -*) ;; *) url=$1 ;; esac; shift; done\n'
            'echo "$url" >> "$FAKE_CURL_LOG"\n'
            'case "$url" in\n'
            f'  */archive/*) [ -z "$FAKE_CURL_FAIL" ] || exit 22; cp "{self.archive}" "$out" ;;\n'
            '  */releases/latest/download/*.sha256) printf \'%s  %s\\n\' "$FAKE_UV_DIGEST" "$FAKE_UV_ASSET" > "$out" ;;\n'
            f'  */releases/latest/download/*) cp "{root / "uv-release.tar.gz"}" "$out" ;;\n'
            "  *) exit 22 ;;\nesac\n"
        )
        self.write_tool(self.bin / "curl", curl)
        # The fake uv release: a tar.gz with one top folder holding the fake uv, as the real ones do.
        release = root / "uv-release/uv-triple"
        release.mkdir(parents=True)
        shutil.copy(self.bin / "uv", release / "uv")
        self.tar(root / "uv-release.tar.gz", root / "uv-release", "uv-triple")
        triples = {
            "Linux-x86_64": "x86_64-unknown-linux-gnu",
            "Linux-aarch64": "aarch64-unknown-linux-gnu",
            "Darwin-x86_64": "x86_64-apple-darwin",
            "Darwin-arm64": "aarch64-apple-darwin",
        }
        self.asset = f"uv-{triples[f'{platform.system()}-{platform.machine()}']}.tar.gz"
        self.digest = hashlib.sha256((root / "uv-release.tar.gz").read_bytes()).hexdigest().upper()
        # Only the fake tools and required system utilities go on the bootstrap's PATH.
        self.system_bin = root / "systembin"
        self.system_bin.mkdir()
        for utility in ("uname", "mktemp", "tar", "gzip", "rm", "mkdir", "cp", "mv", "dirname", "tr", "head", "sed", "sha256sum", "shasum", "wc"):
            found = shutil.which(utility)
            if found:
                (self.system_bin / utility).symlink_to(found)
        self.no_uv = root / "nouv"
        self.no_uv.mkdir()
        shutil.copy(self.bin / "curl", self.no_uv / "curl")
        shutil.copy(SHELL_BOOTSTRAP, self.checkout_script)
        self.path = f"{self.bin}{os.pathsep}{self.system_bin}"

    @staticmethod
    def write_tool(path: Path, text: str) -> None:
        path.write_text(text, encoding="utf-8", newline="\n")
        path.chmod(0o755)

    @staticmethod
    def tar(archive: Path, folder: Path, name: str) -> None:
        subprocess.run([str(shutil.which("tar")), "-czf", str(archive), "-C", str(folder), name], check=True, timeout=TIMEOUT)

    def env(self) -> dict[str, str]:
        env = {k: v for k, v in os.environ.items() if k not in ("UV_INSTALL_DIR", "XDG_BIN_HOME")}
        env.update(
            PATH=self.path,
            HOME=str(self.home),
            TMPDIR=str(self.temp),
            FAKE_UV_LOG=str(self.log),
            FAKE_CURL_LOG=str(self.curl_log),
            FAKE_CURL_ARGS=str(self.curl_args),
            FAKE_UV_ASSET=self.asset,
            FAKE_UV_DIGEST=self.digest,
            FAKE_UV_SOURCE=str(self.bin / "uv"),
        )
        env.update(self.extra)
        return env

    def run(self, *args: str, piped: bool = False, detached: bool = False) -> tuple[int, str]:
        assert self.shell
        command = [self.shell, "-s", "--", *args] if piped else [self.shell, str(self.checkout_script), *args]
        if detached:
            assert self.setsid
            command = [self.setsid, "-w", *command]
        done = subprocess.run(command, env=self.env(), input=self.script if piped else "", capture_output=True, text=True, timeout=TIMEOUT, check=False)
        return done.returncode, done.stdout + done.stderr

    def uv_log(self) -> list[str]:
        return self.log.read_text(encoding="utf-8").splitlines()

    def curl_urls(self) -> list[str]:
        return self.curl_log.read_text(encoding="utf-8").splitlines()

    def left_in_temp(self) -> int:
        return len(list(self.temp.iterdir()))


@pytest.fixture
def shell(fence: Fence) -> Shell:
    return Shell(fence.home / "shell-bootstrap")


@pytest.mark.parametrize("contents", IDENTITY_STATES)
@pytest.mark.parametrize("intent", ["enroll", "verify"])
@POSIX_ONLY
def test_posix_worker_identity_and_handoff(shell: Shell, intent: str, contents: str | None) -> None:
    identity = seed_identity(shell.home, contents)
    custom = str(shell.root / "custom")
    shell.extra.update(UV_INSTALL_DIR=custom, UV_TOOL_BIN_DIR=custom, XDG_BIN_HOME=custom)
    code, output = shell.run("--identity", WORKER_ID, "--intent", intent, "--tool", "claude", "--tool", "codex", "--main", piped=True)
    if contents != f"{WORKER_ID}\n" and (contents is not None or intent == "verify"):
        assert "legion-step identity refused" in output.splitlines(), output
        assert code != 0
        assert not shell.log.exists()
        assert not shell.curl_log.exists()
        assert not identity.exists() if contents is None else identity.read_bytes() == contents.encode("ascii")
        return

    assert code == 0, output
    assert output.splitlines() == [
        "legion-step git ready",
        "legion-step guard ready",
        "legion-step uv installed",
        "legion-step python ready",
        "legion-step legion installed",
        "legion-deploy done",
    ]
    assert identity.read_bytes() == f"{WORKER_ID}\n".encode("ascii")
    assert shell.installed_uv.exists()
    assert not Path(custom).exists()
    assert shell.curl_urls()[-1] == f"{REPO_URL}/main.tar.gz"
    assert shell.uv_log()[5:13] == ["legion", "--home", str(shell.home), "_worker-apply", "claude", "codex", "--ref", "main"]
    assert "bootstrap_path=unset" in shell.uv_log()


@pytest.mark.parametrize("prerequisite", ["no-node", "old-node", "no-npm", "bad-prefix", "ready"])
@POSIX_ONLY
def test_posix_worker_checks_copilot_prerequisites_before_enrollment(shell: Shell, prerequisite: str) -> None:
    if prerequisite != "no-node":
        version = "v21.9.0" if prerequisite == "old-node" else "v22.0.0"
        shell.write_tool(shell.bin / "node", f'#!/bin/sh\n[ "$1" = --version ] && echo {version}\n')
    if prerequisite != "no-npm":
        if prerequisite == "bad-prefix":
            (shell.home / ".local").mkdir()
            (shell.home / ".local/bin").touch()
        shell.write_tool(shell.bin / "npm", '#!/bin/sh\n[ "$*" = "prefix -g" ] && echo "$HOME/.local"\n')

    code, output = shell.run("--identity", WORKER_ID, "--intent", "enroll", "--tool", "copilot", "--tool", "codex", piped=True)

    if prerequisite == "ready":
        assert code == 0, output
        assert "legion-deploy done" in output
        assert shell.uv_log()[8:11] == ["_worker-apply", "copilot", "codex"]
    else:
        assert code != 0
        assert "legion-step copilot-prerequisites missing" in output
        assert "Node.js 22 or later and npm on PATH" in output
        assert "writable npm global install folder" in output
        assert not shell.curl_log.exists()
        assert not shell.log.exists()
        assert not shell.installed_uv.exists()
        assert not (shell.home / ".legion").exists()


@pytest.mark.parametrize("fault", ["root", "git", "runs", "intent", "uv", "python", "archive", "apply"])
@POSIX_ONLY
def test_posix_worker_reports_failed_stage(shell: Shell, fault: str) -> None:
    intent = "enroll"
    outcomes = {
        "root": "admin refused",
        "git": "git missing",
        "runs": "runs refused",
        "intent": "guard refused",
        "uv": "uv failed",
        "python": "python failed",
        "archive": "legion failed",
        "apply": "legion failed",
    }
    if fault == "runs":
        (shell.home / ".legion/run/remote" / ("f" * 32)).mkdir(parents=True)
    if fault == "intent":
        intent = "bad"
    shell.extra.update(
        FAKE_WORKER_UID="0" if fault == "root" else "1000",
        FAKE_GIT_MISSING="1" if fault == "git" else "",
        FAKE_UV_DIGEST="0" * 64 if fault == "uv" else shell.digest,
        FAKE_UV_PYTHON="1" if fault == "python" else "0",
        FAKE_CURL_FAIL="1" if fault == "archive" else "",
        FAKE_UV_EXIT="3" if fault in {"python", "apply"} else "0",
    )
    code, output = shell.run("--identity", WORKER_ID, "--intent", intent, piped=True)
    assert code != 0
    lines = output.splitlines()
    assert f"legion-step {outcomes[fault]}" in lines
    assert "legion-deploy done" not in lines
    if fault in {"root", "git", "runs", "intent"}:
        assert not (shell.home / ".legion/run/remote/identity").exists()
        assert not shell.curl_log.exists()


@POSIX_ONLY
def test_posix_worker_truncated_script_does_not_enter_guard(shell: Shell) -> None:
    full = shell.script
    for end in (len(full) // 2, *range(len(full) - 12, len(full))):
        shell.script = full[:end]
        _, output = shell.run("--identity", WORKER_ID, "--intent", "enroll", piped=True)
        assert "legion-step " not in output
        assert not (shell.home / ".legion").exists()
        assert not shell.curl_log.exists()


def same(first: str | Path, second: str | Path) -> bool:
    return Path(first).resolve() == Path(second).resolve()


def under(path: str | Path, root: Path) -> bool:
    return root.resolve() in Path(path).resolve().parents


def uv_lookups(shell: Shell) -> list[str]:
    return [line for line in shell.uv_log() if line.startswith("uv=")]


@POSIX_ONLY
def test_shell_bootstrap_with_uv_present(shell: Shell) -> None:
    # A checkout run with uv on PATH downloads nothing and passes the options through.
    code, text = shell.run("--yes", "--main", "--dry-run")
    assert code == 0, f"Shell checkout run: {text}"
    logged = "|".join(shell.uv_log())
    words = logged.split("|")
    assert same(words[2], shell.home / "checkout/plugins/legion"), f"Shell checkout project: {logged}"
    assert logged.startswith(f"run|--project|{words[2]}|--frozen|--quiet|legion|--home|{shell.home}|install|--ref|main|--dry-run|--yes|env="), f"Shell hand-over: {logged}"
    assert not shell.curl_log.exists(), "A checkout run downloads nothing"
    assert shell.left_in_temp() == 0, "The shell run removes its temporary folder"
    assert not (shell.home / ".legion/temp").exists(), "Nothing temporary is made inside .legion"
    assert not shell.curl_args.exists() or shell.curl_args.read_text(encoding="utf-8") == "", "A checkout run runs no curl"

    # With uv present but no compatible Python, a preview reports it and a run asks before downloading it.
    shell.log.unlink()
    shell.extra["FAKE_UV_PYTHON"] = "1"
    code, text = shell.run("--dry-run")
    assert "Legion needs Python 3.12.4 or newer" in text, f"A preview reports Python and never runs uv: {text}"
    assert not shell.log.exists(), f"A preview reports Python and never runs uv: {text}"
    if shell.setsid:
        # No controlling terminal, so the question cannot be answered.
        code, text = shell.run(detached=True)
        assert "Nothing changed. Run again with --yes to apply." in text, f"Without a yes Python is not fetched: {text}"
        assert not shell.log.exists(), f"Without a yes Python is not fetched: {text}"
    shell.run("--yes")
    assert shell.log.exists(), "With a yes uv runs and may fetch Python"
    del shell.extra["FAKE_UV_PYTHON"]

    # A purge runs from an environment outside .legion.
    shell.run("--yes", "--uninstall", "--purge")
    logged = shell.uv_log()
    assert re.search(r"\|uninstall\|--purge\|--yes\|env=", "|".join(logged)), "Purge uses the uninstall verb"
    assert "bootstrap_path=unset" in logged
    project_env = next(line for line in logged if line.startswith("env="))[4:]
    assert under(project_env, shell.temp), f"Purge runs outside .legion: {project_env}"
    assert not under(project_env, shell.home / ".legion"), f"Purge runs outside .legion: {project_env}"

    code, text = shell.run("--bogus")
    assert code != 0, "An unknown option is refused"
    assert "Unknown option: --bogus" in text, "An unknown option is refused"


@POSIX_ONLY
def test_shell_bootstrap_downloads_the_archive(shell: Shell) -> None:
    # Piped from curl (no file on disk): the stable archive is downloaded and used.
    shell.extra["LEGION_BOOTSTRAP_PATH"] = "/stale/path"
    code, text = shell.run("--yes", piped=True)
    assert code == 0, f"Shell remote run: {text}"
    assert "Preparing legion (first run can take a minute)..." in text, "The shell announces preparation"
    assert f"{REPO_URL}/stable.tar.gz" in shell.curl_urls(), "The stable archive is downloaded"
    assert fnmatch.fnmatchcase("|".join(shell.uv_log()), "run|--project|*/source/plugins/legion|*"), "uv runs the downloaded project"
    shell.curl_log.unlink()
    shell.log.unlink()
    code, text = shell.run("--main", "--dry-run", "--yes", "--update", piped=True)
    assert code == 0, f"Shell remote dry run: {text}"
    assert shell.curl_urls() == [f"{REPO_URL}/main.tar.gz"], "Only the source archive is downloaded"
    words = shell.uv_log()
    assert words[2].endswith("/source/plugins/legion"), f"uv runs the downloaded project: {words}"
    assert under(words[2], shell.temp), f"uv runs the downloaded project: {words}"
    expected = ["run", "--project", words[2], "--frozen", "--quiet", "legion", "--home", str(shell.home), "update", "--ref", "main", "--dry-run", "--yes"]
    assert words[:-3] == expected, "uv gets the complete dry-run command"
    temporary = Path(words[2]).parents[2]
    assert words[-3] == f"env={temporary}/env", "uv uses a disposable project environment"
    assert words[-1] == f"bootstrap_path={shell.path}"
    assert shell.left_in_temp() == 0, "Temporary files are removed"
    assert not (shell.home / ".legion").exists(), "The dry run leaves the Legion home absent"

    # A failed release download says what to do and never runs uv.
    shell.log.unlink()
    shell.extra["FAKE_CURL_FAIL"] = "1"
    code, text = shell.run("--yes", piped=True)
    assert code != 0, "A failed download stops"
    assert "could not find the latest release; try again or run with --main" in text, "The failure says what to do"
    assert not shell.log.exists(), "uv never runs after a failed download"
    del shell.extra["FAKE_CURL_FAIL"]

    # Every download is HTTPS-only, redirects included.
    shell.run("--yes", piped=True)
    for line in shell.curl_args.read_text(encoding="utf-8").splitlines():
        assert "--proto =https" in line, f"curl is HTTPS-only: {line}"
        assert "--proto-redir =https" in line, f"curl is HTTPS-only: {line}"

    # uv exit code is the bootstrap's.
    shell.extra["FAKE_UV_EXIT"] = "3"
    code, _ = shell.run("--yes", piped=True)
    assert code == 3, "uv's exit code is the bootstrap's"


@POSIX_ONLY
def test_shell_bootstrap_obtains_uv_first(shell: Shell) -> None:
    # Without uv: a remote dry run changes nothing; --yes obtains uv, then hands over.
    shell.path = f"{shell.no_uv}{os.pathsep}{shell.system_bin}"
    code, text = shell.run("--dry-run", "--yes", piped=True)
    assert code == 0, f"Shell remote dry run without uv: {text}"
    assert "uv is missing." in text, "A missing uv is reported"
    assert not shell.curl_log.exists(), "A dry run downloads nothing"
    assert not shell.log.exists(), "A dry run without uv does not reach legion install"
    assert not (shell.home / ".legion").exists(), "The dry run leaves the Legion home absent"
    if shell.setsid:
        # Launched without a controlling terminal, so the question cannot reach a person.
        code, text = shell.run(detached=True)
        assert "Nothing changed. Run again with --yes to apply." in text, "Without a terminal and without --yes nothing changes"
    code, text = shell.run("--yes")
    assert code == 0, f"Shell uv install: {text}"
    uv_url = f"{UV_URL}/{shell.asset}"
    urls = shell.curl_urls()
    assert uv_url in urls, "The uv release is downloaded"
    assert f"{uv_url}.sha256" in urls, "The uv checksum is downloaded"
    assert not [url for url in urls if "api.github.com" in url.lower()], "The GitHub API is not needed"
    assert shell.installed_uv.exists(), "The verified uv is published to the default uv folder"
    assert f"bootstrap_path={shell.path}" in shell.uv_log()
    assert "install" in shell.uv_log(), "Then legion install runs"

    code, text = shell.run("--uninstall", "--purge", "--yes")
    assert code == 0, f"Shell cleanup with installed uv: {text}"
    assert len(uv_lookups(shell)) == 1, "Cleanup records one uv lookup"
    assert same(uv_lookups(shell)[0][3:], shell.installed_uv), "Cleanup children resolve the installed uv"

    # Cleanup from a clean home may download uv twice, but each run must leave the home clean.
    shell.installed_uv.unlink()
    for invocation in (1, 2):
        code, text = shell.run("--uninstall", "--purge", "--yes")
        assert code == 0, f"Shell cleanup invocation {invocation}: {text}"
        assert "temporary" in text, f"Cleanup explains temporary uv on invocation {invocation}: {text}"
        assert "--purge" in shell.uv_log(), f"Cleanup reaches Python on invocation {invocation}"
        lookups = uv_lookups(shell)
        assert len(lookups) == 1, f"Cleanup records one uv lookup on invocation {invocation}"
        uv = lookups[0][3:]
        assert under(uv, shell.temp), f"Cleanup children resolve temporary uv on invocation {invocation}"
        assert not shell.installed_uv.exists(), f"Cleanup leaves no installed uv on invocation {invocation}"
        assert not (shell.home / ".legion").exists(), f"Cleanup leaves a clean home on invocation {invocation}"
        assert Path(uv).is_file(), "Temporary uv is available to the helper after bootstrap exit"
        assert subprocess.run([uv, "--version"], env=shell.env(), timeout=TIMEOUT, check=False).returncode == 0, "Temporary uv is still executable"
        assert shell.left_in_temp() == invocation, "Only temporary uv folders remain"

    # A digest mismatch deletes the download, extracts nothing and never runs uv.
    shell.log.unlink()
    shell.extra["FAKE_UV_DIGEST"] = "0" * 64
    code, text = shell.run("--yes")
    assert code != 0, f"A digest mismatch fails: {text}"
    assert "uv SHA-256 digest mismatch; download deleted." in text, f"A digest mismatch fails: {text}"
    assert not (shell.home / ".local/bin/uv").exists(), "A digest mismatch publishes nothing"
    assert not shell.log.exists(), "uv never runs after a digest mismatch"
    assert shell.left_in_temp() == 2, "A digest mismatch adds no download"
