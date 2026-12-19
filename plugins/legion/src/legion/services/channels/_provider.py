# A channel provider is a package so its private helpers can use relative imports.

import re
import sys
from functools import cache
from importlib.util import module_from_spec, spec_from_file_location
from pathlib import Path
from types import ModuleType

from legion.core import _plugin
from legion.core._plugin import UPDATE_PLUGIN, PackagedToolsError, skill_file
from legion.core._settings_models import ChannelDescriptor
from legion.core._validate import CHANNEL_PROVIDER


class ProviderError(ValueError):
    pass


def load_provider(kind: str) -> ModuleType:
    if kind == "telegram" or not re.fullmatch(_plugin.NAME_PATTERN, kind):
        raise PackagedToolsError(UPDATE_PLUGIN)
    return _load(_plugin.PLUGIN_ROOT / "skills" / f"legion-{kind}", kind)


@cache
def _load(folder: Path, kind: str) -> ModuleType:
    try:
        descriptor = ChannelDescriptor.model_validate_json(skill_file(folder, "channel.json").read_bytes())
        if descriptor.id != kind:
            raise PackagedToolsError(UPDATE_PLUGIN)
        script = skill_file(folder, CHANNEL_PROVIDER)
        spec = spec_from_file_location(f"legion.services.channels._{kind}_provider", script, submodule_search_locations=[str(folder)])
        if spec is None or spec.loader is None:
            raise PackagedToolsError(UPDATE_PLUGIN)
        module = module_from_spec(spec)
        sys.modules[spec.name] = module
        try:
            spec.loader.exec_module(module)
            if not all(callable(getattr(module, name, None)) for name in ("listen", "send", "react")):
                raise PackagedToolsError(UPDATE_PLUGIN)
        except BaseException:
            del sys.modules[spec.name]
            raise
        return module
    except (OSError, ValueError, SyntaxError, ImportError, AttributeError):
        raise PackagedToolsError(UPDATE_PLUGIN) from None
