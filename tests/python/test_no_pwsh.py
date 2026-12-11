import re
from pathlib import Path

from conftest import REPO

# Legion work runs in Python. A skill, reference or doc may name a PowerShell file only for these reasons:
# the root bootstrap, a vendor's installer, or the repository check scripts a project names.
# The Windows worker guide can also name the separate REMOTE administrator script.
ALLOWED_SCRIPTS = re.compile(r"(?:^|[/\\])(?:install|run|check-task|check)\.ps1$|[/\\]scripts[/\\]|^scripts[/\\]")
SCRIPT = re.compile(r"[\w<>./\\-]+\.ps1\b")
FOLDERS = [REPO / "plugins" / "legion" / "skills", REPO / "plugins" / "legion" / "hooks"]
WINDOWS_WORKER_GUIDE = REPO / "docs" / "remote-windows.md"
FILES = [REPO / "README.md", REPO / "docs" / "reference.md", WINDOWS_WORKER_GUIDE]


def documents() -> list[Path]:
    found = [path for folder in FOLDERS for path in folder.rglob("*") if path.is_file() and path.suffix in (".md", ".json", ".py")]
    return found + FILES


def test_no_skill_reference_or_doc_runs_pwsh_for_legion_work() -> None:
    offenders: list[str] = []
    for path in documents():
        for number, line in enumerate(path.read_text(encoding="utf-8").splitlines(), start=1):
            if "pwsh" in line:
                offenders.append(f"{path.relative_to(REPO)}:{number}: {line.strip()[:80]}")
    assert offenders == []


def test_no_skill_reference_or_doc_calls_a_legion_ps1_file() -> None:
    offenders: list[str] = []
    for path in documents():
        for number, line in enumerate(path.read_text(encoding="utf-8").splitlines(), start=1):
            for script in SCRIPT.findall(line):
                if path == WINDOWS_WORKER_GUIDE and script.rsplit("/", 1)[-1] == "remote.ps1":
                    continue
                if not ALLOWED_SCRIPTS.search(script) and "<" not in script:
                    offenders.append(f"{path.relative_to(REPO)}:{number}: {script}")
    assert offenders == []


def test_the_plugin_ships_only_the_powershell_bootstrap() -> None:
    plugin = REPO / "plugins" / "legion"
    assert not (plugin / "bin").exists()
    assert list(plugin.rglob("*.ps1")) == [plugin / "bootstrap" / "install.ps1"]
