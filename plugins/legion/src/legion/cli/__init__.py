import io
import json
import math
import os
import re
import sys
from collections.abc import Callable
from contextlib import nullcontext
from pathlib import Path
from typing import (
    Any,
    Literal,
    Optional,
    TYPE_CHECKING,
)

import click

from legion.core import _home, _plugin
from legion.core._exchange_archive import EXCHANGE_TOOLS
from legion.core._plugin import DEFAULT_SOURCE
from legion.mcp._bridge import (
    MEMBER_BRIDGE_REFUSAL,
    JsonObject,
    assign,
    parse_path,
)

if TYPE_CHECKING:
    from pydantic import BaseModel


def _show_version(context: click.Context, _parameter: click.Parameter, value: bool) -> None:
    if not value:
        return
    from legion.core._settings_models import PluginManifest

    manifest = PluginManifest.model_validate_json((_plugin.PLUGIN_ROOT / "plugin.json").read_text(encoding="utf-8"))
    click.echo(f"{context.find_root().info_name} {manifest.version}")
    context.exit()


# A member reaches no Legion tool, so every command is refused for it except these: the turn-end
# hook, the runner Legion starts for the member, `mcp` (it refuses with its own JSON and stdio answers)
# and `check`, which the member skill tells a member to run for `legion check push`.
_MEMBER_COMMANDS = {"_turn-end", "_dispatch-run", "mcp", "check"}


# Flags before any verb (`legion --no-channel`) belong to the Python overseer launch.
class _LegionGroup(click.Group):
    def parse_args(self, ctx: click.Context, args: list[str]) -> list[str]:
        ctx.meta["words"] = list(args)
        return super().parse_args(ctx, args)

    def resolve_command(self, ctx: click.Context, args: list[str]) -> tuple[Optional[str], Optional[click.Command], list[str]]:
        if args and args[0].startswith("-"):
            return "", _launch_command(""), args
        return super().resolve_command(ctx, args)


@click.group(cls=_LegionGroup, invoke_without_command=True, context_settings={"ignore_unknown_options": True}, help="Legion commands")
@click.option("--version", is_flag=True, is_eager=True, expose_value=False, callback=_show_version, help="Show the version and exit.")
@click.option("--home", type=click.Path(path_type=Path), help="Use this folder as the parent of .legion.")
@click.pass_context
def main(context: click.Context, home: Optional[Path]) -> None:
    # A pipe on Windows defaults to the ANSI code page; messages carry any text.
    for stream in (sys.stdout, sys.stderr):
        if isinstance(stream, io.TextIOWrapper):
            stream.reconfigure(encoding="utf-8")
    command = context.invoked_subcommand
    if _is_member() and command not in _MEMBER_COMMANDS:
        _refuse_member(context)
    # These commands select the home after Click has parsed the subcommand or its JSON flag.
    if command in {"mcp", "status", "limits", "goals", "backlog", "update", "container", "channel", "account"}:
        context.obj = home
        return
    _select_home(context, home)
    if command is None:
        _report_overseer(context, Path.cwd())


def _is_member() -> bool:
    from legion.core._run import is_member

    return is_member(os.environ)


def _refuse_member(context: click.Context) -> None:
    message = "Legion members cannot run legion commands"
    if "--json" in context.meta["words"]:
        from legion.cli._answer import exit_with_error

        exit_with_error(context, message)
    raise click.ClickException(message)


def _select_home(context: click.Context, home: Path | None, *, as_json: bool = False) -> None:
    try:
        selected_home = _resolve_home(home)
    except click.ClickException as error:
        if not as_json:
            raise
        from legion.cli._answer import exit_with_error

        exit_with_error(context, error.format_message())
    context.obj = selected_home if home is not None else None
    context.meta["session_home"] = selected_home


def _resolve_home(home: Path | None) -> Path | None:
    path = _home.selected_home(home)
    if path is None:
        return None
    source = "--home" if home is not None else "LEGION_HOME"
    checked = path
    if not _home.same_path(path, path.parent / ".legion"):
        try:
            checked = _home.resolve_directory(path)
        except (OSError, RuntimeError):
            return path
    if _home.same_path(checked, checked.parent / ".legion") and ((checked / "configuration").is_dir() or _home.footprint_index(checked.parent).is_file()):
        raise click.ClickException(f'{source} points to the .legion folder "{checked}". Use its parent "{checked.parent}" instead.')
    return path


def _report_overseer(
    context: click.Context,
    repo: Path,
    *,
    account: Optional[str] = None,
    guardian: str | None = None,
    tool: Optional[str] = None,
    channels: tuple[str, ...] = (),
    no_channel: bool = False,
    arguments: tuple[str, ...] = (),
    pick: bool = False,
    pair: str | None = None,
    kind: str | None = None,
) -> None:
    from legion.services.accounts._accounts import AccountError
    from legion.services.accounts._launchers import LauncherError
    from legion.services.channels import _overseer
    from legion.services.channels._channel import ChannelError
    from legion.services.repository._repository import RepositoryError
    from legion.core._settings_io import SettingsError

    from legion.services.lifecycle._lifecycle import first_run

    # Validate pairing options before first-run setup can write anything.
    if pair is None and kind is None:
        first_run(_home.legion_home(context.obj))
    try:
        context.exit(
            _overseer.run(
                repo, _home.legion_home(context.obj), account=account, guardian=guardian, tool=tool, channels=channels, no_channel=no_channel, arguments=arguments, pick=pick, pair=pair, kind=kind
            )
        )
    except (AccountError, ChannelError, LauncherError, RepositoryError, SettingsError, _overseer.OverseerError, OSError, ValueError) as error:
        click.echo(" ".join(str(error).split()), err=True)
        context.exit(1)


def _launch_command(verb: str) -> click.Command:
    @click.command(verb, help="Choose which account leads the overseer" if verb else "Start the overseer")
    @click.option("--account")
    @click.option("--guardian", help="Choose an existing Guardian for the repository.")
    @click.option("--tool")
    @click.option("--channel", "channels", multiple=True, help="Use this Guardian's channel.")
    @click.option("--no-channel", is_flag=True, help="Launch in the console only.")
    @click.option("--repo", type=click.Path(path_type=Path))
    @click.option("--argument", "arguments", multiple=True, help="A literal tool argument; repeat for each word (use --argument=--flag for flags).")
    @click.pass_context
    def launch(
        context: click.Context,
        account: Optional[str],
        guardian: str | None,
        tool: Optional[str],
        channels: tuple[str, ...],
        no_channel: bool,
        repo: Optional[Path],
        arguments: tuple[str, ...],
        pair: str | None = None,
        kind: str | None = None,
    ) -> None:
        _report_overseer(
            context, repo=repo or Path.cwd(), account=account, guardian=guardian, tool=tool, channels=channels, no_channel=no_channel, arguments=arguments, pick=verb == "pick", pair=pair, kind=kind
        )

    if not verb:
        click.option("--pair", help="Pair a channel in a terminal with its Guardian stopped.")(launch)
        click.option("--kind", help="Choose a channel kind from its descriptor, including telegram (default, opens Claude) and teams (pairs or repairs in the console).")(launch)
    return launch


@main.command("validate", help="Check home settings, Guardians and this repository's project file")
@click.pass_context
def validate(context: click.Context) -> None:
    from legion.core import _validate
    from legion.core._settings_models import PersonalisationSettings
    from legion.services.repository import _repository
    from legion.services.status import channel_token_warnings

    home = _home.legion_home(context.meta["session_home"])
    issues = _validate.validate("personalisation", _home.settings_path(home))
    issues.extend(_validate.guardian_issues(home))
    issues.extend(_validate.channel_guardian_issues(home))
    try:
        repo = _repository.code_root(Path.cwd())
    except (_repository.RepositoryError, FileNotFoundError):
        pass
    else:
        project = repo / _repository.PROJECT_FILE
        if project.exists():
            issues.extend(_validate.validate("project", project))
    try:
        settings = PersonalisationSettings.model_validate_json(_validate.read_text(_home.settings_path(home)))
    except (OSError, ValueError):
        settings = None
    for issue in [*issues, *channel_token_warnings(home, settings)]:
        click.echo(issue)
    context.exit(1 if issues else 0)


@main.group("check", help="Run read-only checks")
def check() -> None:
    pass


@check.command("push", help="Check commits and an optional PR body for attribution")
@click.option("--repo", required=True, type=click.Path(exists=True, file_okay=False, path_type=Path))
@click.option("--base", required=True, help="Base commit or ref to compare with HEAD.")
@click.option("--body", type=click.Path(exists=True, dir_okay=False, path_type=Path), help="File containing the PR body.")
@click.pass_context
def check_push(context: click.Context, repo: Path, base: str, body: Path | None) -> None:
    from legion.services.repository import _push_check
    from legion.services.repository._repository import RepositoryError

    try:
        issues = _push_check.findings(repo, base, body)
    except (RepositoryError, OSError, ValueError) as error:
        raise click.ClickException(str(error)) from error
    if issues:
        for issue in issues:
            click.echo(issue)
        context.exit(1)
    click.echo("push check: ok")


@main.command("update", help="Check for updates, or update legion to the newest version of its track")
@click.option("--check", is_flag=True, help="Check for updates without installing.")
@click.option("--force", is_flag=True, help="Check again even if today's result is cached; requires --check.")
@click.option("--json", "as_json", is_flag=True, help="Print the check result as JSON. Requires --check.")
@click.option("--source", default=DEFAULT_SOURCE)
@click.option("--ref", type=click.Choice(["release", "main"]), default="release")
@click.option("--dry-run", is_flag=True)
@click.option("--yes", is_flag=True, help="Confirm the update without prompting.")
@click.pass_context
def update(context: click.Context, check: bool, force: bool, as_json: bool, source: str, ref: str, dry_run: bool, yes: bool) -> None:
    if as_json and not check:
        raise click.UsageError("--json requires --check")
    if force and not check:
        raise click.UsageError("--force requires --check")
    _select_home(context, context.obj, as_json=as_json)
    if check:
        for flag in ("yes", "dry_run", "source", "ref"):
            if context.get_parameter_source(flag) == click.core.ParameterSource.COMMANDLINE:
                raise click.UsageError(f"--{flag.replace('_', '-')} cannot be used with --check")
        from legion.cli._answer import exit_with_error, print_answer
        from legion.services.installation import _update

        click.echo("Checking the stable release...", err=as_json)
        result = _update.get_update(_plugin.PLUGIN_ROOT, context.obj, force=force)
        if result is None:
            if as_json:
                exit_with_error(context, _update.FAILURE)
            click.echo(_update.FAILURE, err=True)
            context.exit(1)
        if as_json:
            print_answer({"installed": result.installed, "available": result.available, "newer": result.newer})
            return
        if result.newer:
            click.echo("Run legion update to install the available release.")
        click.echo(f"Legion {result.installed} is installed. Stable release {result.available} is available.")
        return
    _run_lifecycle(context, "update", yes, source=source, ref=ref, dry_run=dry_run)


def _run_lifecycle(
    context: click.Context,
    intent: Literal["install", "update", "setup", "uninstall", "purge"],
    yes: bool,
    *,
    source: str = DEFAULT_SOURCE,
    ref: str = "release",
    dry_run: bool = False,
    knowledge: bool | None = None,
    teams: bool = False,
) -> None:
    from legion.core._run import bound_commands
    from legion.services.installation import _tool_install
    from legion.services.lifecycle import _lifecycle

    home = _home.legion_home(context.obj)
    from legion.core._apply import apply

    if intent in ("uninstall", "purge"):
        click.echo("Checking Legion installations...")
    commands = bound_commands(_lifecycle.COMMAND_SECONDS) if intent == "update" else nullcontext()
    errors = _lifecycle.SETUP_ERRORS if intent == "setup" else _lifecycle.ERRORS
    try:
        with _lifecycle.saved_path(), commands:
            if intent in ("uninstall", "purge"):
                context.exit(_lifecycle.uninstall(home, purge=intent == "purge", dry_run=dry_run, yes=yes))
            run_folder = _home.run_folder(home)
            setup_without_run_folder = intent == "setup" and not run_folder.is_dir()
            if intent == "setup" and not teams:
                _lifecycle.first_run(home)
            changes = _lifecycle.plan(
                home,
                intent,
                source=source,
                source_explicit=context.get_parameter_source("source") == click.core.ParameterSource.COMMANDLINE,
                ref=ref,
                dry_run=dry_run,
                knowledge=knowledge,
                teams=teams,
            )
            tools = _tool_install.load_tools() if intent == "install" and not dry_run else []
            results = apply(changes, yes=yes, errors=errors)
            code = results.exit_code
            if tools and code == 0:
                for line in _lifecycle.guardian_hint(tools, results.ready_targets, changes.rejected_tools):
                    click.echo(line)
            finish_teams_setup = teams and _lifecycle.COMMAND_TARGET in results.ready_targets and (yes or any(step.needs_yes for step in changes.steps))
            finish_plain_setup = not teams and setup_without_run_folder and not dry_run and run_folder.is_dir()
            if code == 0 and (finish_teams_setup or finish_plain_setup):
                _lifecycle.first_run(home, setup_completed=True)
    except errors as error:
        message = " ".join(str(error).split())
        if intent == "update" and not message.startswith("Update failed"):
            message = f"Update failed. {message}"
        click.echo(message, err=True)
        context.exit(1)
    except Exception as error:
        if intent != "update":
            raise
        click.echo(f"Update failed. Unexpected error ({type(error).__name__}).", err=True)
        context.exit(1)
    context.exit(code)


def _report_lines(context: click.Context, change: Callable[[], list[str]], errors: tuple[type[Exception], ...], *, as_json: bool = False) -> None:
    try:
        lines = change()
    except errors as error:
        if as_json:
            from legion.cli._answer import exit_with_error

            exit_with_error(context, str(error))
        click.echo(" ".join(str(error).split()), err=True)
        context.exit(1)
    if as_json:
        from legion.cli._answer import print_answer

        print_answer(list(lines))
        return
    for line in lines:
        click.echo(line)


@main.command("install", help="Install legion for available coding CLIs")
@click.option("--source", default=DEFAULT_SOURCE)
@click.option("--ref", type=click.Choice(["release", "main"]), default="release")
@click.option("--dry-run", is_flag=True)
@click.option("--yes", is_flag=True)
@click.pass_context
def install(context: click.Context, source: str, ref: str, dry_run: bool, yes: bool) -> None:
    _run_lifecycle(context, "install", yes, source=source, ref=ref, dry_run=dry_run)


@main.command("uninstall", help="Remove legion. Use --purge to also delete settings, notes and logins.")
@click.option("--purge", is_flag=True)
@click.option("--dry-run", is_flag=True)
@click.option("--yes", is_flag=True)
@click.pass_context
def uninstall(context: click.Context, purge: bool, dry_run: bool, yes: bool) -> None:
    _run_lifecycle(context, "purge" if purge else "uninstall", yes, dry_run=dry_run)


_MCP_USAGE = "legion mcp [TOOL] [-p PATH VALUE]... [--input FILE|-]"


@main.command("mcp", add_help_option=False, help="Serve Legion's MCP tools over stdio, or call one tool from the shell and print its JSON answer")
@click.argument("tool", required=False)
@click.option("--help", "show_help", is_flag=True, help="List the tools, or with a tool name show its description and input schema.")
@click.option("-p", "assignments", nargs=2, multiple=True, metavar="PATH VALUE", help="Set one argument, for example -p action list. Repeat for more.")
@click.option("--input", "input_source", metavar="FILE|-", help="Read all arguments as one JSON object from a file or standard input.")
@click.pass_context
def mcp_command(context: click.Context, tool: str | None, show_help: bool, assignments: tuple[tuple[str, str], ...], input_source: str | None) -> None:
    if _is_member():
        from legion.cli._answer import exit_with_error

        if not show_help and (tool is not None or assignments or input_source is not None):
            exit_with_error(context, MEMBER_BRIDGE_REFUSAL, code="refused")
        raise click.ClickException(MEMBER_BRIDGE_REFUSAL)
    import anyio

    from legion.cli._answer import emit_answer, exit_with_error

    calling = tool is not None and not show_help
    _select_home(context, context.obj, as_json=calling)
    try:
        from legion.mcp.server import call, main as serve
    except ModuleNotFoundError as error:
        if error.name != "mcp":
            raise
        message = "MCP dependencies are missing; run legion setup."
        if calling:
            exit_with_error(context, message)
        click.echo(message, err=True)
        context.exit(1)
    if show_help:
        for line in _mcp_help(context, context.obj, tool):
            click.echo(line)
        return
    if tool is None:
        if assignments or input_source is not None:
            exit_with_error(context, f"name a tool: {_MCP_USAGE}", code="usage")
        context.exit(serve(context.obj))
    if assignments and input_source is not None:
        exit_with_error(context, "use either -p or --input, not both", code="usage")

    def arguments(schema: JsonObject) -> JsonObject:
        if input_source is not None:
            return _read_input(input_source)
        result: JsonObject = {}
        for path, text in assignments:
            assign(schema, parse_path(path), text, result)
        return result

    emit_answer(context, anyio.run(call, context.obj, tool, arguments, lambda message: click.echo(message, err=True)))


def _read_input(source: str) -> JsonObject:
    try:
        data = sys.stdin.buffer.read() if source == "-" else Path(source).read_bytes()
        text = data.decode("utf-8")
    except OSError as error:
        raise ValueError(f"cannot read the input: {error}") from None
    except UnicodeDecodeError:
        raise ValueError("the input is not JSON: it must be UTF-8") from None
    try:
        value = json.loads(text)
    except ValueError as error:
        raise ValueError(f"the input is not JSON: {error}") from None
    if isinstance(value, dict):
        return value
    raise ValueError("the input must be one JSON object")


def _mcp_help(context: click.Context, home: Path | None, tool: str | None) -> list[str]:
    import anyio

    from legion.cli._answer import exit_with_error
    from legion.mcp.server import build

    tools = {item.name: item for item in anyio.run(build(home).list_tools)}
    if tool is None:
        rows = [f"  {name}  {item.description.split('. ')[0].rstrip('.')}" for name, item in tools.items() if item.description]
        return [f"Usage: {_MCP_USAGE}", "", "Without a tool, serve MCP on standard input and output. With one, print its JSON answer.", "", "Tools:", *rows]
    if tool not in tools:
        exit_with_error(context, f"unknown tool {tool!r}; run legion mcp --help", code="usage")
    return [tool, "", tools[tool].description or "", "", "Input schema:", json.dumps(tools[tool].inputSchema, indent=2)]


@main.command("status", help="Show accounts, commands, channels, Guardians and this repository")
@click.option("--json", "as_json", is_flag=True, help="Print the typed status report as JSON.")
@click.pass_context
def status(context: click.Context, as_json: bool) -> None:
    _select_home(context, context.obj, as_json=as_json)
    home = context.obj
    if not as_json:
        from legion.services.lifecycle._lifecycle import first_run

        first_run(_home.legion_home(home))
    from legion.services.status import _status
    from legion.services.status import status as status_report

    if as_json:
        _report_result(context, lambda: status_report(Path.cwd(), home))
        return
    for line in _status.status_lines(status_report(Path.cwd(), home)):
        click.echo(line)


@main.command(
    "limits",
    help=(
        "Read account quota live without a model turn, with one check per account. Each call shows that call's reading, or unknown with the reason, and live member counts. "
        "A bare text call selects all accounts. JSON and the MCP tool require explicit account IDs."
    ),
)
@click.option("--id", "accounts", multiple=True, help="Account to check. Repeat to select several.")
@click.option("--details", is_flag=True, help="Show all windows and resets in the detailed text table.")
@click.option("--json", "as_json", is_flag=True, help="Print typed limits as JSON; requires explicit --id values.")
@click.pass_context
def limits(context: click.Context, accounts: tuple[str, ...], details: bool, as_json: bool) -> None:
    from legion.cli._answer import exit_with_error, print_answer
    from legion.core._plugin import PackagedToolsError
    from legion.services.dispatch._remote_run import probe_worker_account
    from legion.services.limits.limit_probes import LimitsError
    from legion.services.limits import (
        bars_lines,
        configured_accounts,
        limits as limits_report,
        report_lines,
    )

    _select_home(context, context.obj, as_json=as_json)
    try:
        # A bare text call lists every account; --json and the MCP tool name their accounts.
        if not accounts and not as_json:
            accounts = tuple(agent.id for agent in configured_accounts(context.obj))
            if not accounts:
                click.echo("No accounts yet; run legion account add.")
                return

        reports = limits_report(context.obj, accounts, progress=None if as_json else _limit_check_progress, remote_probe=probe_worker_account)
        lines = [] if as_json else report_lines(reports) if details else bars_lines(reports)
    except (LimitsError, PackagedToolsError) as error:
        if as_json:
            exit_with_error(context, str(error))
        click.echo(str(error), err=True)
        context.exit(1)
    if as_json:
        print_answer([report.model_dump(mode="json") for report in reports])
        return
    for line in lines:
        click.echo(line)


def _print_strategy(read: Callable[[], Any], lines: Callable[[Any], list[str]], as_json: bool) -> None:
    from legion.cli._answer import exit_with_error, print_answer
    from legion.services.strategy import StrategyError

    context = click.get_current_context()
    _select_home(context, context.obj, as_json=as_json)
    try:
        report = read()
    except StrategyError as error:
        if as_json:
            exit_with_error(context, str(error))
        raise click.ClickException(str(error)) from None
    if as_json:
        print_answer(report.model_dump(mode="json", by_alias=True))
        return
    for line in lines(report):
        click.echo(line)
    if getattr(report, "interrupted", None):
        click.echo(report.interrupted)


_JSON = click.option("--json", "as_json", is_flag=True, help="Print the typed result as JSON.")
_ALL = click.option("--all", "all_items", is_flag=True, help="Also read closed items from history.")


@main.group(help="Read and change goals, milestones and tasks")
def goals() -> None:
    pass


@goals.command("list", help="List all open goals, milestones and tasks in order")
@_JSON
@_ALL
def goals_list(as_json: bool, all_items: bool) -> None:
    from legion.services import strategy
    from legion.services.strategy import _view

    _print_strategy(lambda: strategy.goals_list(Path.cwd(), all_items), _view.goal_list_lines, as_json)


@goals.command("show", help="Show one goal by id or by a unique part of its title")
@click.argument("goal")
@_JSON
@_ALL
def goals_show(goal: str, as_json: bool, all_items: bool) -> None:
    from legion.services import strategy
    from legion.services.strategy import _view

    _print_strategy(lambda: strategy.goals_show(Path.cwd(), goal, all_items), _view.goal_show_lines, as_json)


@main.group(help="Read and change parked requests and scope that was cut")
def backlog() -> None:
    pass


@backlog.command("list", help="List backlog items: ordered first, then not ordered")
@_JSON
@_ALL
def backlog_list(as_json: bool, all_items: bool) -> None:
    from legion.services import strategy
    from legion.services.strategy import _view

    _print_strategy(lambda: strategy.backlog_list(Path.cwd(), all_items), _view.backlog_lines, as_json)


@backlog.command("show", help="Show one backlog item by id")
@click.argument("item")
@_JSON
@_ALL
def backlog_show(item: str, as_json: bool, all_items: bool) -> None:
    from legion.services import strategy
    from legion.services.strategy import _view

    _print_strategy(lambda: strategy.backlog_show(Path.cwd(), item, all_items), _view.backlog_lines, as_json)


<<<<<<< HEAD
@main.group(help="Send or read Guardian messages")
@click.pass_context
def inbox(context: click.Context) -> None:
    _select_home(context, context.obj)


@inbox.command("send", help="Send a message to a Guardian")
@click.option("--guardian", help="the recipient Guardian ID")
@click.option("--to", "target", type=click.Path(path_type=Path), help="the repository whose assigned Guardian receives the message")
@click.option("--from", "sender", help="the sender in an owner shell (default: current folder)")
@click.option("--text", required=True)
@click.pass_context
def inbox_send(context: click.Context, guardian: str | None, target: Path | None, sender: str | None, text: str) -> None:
    from legion.core._launch_record import read_guardian_launch
    from legion.services.channels import _inbox
    from legion.services.repository._repository import requesting_launch_id

    if (guardian is None) == (target is None):
        raise click.UsageError("specify exactly one of --guardian or --to")
    if sender and (kind := sender.strip().lower()) in ("telegram", "teams"):
        raise click.UsageError(f"--from {kind} is reserved for the {kind.title()} bridge")
    home = _home.legion_home(context.meta["session_home"])
    if target is not None:
        if not target.is_dir():
            raise click.UsageError(f"--to {target} is not an existing folder")
        recipient = _inbox_guardian(target, home)
        if recipient is None:
            raise click.UsageError(f"--to {target} has no assigned Guardian")
    else:
        assert guardian is not None
        try:
            exists = _home.guardian_profile(home, guardian).is_file()
        except ValueError as error:
            raise click.UsageError(f"unknown Guardian {guardian}: {error}") from None
        if not exists:
            raise click.UsageError(f"unknown Guardian {guardian}")
        recipient = guardian
    launch = read_guardian_launch(home, requesting_launch_id())
    origin = f"Guardian {launch.guardian}" if launch else sender or str(_home.resolve_directory(Path.cwd()))
    _inbox.send(recipient, origin, text, home)


def _inbox_guardian(repo: Path, home: Path) -> str | None:
    from legion.services.repository._repository import RepositoryError, read_guardian

    try:
        return read_guardian(_home.resolve_directory(repo), home)
    except (RepositoryError, OSError) as error:
        raise click.ClickException(str(error)) from None


@inbox.command("read", help="Read this Guardian's inbox, or the assigned Guardian's inbox with --repo")
@click.option("--repo", type=click.Path(path_type=Path), default=None)
@click.pass_context
def inbox_read(context: click.Context, repo: Optional[Path]) -> None:
    from legion.services.channels import _inbox
    from legion.services.repository._repository import RepositoryError

    home = _home.legion_home(context.meta["session_home"])
    if repo is not None:
        guardian = _inbox_guardian(repo, home)
        if guardian is None:
            raise click.UsageError(f"--repo {repo} has no assigned Guardian")
        _inbox.read(guardian, home)
        return
    try:
        _inbox.read_caller(home)
    except RepositoryError as error:
        click.echo(str(error), err=True)
        context.exit(1)


@main.group(help="Manage the Telegram bot, send messages or bridge them into the inbox")
||||||| 50bfa50d
@main.group(help="Send or read Guardian messages")
@click.pass_context
def inbox(context: click.Context) -> None:
    _select_home(context, context.obj)


@inbox.command("send", help="Send a message to a Guardian")
@click.option("--guardian", help="the recipient Guardian ID")
@click.option("--to", "target", type=click.Path(path_type=Path), help="the repository whose assigned Guardian receives the message")
@click.option("--from", "sender", help="the sender in an owner shell (default: current folder)")
@click.option("--text", required=True)
@click.pass_context
def inbox_send(context: click.Context, guardian: str | None, target: Path | None, sender: str | None, text: str) -> None:
    from legion.core._launch_record import read_guardian_launch
    from legion.services.channels import _inbox
    from legion.services.repository._repository import requesting_launch_id

    if (guardian is None) == (target is None):
        raise click.UsageError("specify exactly one of --guardian or --to")
    if sender and sender.strip().lower() == "telegram":
        raise click.UsageError("--from telegram is reserved for the Telegram bridge")
    home = _home.legion_home(context.meta["session_home"])
    if target is not None:
        if not target.is_dir():
            raise click.UsageError(f"--to {target} is not an existing folder")
        recipient = _inbox_guardian(target, home)
        if recipient is None:
            raise click.UsageError(f"--to {target} has no assigned Guardian")
    else:
        assert guardian is not None
        try:
            exists = _home.guardian_profile(home, guardian).is_file()
        except ValueError as error:
            raise click.UsageError(f"unknown Guardian {guardian}: {error}") from None
        if not exists:
            raise click.UsageError(f"unknown Guardian {guardian}")
        recipient = guardian
    launch = read_guardian_launch(home, requesting_launch_id())
    origin = f"Guardian {launch.guardian}" if launch else sender or str(_home.resolve_directory(Path.cwd()))
    _inbox.send(recipient, origin, text, home)


def _inbox_guardian(repo: Path, home: Path) -> str | None:
    from legion.services.repository._repository import RepositoryError, read_guardian

    try:
        return read_guardian(_home.resolve_directory(repo), home)
    except (RepositoryError, OSError) as error:
        raise click.ClickException(str(error)) from None


@inbox.command("read", help="Read this Guardian's inbox, or the assigned Guardian's inbox with --repo")
@click.option("--repo", type=click.Path(path_type=Path), default=None)
@click.pass_context
def inbox_read(context: click.Context, repo: Optional[Path]) -> None:
    from legion.services.channels import _inbox
    from legion.services.repository._repository import RepositoryError

    home = _home.legion_home(context.meta["session_home"])
    if repo is not None:
        guardian = _inbox_guardian(repo, home)
        if guardian is None:
            raise click.UsageError(f"--repo {repo} has no assigned Guardian")
        _inbox.read(guardian, home)
        return
    try:
        _inbox.read_caller(home)
    except RepositoryError as error:
        click.echo(str(error), err=True)
        context.exit(1)


@main.group(help="Manage the Telegram bot, send messages or bridge them into the inbox")
=======
@main.group(help="Manage the Telegram bot or bridge its messages into the inbox")
>>>>>>> upstream/main
def telegram() -> None:
    pass


@telegram.command("menu", help="Set the bot's command menu")
@click.option("--channel", required=True, help="Use this channel's Telegram bot folder.")
@click.pass_context
def telegram_menu(context: click.Context, channel: str) -> None:
    from legion.services.channels import _telegram
    from legion.services.channels._channel import ChannelError

    try:
        result = _telegram.menu(channel, _home.legion_home(context.meta["session_home"]))
    except (_telegram.TelegramError, ChannelError, OSError, RuntimeError) as error:
        click.echo(f"telegram: {' '.join(str(error).split())}", err=True)
        context.exit(1)
    click.echo(result)


@telegram.command("bridge", help="Poll a channel's bot and write owner messages into its Guardian's inbox")
@click.option("--channel", required=True)
@click.option("--repo", required=True, type=click.Path(path_type=Path))
@click.option("--launch", "launch_id", required=True)
@click.pass_context
def telegram_bridge(context: click.Context, channel: str, repo: Path, launch_id: str) -> None:
    from legion.services.channels import _bridge

    context.exit(_bridge.run(channel, repo, launch_id, home=context.obj))


@main.group(help="Send messages through a connected Teams channel")
def teams() -> None:
    pass


@teams.command("check", help="Internal vault readiness probe")
@click.option("--channel", required=True)
@click.pass_context
def teams_check(context: click.Context, channel: str) -> None:
    from legion.core._settings_io import SettingsError
    from legion.services.channels import _teams

    try:
        _teams.check_credential(_home.legion_home(context.obj), channel)
    except _teams.TeamsError as error:
        click.echo(str(error), err=True)
        context.exit(error.code)
    except (SettingsError, OSError, ValueError):
        click.echo("Teams binding could not be checked; run legion validate", err=True)
        context.exit(_teams.CheckCode.INVALID_BINDING)
    click.echo("Teams binding and vault: ready")


@teams.command("bridge", help="Internal Codex receiver for verified Teams messages")
@click.option("--channel", required=True)
@click.option("--repo", required=True, type=click.Path(path_type=Path))
@click.option("--launch", "launch_id", required=True)
@click.pass_context
def teams_bridge(context: click.Context, channel: str, repo: Path, launch_id: str) -> None:
    from legion.services.channels import _teams

    context.exit(_teams.bridge(channel, repo, launch_id, home=context.obj))


@teams.command("channel", help="Internal Claude channel for verified Teams messages")
@click.pass_context
def teams_channel(context: click.Context) -> None:
    from legion.mcp.teams_channel import main as serve

    context.exit(serve(context.meta["session_home"]))


@teams.command("send", help="Send a message to the verified Teams chat from its active Claude or Codex Guardian. Reads UTF-8 text from standard input.")
@click.option("--channel", required=True, help="The connected Teams channel ID.")
@click.pass_context
def teams_send(context: click.Context, channel: str) -> None:
    from legion.core._launch_record import LAUNCH_ID
    from legion.services.channels import _teams

    if sys.stdin.isatty():
        raise click.UsageError("Pipe the message text to legion teams send on standard input.")
    launch_id = os.environ.get(LAUNCH_ID, "")
    if not launch_id:
        raise click.ClickException("Teams send requires an active Claude or Codex Guardian")
    launch = (_home.find_repo_root(Path.cwd()), launch_id)
    try:
        text = sys.stdin.buffer.read().decode("utf-8")
    except (OSError, ValueError):
        click.echo("Teams send could not read UTF-8 message text", err=True)
        context.exit(1)
    click.echo("Sending to the verified Teams chat...", err=True)
    code = _teams.send(channel, text, home=context.meta["session_home"], launch=launch)
    if code == 0:
        click.echo("Teams confirmed delivery.")
    context.exit(code)


_repo_option = click.option("--repo", type=click.Path(path_type=Path), default=None, help="the repository (default: current folder)")


def _limit_check_progress(account: str) -> None:
    click.echo(f"Checking limits for {account}...", err=True)


def _report_result(context: click.Context, change: Callable[[], "BaseModel"]) -> None:
    from legion.cli._answer import exit_with_error, print_answer
    from legion.services.repository._repository import RepositoryError
    from legion.services.strategy import StrategyError

    try:
        result = change()
    except (RepositoryError, StrategyError, OSError) as error:
        exit_with_error(context, str(error))
    print_answer(result.model_dump(mode="json"))


@main.command("dismiss", help="Release this repository from the legion: remove what setup added, then .legion/")
@click.option("--yes", is_flag=True, help="Apply without asking.")
@click.pass_context
def dismiss(context: click.Context, yes: bool) -> None:
    from legion.services.repository import _dismiss
    from legion.services.repository._repository import RepositoryError

    try:
        context.exit(_dismiss.dismiss(Path.cwd(), _home.legion_home(context.meta["session_home"]), yes))
    except (RepositoryError, OSError, _home.LinkedGuardiansLockError) as error:
        click.echo(" ".join(str(error).split()), err=True)
        context.exit(1)


@main.command("repair", help="Repair the strategy activity record after an interrupted write or a lost tag record")
@_repo_option
@click.pass_context
def repair(context: click.Context, repo: Path | None) -> None:
    from legion.services.strategy._activity import repair as repair_activity
    from legion.services.strategy._read import StrategyError

    try:
        click.echo(repair_activity(repo or Path.cwd(), _home.legion_home(context.meta["session_home"])))
    except StrategyError as error:
        click.echo(str(error), err=True)
        context.exit(1)


@main.group(help="Set up this repository for legion orchestration")
def repository() -> None:
    pass


@repository.command("setup", help="Create and commit Private or Shared orchestration files")
@_repo_option
@click.option("--mode", type=click.Choice(["private", "shared"], case_sensitive=False), default="private")
@click.option("--gate")
@click.option("--rules-file")
@click.pass_context
def repository_setup(context: click.Context, repo: Optional[Path], mode: Literal["private", "shared"], gate: Optional[str], rules_file: Optional[str]) -> None:
    from legion.services.repository import _repository

    _report_lines(context, lambda: _repository.setup(repo or Path.cwd(), mode, gate, rules_file), (_repository.RepositoryError,))


@main.group(help="Add, remove or check the owner's channel bindings")
def channel() -> None:
    pass


def _report_channel(context: click.Context, change: Callable[[], list[str]], *, as_json: bool = False) -> None:
    from legion.services.channels._channel import ChannelError
    from legion.core._settings_io import SettingsError

    _select_home(context, context.obj, as_json=as_json)
    _report_lines(context, change, (ChannelError, SettingsError, OSError, ValueError), as_json=as_json)


_channel_kind_option = click.option("--kind", required=True, help="the channel kind, such as telegram")
_channel_accounts_option = click.option("--account", "accounts", required=True, multiple=True, help="an account id; repeat for each account")


@channel.command("add", help="Bind a channel to a Guardian")
@click.option("--id", "channel_id", required=True)
@_channel_kind_option
@click.option("--target", required=True, help="the destination, such as a Telegram chat id")
@click.option("--guardian", required=True)
@click.pass_context
def channel_add(context: click.Context, channel_id: str, kind: str, target: str, guardian: str) -> None:
    from legion.services.channels import _channel

    _report_channel(context, lambda: [_channel.add(_home.legion_home(context.obj), channel_id, kind, target, guardian)])


@channel.command("remove", help="Remove a channel binding while its Guardian is asleep")
@click.option("--id", "channel_id", required=True)
@click.pass_context
def channel_remove(context: click.Context, channel_id: str) -> None:
    from legion.services.channels import _channel

    _report_channel(context, lambda: [_channel.remove(_home.legion_home(context.obj), channel_id, warn=click.echo)])


@channel.command("check", help="Show what a channel needs for each account without starting a coding client")
@_channel_kind_option
@_channel_accounts_option
@click.option("--json", "as_json", is_flag=True, help="Print the report lines as JSON.")
@click.pass_context
def channel_check(context: click.Context, kind: str, accounts: tuple[str, ...], as_json: bool) -> None:
    from legion.services.channels import _channel

    _report_channel(context, lambda: _channel.check(_home.legion_home(context.obj), kind, list(accounts)), as_json=as_json)


@main.group(help="Add, sign in to, rename or remove accounts")
@click.pass_context
def account(context: click.Context) -> None:
    _select_home(context, context.obj)


def _report_account(context: click.Context, change: Callable[[], list[str]]) -> None:
    from legion.services.accounts._accounts import AccountError
    from legion.services.repository._footprints import FootprintError
    from legion.services.accounts._launchers import LauncherError
    from legion.core._settings_io import SettingsError

    _report_lines(context, change, (AccountError, FootprintError, LauncherError, SettingsError, ValueError, OSError))


_account_id_option = click.option("--id", "account_id", required=True, help="the account id")


@account.command("models", help="Show or change a Foundry account's deployments")
@_account_id_option
@click.option("--deployment", "deployments", multiple=True)
@click.option("--default", "default_model")
@click.option("--alias", "aliases", multiple=True)
@click.option("--standard", is_flag=True)
@click.option("--list", "list_only", is_flag=True)
@click.pass_context
def account_models(context: click.Context, account_id: str, deployments: tuple[str, ...], default_model: Optional[str], aliases: tuple[str, ...], standard: bool, list_only: bool) -> None:
    from legion.services.accounts import _accounts

    if standard and (aliases or default_model):
        raise click.UsageError("--standard cannot be combined with --alias or --default")
    selected_aliases = [] if aliases == ("",) else list(aliases) if aliases else None
    _report_account(context, lambda: _accounts.models(_home.legion_home(context.obj), account_id, list(deployments), default_model, selected_aliases, standard, list_only))


@main.command("setup", help="Finish Legion setup")
@click.option("--yes", is_flag=True, help="Confirm the Legion setup plan.")
@click.option("--knowledge/--no-knowledge", default=None, help="Include the llm-wiki choice in the setup plan.")
@click.option("--teams", is_flag=True, help="Include the optional Teams dependencies in the setup plan.")
@click.pass_context
def setup(context: click.Context, yes: bool, knowledge: Optional[bool], teams: bool) -> None:
    _run_lifecycle(context, "setup", yes, knowledge=knowledge, teams=teams)


@main.group(help="Manage SSH connections for accounts")
def remote() -> None:
    pass


@remote.command("deploy", help="Prepare or update an SSH worker")
@click.argument("alias")
@click.option("--tool", type=click.Choice(EXCHANGE_TOOLS), multiple=True)
@click.option("--ref", type=click.Choice(["release", "main"]), default="release")
@click.option("--yes", is_flag=True, help="Apply the worker deployment plan.")
@click.option("--approval", hidden=True, help="Apply a specific preview.")
@click.pass_context
def remote_deploy(context: click.Context, alias: str, tool: tuple[str, ...], ref: str, yes: bool, approval: str | None) -> None:
    from legion.core._generated import owner_shell_literal
    from legion.services.lifecycle import _lifecycle

    legion = f"legion --home {owner_shell_literal(str(context.obj))}" if context.obj is not None else "legion"
    context.exit(_lifecycle.remote_deploy(_home.legion_home(context.obj), alias, list(tool), ref, yes=yes, legion=legion, approval=approval))


@remote.command("remove", help="Remove an SSH enrollment from local settings")
@click.argument("alias")
@click.pass_context
def remote_remove(context: click.Context, alias: str) -> None:
    from legion.services.workers import _setup

    _report_worker(context, lambda: _setup.remove(_home.legion_home(context.obj), alias))


@account.command("signin", help="Open interactive sign-in for an account")
@click.argument("account_id", metavar="ID")
@click.pass_context
def account_signin(context: click.Context, account_id: str) -> None:
    from legion.core import _settings_io
    from legion.core._settings_models import resolve_worker
    from legion.services.accounts._accounts import AccountError
    from legion.services.accounts._launch import run_account_result
    from legion.services.accounts._launchers import LauncherError
    from legion.services.limits import _pool
    from legion.services.limits._summary import forget_reading
    from legion.services.workers import WorkerError, _container, _setup

    home = _home.legion_home(context.obj)
    try:
        settings = _settings_io.load(home)
        agent = next((row for row in settings.agents if row.id == account_id), None)
        if agent is None:
            raise AccountError(f"unknown account '{account_id}'")
        worker = resolve_worker(settings, agent.worker)
        try:
            if worker.kind == "container":
                context.exit(_container.container_signin(home, account_id))
            if worker.kind == "ssh":
                context.exit(_setup.signin(home, account_id))
            result = run_account_result(agent, [], home)
            code = 0 if result.stop_reason else result.code
            if code:
                click.echo(f"Retry: {_setup.signin_command(home, account_id)}", err=True)
            context.exit(code)
        finally:
            _pool.forget(home, agent, worker)
            forget_reading(home, agent, worker)
    except (AccountError, LauncherError, WorkerError, _settings_io.SettingsError, ValueError, OSError) as error:
        click.echo(" ".join(str(error).split()), err=True)
        context.exit(1)


@main.group(help="Manage container environments")
def container() -> None:
    pass


def _check_container_name(context: click.Context, name: str) -> None:
    from legion.core._settings_models import INVALID_CONTAINER_NAME, valid_container_name

    if not valid_container_name(name):
        click.echo(INVALID_CONTAINER_NAME, err=True)
        context.exit(1)


@container.command("lock", help="Approve a named container environment")
@click.argument("name")
@click.option("--build-secret", metavar="NAME", multiple=True, help="Grant a host variable to the Dockerfile build.")
@click.option("--runtime-secret", metavar="NAME", multiple=True, help="Record a host variable name approved for runtime.")
@click.pass_context
def container_lock(context: click.Context, name: str, build_secret: tuple[str, ...], runtime_secret: tuple[str, ...]) -> None:
    from legion.services.dispatch import container_environments
    from legion.services.dispatch._security import SecurityError

    _select_home(context, context.obj)
    try:
        result = container_environments.lock_environment(
            _home.legion_home(context.meta["session_home"]),
            Path.cwd(),
            name,
            build_secrets=build_secret,
            runtime_secrets=runtime_secret,
            progress=lambda message: click.echo(message, err=True),
        )
    except (container_environments.ContainerEnvironmentError, SecurityError) as error:
        click.echo(str(error), err=True)
        context.exit(1)
    click.echo(result)


@container.command("info", help="Show a container environment. Omit NAME or use default to select Legion's own container.")
@click.argument("name", required=False, default="default")
@click.option("--json", "as_json", is_flag=True, help="Print the report lines as JSON.")
@click.pass_context
def container_info(context: click.Context, name: str, as_json: bool) -> None:
    from legion.core._settings_io import SettingsError
    from legion.services.dispatch.container_environments import ContainerEnvironmentError, environment_info

    _select_home(context, context.obj, as_json=as_json)
    home = _home.legion_home(context.meta["session_home"])
    _report_lines(context, lambda: environment_info(home, Path.cwd(), name), (ContainerEnvironmentError, SettingsError, OSError), as_json=as_json)


def _report_worker(context: click.Context, change: Callable[[], list[str]]) -> None:
    from legion.core._settings_io import SettingsError
    from legion.services.workers import WorkerError

    _report_lines(context, change, (WorkerError, SettingsError, ValueError, OSError))


@account.command("add", help="Add a new claude, codex or copilot account. Omit placement options for a local account.")
@click.argument("tool")
@click.option("--yes", is_flag=True, help="Apply without asking.")
@click.argument("account_id", required=False, metavar="[ID]")
@click.option("--remote", metavar="ALIAS", help="Use this SSH alias.")
@click.option("--container", "container_name", metavar="NAME", help="Use a named container environment. Pass default to use Legion's own container.")
@click.option("--source", hidden=True, help="where the plugin installer takes legion from")
@click.option("--approval", hidden=True, help="Apply a specific preview.")
@click.option("--provider", type=click.Choice(["foundry"]))
@click.option("--endpoint")
@click.option("--deployment", "deployments", multiple=True)
@click.option("--default", "default_model")
@click.option("--alias", "aliases", multiple=True)
@click.option("--standard", is_flag=True)
@click.option("--list", "list_only", is_flag=True)
@click.pass_context
def account_add(
    context: click.Context,
    tool: str,
    yes: bool,
    account_id: str | None,
    remote: str | None,
    container_name: str | None,
    source: str | None,
    approval: str | None,
    provider: str | None,
    endpoint: str | None,
    deployments: tuple[str, ...],
    default_model: str | None,
    aliases: tuple[str, ...],
    standard: bool,
    list_only: bool,
) -> None:
    from legion.core._settings_models import NAME_PATTERN

    if remote is not None and container_name is not None:
        click.echo("Choose either --remote or --container.", err=True)
        context.exit(1)
    worker_id = "local"
    if remote is not None:
        if not re.fullmatch(NAME_PATTERN, remote):
            click.echo("Use a lowercase SSH alias starting with a letter.", err=True)
            context.exit(1)
        worker_id = f"ssh:{remote}"
    elif container_name is not None:
        _check_container_name(context, container_name)
        worker_id = "container" if container_name == "default" else f"container:{container_name}"
    if standard and (aliases or default_model):
        raise click.UsageError("--standard cannot be combined with --alias or --default")
    if worker_id != "local" and (provider is not None or endpoint or deployments or default_model or aliases or standard or list_only or source is not None):
        raise click.UsageError("Foundry and installer options require a local account")
    if provider is None:
        if endpoint or deployments or default_model or aliases or standard or list_only:
            raise click.UsageError("Foundry options require --provider foundry")
        from legion.core._generated import owner_shell_literal
        from legion.services.lifecycle._lifecycle import add_account

        legion = f"legion --home {owner_shell_literal(str(context.obj))}" if context.obj is not None else "legion"
        context.exit(add_account(_home.legion_home(context.obj), tool, account_id, worker_id, yes=yes, source=source, legion=legion, approval=approval))
    if not endpoint:
        raise click.UsageError("--endpoint is required for Foundry")
    if approval is not None:
        raise click.UsageError("--approval belongs to the add preview that printed it")
    from legion.core._apply import (
        Plan,
        Step,
        StepResult,
        apply,
    )
    from legion.services.accounts import _accounts
    from legion.core import _settings_io
    from legion.services.lifecycle._lifecycle import ERRORS, _notes_step

    home = _home.legion_home(context.obj)

    def foundry() -> list[str]:
        name = account_id or _accounts.next_id(home, _settings_io.load_or_empty(home), _accounts.get_tool(tool).id)
        change = _accounts.prepare_foundry(home, name, tool, endpoint, list(deployments), default_model, list(aliases), standard, list_only)
        if isinstance(change, list):
            return change

        def save(_say: Callable[[str], None]) -> StepResult:
            return StepResult("created", change()[0])

        step = Step(f"Add {name} ({tool}, Foundry)", name, _accounts.new_folder(home, name), save, stop_on_failure=True)
        changes = Plan("add", [step])
        _notes_step(changes, home)
        return context.exit(apply(changes, yes=yes, errors=ERRORS).exit_code)

    _report_account(context, foundry)


@main.group(help="Check and install the CLI tools legion needs")
def tool() -> None:
    pass


@tool.command("install", help="Show what installing a tool would do; with --yes, install it")
@click.option("--tool", "tool_id", required=True, help="the tool, such as claude, git or uv")
@click.option("--yes", is_flag=True, help="the owner agreed: run the install")
@click.option("--method", type=click.Choice(["winget", "msi", "zip"]), help="Windows only: how to install")
@click.pass_context
def tool_install(context: click.Context, tool_id: str, yes: bool, method: Optional[str]) -> None:
    from legion.services.installation._tool_install import ToolInstaller, ToolInstallError, current_platform

    try:
        context.exit(ToolInstaller(_home.legion_home(context.obj), current_platform(), yes, click.echo).install(tool_id, method))
    except (ToolInstallError, ValueError, OSError) as error:
        click.echo(" ".join(str(error).split()), err=True)
        context.exit(1)


def _finite_seconds(_context: click.Context, _parameter: click.Parameter, value: float | None) -> float | None:
    if value is not None and not math.isfinite(value):
        raise click.BadParameter("must be a finite number of seconds")
    return value


@main.command("wait", help="Wait for a dispatched member and print its result")
@click.argument("dispatch_id")
@click.option("--timeout", type=click.FloatRange(min=0), callback=_finite_seconds, help="stop waiting after this many seconds")
@click.pass_context
def wait_command(context: click.Context, dispatch_id: str, timeout: float | None) -> None:
    from legion.services.dispatch import DispatchError, wait

    try:
        result = wait(_home.legion_home(context.meta["session_home"]), dispatch_id, timeout)
    except (DispatchError, OSError, ValueError) as error:
        click.echo(" ".join(str(error).split()), err=True)
        context.exit(2)
    for line in result.lines:
        click.echo(line, err=result.code == 2)
    context.exit(result.code)


@main.command("forget-container", help="Clear pending cleanup for a dispatch whose Docker engine is permanently gone")
@click.argument("dispatch_id")
@click.option("--engine-gone", is_flag=True, required=True, expose_value=False, help="Confirm that the recorded engine and its containers are permanently gone.")
@click.pass_context
def forget_container_command(context: click.Context, dispatch_id: str) -> None:
    from legion.services.dispatch._journal import DispatchError, forget_container

    try:
        click.echo(forget_container(_home.legion_home(context.meta["session_home"]), dispatch_id))
    except (DispatchError, OSError, ValueError) as error:
        raise click.ClickException(str(error)) from error


# Starts an account's program with its config folder: `legion run --account <id> -- <tool arguments>`.
@main.command("run", help="Run an account's tool with that account's folder", context_settings={"ignore_unknown_options": True, "allow_interspersed_args": False})
@click.option("--account", required=True)
@click.argument("arguments", nargs=-1, type=click.UNPROCESSED)
@click.pass_context
def run_command(context: click.Context, account: str, arguments: tuple[str, ...]) -> None:
    from legion.services.accounts._accounts import AccountError
    from legion.services.accounts._launch import run_account
    from legion.services.accounts._launchers import LauncherError
    from legion.core._settings_io import SettingsError

    try:
        context.exit(run_account(account, list(arguments), _home.legion_home(context.obj)))
    except (AccountError, LauncherError, SettingsError, ValueError, OSError) as error:
        click.echo(" ".join(str(error).split()), err=True)
        context.exit(1)


@account.command("rename", help="Give an account a new id; its folder stays")
@click.argument("account_id", metavar="ID")
@click.argument("new_id")
@click.pass_context
def account_rename(context: click.Context, account_id: str, new_id: str) -> None:
    from legion.services.accounts import _accounts

    _report_account(context, lambda: _accounts.rename(_home.legion_home(context.obj), account_id, new_id))


@account.command("remove", help="Remove an account (its folder is kept)")
@click.argument("account_id", metavar="ID")
@click.option("--forget", is_flag=True, help="Forget the account here even if its worker cannot be reached (it stays set up on the worker).")
@click.pass_context
def account_remove(context: click.Context, account_id: str, forget: bool) -> None:
    from legion.services.accounts import _remove

    _report_account(context, lambda: _remove.remove(_home.legion_home(context.obj), account_id, forget=forget))


main.add_command(_launch_command("pick"))


@main.command("_remote", hidden=True, context_settings={"ignore_unknown_options": True, "help_option_names": []})
@click.argument("words", nargs=-1, type=click.UNPROCESSED)
@click.pass_context
def remote_command(context: click.Context, words: tuple[str, ...]) -> None:
    from legion.services.lifecycle._lifecycle import saved_path
    from legion.services.workers._remote import main as worker_main

    home = _home.legion_home(context.meta["session_home"])
    own_bin = Path(sys.argv[0]).absolute().parent
    with saved_path(own_bin, home / ".local" / "bin"):
        context.exit(worker_main(words, home=home))


@main.command("_worker-apply", hidden=True)
@click.argument("tools", nargs=-1, type=click.Choice(EXCHANGE_TOOLS))
@click.option("--ref", type=click.Choice(["main"]), default=None)
@click.pass_context
def worker_apply_command(context: click.Context, tools: tuple[str, ...], ref: str | None) -> None:
    from legion.services.workers._worker_apply import apply_worker

    context.exit(apply_worker(_home.legion_home(context.meta["session_home"]), tools, ref or "release"))


@main.command("_dispatch-run", hidden=True)
@click.argument("dispatch_id")
@click.pass_context
def dispatch_runner(context: click.Context, dispatch_id: str) -> None:
    import psutil

    from legion.services.dispatch import DispatchError, run_dispatch

    try:
        context.exit(run_dispatch(_home.legion_home(context.meta["session_home"]), dispatch_id))
    except (DispatchError, OSError, ValueError, psutil.Error) as error:
        click.echo(" ".join(str(error).split()), err=True)
        context.exit(1)


@main.command("_turn-end", hidden=True, help="Answer a turn-end hook from its JSON on standard input")
@click.pass_context
def turn_end_command(context: click.Context) -> None:
    from legion.hook._turn_end import turn_end

    text = sys.stdin.buffer.read().decode("utf-8-sig", errors="replace")
    click.echo(turn_end(text, _home.legion_home(context.meta["session_home"]), os.environ))


@main.command("help", help="Show the legion commands")
@click.pass_context
def help_command(context: click.Context) -> None:
    if context.parent is None:
        return
    click.echo(context.parent.get_help())
