# Load the limits script packaged with a stock tool skill.

from functools import cache
from importlib.util import module_from_spec, spec_from_file_location
from types import ModuleType

from legion.core._plugin import PLUGIN_ROOT


PROBE_SECONDS = 30
CLEANUP_SECONDS = 0.2


@cache
def load_limits(tool: str) -> ModuleType:
    if tool not in ("claude", "codex", "copilot", "agy"):
        raise ValueError("unknown limits tool")
    script = PLUGIN_ROOT / "skills" / f"legion-{tool}" / "limits.py"
    spec = spec_from_file_location(f"legion_{tool}_limits", script)
    if spec is None or spec.loader is None:
        raise OSError("limits script unavailable")
    module = module_from_spec(spec)
    spec.loader.exec_module(module)
    return module
