import re
from dataclasses import dataclass
from functools import cache
from pathlib import Path
from typing import (
    Annotated,
    Literal,
    Optional,
    Self,
    TypeVar,
    Union,
    cast,
)

from pydantic import (
    AfterValidator,
    BaseModel,
    ConfigDict,
    Field,
    ModelWrapValidatorHandler,
    RootModel,
    ValidationError,
    field_validator,
    model_validator,
)
from pydantic.alias_generators import to_camel
from pydantic.json_schema import JsonSchemaValue
from pydantic_core import InitErrorDetails, PydanticCustomError

from legion.core._plugin import PLUGIN_ROOT

DEFAULT_REREAD_HOURS = 2


def _unique(items: list[str]) -> list[str]:
    if len(set(items)) < len(items):
        raise ValueError("items must be unique")
    return items


# Apply constraints on the list before checking its uniqueness.
_StringList = TypeVar("_StringList", bound=list[str])
UniqueItems = Annotated[_StringList, Field(json_schema_extra={"uniqueItems": True}), AfterValidator(_unique)]


def _regex(pattern: str) -> str:
    try:
        re.compile(pattern)
    except re.error as error:
        raise ValueError(f"not a regular expression: {error}") from None
    return pattern


Regex = Annotated[str, Field(json_schema_extra={"format": "regex"}), AfterValidator(_regex)]


def _named_command(words: list[str]) -> list[str]:
    if not words[0]:
        raise ValueError("the first word must not be empty")
    return words


def _command_schema(schema: JsonSchemaValue) -> None:
    # Draft-07 tuple validation lets us constrain the first array item.
    items = schema["items"]
    schema["items"] = [{**items, "minLength": 1}]
    schema["additionalItems"] = items


Command = Annotated[list[str], Field(min_length=1, json_schema_extra=_command_schema), AfterValidator(_named_command)]


def _schema_version_const(schema: JsonSchemaValue) -> None:
    schema["const"] = schema.pop("minimum")
    schema.pop("maximum")


# Account, tool and channel ids; an id names files under the legion home, so it cannot hold a path.
NAME_PATTERN = r"[a-z][a-z0-9-]*"
Name = Annotated[str, Field(pattern=f"^{NAME_PATTERN}$")]
Text = Annotated[str, Field(min_length=1)]
# A Literal[1] would accept true; JSON Schema's const 1 does not.
_SCHEMA_VERSION = 1
SchemaVersion = Annotated[int, Field(ge=_SCHEMA_VERSION, le=_SCHEMA_VERSION, json_schema_extra=_schema_version_const)]


def _settings_schema(schema: JsonSchemaValue, model: type["SettingsModel"]) -> None:
    properties = schema["properties"]
    for field in model.model_fields.values():
        if field.is_required():
            continue
        property_schema = properties[field.alias]
        choices = property_schema.get("anyOf")
        if choices is None:
            continue
        non_null = [choice for choice in choices if choice.get("type") != "null"]
        if len(non_null) == len(choices):
            continue
        if property_schema.get("default") is None:
            property_schema.pop("default", None)
        if len(non_null) == 1:
            del property_schema["anyOf"]
            property_schema.update(non_null[0])
        else:
            property_schema["anyOf"] = non_null


class SettingsModel(BaseModel):
    # A legion JSON file: camelCase property names, no unknown properties, exact JSON types.
    model_config = ConfigDict(alias_generator=to_camel, extra="forbid", strict=True, json_schema_extra=_settings_schema)

    # A property with a default may be omitted. If supplied, it must have a value.
    @model_validator(mode="before")
    @classmethod
    def _optional_is_not_null(cls, data: object) -> object:
        if isinstance(data, dict):
            for name, field in cls.model_fields.items():
                key = field.alias or name
                if not field.is_required() and key in data and data[key] is None:
                    raise ValueError(f"'{key}' must not be null")
        return data


class Deployment(SettingsModel):
    name: str = Field(description="Unique deployment name.")
    model: Annotated[Optional[str], Field(description="Underlying model name when discovery knows it.")] = None
    alias: Annotated[Optional[Text], Field(description="Optional unique model alias supported by the tool.")] = None


class Provider(SettingsModel):
    kind: Text
    endpoint: str = Field(pattern=r"^https://[^/]+$", description="HTTPS endpoint scheme and host, without a path or trailing slash.")
    default: str = Field(description="Default deployment name from deployments.")
    deployments: Annotated[list[Deployment], Field(min_length=1)]


WorkerSystem = Literal["windows", "linux", "macos"]


class Worker(SettingsModel):
    id: Name = Field(description="Unique worker name. It is also the Host alias in the owner's SSH config.")
    identity: str = Field(pattern=r"^[0-9a-f]{32}$", description="Random ID created when enrolling the SSH alias. A different ID is refused.")
    os: Optional[WorkerSystem] = Field(None, description="Operating system detected over SSH at setup.")


_HOST_WORKERS = ["local", "container"]
_REMOTE_REFUSED = ["config_dir", "provider", "command"]
_CONTAINER_REFUSED = ["provider", "command"]
CONTAINER_TOOLS = ["claude", "codex", "copilot"]
REMOTE_TOOLS = list(CONTAINER_TOOLS)
COPILOT_PROVEN_SSH_SYSTEMS: tuple[WorkerSystem, ...] = ()


def copilot_ssh_refusal(tool: str, system: WorkerSystem | None) -> str | None:
    if tool != "copilot" or system in COPILOT_PROVEN_SSH_SYSTEMS:
        return None
    if system is None:
        if COPILOT_PROVEN_SSH_SYSTEMS:
            return None  # The worker's system will be checked when it is known.
        return "Copilot sign-in storage has not been verified on SSH workers."
    return f"Copilot sign-in storage has not been verified on SSH workers running {system}."


Placement = Literal["local", "container", "ssh"]
_CONTAINER_PATTERN = rf"^container(:{NAME_PATTERN})?$"
# Windows device names that fit NAME_PATTERN. Reject them on every host.
_WINDOWS_DEVICE_NAME = r"aux|con|nul|prn|com[1-9]|lpt[1-9]"
INVALID_CONTAINER_NAME = "Use a lowercase container name starting with a letter."


def valid_container_name(name: str) -> bool:
    # The commands accept "default" as the name of the packaged environment.
    return re.fullmatch(NAME_PATTERN, name) is not None and re.fullmatch(_WINDOWS_DEVICE_NAME, name) is None


def container_name(selector: object) -> str | None:
    if isinstance(selector, str) and selector.startswith("container:"):
        name = selector.removeprefix("container:")
        if name != "default" and valid_container_name(name):
            return name
    return None


def parse_worker(selector: object) -> tuple[Placement, str | None]:
    if selector is None or selector == "local":
        return "local", None
    if selector == "container" or container_name(selector) is not None:
        return "container", None
    return "ssh", selector.removeprefix("ssh:") if isinstance(selector, str) else None


def placement(agent: "Agent") -> Placement:
    # Destination checks only need the syntax of a validated account.
    return parse_worker(agent.worker)[0]


def ssh_alias(agent: "Agent") -> str | None:
    return parse_worker(agent.worker)[1]


def ssh_selector(alias: str) -> str:
    return f"ssh:{alias}" if alias in _HOST_WORKERS else alias


@cache
def worker_only_tools() -> frozenset[str]:
    return frozenset(tool.id for tool in read_descriptors(PLUGIN_ROOT, ToolDescriptor, "tool.json") if tool.plugin is None)


def _agent_schema(schema: JsonSchemaValue, model: type[SettingsModel]) -> None:
    _settings_schema(schema, model)
    schema["required"] = [name for name in schema["required"] if name != "configDir"]
    del schema["properties"]["configDir"]["default"]
    schema["allOf"] = [
        {
            "if": {"properties": {"tool": {"enum": sorted(worker_only_tools())}}},
            "then": {"properties": {"worker": {"const": "local"}, "command": False, "provider": False}},
        }
    ]
    schema["if"] = {"required": ["worker"], "properties": {"worker": {"not": {"anyOf": [{"const": "local"}, {"pattern": _CONTAINER_PATTERN}]}}}}
    schema["then"] = {"properties": {to_camel(name): False for name in _REMOTE_REFUSED}}
    schema["else"] = {
        "required": ["configDir"],
        "if": {"required": ["worker"], "properties": {"worker": {"pattern": _CONTAINER_PATTERN}}},
        "then": {"properties": {"tool": {"enum": list(CONTAINER_TOOLS)}, **dict.fromkeys(_CONTAINER_REFUSED, False)}},
    }


class Agent(SettingsModel):
    model_config = ConfigDict(json_schema_extra=_agent_schema)

    id: Name = Field(description="Unique lowercase hyphenated account id.")
    tool: Name = Field(description="CLI provider.")
    # Unset only for a remote account, which the validator below enforces; typed as text so code for accounts on this machine stays simple.
    config_dir: Text = Field(cast(str, None), description="Account folder, normally ~/.legion/agents/<id>/. Worker-only tools reserve the path without creating a folder. SSH accounts omit it.")
    command: Annotated[Optional[Text], Field(description="The account's own CLI program, only when it is not the tool's stock command. Subscription accounts only.")] = None
    provider: Optional[Provider] = None
    worker: Optional[str] = Field(
        None,
        pattern=rf"^(ssh:|container:)?{NAME_PATTERN}$",
        json_schema_extra={"not": {"pattern": rf"^container:(?:default|{_WINDOWS_DEVICE_NAME})$"}},
        description=(
            "Omit for local. Use container for the default, container:<name> for a repository environment, or an enrolled SSH alias. "
            "Container names cannot be Windows device names. Qualify reserved SSH aliases with ssh:."
        ),
    )

    @field_validator("worker")
    @classmethod
    def _named_container_selector(cls, worker: str | None) -> str | None:
        if worker == "container:default":
            raise ValueError("Use container for Legion's default container.")
        if worker is not None and worker.startswith("container:") and container_name(worker) is None:
            raise ValueError(INVALID_CONTAINER_NAME)
        return worker

    # An account on this machine needs its folder. This reports it next to any other problem of the same account.
    @model_validator(mode="wrap")
    @classmethod
    def _folder_is_required_here(cls, data: object, handler: ModelWrapValidatorHandler[Self]) -> Self:
        missing = False
        if isinstance(data, dict):
            account, tool, worker = data.get("id"), data.get("tool"), data.get("worker")
            if "guest" in data:
                message = f"Remove guest from local account {account}."
                if data["guest"] is not False or parse_worker(worker)[0] != "local":
                    message = (
                        f"Account {account} uses the removed guest setting. Remove the old account record and re-add it with legion account add {tool} {account} --container default. Keep its folder."
                    )
                raise PydanticCustomError("removed_setting", "{message}", {"message": message})
            missing = parse_worker(worker)[0] != "ssh" and "configDir" not in data
        try:
            agent = handler(data)
        except ValidationError as error:
            if not missing:
                raise
            found: list[InitErrorDetails] = []
            for problem in error.errors():
                detail = InitErrorDetails(type=problem["type"], loc=problem["loc"], input=problem["input"])
                if "ctx" in problem:
                    detail["ctx"] = problem["ctx"]
                found.append(detail)
            raise ValidationError.from_exception_data(error.title, [*found, {"type": "missing", "loc": ("configDir",), "input": data}]) from None
        if missing:
            raise ValidationError.from_exception_data(cls.__name__, [{"type": "missing", "loc": ("configDir",), "input": data}])
        return agent

    @model_validator(mode="after")
    def _placement_fields(self) -> Self:
        destination, _ = parse_worker(self.worker)
        if self.tool in worker_only_tools() and (destination != "local" or self.command is not None or self.provider is not None):
            raise ValueError(f"tool '{self.tool}' requires a local account without command or provider")
        if destination == "local":
            return self
        refused = _REMOTE_REFUSED if destination == "ssh" else _CONTAINER_REFUSED
        extra = [to_camel(name) for name in refused if name in self.model_fields_set]
        if extra:
            location = "a worker" if destination == "ssh" else "a container"
            raise ValueError(f"an account on {location} does not allow {', '.join(extra)}")
        if destination == "container" and self.tool not in CONTAINER_TOOLS:
            raise ValueError(f"tool '{self.tool}' does not run in a container")
        return self


class Channel(SettingsModel):
    id: Name
    kind: Name
    target: Text
    guardian: Name


class PersonalisationSettings(SettingsModel):
    schema_uri: Optional[str] = Field(None, alias="$schema")
    schema_version: SchemaVersion
    agents: list[Agent]
    channels: list[Channel]
    workers: Optional[list[Worker]] = None
    knowledge_enabled: Optional[bool] = None
    reread_hours: int = Field(DEFAULT_REREAD_HOURS, alias="reread_hours", ge=0, description="Hours between overseer context rereads. Zero disables periodic rereads.")

    @model_validator(mode="after")
    def _one_registration_per_worker_tool(self) -> Self:
        for tool in worker_only_tools():
            if sum(agent.tool == tool for agent in self.agents) > 1:
                raise ValueError(f"only one {tool} account can be registered in these settings")
        return self

    @model_validator(mode="before")
    @classmethod
    def _reserved_worker_bindings(cls, data: object) -> object:
        if not isinstance(data, dict) or not isinstance(data.get("workers"), list) or not isinstance(data.get("agents"), list):
            return data
        reserved = [row.get("id") for row in data["workers"] if isinstance(row, dict) and row.get("id") in _HOST_WORKERS]
        for row in data["agents"]:
            if isinstance(row, dict) and row.get("worker") in reserved and "configDir" not in row and "guest" not in row:
                worker = row["worker"]
                message = f"Account {row.get('id')} used SSH worker {worker}. Set its worker to ssh:{worker} to keep that binding."
                raise PydanticCustomError("reserved_worker", "{message}", {"message": message})
        return data


@dataclass(frozen=True)
class ResolvedWorker:
    selector: str
    kind: Placement
    alias: str | None
    identity: str | None
    system: WorkerSystem | None = None


class UnknownWorkerError(ValueError):
    def __init__(self, alias: str) -> None:
        self.alias = alias
        super().__init__(f"unknown worker '{alias}'")


def resolve_worker(settings: PersonalisationSettings, selector: str | None) -> ResolvedWorker:
    kind, alias = parse_worker(selector)
    if alias is None:
        return ResolvedWorker(selector or kind, kind, None, None)
    for worker in settings.workers or ():
        if worker.id == alias:
            return ResolvedWorker(ssh_selector(alias), "ssh", alias, worker.identity, worker.os)
    raise UnknownWorkerError(alias)


REMOVED_SECURITY_LEVEL = "Remove securityLevel from project.json. Choose where a member runs with its account's worker."


class ProjectSettings(SettingsModel):
    schema_uri: Optional[str] = Field(None, alias="$schema")
    schema_version: SchemaVersion

    @model_validator(mode="before")
    @classmethod
    def _removed_level(cls, data: object) -> object:
        if isinstance(data, dict) and "securityLevel" in data:
            raise PydanticCustomError("removed_setting", REMOVED_SECURITY_LEVEL)
        return data


class ChannelState(SettingsModel):
    variable: str
    folder: str
    remove: list[str]
    token_file: str
    setup: str


class ChannelReady(SettingsModel):
    command: str
    plugin_folder: dict[str, str]


def _receiver_filename(name: str) -> str:
    if name == "." or ".." in name:
        raise ValueError("receiver PID files must be plain file names")
    return name


ReceiverFilename = Annotated[str, Field(pattern=r"^[^/\\:\x00-\x1f]+$"), AfterValidator(_receiver_filename)]


class ChannelPairing(SettingsModel):
    label: Text
    steps: list[Text] = Field(min_length=1)


class ChannelDescriptor(SettingsModel):
    schema_version: SchemaVersion
    id: Name
    launch: dict[str, list[str]]
    state: Optional[dict[str, ChannelState]] = None
    ready: Optional[ChannelReady] = None
    receiver_pid_files: Optional[dict[str, ReceiverFilename]] = None
    pairing: Optional[ChannelPairing] = None

    @model_validator(mode="after")
    def _pairing_state_required(self) -> "ChannelDescriptor":
        if self.pairing is not None and ("claude" not in self.launch or "claude" not in (self.state or {})):
            raise ValueError("pairing requires Claude launch arguments and state")
        return self


# Tool descriptor patterns use look-ahead, which needs Python's regular expressions.
class ToolModel(SettingsModel):
    model_config = ConfigDict(regex_engine="python-re")


NO_PARENT = r"(?!.*(?:^|[/\\])\.\.(?:[/\\]|$))"
RelativeFolder = Annotated[str, Field(pattern=rf"^(?![/\\]|[A-Za-z]:){NO_PARENT}.*$")]
EnvironmentName = Annotated[str, Field(pattern=r"^[A-Z_][A-Z0-9_]*$")]


def _listing_env_schema(schema: JsonSchemaValue) -> None:
    # patternProperties alone would leave keys outside the pattern unconstrained.
    ((pattern, value_schema),) = schema.pop("patternProperties").items()
    schema["propertyNames"] = {"pattern": pattern}
    schema["additionalProperties"] = value_schema


class Foundry(ToolModel):
    deployment_prefix: Text
    aliases: UniqueItems[list[Text]]


class MarketplaceListing(ToolModel):
    format: Literal["json"]
    collection_field: Optional[Text] = None
    root_field: Optional[Text] = None
    name_field: Text


class JsonListing(ToolModel):
    format: Literal["json"]
    collection_field: Optional[Text] = None
    id_field: Text
    marketplace_field: Optional[Text] = None
    enabled_field: Text


class Plugin(ToolModel):
    default_config_dir: Optional[Annotated[str, Field(pattern=rf"^{NO_PARENT}~/[^:]+$")]] = None
    installed_root: Optional[Annotated[str, Field(pattern=rf"^(?![/\\]|[A-Za-z]:|~[/\\]){NO_PARENT}.+$")]] = None
    marketplace_add: list[str]
    marketplace_add_ref: list[str]
    marketplace_remove: list[str]
    install: list[str]
    uninstall: list[str]
    marketplace_update: list[str]
    update: list[str]
    marketplace_listing: MarketplaceListing
    listing_env: Optional[Annotated[dict[EnvironmentName, str], Field(json_schema_extra=_listing_env_schema)]] = None
    marketplace_list: list[str]
    list_command: list[str] = Field(alias="list", description="Command arguments for the plugin listing. {marketplace} expands to the marketplace from the plugin ID.")
    listing: JsonListing


class Hooks(ToolModel):
    hint: str


class Platform(ToolModel):
    needs: UniqueItems[list[Name]]
    commands: list[Command]
    docs: str


class ScriptDownload(ToolModel):
    kind: Literal["script"]
    url: Text


# Per resolver: the properties it needs, the ones it does not allow, and its verification.
_RESOLVER_RULES = {
    "release-assets": (["metadata_url", "asset_pattern"], ["asset_name", "url", "checksum_url"], "asset-digest"),
    "lts-index": (["metadata_url", "asset_name", "url", "checksum_url"], ["asset_pattern"], "checksum-file"),
}
_ZIP_KIND = "zip"
_PATH_FOLDER = "path_folder"


def _binary_download_schema(schema: JsonSchemaValue, model: type[SettingsModel]) -> None:
    _settings_schema(schema, model)
    path_folder = to_camel(_PATH_FOLDER)
    rules: list[JsonSchemaValue] = [
        {
            "if": {"properties": {"kind": {"const": _ZIP_KIND}}},
            "then": {"required": [path_folder]},
            "else": {"properties": {path_folder: False}},
        }
    ]
    for resolver, (needed, refused, verification) in _RESOLVER_RULES.items():
        rules.append(
            {
                "if": {"properties": {"resolver": {"const": resolver}}},
                "then": {
                    "required": [to_camel(name) for name in needed],
                    "properties": {"verification": {"const": verification}, **dict.fromkeys(map(to_camel, refused), False)},
                },
            }
        )
    schema["allOf"] = rules


class BinaryDownload(ToolModel):
    model_config = ConfigDict(json_schema_extra=_binary_download_schema)

    kind: Literal["msi", "exe", "zip"]
    resolver: Literal["release-assets", "lts-index"]
    metadata_url: Optional[Text] = None
    asset_pattern: Optional[Annotated[Regex, Field(min_length=1)]] = None
    asset_name: Optional[Text] = None
    url: Optional[Text] = None
    checksum_url: Optional[Text] = None
    verification: Literal["asset-digest", "checksum-file"]
    arguments: list[str]
    path_folder: Optional[RelativeFolder] = None

    @model_validator(mode="after")
    def _kind_and_resolver_rules(self) -> Self:
        given = self.model_fields_set
        if self.kind == _ZIP_KIND and _PATH_FOLDER not in given:
            raise ValueError("a zip download needs pathFolder")
        if self.kind != _ZIP_KIND and _PATH_FOLDER in given:
            raise ValueError("only a zip download has pathFolder")
        needed, refused, verification = _RESOLVER_RULES[self.resolver]
        missing = [to_camel(name) for name in needed if name not in given]
        if missing:
            raise ValueError(f"resolver '{self.resolver}' needs {', '.join(missing)}")
        extra = [to_camel(name) for name in refused if name in given]
        if extra:
            raise ValueError(f"resolver '{self.resolver}' does not allow {', '.join(extra)}")
        if self.verification != verification:
            raise ValueError(f"resolver '{self.resolver}' needs verification '{verification}'")
        return self


Download = Annotated[Union[ScriptDownload, BinaryDownload], Field(discriminator="kind")]


class WindowsDownload(ToolModel):
    msi: Download
    zip: Download


class NpmInstall(ToolModel):
    check: Text
    command: Command


class Windows(ToolModel):
    winget_id: Text
    portable_command: Annotated[RelativeFolder, Field(min_length=1)]
    npm_when_available: Optional[NpmInstall] = None
    download: WindowsDownload


# How to find and install one program; the helpers in helpers.json have no hint.
class InstallRecipe(ToolModel):
    check: Command
    windows: Optional[Windows]
    macos: Platform
    linux: Platform


class Install(InstallRecipe):
    hint: str


class OverseerNameArgs(ToolModel):
    arguments: Annotated[list[str], Field(min_length=1, description="Overseer session naming arguments. Replace {name} in each argument with the display name.")]
    on_resume: bool = False


class MemberResume(ToolModel):
    directory: Annotated[str, Field(pattern=r"^[A-Za-z0-9][A-Za-z0-9_.-]*$")]
    argument_prefix: Text


class IdentityEnvironment(ToolModel):
    prefixes: list[EnvironmentName]
    config_variable: Optional[EnvironmentName] = None
    directory: Optional[Annotated[str, Field(pattern=r"^[A-Za-z0-9][A-Za-z0-9_.-]*$")]] = None


_PLUGIN_FIELDS = ("config_env", "overseer_args", "hooks", "install")
_PROFILE_FIELDS = (*_PLUGIN_FIELDS, "overseer_name_args", "member_resume", "allow_rules", "account_settings")
_WORKER_FIELDS = ("install_hint", "login_status_args")
_IDENTITY_FIELDS = ("config_variable", "directory")


def _tool_schema(schema: JsonSchemaValue, model: type[SettingsModel]) -> None:
    _settings_schema(schema, model)
    identity = list(map(to_camel, _IDENTITY_FIELDS))
    schema["if"] = {"required": ["plugin"]}
    schema["then"] = {
        "required": list(map(to_camel, _PLUGIN_FIELDS)),
        "properties": {"identityEnvironment": {"required": identity}, **dict.fromkeys(map(to_camel, _WORKER_FIELDS), False)},
    }
    schema["else"] = {
        "properties": {
            **dict.fromkeys(map(to_camel, _PROFILE_FIELDS), False),
            "identityEnvironment": {"properties": dict.fromkeys(identity, False)},
            "loginFiles": {"maxProperties": 0},
            "foundry": {"type": "null"},
        }
    }


class ToolDescriptor(ToolModel):
    model_config = ConfigDict(json_schema_extra=_tool_schema)

    schema_version: SchemaVersion
    id: Name
    command: Text
    config_env: Optional[EnvironmentName] = None
    signin_args: list[str]
    login_status_args: Optional[Annotated[list[Text], Field(min_length=1)]] = None
    login_files: dict[Literal["ready", "link"], Annotated[str, Field(pattern=r"^\.?[A-Za-z0-9][A-Za-z0-9_.-]*$")]]
    foundry: Optional[Foundry]
    overseer_args: Optional[list[str]] = None
    overseer_name_args: Optional[OverseerNameArgs] = None
    member_resume: Optional[MemberResume] = None
    minimum_member_version: Optional[Text] = None
    version_banner: Optional[Text] = None
    version_check_args: list[str] = Field(default_factory=list)
    identity_environment: Optional[IdentityEnvironment] = None
    allow_rules: Optional[UniqueItems[list[Text]]] = None
    account_settings: Optional[dict[str, dict[str, str]]] = None
    plugin: Optional[Plugin] = None
    hooks: Optional[Hooks] = None
    install: Optional[Install] = None
    install_hint: Optional[Text] = None

    @model_validator(mode="after")
    def _plugin_fields(self) -> Self:
        if self.plugin is None:
            for name in _PROFILE_FIELDS:
                if name in self.model_fields_set:
                    raise ValueError(f"{to_camel(name)} requires a plugin")
            if self.login_files or self.foundry is not None:
                raise ValueError("worker-only tools require empty loginFiles and null foundry")
        else:
            for name in _WORKER_FIELDS:
                if name in self.model_fields_set:
                    raise ValueError(f"plugin tools cannot declare {to_camel(name)}")
            for name in _PLUGIN_FIELDS:
                if name not in self.model_fields_set:
                    raise ValueError(f"a plugin requires {to_camel(name)}")
        if self.identity_environment is not None:
            for name in _IDENTITY_FIELDS:
                if (name in self.identity_environment.model_fields_set) != (self.plugin is not None):
                    raise ValueError("identityEnvironment requires configVariable and directory together for plugin tools only")
        return self


def read_descriptors[Descriptor: ToolDescriptor | ChannelDescriptor](root: Path, model: type[Descriptor], file_name: str) -> list[Descriptor]:
    paths = sorted((root / "skills").glob(f"legion-*/{file_name}"))
    descriptors = [model.model_validate_json(path.read_text(encoding="utf-8")) for path in paths]
    seen: set[str] = set()
    for descriptor in descriptors:
        if descriptor.id in seen:
            raise ValueError(f"duplicate {Path(file_name).stem} id '{descriptor.id}'")
        seen.add(descriptor.id)
    for path, descriptor in zip(paths, descriptors, strict=True):
        if path.parent.name != f"legion-{descriptor.id}":
            raise ValueError(f"descriptor id '{descriptor.id}' does not match its skill directory: {path}")
    return descriptors


class CatalogTool(ToolModel):
    id: Name
    command: Text
    config_env: EnvironmentName
    plugin: Plugin
    hooks: Hooks
    install_hint: str


class PluginPin(ToolModel):
    marketplace: Name
    plugin_id: Text
    source: Text
    tag: Text
    commit: Annotated[str, Field(pattern=r"^[0-9a-f]{40}$")]


class ToolsCatalog(ToolModel):
    schema_version: SchemaVersion
    tools: list[CatalogTool]
    wiki: Optional[PluginPin] = None


class HelpersCatalog(RootModel[dict[Name, InstallRecipe]]):
    model_config = ConfigDict(strict=True)


class PluginManifest(BaseModel):
    name: str
    version: str
