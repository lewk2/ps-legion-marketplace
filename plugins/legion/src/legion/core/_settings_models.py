import re
from collections.abc import Sequence
from dataclasses import dataclass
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
    PrivateAttr,
    RootModel,
    ValidationError,
    field_validator,
    model_validator,
)
from pydantic.alias_generators import to_camel
from pydantic.json_schema import JsonSchemaValue
from pydantic_core import InitErrorDetails, PydanticCustomError

from legion.core._plugin import NAME_PATTERN

DEFAULT_REREAD_HOURS = 2


def _unique[Items: Sequence[str]](items: Items) -> Items:
    if len(set(items)) < len(items):
        raise ValueError("items must be unique")
    return items


# Apply constraints on the list before checking its uniqueness.
_StringList = TypeVar("_StringList", bound=Sequence[str])
UniqueItems = Annotated[_StringList, Field(json_schema_extra={"uniqueItems": True}), AfterValidator(_unique)]


def _regex(pattern: str) -> str:
    try:
        re.compile(pattern)
    except re.error as error:
        raise ValueError(f"not a regular expression: {error}") from None
    return pattern


Regex = Annotated[str, Field(json_schema_extra={"format": "regex"}), AfterValidator(_regex)]


def _version_banner(banner: str) -> str:
    probe = _regex(banner.replace("{version}", "(?P<version>0)", 1))
    if "version" not in re.compile(probe).groupindex:
        raise ValueError("the banner must capture {version}")
    return banner


_EXECUTABLE_PATTERN = r"^[A-Za-z0-9](?:[A-Za-z0-9_.-]*[A-Za-z0-9_-])?$"
Executable = Annotated[str, Field(pattern=_EXECUTABLE_PATTERN)]


def _named_command(words: list[str]) -> list[str]:
    if not re.fullmatch(_EXECUTABLE_PATTERN, words[0]):
        raise ValueError("the first word must be an executable basename")
    return words


def _command_schema(schema: JsonSchemaValue) -> None:
    # Draft-07 tuple validation lets us constrain the first array item.
    items = schema["items"]
    schema["items"] = [{**items, "pattern": _EXECUTABLE_PATTERN}]
    schema["additionalItems"] = items


Command = Annotated[list[str], Field(min_length=1, json_schema_extra=_command_schema), AfterValidator(_named_command)]


def _schema_version_const(schema: JsonSchemaValue) -> None:
    schema["const"] = schema.pop("minimum")
    schema.pop("maximum")


# Account, tool and channel ids; an id names files under the legion home, so it cannot hold a path.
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


def _agent_schema(schema: JsonSchemaValue, model: type[SettingsModel]) -> None:
    _settings_schema(schema, model)
    schema["required"] = [name for name in schema["required"] if name != "configDir"]
    del schema["properties"]["configDir"]["default"]
    schema["if"] = {"required": ["worker"], "properties": {"worker": {"not": {"anyOf": [{"const": "local"}, {"pattern": _CONTAINER_PATTERN}]}}}}
    schema["then"] = {"properties": {to_camel(name): False for name in _REMOTE_REFUSED}}
    schema["else"] = {
        "required": ["configDir"],
        "if": {"required": ["worker"], "properties": {"worker": {"pattern": _CONTAINER_PATTERN}}},
        "then": {"properties": dict.fromkeys(_CONTAINER_REFUSED, False)},
    }


class Agent(SettingsModel):
    model_config = ConfigDict(json_schema_extra=_agent_schema)

    id: Name = Field(description="Unique lowercase hyphenated account id.")
    tool: Name = Field(description="CLI provider.")
    # Unset only for a remote account, which the validator below enforces; typed as text so code for accounts on this machine stays simple.
    config_dir: Text = Field(cast(str, None), description="Concrete account configuration folder. New accounts use ~/.legion/agents/<id>/. A remote account has none: its folder is on the worker.")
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
        if destination == "local":
            return self
        refused = _REMOTE_REFUSED if destination == "ssh" else _CONTAINER_REFUSED
        extra = [to_camel(name) for name in refused if name in self.model_fields_set]
        if extra:
            location = "a worker" if destination == "ssh" else "a container"
            raise ValueError(f"an account on {location} does not allow {', '.join(extra)}")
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


def _receiver_filename(name: str) -> str:
    if name == "." or ".." in name:
        raise ValueError("receiver PID files must be plain file names")
    return name


ReceiverFilename = Annotated[str, Field(pattern=r"^[^/\\:\x00-\x1f]+$"), AfterValidator(_receiver_filename)]


class ChannelState(SettingsModel):
    variable: str
    folder: str
    remove: list[str]
    token_file: ReceiverFilename | None = None
    credential: Literal["os-vault"] | None = None
    setup: str

    @model_validator(mode="after")
    def _credential_source(self) -> Self:
        if (self.token_file is None) == (self.credential is None):
            raise ValueError("channel state requires exactly one of tokenFile and credential")
        return self


class ChannelPairing(SettingsModel):
    label: Text
    steps: list[Text] = Field(min_length=1)


class ChannelTool(SettingsModel):
    attach: list[str]
    prompt_separator: Optional[Text] = None
    plugin_folder: Optional[Text] = None
    state: Optional[ChannelState] = None
    receiver_pid_file: Optional[ReceiverFilename] = None
    pairing: Optional[ChannelPairing] = None
    listener: bool = False
    command: Optional[Text] = None


class ChannelDescriptor(SettingsModel):
    schema_version: SchemaVersion
    id: Name
    state: Optional[ChannelState] = None
    _tools: dict[str, ChannelTool] = PrivateAttr(default_factory=dict)

    @property
    def tools(self) -> dict[str, ChannelTool]:
        return self._tools

    @property
    def uses_vault(self) -> bool:
        return self.state is not None and self.state.credential == "os-vault"

    @property
    def pairing_tool(self) -> str | None:
        return next((name for name, ref in self.tools.items() if ref.pairing), None)

    @property
    def pairing(self) -> ChannelPairing | None:
        return self.tools[self.pairing_tool].pairing if self.pairing_tool else None

    @property
    def receiver_pid_files(self) -> dict[str, str]:
        return {name: ref.receiver_pid_file for name, ref in self.tools.items() if ref.receiver_pid_file}

    @property
    def states(self) -> dict[str, ChannelState]:
        return {name: state for name, ref in self.tools.items() if (state := ref.state or self.state)}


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
    preferred_token: Text | None = None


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
    manifest_path: Annotated[str, Field(pattern=rf"^{NO_PARENT}[A-Za-z0-9_.-]+(?:/[A-Za-z0-9_.-]+)*$")] = "plugin.json"
    root_env: EnvironmentName | None = None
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
    rules_file: Annotated[str, Field(pattern=r"^[A-Za-z0-9][A-Za-z0-9_.-]*\.md$")] | None = None
    import_prefix: Text | None = None
    thread_evidence: Annotated[list[Text], Field(min_length=3, max_length=3, description="Launch thread for resume and inbox nudges (event field, matching value, and ID field).")] | None = None
    turn_end: Annotated[list[Text], Field(min_length=2, max_length=2, description="Event field and matching value.")] | None = None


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
    container: bool = False
    ssh_systems: UniqueItems[list[WorkerSystem]] = Field(default_factory=list)


class OverseerNameArgs(ToolModel):
    arguments: Annotated[list[str], Field(min_length=1, description="Overseer session naming arguments. Replace {name} in each argument with the display name.")]
    on_resume: bool = False


class MemberResume(ToolModel):
    directory: Annotated[str, Field(pattern=r"^[A-Za-z0-9][A-Za-z0-9_.-]*$")]
    argument_prefix: Text


class IdentityEnvironment(ToolModel):
    local_presence_only: bool = False
    requires_terminal: bool = False
    prefixes: list[EnvironmentName] = Field(default_factory=list)
    config_variable: EnvironmentName | None = None
    directory: Annotated[str, Field(pattern=r"^[A-Za-z0-9][A-Za-z0-9_.-]*$")] | None = None
    reserved: list[EnvironmentName] = Field(default_factory=list)
    grant_prefixes: list[EnvironmentName] = Field(default_factory=list)
    clear_on_launch: list[EnvironmentName] = Field(default_factory=list)
    probe_defaults: dict[EnvironmentName, str] = Field(default_factory=dict)
    guest_defaults: dict[EnvironmentName, str] = Field(default_factory=dict)


class ToolDescriptor(ToolModel):
    schema_version: SchemaVersion
    id: Name
    command: Executable
    config_env: EnvironmentName
    signin_args: list[str]
    login_files: dict[Literal["ready", "link"], Annotated[str, Field(pattern=r"^\.?[A-Za-z0-9][A-Za-z0-9_.-]*$")]]
    foundry: Optional[Foundry]
    roles: Annotated[UniqueItems[list[Literal["overseer", "member"]]], Field(min_length=1, description="Roles the tool supports. The overseer role also needs overseerArgs.")]
    overseer_args: list[str] = Field(default_factory=list)
    inbox_queue_args: list[str] = Field(default_factory=list)
    overseer_name_args: Optional[OverseerNameArgs] = None
    member_resume: Optional[MemberResume] = None
    minimum_member_version: Optional[Text] = None
    version_banner: Optional[Annotated[str, Field(pattern=r"\{version\}", json_schema_extra={"format": "regex"}), AfterValidator(_version_banner)]] = None
    version_check_args: list[str] = Field(default_factory=list)
    identity_environment: Optional[IdentityEnvironment] = None
    allow_rules: Optional[UniqueItems[list[Text]]] = None
    account_settings: Optional[dict[str, dict[str, str]]] = None
    plugin: Plugin
    hooks: Hooks
    install: Install

    @model_validator(mode="after")
    def _overseer_needs_arguments(self) -> Self:
        if "overseer" in self.roles and "overseer_args" not in self.model_fields_set:
            raise ValueError("a tool with the overseer role needs overseerArgs")
        return self

    @property
    def presence_only(self) -> bool:
        return bool(self.identity_environment and self.identity_environment.local_presence_only and "ready" in self.login_files)


class CatalogTool(ToolModel):
    id: Name
    command: Executable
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
