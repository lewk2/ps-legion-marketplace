# Apply and inspect plugin registrations using the tools catalog.

import json
import os
import re
import shutil
import tempfile
import tomllib
from collections import deque
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

from legion.services.accounts._launchers import command_prefix
from legion.services.lifecycle import _targets
from legion.services.lifecycle._targets import LEGION_MARKETPLACE, LEGION_PLUGIN
from legion.core._home import resolve_directory, same_path
from legion.core._apply import Say
from legion.core._run import CommandTimeoutError, display_command, run_command
from legion.core._settings_models import (
    CatalogTool,
    JsonListing,
    Plugin,
    PluginPin,
)


Copy = tuple[str, Path]


@dataclass(frozen=True)
class Installation:
    existing_copy: Copy | None
    commands: list[list[str]]


class PluginError(ValueError):
    pass


@dataclass(frozen=True)
class UpdateTarget:
    tool: str
    name: str
    say: Say

    @property
    def label(self) -> str:
        return f"{self.tool} for {self.name}"


@dataclass(frozen=True)
class Source:
    location: str | Path
    ref: str
    explicit: bool = False
    checkout: Path | None = None
    digest: str | None = None

    @classmethod
    def resolve(cls, location: str | Path, ref: str, explicit: bool) -> "Source":
        folder = Path(location)
        checkout = resolve_directory(folder) if folder.is_dir() else None
        return cls(location, ref, explicit, checkout, _targets.plugin_digest(checkout / "plugins/legion") if checkout else None)


def _execute(entry: CatalogTool, arguments: list[str], folder: Path, listing: bool = False, progress: Callable[[str], None] | None = None, *, quiet: bool = False) -> str:
    env = dict(os.environ)
    env[entry.config_env] = str(folder)
    if listing:
        env.update(entry.plugin.listing_env or {})
    command = entry.command if Path(entry.command).is_absolute() else shutil.which(entry.command) or entry.command
    program, prefix = command_prefix(Path(command))
    result = run_command(str(program), [*prefix, *arguments], env=env, cwd=Path(tempfile.gettempdir()), progress=progress)
    if result.exit_code:
        detail = result.error.strip() or result.output.strip()
        if quiet:
            if re.search(
                r"(local (path|folder|directory|source|marketplace)|filesystem|directory source).{0,80}(not supported|unsupported|not allowed|not permitted|cannot|refus|rejected)",
                " ".join(detail.split()),
                re.IGNORECASE,
            ):
                raise PluginError("this tool does not support this local marketplace. Use its published source")
            raise PluginError(f"the tool exited with code {result.exit_code}. Check that it works for this folder, then retry")
        message = f"{entry.command} {'listing ' if listing else ''}exited {result.exit_code}" + (f"\n{detail}" if detail else "")
        raise PluginError(message)
    return result.output


def _listing(entry: CatalogTool, folder: Path, kind: str, target: UpdateTarget | None) -> str:
    if not folder.is_dir():
        return ""
    arguments = entry.plugin.marketplace_list if kind == "marketplace" else entry.plugin.list_command
    if target is None:
        return _execute(entry, arguments, folder, listing=True)
    tool, name = target.tool, target.name
    action = f"checking {tool} {kind}s for {name}"
    target.say(f"Checking {tool} {kind}s for {name}...")
    try:
        return _execute(entry, arguments, folder, listing=True, quiet=True)
    except CommandTimeoutError:
        raise CommandTimeoutError(f"Update failed while {action} (timed out).") from None
    except (PluginError, OSError) as error:
        reason = error.strerror if isinstance(error, OSError) else str(error)
        raise PluginError(f"{action}: {reason or 'could not start the tool'}") from None


def _marketplace_item(entry: CatalogTool, folder: Path, name: str, target: UpdateTarget | None = None) -> dict[str, object]:
    output = _listing(entry, folder, "marketplace", target)
    if not output:
        return {}
    try:
        data = json.loads(output)
        listing = entry.plugin.marketplace_listing
        if listing.collection_field is not None:
            data = data[listing.collection_field]
        for item in data:
            if isinstance(item, dict) and item.get(listing.name_field) == name:
                return item
        return {}
    except (ValueError, TypeError, KeyError) as error:
        raise PluginError(f"{entry.id} marketplace listing returned invalid JSON") from error


# The id is the first word of a listing row, or the second after a bullet in any spelling (the Windows console may print it as other
# characters). A continuation line such as "from <path>" has none. tests/integration/run.py keeps an identical copy.
def _row_id(line: str) -> str | None:
    words = line.split()
    if words and "@" in words[0]:
        return words[0]
    if len(words) > 1 and "@" in words[1] and words[0].rstrip(":") != "from":
        return words[1]
    return None


def _plugin_state(entry: CatalogTool, folder: Path, plugin_id: str, target: UpdateTarget | None = None) -> tuple[bool, bool, str | None]:
    output = _listing(entry, folder, "plugin", target)
    if not output:
        return False, False, None
    listing = entry.plugin.listing
    if isinstance(listing, JsonListing):
        try:
            items = json.loads(output)
            if not isinstance(items, list):
                raise TypeError("expected a JSON array")
        except (ValueError, TypeError) as error:
            raise PluginError(f"{entry.id} plugin listing returned invalid JSON") from error
        matches = [item for item in items if isinstance(item, dict) and item.get(listing.id_field) == plugin_id and isinstance(item.get(listing.enabled_field), bool)]
        enabled = [item for item in matches if item[listing.enabled_field]]
        version = next((item["version"] for item in enabled or matches if isinstance(item.get("version"), str)), None)
        return bool(matches), bool(enabled), version
    lines = [line for line in output.splitlines() if _row_id(line) == plugin_id and "not installed" not in line]
    enabled = [line for line in lines if not re.search(listing.reject_pattern, line)]
    version = None
    for line in enabled or lines:
        match = re.search(r"\s\(?v?(\d+\.\d+\.\d+(?:[-+][\w.+-]+)?)(?:\)|\s|$)", line)
        if match:
            version = match[1]
            break
    return bool(lines), bool(enabled), version


def command_line(entry: CatalogTool, arguments: list[str], folder: Path) -> str:
    program, prefix = command_prefix(Path(entry.command))
    return f"{entry.config_env}={display_command([str(folder)])} {display_command([str(program), *prefix, *arguments])}"


def run_step(entry: CatalogTool, arguments: list[str], folder: Path, dry_run: bool, say: Callable[[str], None]) -> None:
    say(command_line(entry, arguments, folder))
    if dry_run:
        return
    tail: deque[str] = deque(maxlen=5)

    def progress(line: str) -> None:
        tail.append(line)
        say(line)

    try:
        _execute(entry, arguments, folder, progress=progress)
    except PluginError as error:
        detail = "\n".join(tail).strip()
        if detail:
            raise PluginError(f"{error}\n{detail}") from error
        raise


def local_marketplace(item: dict[str, object]) -> Path | None:
    nested = item.get("marketplaceSource") or item.get("source")
    if isinstance(nested, dict):
        value = nested.get("path") or nested.get("source")
    elif nested == "directory":
        value = item.get("path")
    elif isinstance(nested, str):
        value = nested.removeprefix("Local: ").removeprefix("Directory: ")
    else:
        value = item.get("root")
    return resolve_directory(Path(value)) if isinstance(value, str) and Path(value).is_absolute() and Path(value).is_dir() else None


def _registered_copy(entry: CatalogTool, item: dict[str, object], copy: Copy | None) -> Copy | None:
    field = entry.plugin.marketplace_listing.root_field
    root = item.get(field) if field else None
    if item and (field is None or (isinstance(root, str) and root and Path(root).is_dir())):
        return copy
    return None


def registered_copy(entry: CatalogTool, folder: Path) -> Copy | None:
    _, enabled, version = _plugin_state(entry, folder, LEGION_PLUGIN)
    if not enabled:
        return None
    item = _marketplace_item(entry, folder, LEGION_MARKETPLACE)
    return _registered_copy(entry, item, _targets.plugin_copy(folder, entry, version=version))


def installation_steps(
    entry: CatalogTool,
    folder: Path,
    source: Source,
    *,
    pin: PluginPin | None = None,
    updating: bool = False,
    target: UpdateTarget | None = None,
) -> Installation:
    checkout = source.checkout
    plugin = _wiki_recipe(entry.plugin, pin) if pin else entry.plugin
    marketplace = pin.marketplace if pin else LEGION_MARKETPLACE
    plugin_id = pin.plugin_id if pin else LEGION_PLUGIN
    branch = pin.tag if pin else "main" if source.ref == "main" else "stable"
    template = plugin.marketplace_add if checkout else plugin.marketplace_add_ref
    location = checkout.as_posix() if checkout else str(source.location)
    add = [word.replace("{source}", location).replace("{ref}", branch) for word in template]

    item = _marketplace_item(entry, folder, marketplace, target)
    listed, enabled, version = _plugin_state(entry, folder, plugin_id, target)
    registered = bool(item)
    steps: list[list[str]] = []
    before = _targets.plugin_copy(folder, entry, version=version) if listed and not pin else None
    ready = _registered_copy(entry, item, before) is not None
    local = local_marketplace(item)
    if pin:
        ready = registered and _marketplace_matches(entry, folder, item, pin.source, pin.tag, pin.marketplace)
        if not ready:
            steps.extend(_removal_steps(plugin, listed, registered))
            registered = False
    elif checkout:
        matching = local is not None and same_path(checkout, local)
        if matching and ready and before and _targets.plugin_digest(before[1]) == source.digest:
            return Installation(before, [] if enabled else [plugin.install])
        steps.extend(_removal_steps(plugin, listed, registered))
        ready = registered = False
    elif (source.explicit or source.ref == "main") and registered and not _marketplace_matches(entry, folder, item, str(source.location), branch, marketplace):
        steps.extend(_removal_steps(plugin, listed, registered))
        ready = registered = False

    if ready and enabled and updating:
        if local and before and _marketplace_origin(entry, folder, item, marketplace) is None and _targets.plugin_digest(local / "plugins/legion") == _targets.plugin_digest(before[1]):
            return Installation(before, [])
        return Installation(before, [args for args in (plugin.marketplace_update, plugin.update) if args])
    if ready and enabled:
        return Installation(before, [])
    if not registered:
        steps.append(add)
    if plugin.marketplace_update and not checkout:
        steps.append(plugin.marketplace_update)
    steps.append(plugin.install)
    return Installation(before, steps)


def install(
    entry: CatalogTool,
    folder: Path,
    source: Source,
    dry_run: bool,
    say: Callable[[str], None],
    *,
    pin: PluginPin | None = None,
    updating: bool = False,
    prepared: Installation | None = None,
    target: UpdateTarget | None = None,
) -> tuple[Copy | None, str]:
    prepared = prepared or installation_steps(entry, folder, source, pin=pin, updating=updating, target=target)
    before = prepared.existing_copy
    if not prepared.commands:
        label = pin.plugin_id if pin else f"legion {before[0]}" if before else None
        if label:
            if target is None:
                say(f"skip: {label} in {folder} (already done)")
            return before, "already done"

    before_digest = None
    if not dry_run:
        folder.mkdir(parents=True, exist_ok=True)
        if updating and before:
            before_digest = _targets.plugin_digest(before[1])
    for arguments in prepared.commands:
        if target is None:
            run_step(entry, arguments, folder, dry_run, say)
        else:
            _update_step(entry, arguments, folder, dry_run)
    if dry_run:
        return before, "previewed"
    if pin:
        if not _marketplace_matches(entry, folder, _marketplace_item(entry, folder, pin.marketplace, target), pin.source, pin.tag, pin.marketplace):
            raise PluginError(f"llm-wiki marketplace could not be verified at {pin.tag}")
        return None, "ready"

    _, enabled, listed_version = _plugin_state(entry, folder, LEGION_PLUGIN, target)
    after = _targets.plugin_copy(folder, entry, version=listed_version) if enabled else None
    if after is None:
        raise PluginError(f"{entry.id} legion copy is missing after {'update' if updating else 'install'}")
    version, root = after
    if source.digest is not None and _targets.plugin_digest(root) != source.digest:
        raise PluginError(f"{entry.id} did not install the checkout contents in {folder}")
    if updating and before:
        return after, _update_result(entry, before, after, before_digest, prepared.commands, say)
    if entry.hooks.hint:
        say(entry.hooks.hint)
    return after, f"installed legion {version}"


def _update_step(entry: CatalogTool, arguments: list[str], folder: Path, dry_run: bool) -> None:
    if dry_run:
        return
    try:
        _execute(entry, arguments, folder, quiet=True)
    except CommandTimeoutError:
        raise CommandTimeoutError("the tool timed out. Run legion update again") from None
    except OSError as error:
        raise PluginError(error.strerror or "could not start the tool") from None


def _update_result(entry: CatalogTool, before: Copy, after: Copy, before_digest: str | None, steps: list[list[str]], say: Say) -> str:
    version, root = after
    if before[0] != version:
        return f"{before[0]} -> {version}"
    update_steps = [args for args in (entry.plugin.marketplace_update, entry.plugin.update) if args]
    if steps == update_steps and before_digest == _targets.plugin_digest(root):
        return "already done"
    if entry.hooks.hint:
        say(entry.hooks.hint)
    return f"installed legion {version}"


def _wiki_recipe(plugin: Plugin, pin: PluginPin) -> Plugin:
    names = _targets.plugin_names(pin)
    return plugin.model_copy(
        update={
            "install": [names.get(word, word) for word in plugin.install],
            "uninstall": [names.get(word, word) for word in plugin.uninstall],
            "marketplace_remove": [names.get(word, word) for word in plugin.marketplace_remove],
            "marketplace_update": [],
        }
    )


def _marketplace_origin(entry: CatalogTool, folder: Path, item: dict[str, object], marketplace: str) -> tuple[str, object] | None:
    nested = item.get("marketplaceSource") or item.get("source")
    details = nested if isinstance(nested, dict) else item
    source = details.get("repo") or details.get("url") or details.get("source")
    if not isinstance(source, str):
        return None
    source, _, source_ref = source.partition("#")
    source = source.removeprefix("GitHub: ").removesuffix(".git").removeprefix("https://github.com/").removeprefix("git@github.com:")
    if not re.fullmatch(r"[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+", source):
        return None
    ref = details.get("ref") or item.get("ref") or source_ref
    if not ref:
        # Codex and Copilot can omit the ref from their marketplace listings.
        try:
            if entry.id == "codex":
                ref = tomllib.loads((folder / "config.toml").read_text(encoding="utf-8-sig"))["marketplaces"][marketplace]["ref"]
            elif entry.id == "copilot":
                ref = json.loads((folder / "settings.json").read_text(encoding="utf-8-sig"))["extraKnownMarketplaces"][marketplace]["source"]["ref"]
        except (OSError, ValueError, TypeError, KeyError):
            return source, None
    return source, ref


def _marketplace_matches(entry: CatalogTool, folder: Path, item: dict[str, object], expected_source: str, tag: str, marketplace: str) -> bool:
    return _marketplace_origin(entry, folder, item, marketplace) == (expected_source, tag)


def _removal_steps(plugin: Plugin, listed: bool, registered: bool) -> list[list[str]]:
    return [arguments for present, arguments in ((listed, plugin.uninstall), (registered, plugin.marketplace_remove)) if present]


def removal_steps(entry: CatalogTool, folder: Path, pin: PluginPin | None = None) -> list[list[str]]:
    plugin = _wiki_recipe(entry.plugin, pin) if pin else entry.plugin
    listed, _, _ = _plugin_state(entry, folder, pin.plugin_id if pin else LEGION_PLUGIN)
    registered = bool(_marketplace_item(entry, folder, pin.marketplace if pin else LEGION_MARKETPLACE))
    return _removal_steps(plugin, listed, registered)
