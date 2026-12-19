import os
import re
import time
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import TypedDict
from uuid import uuid4

from legion.core._generated import write_generated
from legion.core._home import home_path
from legion.core._plugin import UPDATE_PLUGIN, PackagedToolsError
from legion.core._settings_models import Agent, Provider, ToolDescriptor
from legion.core._skill_limits import load_skill
from legion.core._text import decode_text, encode_text
from legion.services.foundry import _az

type ProviderFile = tuple[Path, bytes]


class FoundryRecipe(TypedDict, total=False):
    config_file: str
    config_error: str
    render_config: Callable[[Provider, str | None, Callable[[], Path], str], str]

    environment: Callable[[Provider, list[str]], tuple[dict[str, str], list[str]]]

    temporary_prefix: str
    temporary_suffix: str
    temporary_env: str
    render_temporary: Callable[[Provider, str], bytes]


def recipe(tool: str) -> FoundryRecipe:
    foundry: FoundryRecipe | None = getattr(load_skill(tool, "plan.py"), "FOUNDRY", None)
    if foundry is None:
        raise ValueError(f"tool '{tool}' does not support Foundry")
    return foundry


def configure(agent: Agent, home: Path, foundry: FoundryRecipe) -> bool:
    if (render := foundry.get("render_config")) is None:
        return False
    if "config_file" not in foundry or "config_error" not in foundry:
        raise PackagedToolsError(UPDATE_PLUGIN)
    assert agent.provider is not None
    path = home_path(agent.config_dir, home) / foundry["config_file"]
    try:
        original = path.read_bytes()
    except FileNotFoundError:
        original = b""
    try:
        text, format = decode_text(original)
    except UnicodeError:
        raise ValueError(foundry["config_error"]) from None
    content = encode_text(render(agent.provider, text if original else None, _az.az, _az.RESOURCE), format, normalize_newlines=True)
    return content != original and write_generated(path, content, executable=False)


def launch(agent: Agent, home: Path, tool: ToolDescriptor, token_check: Callable[[], _az.AzAccessToken]) -> tuple[dict[str, str], list[str], ProviderFile | None, str | None]:
    assert agent.provider is not None
    assert tool.foundry is not None
    foundry = recipe(tool.id)
    token = token_check()
    environment = foundry.get("environment")
    variables, clear = environment(agent.provider, tool.foundry.aliases) if environment else ({}, [])
    variables = {tool.config_env: str(home_path(agent.config_dir, home)), **variables}
    if (render := foundry.get("render_temporary")) is None:
        return variables, clear, None, None
    if "temporary_prefix" not in foundry or "temporary_suffix" not in foundry or "temporary_env" not in foundry:
        raise PackagedToolsError(UPDATE_PLUGIN)
    prefix, suffix = foundry["temporary_prefix"], foundry["temporary_suffix"]
    folder = home / ".legion" / "temp"
    pattern = re.compile(rf"{re.escape(prefix)}-([0-9]+)-[0-9a-f]{{8}}(?:-[0-9a-f]{{4}}){{3}}-[0-9a-f]{{12}}{re.escape(suffix)}")
    now = time.time()
    if folder.is_dir():
        for path in folder.glob(f"{prefix}-*{suffix}"):
            match = pattern.fullmatch(path.name)
            if match and int(match[1]) <= now:
                path.unlink(missing_ok=True)
    expiry = token.expiry()
    path = folder / f"{prefix}-{int(expiry.timestamp())}-{uuid4()}{suffix}"
    variables[foundry["temporary_env"]] = str(path)
    notice = f"token valid until {expiry.strftime('%H:%M')}; after that restart with: legion run --account {agent.id} -- --resume"
    return variables, clear, (path, render(agent.provider, token.access_token)), notice


@contextmanager
def provider_file(file: ProviderFile | None) -> Iterator[None]:
    if file is None:
        yield
        return
    path, content = file
    path.parent.mkdir(parents=True, exist_ok=True)
    # Exclusive creation avoids replacing another launch's file. Windows inherits the directory ACL.
    descriptor = os.open(path, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
    try:
        with os.fdopen(descriptor, "wb") as stream:
            stream.write(content)
        yield
    finally:
        path.unlink(missing_ok=True)
