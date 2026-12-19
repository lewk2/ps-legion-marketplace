import json
from pathlib import Path

from pydantic import (
    BaseModel,
    ValidationError,
)
from pydantic_core import ErrorDetails

from legion.core._exchange_archive import EXCHANGE_TOOLS
from legion.core._home import guardian_profile, scan_guardians, settings_path
from legion.core._plugin import (
    PLUGIN_ROOT,
    UPDATE_PLUGIN,
    PackagedToolsError,
    packaged_skills,
    read_channel_tool,
    skill_file,
)
from legion.core._settings_models import (
    ChannelDescriptor,
    ChannelTool,
    PersonalisationSettings,
    Placement,
    ProjectSettings,
    ToolDescriptor,
    UnknownWorkerError,
    WorkerSystem,
    resolve_worker,
)
from legion.core._skill_limits import load_limits, tool_label
from legion.core._text import decode_text

FRAME = "$: {}; run legion setup to update your settings"
OLD_CHANNEL_ROWS = "Replace accounts in each channel row with its guardian in personalisation.json, then run legion validate."


def _framed(message: str) -> str:
    return FRAME.format(" ".join(message.split()))


def read_text(path: Path) -> str:
    return decode_text(path.read_bytes())[0]


# JSON allows a key twice and keeps the last value; legion settings reject it.
def _unique_keys(pairs: list[tuple[str, object]]) -> dict[str, object]:
    keys = [key for key, _ in pairs]
    for key in keys:
        if keys.count(key) > 1:
            raise ValueError(f"duplicate key '{key}'")
    return dict(pairs)


# One schema problem as `agents[0].id: <message>`, the path written like legion's own messages.
def _describe(problem: ErrorDetails) -> str:
    if problem["type"] in ("removed_setting", "reserved_worker"):
        return problem["msg"]
    where = "".join(f"[{part}]" if isinstance(part, int) else f".{part}" for part in problem["loc"]).removeprefix(".")
    return f"{where}: {problem['msg']}" if where else problem["msg"]


def read_channel(path: Path) -> ChannelDescriptor:
    channel = ChannelDescriptor.model_validate_json(path.read_text(encoding="utf-8"))
    for file in sorted((path.parent / "references/tools").glob("*.md")):
        ref = ChannelTool.model_validate_json(read_channel_tool(file))
        if ref.pairing and (channel.pairing_tool or not (ref.state or channel.state)):
            raise ValueError("pairing requires one tool with channel state")
<<<<<<< HEAD
        if ref.bridge and channel.id not in ("telegram", "teams"):
            raise ValueError("bridge is only supported for Telegram and Teams")
        if ref.bridge and not ref.receiver_pid_file:
            raise ValueError("a bridge requires a receiver PID file")
||||||| 5bcfea52
        if ref.bridge and channel.id != "telegram":
            raise ValueError("bridge is only supported for Telegram")
        if ref.bridge and not ref.receiver_pid_file:
            raise ValueError("a bridge requires a receiver PID file")
=======
        if ref.listener and channel.id != "telegram":
            raise ValueError("listener is only supported for Telegram")
        if ref.listener and not ref.receiver_pid_file:
            raise ValueError("a listener requires a receiver PID file")
>>>>>>> upstream/main
        channel.tools[file.stem] = ref
    return channel


def load_descriptors[Descriptor: BaseModel](model: type[Descriptor], file_name: str) -> list[Descriptor]:
    if file_name == "tool.json":
        return [model.model_validate(load_tool_descriptor(tool_id)) for tool_id in packaged_skills(PLUGIN_ROOT)]
    paths = sorted((PLUGIN_ROOT / "skills").glob(f"legion-*/{file_name}"))
    return [model.model_validate(read_channel(path)) for path in paths]


def load_tool_descriptor(tool_id: str) -> ToolDescriptor | None:
    folder = packaged_skills(PLUGIN_ROOT).get(tool_id)
    if folder is None:
        return None
    tool = ToolDescriptor.model_validate_json(skill_file(folder, "tool.json").read_bytes())
    if tool.id != tool_id:
        raise PackagedToolsError(UPDATE_PLUGIN)
    return tool


def identity_controls(*, grants: bool = False, account_probe: bool = False) -> tuple[set[str], tuple[str, ...]]:
    names: set[str] = set()
    prefixes: list[str] = []
    for tool in load_descriptors(ToolDescriptor, "tool.json"):
        names.add(tool.config_env)
        if account_probe:
            prefixes.extend(getattr(load_limits(tool.id), "PROBE_IDENTITY_PREFIXES", ()))
        if policy := tool.identity_environment:
            names.update(policy.reserved, policy.clear_on_launch)
            if grants:
                names.update(policy.probe_defaults, policy.guest_defaults, (policy.config_variable,) if policy.config_variable else ())
                prefixes.extend(policy.grant_prefixes)
            if account_probe:
                prefixes.extend(policy.prefixes)
    return names, tuple(prefixes)


def placement_refusal(tool: ToolDescriptor, placement: Placement, system: WorkerSystem | None = None) -> str | None:
    if placement == "container" and not tool.install.container:
        return f"{tool_label(tool.id, full=True)} does not run in a container"
    if placement == "ssh":
        if tool.id not in EXCHANGE_TOOLS:
            return f"{tool_label(tool.id, full=True)} does not run on SSH workers."
        systems = tool.install.ssh_systems
        if system not in systems and (system is not None or not systems):
            suffix = f" running {system}" if system is not None else ""
            return f"{tool_label(tool.id, full=True)} does not support SSH workers{suffix}; its skill lists: {', '.join(systems) or 'none'}."
    return None


def _reference_issues(settings: PersonalisationSettings, tools: list[ToolDescriptor], channel_kinds: list[ChannelDescriptor]) -> list[str]:
    issues: list[str] = []
    descriptors = {tool.id: tool for tool in tools}
    ids: list[str] = []
    worker_ids: list[str] = []
    for worker in settings.workers or []:
        if worker.id in worker_ids:
            issues.append(f"workers: duplicate id '{worker.id}'")
        worker_ids.append(worker.id)
    for agent in settings.agents:
        if agent.id in ids:
            issues.append(f"agents: duplicate id '{agent.id}'")
        tool = descriptors.get(agent.tool)
        if tool is None:
            issues.append(f"agents: unknown tool '{agent.tool}'")
        try:
            worker = resolve_worker(settings, agent.worker)
        except UnknownWorkerError as error:
            issues.append(f"agents: account '{agent.id}' names {error}")
        else:
            if tool is not None and (reason := placement_refusal(tool, worker.kind, worker.system)):
                issues.append(f"agents: account '{agent.id}': {reason}")
        ids.append(agent.id)
    channel_ids: list[str] = []
    owners: dict[tuple[str, str], str] = {}
    kinds = {kind.id for kind in channel_kinds}
    for channel in settings.channels:
        if channel.id in channel_ids:
            issues.append(f"channels: duplicate id '{channel.id}'")
        channel_ids.append(channel.id)
        if channel.kind not in kinds:
            issues.append(f"unknown channel kind '{channel.kind}'")
        first = owners.setdefault((channel.guardian, channel.kind), channel.id)
        if first != channel.id:
            issues.append(f"channel '{channel.id}': Guardian {channel.guardian} already owns {channel.kind} channel '{first}'; remove it first")
    return issues


def _provider_issues(settings: PersonalisationSettings, tools: list[ToolDescriptor]) -> list[str]:
    issues: list[str] = []
    for index, agent in enumerate(settings.agents):
        provider = agent.provider
        if provider is None:
            continue
        if agent.command is not None:
            issues.append(f"agents[{index}]: command is only for subscription accounts")
        prefix = f"agents[{index}].provider:"
        if provider.kind != "foundry":
            issues.append(f"{prefix} unsupported provider '{provider.kind}'")
            continue
        matching = [tool for tool in tools if tool.id == agent.tool]
        if not matching:
            issues.append(f"{prefix} unknown tool '{agent.tool}'")
            continue
        foundry = matching[0].foundry
        if foundry is None:
            issues.append(f"{prefix} tool '{agent.tool}' does not support Foundry")
            continue
        names: list[str] = []
        aliases: list[str] = []
        for deployment in provider.deployments:
            if deployment.name in names:
                issues.append(f"{prefix} duplicate deployment '{deployment.name}'")
            names.append(deployment.name)
            alias = deployment.alias
            if alias:
                if alias in aliases:
                    issues.append(f"{prefix} alias '{alias}' used twice")
                aliases.append(alias)
                if alias not in foundry.aliases:
                    issues.append(f"{prefix} alias '{alias}' is not supported by tool '{agent.tool}'")
        if provider.default not in names:
            issues.append(f"{prefix} default '{provider.default}' is not a deployment")
    return issues


# The checks a settings model must pass before legion writes it: the schema, then references and providers.
def settings_issues(settings: PersonalisationSettings) -> list[str]:
    try:
        settings = PersonalisationSettings.model_validate(settings.model_dump(by_alias=True, exclude_none=True))
    except ValidationError as error:
        return [_describe(problem) for problem in error.errors()]
    return _semantic_issues(settings)


def _semantic_issues(settings: PersonalisationSettings) -> list[str]:
    tools = load_descriptors(ToolDescriptor, "tool.json")
    return _reference_issues(settings, tools, load_descriptors(ChannelDescriptor, "channel.json")) + _provider_issues(settings, tools)


# Shape problems stop the reference and provider checks, which need a well-formed file.
def validate_text(kind: str, text: str, *, references: bool = True) -> list[str]:
    try:
        data = json.loads(text, object_pairs_hook=_unique_keys)
        rows = data.get("channels") if kind == "personalisation" and isinstance(data, dict) else None
        old_rows = {index for index, row in enumerate(rows) if isinstance(row, dict) and "accounts" in row} if isinstance(rows, list) else set()
        model = PersonalisationSettings if kind == "personalisation" else ProjectSettings
        try:
            settings = model.model_validate_json(text)
        except ValidationError as error:
            issues = [OLD_CHANNEL_ROWS] if old_rows else []
            for problem in error.errors():
                location = problem["loc"]
                old_row_error = len(location) == 3 and location[0] == "channels" and location[1] in old_rows
                if old_row_error and (location[2] == "accounts" or (location[2] == "guardian" and problem["type"] == "missing")):
                    continue
                message = _describe(problem)
                issues.append(message if problem["type"] in ("removed_setting", "reserved_worker") else _framed(message))
            return issues
        if not isinstance(settings, PersonalisationSettings) or not references:
            return []
        return _semantic_issues(settings)
    except Exception as error:
        return [_framed(str(error))]


def guardian_issues(home: Path) -> list[str]:
    try:
        _, issues = scan_guardians(home)
    except (OSError, ValueError) as error:
        return [str(error)]
    return issues


def channel_guardian_issues(home: Path) -> list[str]:
    try:
        text = read_text(settings_path(home))
    except (OSError, ValueError):
        return []
    # The settings validation already reports file errors. The profile check only needs valid rows.
    if validate_text("personalisation", text, references=False):
        return []
    settings = PersonalisationSettings.model_validate_json(text)
    issues: list[str] = []
    for row in settings.channels:
        try:
            exists = guardian_profile(home, row.guardian).is_file()
        except (OSError, ValueError):
            exists = False
        if not exists:
            issues.append(f"channel '{row.id}': Guardian '{row.guardian}' does not exist")
    return issues


def validate(kind: str, path: Path) -> list[str]:
    try:
        return validate_text(kind, read_text(path))
    except Exception as error:
        return [_framed(str(error))]
