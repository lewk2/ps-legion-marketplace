import json
import shutil
import subprocess
import sys
from pathlib import Path
from tempfile import TemporaryDirectory

import pytest

from conftest import REPO

PLUGIN = REPO / "plugins/legion"


@pytest.fixture(scope="session")
def wheel_uv() -> list[str]:
    uv = shutil.which("uv")
    assert uv is not None, "uv is required for the wheel smoke test"
    # Discover the cache populated by uv run before the per-test fence sets UV_CACHE_DIR.
    cache = subprocess.check_output([uv, "cache", "dir", "--offline"], encoding="utf-8", timeout=30).strip()
    return [uv, "--offline", "--no-python-downloads", "--cache-dir", cache]


@pytest.mark.integration
@pytest.mark.wheel
@pytest.mark.parametrize("teams", [False, True], ids=["base", "teams"])
def test_wheel_runs_without_its_plugin_tree(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, wheel_uv: list[str], teams: bool) -> None:
    version = json.loads((PLUGIN / "plugin.json").read_text(encoding="utf-8"))["version"]
    tool_ids = [entry["id"] for entry in json.loads((PLUGIN / "tools.json").read_bytes())["tools"]]
    monkeypatch.setenv("PYTHONPATH", str(REPO / "tests/python/socket_fence"))
    monkeypatch.setenv("UV_LINK_MODE", "copy")
    monkeypatch.delenv("VIRTUAL_ENV", raising=False)
    dist = tmp_path / "dist"
    venv = tmp_path / "venv"
    scripts = venv / ("Scripts" if sys.platform == "win32" else "bin")
    python = scripts / ("python.exe" if sys.platform == "win32" else "python")
    legion = scripts / ("legion.exe" if sys.platform == "win32" else "legion")
    with TemporaryDirectory(dir=tmp_path) as staging:
        source = Path(staging) / "plugin"
        shutil.copytree(PLUGIN, source, ignore=shutil.ignore_patterns("__pycache__", ".venv", "dist"))
        build = subprocess.run(
            [*wheel_uv, "build", "--python", sys.executable, "--out-dir", str(dist), str(source)],
            cwd=tmp_path,
            capture_output=True,
            encoding="utf-8",
            timeout=120,
            check=False,
        )
        if build.returncode and "resolve requirements from `build-system.requires`" in build.stderr and "not found in the cache" in build.stderr:
            pytest.skip("uv cache lacks the wheel build backend or one of its dependencies")
        assert build.returncode == 0, build.stderr
        (wheel,) = dist.glob("*.whl")
        assert wheel.name == f"legion-{version}-py3-none-any.whl"

        # Populate dependencies from the same lock in a fresh environment, then install the built wheel.
        monkeypatch.setenv("UV_PROJECT_ENVIRONMENT", str(venv))
        extras = ["--extra", "teams"] if teams else []
        subprocess.run([*wheel_uv, "sync", "--frozen", "--no-default-groups", "--extra", "mcp", *extras, "--no-install-project", "--python", sys.executable], cwd=source, check=True, timeout=120)
        subprocess.run([*wheel_uv, "pip", "install", "--no-deps", "--python", str(python), str(wheel)], cwd=tmp_path, check=True, timeout=120)

    assert not source.exists()
    result = subprocess.check_output([str(legion), "--version"], cwd=tmp_path, text=True, timeout=30)
    assert result.strip() == f"legion {version}"

    probe = """
import json
from importlib.metadata import version
from importlib.util import find_spec
from pathlib import Path
import sys
import legion
from legion.services.lifecycle._lifecycle import NOTES_TEMPLATE
from legion.services.installation._tool_install import find_recipe, load_tools
from legion.core._plugin import DEFAULT_SOURCE, PLUGIN_ROOT
from legion.services.lifecycle._catalog import load_catalog
from legion.services.repository._repository import _check_templates

assert Path(legion.__file__).resolve().is_relative_to(Path(sys.prefix).resolve())
assert version("legion") == sys.argv[1]
tool_ids = json.loads(sys.argv[2])
assert [tool.id for tool in load_catalog(DEFAULT_SOURCE, "release").tools] == tool_ids
tools = load_tools()
assert sorted(tool.id for tool in tools) == sorted(tool_ids)
assert find_recipe("uv").check == ["uv", "--version"]
assert NOTES_TEMPLATE.read_text(encoding="utf-8").strip()
assert (PLUGIN_ROOT / "skills/legion-overseer/references/takeover.md").is_file()
assert (PLUGIN_ROOT / "containment/Dockerfile").is_file()
assert (PLUGIN_ROOT / "containment/Dockerfile.base").is_file()
assert b"\\r\\n" not in (PLUGIN_ROOT / "containment/check.sh").read_bytes()
for tool in tools:
    skill = PLUGIN_ROOT / f"skills/legion-{tool.id}"
    for name in ("SKILL.md", "plan.py", "limits.py"):
        assert (skill / name).is_file()
    if tool.install.container:
        assert (skill / "Dockerfile").is_file()
assert (PLUGIN_ROOT / "containment/devcontainer.json").is_file()
assert (PLUGIN_ROOT / "hooks/session_start.py").is_file()
assert (PLUGIN_ROOT / "hooks/hooks.json").is_file()
_check_templates()
import mcp.server
from legion.services.channels._provider import load_provider
provider = load_provider("teams")
assert Path(provider.__file__).parent == PLUGIN_ROOT / "skills/legion-teams"
assert callable(provider.pair) and callable(provider.listen) and callable(provider.serve)
teams = sys.argv[3] == "True"
assert provider.installed() == teams
assert (find_spec("keyring") is not None) == teams
assert (find_spec("microsoft_teams") is not None) == teams
if teams:
    import keyring
    import microsoft_teams.api
    import microsoft_teams.apps
"""
    subprocess.run([str(python), "-c", probe, version, json.dumps(tool_ids), str(teams)], cwd=tmp_path, check=True, timeout=30)
