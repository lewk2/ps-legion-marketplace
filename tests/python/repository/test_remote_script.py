import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest
from conftest import REPO, Fence
from remote_script_harness import HARNESS

REMOTE_SCRIPT = REPO / "remote.ps1"
WINDOWS_ONLY = pytest.mark.skipif(sys.platform != "win32", reason="Requires Windows")


def run_powershell(runtime: str, fence: Fence, *args: str) -> str:
    env = {**os.environ, "REMOTE_SCRIPT": str(REMOTE_SCRIPT), "PSModuleAnalysisCachePath": str(fence.home / "module-cache")}
    if Path(runtime).name.lower() == "powershell.exe":
        env["PSModulePath"] = str(Path(os.environ["SYSTEMROOT"]) / "System32/WindowsPowerShell/v1.0/Modules")
    done = subprocess.run(
        [runtime, "-NoProfile", "-NonInteractive", *args],
        cwd=fence.home,
        env=env,
        capture_output=True,
        text=True,
        timeout=120,
        check=False,
    )
    assert done.returncode == 0, done.stdout + done.stderr
    return done.stdout


@pytest.fixture(params=["pwsh", pytest.param("powershell", marks=WINDOWS_ONLY)])
def runtime(request: pytest.FixtureRequest, pwsh_path: Path) -> str:
    if request.param == "pwsh":
        return str(pwsh_path)
    legacy = shutil.which("powershell.exe")
    assert legacy, "Windows PowerShell 5.1 is required on Windows"
    return legacy


@pytest.mark.integration
def test_remote_script_parses(runtime: str, fence: Fence) -> None:
    command = "$errors = $null; $null = [Management.Automation.Language.Parser]::ParseFile($env:REMOTE_SCRIPT, [ref]$null, [ref]$errors); if ($errors) { $errors; exit 1 }; 'parsed'"
    assert run_powershell(runtime, fence, "-Command", command).strip() == "parsed"


@pytest.mark.integration
@pytest.mark.skipif(sys.platform != "win32", reason="Requires Windows administrator detection")
def test_remote_refusal_returns_to_the_calling_shell(runtime: str, fence: Fence) -> None:
    command = "& ([scriptblock]::Create((Get-Content -LiteralPath $env:REMOTE_SCRIPT -Raw))) -Install -Uninstall; if ($LASTEXITCODE -ne 1) { throw 'Expected a failure status.' }; 'shell still open'"
    lines = run_powershell(runtime, fence, "-Command", command).splitlines()
    assert any(line.startswith("REMOTE setup failed.") for line in lines)
    assert lines[-1] == "shell still open"


@pytest.mark.integration
@pytest.mark.parametrize(
    "scenario",
    ["key", "authorized_keys", "profile", "user", "firewall", "openssh", "uninstall", pytest.param("key_permissions", marks=WINDOWS_ONLY)],
)
def test_remote_decisions(scenario: str, runtime: str, fence: Fence) -> None:
    decisions = fence.home / "remote_script_harness.ps1"
    decisions.write_text(HARNESS, encoding="utf-8")
    output = run_powershell(runtime, fence, "-File", str(decisions), scenario)
    assert output.splitlines()[-1] == "decisions passed"
