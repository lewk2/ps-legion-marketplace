# Plan and apply changes to Legion installations and accounts.

import hashlib
import json
import os
import re
import sys
from collections.abc import Callable, Iterator
from contextlib import ExitStack, contextmanager, suppress
from functools import cmp_to_key, partial
from pathlib import Path
from typing import Literal

import click

from legion.core._apply import (
    Failure,
    Plan,
    Say,
    Step,
    StepResult,
    _approved,
    apply,
)
from legion.core import (
    _generated,
    _run,
    _settings_io,
    _stop_event,
)
from legion.core._home import (
    full_path,
    is_reparse,
    owner_path_safe,
    path_contains,
    resolve_directory,
    run_folder,
    same_path,
    settings_path,
)
from legion.core._plugin import DEFAULT_SOURCE, PLUGIN_ROOT, PackagedToolsError
from legion.core._settings_models import (
    Agent,
    CatalogTool,
    PersonalisationSettings,
    PluginPin,
    ToolDescriptor,
    ToolsCatalog,
    NAME_PATTERN,
    container_name,
    parse_worker,
    resolve_worker,
)
from legion.core._skill_limits import tool_label
from legion.core._validate import load_tool_descriptor, placement_refusal
from legion.services.accounts import _accounts, _launchers
from legion.services.accounts._profile import Profile, account_profile
from legion.services.channels import _teams
from legion.services.installation import (
    _knowledge_hub,
    _tool_install,
    _user_path,
    _uv_tool,
)
from legion.services.installation._update import compare_versions
from legion.services.lifecycle import _plugins, _targets
from legion.services.lifecycle._catalog import CatalogError, catalog_tool, load_catalog
from legion.services.repository._footprints import FootprintError
from legion.services.dispatch._security import SecurityError, container_folder
from legion.services.dispatch import DispatchError
from legion.services.workers import (
    WorkerError,
    _container,
    _deploy,
    _setup,
)

Intent = Literal["setup", "install", "update"]
Copy = tuple[str, Path]
NOTES_TEMPLATE = PLUGIN_ROOT / "skills/legion-personalisation/references/notes-template.md"
NEEDS_SETUP = "Some steps need approval. Run legion setup."
COMMAND_SECONDS = 180.0
COMMAND_TARGET = "legion command"
MEMBERS_KEEP_PLUGIN = "Running members keep their current plugin until they exit. Let them finish before updating."


class LifecycleError(ValueError):
    pass


ERRORS = (
    _run.CommandTimeoutError,
    LifecycleError,
    CatalogError,
    _plugins.PluginError,
    _settings_io.SettingsError,
    _accounts.AccountError,
    _launchers.LauncherError,
    _tool_install.ToolInstallError,
    _uv_tool.UvToolError,
    _knowledge_hub.KnowledgeError,
    _teams.TeamsError,
    FootprintError,
    OSError,
)
SETUP_ERRORS = (*ERRORS, PackagedToolsError, SecurityError)


@contextmanager
def saved_path(*first: Path) -> Iterator[None]:
    before = os.environ.get("PATH")
    try:
        if first:
            os.environ["PATH"] = os.pathsep.join([*(str(folder) for folder in first), *filter(None, (before or "").split(os.pathsep))])
        _add_saved_folders()
        yield
    finally:
        if before is None:
            os.environ.pop("PATH", None)
        else:
            os.environ["PATH"] = before


def _add_saved_folders() -> None:
    if sys.platform == "win32":
        path = os.environ.get("PATH", "")
        for folder in _user_path.persistent_folders():
            if not path_contains(path, Path(folder)):
                path = os.pathsep.join(filter(None, (path, folder)))
        os.environ["PATH"] = path


def plan(
    home: Path,
    intent: Intent,
    *,
    source: str | Path = DEFAULT_SOURCE,
    source_explicit: bool = False,
    ref: str = "release",
    dry_run: bool = False,
    knowledge: bool | None = None,
    teams: bool = False,
    finishing: bool = False,
) -> Plan:
    updating = intent == "update"
    if updating:
        click.echo("Checking the update source...")
    home = full_path(home)
    if updating and not dry_run and sys.platform == "win32" and _stop_event.has_registered_ancestor(home):
        raise LifecycleError("Close this Legion session, run `legion update` from a terminal, then reopen Legion.")
    changes = Plan(intent, dry_run=dry_run)
    file = settings_path(home)
    origin = _plugins.Source.resolve(source, ref, source_explicit)
    catalog = load_catalog(origin.checkout or origin.location, origin.ref)
    settings = _load_settings(home)
    label = _source_label(origin)
    if updating:
        click.echo(f"Source: {label}")
    else:
        changes.source_label = label
    roots: list[Copy] = []
    if intent == "setup":
        uv = _uv_tool.find_uv()
        enabled_teams = teams and uv is not None and _uv_tool.installed_teams(uv, require_support=True)
        agents = [agent for agent in settings.agents if _targets.is_host_account(settings, agent)]
        pending_plugin = _setup_steps(changes, home, catalog, agents, origin, roots)
        if teams and not agents:
            for entry in catalog.tools:
                stock = _targets.outlander(home, entry)
                if stock and (copy := _plugins.registered_copy(entry, stock[0], source=origin)):
                    roots.append(copy)
        if knowledge is not None:
            line = f"Turn knowledge {'on' if knowledge else 'off'}"
            changes.steps.append(Step(line, "knowledge", file.parent, partial(_set_knowledge, home, catalog, knowledge)))
        enabled = knowledge if knowledge is not None else settings.knowledge_enabled
        _knowledge_steps(changes, home, catalog.tools, settings, agents, catalog.wiki, enabled, only_changes=finishing)
        existing = _uv_tool.installed_version(uv) if uv else None
        teams_needed = teams and not enabled_teams
        expected = _newest(roots)[0] if roots else _uv_tool.plugin_version(PLUGIN_ROOT)
        command_needed = pending_plugin or existing != expected or teams_needed or bool(uv and _uv_tool.path_missing(uv))
        if command_needed or teams:
            changes.steps.append(_command_step(home, roots, changes, fallback=not agents, needed=command_needed, teams=teams))
        return changes

    _installation_steps(changes, home, catalog, settings, origin, roots, updating=updating)
    return changes


def _load_settings(home: Path, notices: list[str] | None = None) -> PersonalisationSettings:
    file = settings_path(home)
    try:
        return _settings_io.load_unchecked(home) if file.exists() else _settings_io.load_or_empty(home)
    except _settings_io.SettingsError as error:
        if notices is None:
            if isinstance(error, _settings_io.OldChannelRowsError):
                raise
            raise LifecycleError(f"Fix invalid settings in {file}: {error}") from error
        reason = " ".join(str(error).split()).split("; ", 1)[0]
        notices.append(f"skip: account folders (settings invalid: {reason})")
        return PersonalisationSettings.model_validate_json(_settings_io.EMPTY)


def _source_label(source: _plugins.Source) -> str:
    if source.checkout:
        return str(source.checkout)
    if source.location == DEFAULT_SOURCE and source.ref == "release" and not source.explicit:
        return f"{source.location} (stable for new registrations; existing targets use their registered marketplace)"
    return f"{source.location} ({'main' if source.ref == 'main' else 'stable'})"


def _update_target(home: Path, entry: CatalogTool, folder: Path, settings: PersonalisationSettings) -> _plugins.UpdateTarget:
    account = next(
        (agent.id for agent in settings.agents if agent.tool == entry.id and _targets.is_host_account(settings, agent) and same_path(_targets.account_folder(home, agent), folder)),
        None,
    )
    name = f"{account} ({folder})" if account else str(folder)
    return _plugins.UpdateTarget(tool_label(entry.id), name, click.echo)


def _failed_check(changes: Plan, target: _plugins.UpdateTarget, error: Exception) -> None:
    reason = " ".join(str(error).split())
    target.say(f"{target.label} check failed. {reason.rstrip('.')}.")
    changes.failures.append(Failure(target.label, reason))


def _install_hint(entry: CatalogTool | ToolDescriptor) -> str:
    if isinstance(entry, CatalogTool):
        tool, fallback = load_tool_descriptor(entry.id), entry.install_hint
    else:
        tool, fallback = entry, entry.install.hint
    platform = _tool_install.current_platform()
    if platform == "windows":
        return fallback
    if tool is None:
        return ""
    recipe = tool.install.macos if platform == "macos" else tool.install.linux
    if recipe.commands:
        return "\n".join(_run.display_command(command) for command in recipe.commands)
    return recipe.docs


def guardian_hint(tools: list[ToolDescriptor], ready_targets: set[str], rejected_tools: set[str]) -> list[str]:
    tools = [tool for tool in tools if "overseer" in tool.roles]
    if COMMAND_TARGET not in ready_targets or any(tool.id in ready_targets for tool in tools) or not _uv_tool.reachable():
        return []
    message = "No coding CLI that can host a Legion Guardian was found."
    candidates = [tool for tool in tools if tool.id not in rejected_tools]
    if tools and not candidates:
        return [message, "The command on PATH is not the real CLI or needs an update. Put a supported CLI first on PATH and run `legion install` again."]
    retry = "Then run `legion install` again to install the plugin."
    platform = _tool_install.current_platform()
    for tool in candidates:
        if platform == "windows" and tool.install.windows is None:
            continue
        if _tool_install.install_commands(tool.install, platform):
            return [message, f"Next: open a new terminal and run `legion tool install --tool {tool.id}` to preview.", "Add `--yes` to install the CLI.", retry]
    hints = [hint for tool in candidates if (hint := _install_hint(tool))]
    if not hints:
        return [message]
    return [message, "Next: follow the CLI install hints.", *hints, retry]


def _installation_steps(changes: Plan, home: Path, catalog: ToolsCatalog, settings: PersonalisationSettings, source: _plugins.Source, roots: list[Copy], *, updating: bool) -> None:
    dry_run = changes.dry_run
<<<<<<< HEAD
    plugin_plans: list[_plugins.Installation] = []
||||||| 48c6879d
    copies: list[Copy] = []
    plugins_may_change = False
=======
    copies: list[Copy] = []
    plugins_may_change = False
    skipped: list[str] = []
    knowledge_agents = settings.agents
>>>>>>> upstream/main
    for entry in catalog.tools:
        folders = _targets.folders(home, entry, settings)
        versions = {} if updating else {folder: _targets.installed_version(folder, entry) for folder, _ in folders}
        show_probe = updating or any(command and versions[folder] is None for folder, command in folders)
        problem = _targets.stock_problem(entry, click.echo if show_probe else None)
        if problem:
            changes.rejected_tools.add(entry.id)
            skipped.extend(filter(None, (f"skip: {entry.id} ({problem})", _install_hint(entry))))
            knowledge_agents = [agent for agent in knowledge_agents if agent.tool != entry.id or agent.command is not None]
            folders = _targets.folders(home, entry, settings, include_stock=False)
        if not problem and not updating and not any(command for _, command in folders):
            changes.notices.extend(filter(None, (f"skip: {entry.id} (not installed)", _install_hint(entry))))
        for folder, command in folders:
            target = _update_target(home, entry, folder, settings) if updating else None
            line = ""
            if not updating:
                version = versions[folder] if folder in versions else _targets.installed_version(folder, entry)
                line = f"Install legion for {entry.id} in {folder} ({version or 'not installed'})"
            try:
                if problem and command == entry.command:
                    raise LifecycleError(problem)
                if command is None:
                    message = f"{entry.id} command is missing"
                    if updating:
                        message += ". Check this account's command and retry"
                    raise LifecycleError(message)
                tool = entry.model_copy(update={"command": command})
                prepared = _plugins.installation_steps(tool, folder, source, updating=updating, target=target)
            except _run.CommandTimeoutError:
                raise
            except ERRORS as error:
                if target:
                    _failed_check(changes, target, error)
                else:
                    changes.steps.append(Step(line, entry.id, folder, partial(_removal_error, error)))
                continue
            before = prepared.existing_copy
            needs_yes = bool(prepared.commands)
            plugin_plans.append(prepared)
            progress = None
            if target:
                line = f"{'Update' if before else 'Install'} the {target.tool} plugin for {target.name}."
                progress = f"{'Updating' if before else 'Installing'} the {target.tool} plugin for {target.name}..." if needs_yes else None
            action = partial(_install_plugin, tool, folder, source, roots, dry_run=dry_run, updating=updating, prepared=prepared, target=target)
            changes.steps.append(Step(line, target.label if target else entry.id, folder, action, needs_yes=needs_yes, progress=progress))
    fallback = not changes.steps and not changes.failures
    if updating:
<<<<<<< HEAD
        _knowledge_steps(changes, home, catalog.tools, settings, settings.agents, catalog.wiki, settings.knowledge_enabled)
    _plan_command(changes, home, source, roots, plugin_plans, fallback=fallback)
||||||| 48c6879d
        _knowledge_steps(changes, home, catalog.tools, settings, settings.agents, catalog.wiki, settings.knowledge_enabled)
    _plan_command(changes, home, source, roots, copies, fallback=fallback, plugins_may_change=plugins_may_change)
=======
        _knowledge_steps(changes, home, catalog.tools, settings, knowledge_agents, catalog.wiki, settings.knowledge_enabled)
    _plan_command(changes, home, source, roots, copies, fallback=fallback, plugins_may_change=plugins_may_change)
    # Keep failed version checks visible even when the command is already current.
    changes.notices.extend(skipped)
>>>>>>> upstream/main


def _plan_command(changes: Plan, home: Path, source: _plugins.Source, roots: list[Copy], plugin_plans: list[_plugins.Installation], *, fallback: bool) -> None:
    updating = changes.name == "update"
    if fallback and source.explicit and not source.checkout:
        if updating:
            changes.notices.append("The Legion command uses the bundled copy because no coding CLI can use the selected marketplace.")
        else:
            changes.source_label = (changes.source_label or str(source.location)) + " (no available CLI for this marketplace; the command uses the bundled copy)"
    if updating:
        click.echo("Checking the installed Legion command...")
    uv = _uv_tool.find_uv()
    checkout_root = source.checkout / "plugins/legion" if source.checkout else None
    receipt = f"{checkout_root}\n{source.digest}" if checkout_root else None
    copies = [plan.existing_copy for plan in plugin_plans if plan.existing_copy]
    plugins_may_change = any(plan.commands for plan in plugin_plans)
    expected_root = checkout_root or (_newest(copies)[1] if copies else PLUGIN_ROOT)
    try:
        existing = _uv_tool.installed_version(uv, updating=updating) if uv is not None else None
        replacing = uv is None or _uv_tool.replacement_needed(_uv_tool.plugin_version(expected_root), existing, home, receipt)
        command_needed = replacing or (uv is not None and not updating and _uv_tool.path_repair_needed(uv))
    except _run.CommandTimeoutError:
        raise _run.CommandTimeoutError("Update failed while checking the installed Legion command (timed out).") from None
    if updating and uv is not None and (command_needed or plugins_may_change):
        changes.notices.extend(_uv_tool.dispatch_stop_warnings(home))
    if not updating or plugins_may_change or (command_needed and (fallback or copies)):
        step = _command_step(home, roots, changes, fallback=fallback, checkout_root=checkout_root, receipt=receipt, needed=command_needed or (updating and plugins_may_change), updating=updating)
        if updating:
            if plugins_may_change and checkout_root is None:
                step.line = "Install or refresh the Legion command from the resulting plugin version if needed."
            else:
                step.line = f"Replace the Legion command with version {_uv_tool.plugin_version(expected_root)}."
            if uv is None:
                step.line += f" {_uv_tool.UV_MISSING}"
        changes.steps.append(step)
    if not any(step.needs_yes for step in changes.steps):
        if not updating:
            changes.current_targets = {step.target for step in changes.steps}
            changes.notices.clear()
            changes.summary = "Nothing to do. Legion is already installed for the available targets."
        changes.steps.clear()
    elif updating and _stop_event.running_members(home):
        changes.notices.append(MEMBERS_KEEP_PLUGIN)


def _removal_targets(home: Path, catalog: ToolsCatalog, settings: PersonalisationSettings) -> Iterator[tuple[CatalogTool, Path, str | None, PluginPin | None]]:
    wiki_folders = set()
    if settings.knowledge_enabled:
        wiki_folders = {(agent.tool, _targets.folder_key(_targets.account_folder(home, agent))) for agent in settings.agents if _targets.is_host_account(settings, agent)}
    for entry in catalog.tools:
        for folder, command in _targets.folders(home, entry, settings):
            with_wiki = (entry.id, _targets.folder_key(folder)) in wiki_folders and not _targets.is_default_folder(home, entry, folder)
            yield entry, folder, command, catalog.wiki if with_wiki else None


def uninstall(home: Path, *, purge: bool, dry_run: bool, yes: bool) -> int:
    _uv_tool.require_no_active_dispatches(home)
    changes = Plan("purge" if purge else "uninstall", dry_run=dry_run)
    catalog = load_catalog(DEFAULT_SOURCE, "release")
    settings = _load_settings(home, changes.notices)
    with ExitStack() as stop_cleanup:
        _uninstall_steps(changes, home, catalog, settings, stop_cleanup, purge=purge)
        return apply(changes, yes=yes, errors=ERRORS).exit_code


def _uninstall_steps(changes: Plan, home: Path, catalog: ToolsCatalog, settings: PersonalisationSettings, stop_cleanup: ExitStack, *, purge: bool) -> None:
    for entry, folder, command, pin in _removal_targets(home, catalog, settings):
        if command is None:
            changes.notices.append(f"skip: {entry.id} in {folder} (no command for this folder)")
            continue
        target = entry.model_copy(update={"command": command})
        for recipe in (None, pin) if pin else (None,):
            plugin = "llm-wiki" if recipe else "legion"
            line = f"Remove {plugin} for {entry.id} in {folder}"
            label = f"{entry.id} knowledge" if recipe else entry.id
            action: Callable[[Say], str]
            try:
                arguments = _plugins.removal_steps(target, folder, recipe)
            except ERRORS as error:
                action = partial(_removal_error, error)
            else:
                if not arguments:
                    changes.notices.append(f"skip: {plugin} for {entry.id} in {folder} (already done)")
                    continue
                action = partial(_remove_from, target, folder, arguments, changes.dry_run)
            changes.steps.append(Step(line, label, folder, action))

    legion = home / ".legion"
    hub = purge and os.path.lexists(legion / "knowledge")
    folders = _purge_folders(home, keep_hub=hub) if purge else []
    path_lines = _user_path.remove(home, purge, dry_run=True)
    uv_preview = _uv_tool.uninstall(home, dry_run=True)
    if not (changes.steps or folders or hub or path_lines or uv_preview):
        changes.notices.append(f"skip: {changes.name} (already done)")
        return

    stopped = bool(uv_preview) or owner_path_safe(_stop_event.stop_path(home), home)
    if stopped:

        def stop(_say: Say) -> str:
            if changes.dry_run:
                return "previewed"
            _uv_tool.stop_running(home, removing=True)
            stop_cleanup.callback(_stop_event.clear_stop, home)
            return "stopped"

        changes.steps.insert(0, Step("Waiting for running Legion sessions to exit...", "sessions", home, stop, stop_on_failure=True))

    preview = [*path_lines, *uv_preview.lines[1:]] if uv_preview else path_lines
    if folders or hub:
        preview.append(f"Remove folder: {legion}")
    if hub:
        preview.append("Asked separately: the knowledge hub in ~/.legion/knowledge")
    line = "\n  ".join(preview) or "Finish uninstall"
    changes.steps.append(Step(line, COMMAND_TARGET, home, partial(_removal_handover, home, hub, stopped, stop_cleanup, purge=purge, dry_run=changes.dry_run)))


def _removal_error(error: Exception, _say: Say) -> str:
    raise error


def _remove_from(entry: CatalogTool, folder: Path, arguments: list[list[str]], dry_run: bool, say: Say) -> str:
    for command in arguments:
        _plugins.run_step(entry, command, folder, dry_run, say)
    return "previewed" if dry_run else "removed"


def _removal_handover(home: Path, hub: bool, stopped: bool, stop_cleanup: ExitStack, say: Say, *, purge: bool, dry_run: bool) -> str | StepResult:
    if dry_run:
        return "previewed"
    if purge and owner_path_safe(settings_path(home), home):
        for channel in _load_settings(home, []).channels:
            if channel.kind == "teams":
                say(f"Removing the Teams vault entry for {channel.id}")
                warning = _teams.delete_registered_secret(home, channel.id)
                if warning:
                    say(warning)
    for line in _user_path.remove(home, purge):
        say(line)
    with_knowledge = False
    if hub:
        with suppress(click.Abort):
            with_knowledge = click.confirm("Also delete the knowledge hub in ~/.legion/knowledge? [y/N]", default=False, prompt_suffix=" ", show_default=False)
    if with_knowledge:
        lines: list[str] = []
        _knowledge_hub.purge(home, lines)
        for line in lines:
            say(line)
    remaining = _purge_folders(home, keep_hub=hub and not with_knowledge) if purge else []
    result = _uv_tool.uninstall(home, stopped=stopped, purge=remaining, progress=say)
    if result is None:
        return "already done"
    stop_cleanup.pop_all()  # The uv handover owns the stop file now.
    return StepResult("removal scheduled" if result.state == "scheduled" else "removed", result.lines[-1])


def _purge_folders(home: Path, *, keep_hub: bool) -> list[Path]:
    legion = home / ".legion"
    if not os.path.lexists(legion):
        return []
    # Handover removes a linked Legion folder as a link.
    if is_reparse(legion) or not keep_hub:
        return [legion]
    return [child for child in legion.iterdir() if child.name != "knowledge"]


def _install_plugin(
    entry: CatalogTool,
    folder: Path,
    source: _plugins.Source,
    roots: list[Copy],
    say: Say,
    *,
    dry_run: bool = False,
    updating: bool = False,
    prepared: _plugins.Installation | None = None,
    target: _plugins.UpdateTarget | None = None,
) -> str:
    copy, result = _plugins.install(entry, folder, source, dry_run, say, updating=updating, prepared=prepared, target=target)
    if copy:
        roots.append(copy)
    return result


def _newest(roots: list[Copy]) -> Copy:
    return max(roots, key=cmp_to_key(lambda left, right: compare_versions(left[0], right[0])))


def _command_step(
    home: Path,
    roots: list[Copy],
    changes: Plan,
    *,
    fallback: bool,
    checkout_root: Path | None = None,
    receipt: str | None = None,
    needed: bool = True,
    updating: bool = False,
    teams: bool = False,
) -> Step:
    line = "Refresh the legion command with uv"
    if teams:
        line += " with the Teams extra"
    line += " (running Legion sessions end before replacement)"
    if not updating:
        line += " and put uv's tool folder on your PATH if needed"
    if _uv_tool.find_uv() is None:
        line += ". " + _uv_tool.UV_MISSING

    def run(say: Say) -> str | StepResult:
        if not (roots or fallback or changes.dry_run):
            return StepResult("skipped (no successful plugin copy)", ready=False)
        root = checkout_root or (_newest(roots)[1] if roots else PLUGIN_ROOT)
        version = _uv_tool.plugin_version(root)
        outcome = _uv_tool.install(root, home, dry_run=changes.dry_run, update_shell=not updating, updating=updating, progress=say, receipt=receipt, teams=teams)
        if outcome.state in ("previewed", "already done"):
            if not updating:
                for line in outcome.lines:
                    say(line)
            return outcome.state
        result = outcome.state
        if updating and result == "not on PATH":
            say(outcome.lines[-1])
        if result == "scheduled" and not updating:
            result = f"replacement scheduled. See {home / _uv_tool.HANDOVER_LOG}."
        elif result == "installed":
            result = f"installed ({version})"
        return StepResult(result, outcome.lines[-1], ready=outcome.state not in ("scheduled", "not on PATH"))

    return Step(line, COMMAND_TARGET, home, run, needs_yes=needed)


def add_account(home: Path, tool_id: str, account: str | None, worker: str, *, yes: bool, source: str | None, legion: str = "legion", approval: str | None = None) -> int:
    errors = (*SETUP_ERRORS, WorkerError, DispatchError, ValueError)
    options = f" --source {_generated.owner_shell_literal(source)}" if source is not None else ""

    def operand(value: str) -> str:
        return value if re.fullmatch(NAME_PATTERN, value) else _generated.owner_shell_literal(value)

    destination, alias = parse_worker(worker)
    placement_flag = ""
    if alias is not None:
        placement_flag = f" --remote {operand(alias)}"
    elif destination == "container":
        placement_flag = f" --container {container_name(worker) or 'default'}"

    def add_command(account_id: str | None) -> str:
        selected_id = f" {operand(account_id)}" if account_id is not None else ""
        return f"{legion} account add {operand(tool_id)}{selected_id}{placement_flag}{options}"

    retry = add_command(account)
    changes = Plan("add")
    binding: list[str] = []
    try:
        with saved_path():
            tool = _accounts.get_tool(tool_id)
            if alias is None and (reason := placement_refusal(tool, destination)):
                raise LifecycleError(reason)
            settings = _settings_io.load_or_empty(home)
            if alias is not None:
                if source is not None:
                    raise WorkerError("SSH workers install Legion from the release or main archive.")
                if not yes:
                    click.echo(f"Checking SSH worker {alias}...")
                existing = _accounts.ssh_add_target(settings, account, tool.id, alias)
                target = _deploy.inspect(home, settings, alias, [tool.id], account_tool=tool.id)
                account = _accounts.remote_add_plan(home, settings, tool, account, existing, target, changes, binding)
                if changes.steps:
                    changes.summary = f"Ready to sign in: {legion} account signin {account}"
                retry = add_command(account)
                return _apply_account_plan(changes, retry, binding, yes=yes, approval=approval, errors=errors, remote=True)
            account = account or _accounts.next_id(home, settings, tool_id)
            agent = _accounts.profile_request(home, settings, tool_id, account, worker if destination == "container" else None)
            binding.append(agent.model_dump_json())
            _profile_add_steps(changes, home, settings, tool, agent, source)
            if changes.summary and changes.summary.startswith("Sign in: legion "):
                changes.summary = changes.summary.replace("Sign in: legion ", f"Sign in: {legion} ", 1)
            _notes_step(changes, home)
            code = _apply_account_plan(changes, add_command(account), binding, yes=yes, approval=approval, errors=errors)
    except _accounts.OccupiedContainerFolderError as error:
        click.echo(str(error), err=True)
        retry = add_command(None)
        code = 1
    except _accounts.RemoteProvisionError as error:
        click.echo(" ".join(str(error).split()), err=True)
        click.echo(f"Retry: {retry}", err=True)
        return 1
    except errors as error:
        click.echo(" ".join(str(error).split()), err=True)
        code = 1
    if code and alias is None:
        click.echo(f"Retry: {retry}", err=True)
    return code


def remote_deploy(home: Path, alias: str, tools: list[str], ref: str, *, yes: bool, legion: str, approval: str | None) -> int:
    errors = (*ERRORS, DispatchError, WorkerError, ValueError)
    try:
        target = _deploy.inspect(home, _settings_io.load_or_empty(home), alias, tools, ref)
        version = target.before.version or "unavailable"
        protocol = target.protocol if target.protocol is not None else "unavailable"
        changes = Plan("deploy", notices=[f"Prepare SSH worker {alias} ({target.probe.system}, Legion {version}, protocol {protocol})."])
        changes.notices.extend(_setup.PREPARATION_NOTICES)

        def prepare(say: Say) -> StepResult:
            with target.locked(home, tools):
                after = target.prepare(home, say)
            return StepResult("verified", target.summary(after))

        changes.steps.append(Step(target.line(), alias, home, prepare))
        tool_flags = "".join(f" --tool {tool}" for tool in sorted(set(tools)))
        ref_flag = " --ref main" if ref == "main" else ""
        return _apply_account_plan(changes, f"{legion} remote deploy {alias}{tool_flags}{ref_flag}", target.binding(), yes=yes, approval=approval, errors=errors, remote=True)
    except errors as error:
        click.echo(" ".join(str(error).split()), err=True)
        return 1


def _apply_account_plan(changes: Plan, apply_command: str, binding: list[str], *, yes: bool, approval: str | None, errors: tuple[type[Exception], ...], remote: bool = False) -> int:
    lines = [step.line for step in changes.steps]
    fingerprint = hashlib.sha256(json.dumps([apply_command, *binding, *changes.notices, *lines]).encode()).hexdigest()
    if remote:
        return _apply_remote_plan(changes, f"{apply_command} --approval {fingerprint} --yes", yes=yes, changed=approval is not None and approval != fingerprint)
    if changes.steps:
        changes.notices.append(f"Apply with: {apply_command} --approval {fingerprint} --yes")
    if approval is not None and approval != fingerprint:
        click.echo("The add plan changed. Review the current plan before applying.", err=True)
        for line in [*changes.notices, *lines]:
            click.echo(line)
        return 1
    for step in changes.steps:
        step.needs_yes = True
        step.stop_on_failure = True
    return apply(changes, yes=yes, errors=errors).exit_code


def _apply_remote_plan(changes: Plan, command: str, *, yes: bool, changed: bool) -> int:
    step = next(iter(changes.steps), None)
    if step is None:
        if changes.summary:
            click.echo(changes.summary)
        return 0
    if changed:
        click.echo(f"The {changes.name} plan changed. Review the current plan before applying.", err=True)
        click.echo("Read-only preview. Nothing changed.")
    if changed or not yes:
        for line in changes.notices:
            click.echo(line)
        if not changed:
            click.echo("Legion will run these steps over SSH if you answer yes.")
        for number, line in enumerate(step.line.splitlines(), 1):
            click.echo(f"{number}. {line}")
        if changed:
            click.echo(f"Apply with: {command}")
            return 1
        if not _approved():
            click.echo("Plan left unapplied. Nothing changed.")
            click.echo(f"Apply with: {command}")
            return 0
    elif changes.name == "add" and _setup.DISPATCH_PAUSE_NOTICE in changes.notices:
        click.echo(_setup.DISPATCH_PAUSE_NOTICE)
    outcome = step.run(click.echo)
    if isinstance(outcome, StepResult):
        click.echo(outcome.summary)
    if changes.summary:
        click.echo()
        click.echo(changes.summary)
    return 0


def _provision_container(prerequisites: list[_container.Prerequisite], _say: Say) -> str:
    for prerequisite in prerequisites:
        if prerequisite.owner_only:
            raise SecurityError(prerequisite.hint)
    _container.apply_prerequisites(prerequisites)
    return "verified"


def _profile_add_steps(changes: Plan, home: Path, settings: PersonalisationSettings, tool: ToolDescriptor, agent: Agent, source: str | None) -> None:
    account = agent.id
    existing = next((row for row in settings.agents if row.id == account), None)
    is_container = resolve_worker(settings, agent.worker).kind == "container"
    folder = _targets.account_folder(home, agent)
    name = container_name(agent.worker)
    container_location = f"in container environment {name}" if name is not None else "in a local container"
    where = container_location if is_container else "on this machine"
    changes.notices.append(f"Add {tool.id.capitalize()} account {account} {where}.")
    file = settings_path(home)
    location = where if file.is_file() else f"{where} in {file}"
    changes.summary = f"Sign in: legion account signin {account}"

    def record_account(before_record: Callable[[], None], _say: Say, *, after_record: Callable[[], None] | None = None) -> str:
        _accounts.record_profile(home, agent, existing, before_record, after_record=after_record)
        return "created" if existing is None else "ready"

    if is_container:
        container_folder(home, agent, settings)
        prerequisites = _container.container_prerequisites()
        _container.check_profile_access(folder)
        if prerequisites:
            changes.steps.append(Step("Verify container prerequisites and apply the listed steps.", "container prerequisites", home, partial(_provision_container, prerequisites)))
            changes.notices.extend(prerequisite.hint for prerequisite in prerequisites)
        profile = account_profile(home, folder, tool, worker=True)
        if existing is None or not folder.is_dir() or (profile is not None and not profile.path.is_file()):
            prefix = f"Record {account} {location}. " if existing is None else ""
            edits, _ = profile.changes("preview") if profile is not None else ([], [])
            action = " and ".join([f"{prefix}Create dedicated account folder {folder}", *edits])

            def check_container() -> None:
                if not prerequisites:
                    # Verify that tools present at preview are still usable before recording the profile.
                    _container.apply_prerequisites(prerequisites)
                _container.check_profile_access(_container.container_profile_folder(home, agent))

            def prepare_container() -> None:
                _container.prepare_container_profile(home, agent)

            changes.steps.append(Step(action, account, folder, partial(record_account, check_container, after_record=prepare_container)))
    else:
        origin = _plugins.Source.resolve(source or DEFAULT_SOURCE, "release", source is not None)
        catalog = load_catalog(origin.checkout or origin.location, origin.ref)
        entry = catalog_tool(catalog, tool.id)
        if _targets.is_default_folder(home, entry, folder) or any(
            other.id != account and resolve_worker(settings, other.worker).kind != "ssh" and same_path(resolve_directory(folder), resolve_directory(_targets.account_folder(home, other)))
            for other in settings.agents
        ):
            raise LifecycleError(f"account {account} shares {folder}; choose an account with a dedicated folder.")
        prepare = None
        if existing is None or not folder.is_dir():

            def prepare_local() -> None:
                _launchers.target(agent, tool, home)
                folder.mkdir(parents=True, exist_ok=True)

            action = f"Create account folder {folder}" + (f" and record {account} {location}" if existing is None else "") + "."
            prepare = Step(action, account, folder, partial(record_account, prepare_local))
        changes.steps.extend(_profile_steps(home, agent, entry, origin, [], offer_install=True, needs_plugin=_profile_plugin_copy(home, agent, entry, origin) is None, prepare=prepare))
        _knowledge_steps(changes, home, catalog.tools, settings, [agent], catalog.wiki, settings.knowledge_enabled, only_changes=True, include_hub=False)

    if not changes.steps:
        changes.notices.append(f"skip: account {account} (already done)")
    else:
        first = changes.steps[0]
        run = first.run

        def recheck(say: Say) -> str | StepResult:
            _accounts.check_profile(home, agent, existing)
            return run(say)

        first.run = recheck


def _notes_step(changes: Plan, home: Path) -> None:
    file = settings_path(home)
    notes = file.with_name("notes.md")
    if not notes.is_file():
        changes.steps.append(Step(f"Create notes in {notes}", "notes", file.parent, partial(_initialize_notes, home, notes), needs_yes=False))


def _initialize_settings(home: Path, say: Say) -> str:
    with _settings_io.writer(home, require_existing=False):
        if settings_path(home).is_file():
            say("skip: settings (already done)")
            return "already done"
        _settings_io.save_locked(home, _settings_io.load_or_empty(home))
    return "created"


def _initialize_notes(home: Path, notes: Path, say: Say) -> str:
    with _settings_io.writer(home):
        if notes.is_file():
            say("skip: notes (already done)")
            return "already done"
        _generated.write_generated(notes, NOTES_TEMPLATE.read_text(encoding="utf-8-sig"), executable=False)
    return "created"


def _install_cli(home: Path, entry: CatalogTool, say: Say) -> str:
    installer = _tool_install.ToolInstaller(home, _tool_install.current_platform(), True, say)
    if installer.install(entry.id) != 0:
        raise LifecycleError(f"{entry.id} install failed")
    _add_saved_folders()
    if _targets.account_command(home, entry, None) is None:
        raise LifecycleError(f"open a new terminal, then repeat setup for {entry.id}")
    return "available"


def _setup_steps(
    changes: Plan,
    home: Path,
    catalog: ToolsCatalog,
    agents: list[Agent],
    source: _plugins.Source,
    roots: list[Copy],
) -> bool:
    file = settings_path(home)
    if not file.is_file():
        changes.steps.append(Step(f"Create settings in {file}", "settings", file.parent, partial(_initialize_settings, home)))
    _notes_step(changes, home)

    missing_tools: set[str] = set()
    pending_plugin = False
    seen: set[tuple[str, str]] = set()
    for agent in agents:
        entry = catalog_tool(catalog, agent.tool)
        key = agent.tool, _targets.folder_key(_targets.account_folder(home, agent))
        if key in seen:
            continue
        seen.add(key)
        copy = _profile_plugin_copy(home, agent, entry, source)
        if copy is not None:
            roots.append(copy)
        steps = _profile_steps(home, agent, entry, source, roots, offer_install=entry.id not in missing_tools, needs_plugin=copy is None, notices=changes.notices)
        if steps and steps[0].target == entry.id:
            missing_tools.add(entry.id)
        pending_plugin |= copy is None
        changes.steps.extend(steps)
    return pending_plugin


def _profile_plugin_copy(home: Path, agent: Agent, entry: CatalogTool, source: _plugins.Source) -> Copy | None:
    command = _targets.account_command(home, entry, agent.command)
    if command is None:
        return None
    try:
        return _plugins.registered_copy(entry.model_copy(update={"command": command}), _targets.account_folder(home, agent), source=source)
    except ERRORS:
        return None  # The account step reports the listing failure during apply.


def _profile_steps(
    home: Path,
    agent: Agent,
    entry: CatalogTool,
    source: _plugins.Source,
    roots: list[Copy],
    *,
    offer_install: bool,
    needs_plugin: bool,
    notices: list[str] | None = None,
    prepare: Step | None = None,
) -> list[Step]:
    folder = _targets.account_folder(home, agent)
    command = _targets.account_command(home, entry, agent.command)
    steps: list[Step] = []
    if command is None and agent.command is None and offer_install:
        hints = ", ".join(_tool_install.install_hints(entry.id, _tool_install.current_platform()))
        steps.append(Step(f"Install {entry.id} ({hints})", entry.id, home, partial(_install_cli, home, entry)))
    if prepare is not None:
        steps.append(prepare)
    tool = _accounts.get_tool(agent.tool)
    profile = account_profile(home, folder, tool)
    actions = [f"Install legion for {entry.id} in {folder}"] if needs_plugin else []
    if profile is not None:
        pending, _ = profile.changes("preview")
        actions.extend(pending)
    if actions:
        action = partial(_setup_account, home, agent, entry, profile, source, roots, needs_plugin)
        steps.append(Step(" and ".join(actions), agent.id, folder, action))
    elif notices is not None:
        notices.extend(f"skip: {key} in {folder} (already done)" for key in tool.account_settings or {})
    return steps


def _setup_account(
    home: Path,
    agent: Agent,
    entry: CatalogTool,
    profile: Profile | None,
    source: _plugins.Source,
    roots: list[Copy],
    needs_plugin: bool,
    say: Say,
) -> str:
    folder = _targets.account_folder(home, agent)
    command = _targets.account_command(home, entry, agent.command)
    if command is None:
        raise LifecycleError(f"{entry.id} command is missing; install it or repair the configured command.")
    if profile is not None:
        _, notices = profile.changes("apply")
        for notice in notices:
            say(f"skip: {notice} (already done)")
    entry = entry.model_copy(update={"command": command})
    copy = _plugins.registered_copy(entry, folder, source=source)
    if copy:
        roots.append(copy)
        say(f"skip: legion in {folder} (already done)")
        return "already done"
    if not needs_plugin:
        raise LifecycleError(f"Legion in {folder} changed; preview the command again.")
    return _install_plugin(entry, folder, source, roots, say)


def _set_knowledge(home: Path, catalog: ToolsCatalog, choice: bool, say: Say) -> str:
    with _settings_io.writer(home, require_existing=False):
        settings = _settings_io.load_or_empty(home)
        if settings.knowledge_enabled == choice:
            say(f"skip: knowledge {'enabled' if choice else 'declined'} (already done)")
            return "already done"
        if not choice and settings.knowledge_enabled:
            for entry, folder, command, pin in _removal_targets(home, catalog, settings):
                if pin is None:
                    continue
                if command is None:
                    say(f"skip: knowledge: {entry.id} in {folder} (no command for this folder)")
                    continue
                target = entry.model_copy(update={"command": command})
                _remove_from(target, folder, _plugins.removal_steps(target, folder, pin), False, say)
        settings.knowledge_enabled = choice
        _settings_io.save_locked(home, settings)
    return "enabled" if choice else "declined"


def _with_knowledge(home: Path, run: Callable[[], str], say: Say) -> str:
    with _settings_io.writer(home, require_existing=False):
        if not _settings_io.load_or_empty(home).knowledge_enabled:
            say("skip: knowledge (off)")
            return "off"
        return run()


def _initialize_hub(home: Path, updating: bool, say: Say) -> str:
    def initialize() -> str:
        lines: list[str] = []
        try:
            return "ready" if _knowledge_hub.initialize(home, lines) else "already done"
        except _knowledge_hub.KnowledgeGitError as error:
            if not updating:
                raise
            raise LifecycleError(f"git {error.operation} exited with code {error.exit_code}. Check Git in the knowledge hub, then run legion update again") from None
        finally:
            for line in lines:
                say(line)

    return _with_knowledge(home, initialize, say)


def _knowledge_steps(
    changes: Plan,
    home: Path,
    entries: list[CatalogTool],
    settings: PersonalisationSettings,
    agents: list[Agent],
    pin: PluginPin | None,
    enabled: bool | None,
    *,
    only_changes: bool = False,
    include_hub: bool = True,
) -> None:
    if not enabled or pin is None:
        return

    updating = changes.name == "update"
    if include_hub:
        folder = home / ".legion/knowledge"
        if updating:
            click.echo("Checking the knowledge hub...")
            prepare_hub = _knowledge_hub.needs_initialization(home)
        else:
            prepare_hub = not changes.dry_run and (not only_changes or _knowledge_hub.hub_status(home) != "ready")
        if prepare_hub:
            action = partial(_initialize_hub, home, updating)
            changes.steps.append(Step(f"Prepare the knowledge hub in {folder}", "knowledge hub", folder, action, needs_yes=updating, progress="Preparing the knowledge hub...", loads_skills=False))

    by_tool = {entry.id: entry for entry in entries}
    seen: set[tuple[str, str]] = set()
    for agent in (agent for agent in agents if _targets.is_host_account(settings, agent)):
        entry = by_tool.get(agent.tool)
        if entry is None:
            if updating:
                target = f"{agent.id} knowledge"
                reason = f"The selected catalog does not list {agent.tool}."
                click.echo(f"{target} check failed. {reason}")
                changes.failures.append(Failure(target, reason))
            continue
        folder = _targets.account_folder(home, agent)
        key = agent.tool, _targets.folder_key(folder)
        if key not in seen and not _targets.is_default_folder(home, entry, folder):
            seen.add(key)
            update_target = _plugins.UpdateTarget(_update_target(home, entry, folder, settings).tool, f"{agent.id} knowledge in {folder}", click.echo) if updating else None
            prepared = None
            if update_target:
                prepared = _plan_wiki_update(changes, home, agent, entry, folder, pin, update_target)
                if prepared is None or not prepared.commands:
                    continue
            elif only_changes:
                command = _targets.account_command(home, entry, agent.command)
                if command is not None and not _wiki_needs_install(changes, entry.model_copy(update={"command": command}), folder, pin):
                    continue
            action = partial(_install_wiki, home, agent, entry, folder, pin, dry_run=changes.dry_run, target=update_target, prepared=prepared)
            line = f"Ensure llm-wiki for {agent.id} in {folder}"
            changes.steps.append(Step(line, f"{agent.id} knowledge", folder, action, progress=f"Installing llm-wiki for {agent.id} in {folder}..."))


def _install_wiki(
    home: Path,
    agent: Agent,
    entry: CatalogTool,
    folder: Path,
    pin: PluginPin,
    say: Say,
    *,
    dry_run: bool,
    target: _plugins.UpdateTarget | None,
    prepared: _plugins.Installation | None,
) -> str:
    def ensure() -> str:
        command = _targets.account_command(home, entry, agent.command)
        if command is None:
            raise LifecycleError(f"{entry.id} command is missing")
        tool = entry.model_copy(update={"command": command})
        return _plugins.install(tool, folder, _plugins.Source(pin.source, pin.tag), dry_run, say, pin=pin, target=target, prepared=prepared)[1]

    return ensure() if dry_run else _with_knowledge(home, ensure, say)


def _plan_wiki_update(changes: Plan, home: Path, agent: Agent, entry: CatalogTool, folder: Path, pin: PluginPin, target: _plugins.UpdateTarget) -> _plugins.Installation | None:
    try:
        command = _targets.account_command(home, entry, agent.command)
        if command is None:
            raise LifecycleError("the tool command is missing. Check this account's command and retry")
        tool = entry.model_copy(update={"command": command})
        return _plugins.installation_steps(tool, folder, _plugins.Source(pin.source, pin.tag), pin=pin, target=target)
    except _run.CommandTimeoutError:
        raise
    except ERRORS as error:
        _failed_check(changes, target, error)
        return None


def _wiki_needs_install(changes: Plan, entry: CatalogTool, folder: Path, pin: PluginPin) -> bool:
    try:
        prepared = _plugins.installation_steps(entry, folder, _plugins.Source(pin.source, pin.tag), pin=pin)
    except _plugins.PluginError:
        # A broken Legion copy can also break the wiki listing.
        if changes.name == "setup" and any(step.needs_yes and same_path(step.folder, folder) for step in changes.steps):
            return False
        raise
    return bool(prepared.commands)


def first_run(home: Path, *, setup_completed: bool = False) -> None:
    stamp = home / ".legion/version"
    if not run_folder(home).is_dir() and not stamp.exists():
        return
    try:
        version = _uv_tool.plugin_version(PLUGIN_ROOT)
        if not owner_path_safe(stamp, home):
            raise LifecycleError(f"version stamp path contains a link: {stamp}")
        if stamp.is_file() and stamp.read_text(encoding="utf-8").strip() == version:
            return
        with saved_path():
            if not setup_completed and settings_path(home).is_file():
                changes = plan(home, "setup", finishing=True)
                pending = [step for step in changes.steps if step.needs_yes]
                changes.steps = [step for step in changes.steps if not step.needs_yes]
                changes.notices.clear()
                changes.name = "finish"
                changes.source_label = None
                result = apply(changes, yes=True, errors=SETUP_ERRORS) if changes.steps else None
                if pending:
                    if not changes.steps:
                        click.echo("Finish plan:")
                        for step in pending:
                            click.echo(f"  {step.line}")
                    click.echo(NEEDS_SETUP)
                if result and result.failures:
                    for failure in result.failures:
                        click.echo(f"First-run check: {failure.target}: {failure.reason}", err=True)
                    return
            _generated.write_generated(stamp, version + "\n", executable=False)
    except _settings_io.OldChannelRowsError:
        return
    except SETUP_ERRORS as error:
        if setup_completed:
            raise
        click.echo(f"First-run check: {' '.join(str(error).split())}", err=True)
