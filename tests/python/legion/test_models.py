import json
from collections.abc import Mapping
from pathlib import Path

import pytest
from jsonschema import Draft7Validator
from pydantic import (
    JsonValue,
    ValidationError,
)

from legion.core._schemas import generated_schemas
from legion.core._settings_models import (
    Channel,
    ChannelDescriptor,
    PersonalisationSettings,
    ProjectSettings,
    ToolDescriptor,
    container_name,
    parse_worker,
    placement,
    resolve_worker,
    ssh_alias,
)
from legion.core._validate import validate_text

REPO = Path(__file__).resolve().parents[3]
FIXTURES = REPO / "tests" / "fixtures"
SKILLS = REPO / "plugins" / "legion" / "skills"
COPILOT = SKILLS / "legion-copilot" / "tool.json"
AGY: dict[str, JsonValue] = {
    "schemaVersion": 1,
    "id": "agy",
    "command": "agy",
    "signinArgs": ["login"],
    "loginStatusArgs": ["login", "--status"],
    "loginFiles": {},
    "foundry": None,
    "installHint": "curl -fsSL https://antigravity.google/cli/install.sh | bash",
    "minimumMemberVersion": "1.5.30",
    "versionBanner": r"{version}(?:\r?\n)?",
    "identityEnvironment": {"prefixes": ["GEMINI_", "GOOGLE_", "AGY_"]},
}
LTS_ZIP: dict[str, JsonValue] = {
    "kind": "zip",
    "resolver": "lts-index",
    "metadataUrl": "https://example.test/index.json",
    "assetName": "tool.zip",
    "url": "https://example.test/tool.zip",
    "checksumUrl": "https://example.test/sums.txt",
    "verification": "checksum-file",
    "arguments": [],
    "pathFolder": "tool",
}


def problems(error: pytest.ExceptionInfo[ValidationError]) -> list[str]:
    found: list[str] = []
    for problem in error.value.errors():
        where = ".".join(str(part) for part in problem["loc"])
        found.append(f"{where}: {problem['msg']}" if where else problem["msg"])
    return found


def with_download(download: dict[str, JsonValue]) -> str:
    data = json.loads(COPILOT.read_text(encoding="utf-8"))
    data["install"]["windows"]["download"]["zip"] = download
    return json.dumps(data)


@pytest.mark.parametrize("path", [*sorted(SKILLS.glob("legion-*/tool.json")), FIXTURES / "tools" / "legion-fourth" / "tool.json"], ids=lambda path: path.parent.name)
def test_every_tool_descriptor_is_accepted(path: Path) -> None:
    assert ToolDescriptor.model_validate_json(path.read_text(encoding="utf-8")).schema_version == 1


def test_agy_descriptor_is_exact() -> None:
    assert json.loads((SKILLS / "legion-agy/tool.json").read_bytes()) == AGY
    tool = ToolDescriptor.model_validate(AGY)
    assert tool.member_resume is None
    assert tool.version_check_args == []


def test_worker_only_descriptor_shapes() -> None:
    schema = Draft7Validator(json.loads(generated_schemas()["tool.schema.json"]))
    plugin = json.loads(COPILOT.read_bytes())
    worker: dict[str, JsonValue] = AGY | {"id": "reviewer"}
    for valid in (plugin, worker, {key: value for key, value in worker.items() if key not in ("installHint", "loginStatusArgs")}):
        ToolDescriptor.model_validate(valid)
        schema.validate(valid)

    def reject(data: Mapping[str, JsonValue]) -> None:
        with pytest.raises(ValidationError):
            ToolDescriptor.model_validate(data)
        assert not schema.is_valid(data)

    reject(plugin | {"installHint": worker["installHint"]})
    reject(plugin | {"loginStatusArgs": worker["loginStatusArgs"]})
    reject(worker | {"loginStatusArgs": None})
    reject(worker | {"loginStatusArgs": []})
    reject(worker | {"installHint": None})
    reject(worker | {"installHint": ""})
    for key in ("plugin", "hooks", "install", "configEnv", "overseerArgs"):
        reject({name: value for name, value in plugin.items() if name != key})
        reject(worker | {key: plugin[key]})
        reject(worker | {key: None})
    reject(plugin | {"identityEnvironment": worker["identityEnvironment"]})
    for key in ("overseerNameArgs", "memberResume", "loginFiles", "foundry", "identityEnvironment"):
        reject(worker | {key: plugin[key]})
    for key in ("configVariable", "directory"):
        partial: dict[str, JsonValue] = {"prefixes": [], key: plugin["identityEnvironment"][key]}
        reject(plugin | {"identityEnvironment": partial})
        reject(worker | {"identityEnvironment": partial})


@pytest.mark.parametrize("path", [*sorted(SKILLS.glob("legion-*/channel.json")), *sorted((FIXTURES / "channels").glob("*/channel.json"))], ids=lambda path: path.parent.name)
def test_every_channel_descriptor_is_accepted(path: Path) -> None:
    assert ChannelDescriptor.model_validate_json(path.read_text(encoding="utf-8")).launch


@pytest.mark.parametrize("name", ["valid-owner", "valid-foundry", "invalid-tool", "invalid-duplicate", "invalid-foundry-default", "invalid-foundry-alias"])
def test_settings_with_the_right_shape_are_accepted(name: str) -> None:
    # Unknown tools and duplicate ids are reference problems; validate reports them after the shape passes.
    PersonalisationSettings.model_validate_json((FIXTURES / "personalisation" / f"{name}.json").read_text(encoding="utf-8"))


def test_project_file_is_accepted() -> None:
    ProjectSettings.model_validate_json((FIXTURES / "project" / "valid.json").read_text(encoding="utf-8"))


@pytest.mark.parametrize(
    ("path", "expected"),
    [
        ("personalisation/invalid-version.json", ["schemaVersion: Field required"]),
        ("personalisation/invalid-id.json", ["agents.0.id: String should match pattern '^[a-z][a-z0-9-]*$'"]),
    ],
)
def test_wrong_settings_shape_names_every_problem(path: str, expected: list[str]) -> None:
    with pytest.raises(ValidationError) as error:
        PersonalisationSettings.model_validate_json((FIXTURES / path).read_text(encoding="utf-8"))
    assert problems(error) == expected


def test_wrong_project_shape_names_every_problem() -> None:
    with pytest.raises(ValidationError) as error:
        ProjectSettings.model_validate_json((FIXTURES / "validate" / "invalid-project.json").read_text(encoding="utf-8"))
    assert problems(error) == ["schemaVersion: Input should be less than or equal to 1", "extra: Extra inputs are not permitted"]


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ('{"schemaVersion": true}', "schemaVersion: Input should be a valid integer"),
        ('{"schemaVersion": 1, "$schema": null}', "Value error, '$schema' must not be null"),
        ('{"schemaVersion": "1"}', "schemaVersion: Input should be a valid integer"),
    ],
)
def test_project_rejects_json_types_the_schema_rejects(text: str, expected: str) -> None:
    with pytest.raises(ValidationError) as error:
        ProjectSettings.model_validate_json(text)
    assert problems(error) == [expected]


def test_channel_row_requires_one_guardian_and_rejects_accounts() -> None:
    row = {"id": "tg", "kind": "telegram", "target": "1"}
    text = json.dumps({"schemaVersion": 1, "agents": [], "channels": [row | {"accounts": ["a"]}]})
    with pytest.raises(ValidationError) as error:
        PersonalisationSettings.model_validate_json(text)
    assert problems(error) == ["channels.0.guardian: Field required", "channels.0.accounts: Extra inputs are not permitted"]
    valid = PersonalisationSettings.model_validate({"schemaVersion": 1, "agents": [], "channels": [row | {"guardian": "keeper"}]})
    assert valid.channels[0].model_dump(exclude_none=True) == row | {"guardian": "keeper"}


def test_lts_index_zip_download_is_accepted() -> None:
    ToolDescriptor.model_validate_json(with_download(LTS_ZIP))


@pytest.mark.parametrize(
    ("change", "message"),
    [
        ({"pathFolder": None}, "a zip download needs pathFolder"),
        ({"kind": "msi"}, "only a zip download has pathFolder"),
        ({"assetPattern": "x"}, "resolver 'lts-index' does not allow assetPattern"),
        ({"checksumUrl": None}, "resolver 'lts-index' needs checksumUrl"),
        ({"verification": "asset-digest"}, "resolver 'lts-index' needs verification 'checksum-file'"),
        ({"resolver": "release-assets", "assetName": None, "url": None, "checksumUrl": None}, "resolver 'release-assets' needs assetPattern"),
    ],
)
def test_download_rules_follow_kind_and_resolver(change: dict[str, JsonValue], message: str) -> None:
    download: dict[str, JsonValue] = {key: value for key, value in (LTS_ZIP | change).items() if value is not None}
    with pytest.raises(ValidationError) as error:
        ToolDescriptor.model_validate_json(with_download(download))
    assert [problem.split("Value error, ")[-1] for problem in problems(error)] == [message]


@pytest.mark.parametrize(
    ("pointer", "value"),
    [
        (("install", "windows", "download", "zip", "assetPattern"), "("),
        (("plugin", "listing", "marketplaceField"), ""),
        (("allowRules",), ["x", "x"]),
        (("plugin", "defaultConfigDir"), "/abs"),
        (("plugin", "listingEnv"), {"lower": "1"}),
        (("foundry", "aliases"), ["a", "a"]),
        (("hooks", "extra"), ""),
        (("install", "windows", "portableCommand"), "C:/x.exe"),
        (("plugin", "installedRoot"), "~/x"),
    ],
)
def test_tool_descriptor_rejects_broken_values(pointer: tuple[str, ...], value: JsonValue) -> None:
    data = json.loads(COPILOT.read_text(encoding="utf-8"))
    target = data
    for key in pointer[:-1]:
        target = target[key]
    target[pointer[-1]] = value
    with pytest.raises(ValidationError) as error:
        ToolDescriptor.model_validate_json(json.dumps(data))
    (problem,) = problems(error)
    assert problem.startswith(pointer[0])
    assert pointer[-1] in problem


def test_tool_foundry_and_windows_may_be_null() -> None:
    data = json.loads(COPILOT.read_text(encoding="utf-8"))
    data["foundry"] = None
    data["install"]["windows"] = None
    tool = ToolDescriptor.model_validate_json(json.dumps(data))
    assert tool.foundry is None
    assert tool.install is not None
    assert tool.install.windows is None


def test_committed_schemas_match_generated_output() -> None:
    schema_dir = REPO / "plugins" / "legion" / "schemas"
    committed = {path.name: path.read_text(encoding="utf-8") for path in schema_dir.glob("*.schema.json")}
    assert committed == generated_schemas()
    strategy = {"goal", "milestone", "task", "backlog-item", "closed-item", "goal-list", "goal-show", "backlog-list"}
    assert {f"{name}.schema.json" for name in strategy} <= set(committed)


def test_channel_rejects_unknown_settings() -> None:
    row = {"id": "chat", "kind": "telegram", "target": "1", "guardian": "keeper"}
    assert Channel.model_validate(row).id == "chat"
    with pytest.raises(ValidationError) as error:
        Channel.model_validate(row | {"unknown": True})
    assert problems(error) == ["unknown: Extra inputs are not permitted"]


def test_agent_command_is_a_non_empty_text_and_stays_in_field_order() -> None:
    data = json.loads((FIXTURES / "personalisation" / "valid-owner.json").read_text(encoding="utf-8"))
    settings = PersonalisationSettings.model_validate(data)
    assert [agent.command for agent in settings.agents] == [None] * 5 + ["~/bin/codex-custom"]
    dumped = json.loads(settings.model_dump_json(by_alias=True, exclude_none=True))
    assert list(dumped["agents"][5]) == ["id", "tool", "configDir", "command"]
    data["agents"][5]["command"] = ""
    with pytest.raises(ValidationError) as error:
        PersonalisationSettings.model_validate(data)
    assert problems(error) == ["agents.5.command: String should have at least 1 character"]


IDENTITY = "5b1e" + "0" * 28
LOCAL_ACCOUNT: dict[str, JsonValue] = {"id": "claude-a", "tool": "claude", "configDir": "~/.legion/agents/claude-a"}
FOUNDRY_PROVIDER: dict[str, JsonValue] = {"kind": "foundry", "endpoint": "https://a", "default": "d", "deployments": [{"name": "d"}]}
REMOTE_ACCOUNT: dict[str, JsonValue] = {"id": "claude-remote", "tool": "claude", "worker": "build-box"}


def personalisation(agents: list[dict[str, JsonValue]], workers: list[dict[str, JsonValue]] | None = None) -> dict[str, JsonValue]:
    data: dict[str, JsonValue] = {"schemaVersion": 1, "agents": list(agents), "channels": []}
    if workers is not None:
        data["workers"] = list(workers)
    return data


def schema_problems(data: dict[str, JsonValue]) -> int:
    schema = json.loads(generated_schemas()["personalisation.schema.json"])
    return len(list(Draft7Validator(schema).iter_errors(data)))


def test_remote_account_and_its_worker_are_accepted_without_a_folder() -> None:
    data = personalisation([LOCAL_ACCOUNT, REMOTE_ACCOUNT], [{"id": "build-box", "identity": IDENTITY}])
    settings = PersonalisationSettings.model_validate(data)
    assert settings.workers is not None
    assert settings.workers[0].identity == IDENTITY
    assert settings.agents[1].worker == "build-box"
    assert settings.model_dump(by_alias=True, exclude_none=True)["agents"][1] == REMOTE_ACCOUNT
    assert schema_problems(data) == 0


def test_settings_without_workers_stay_without_them() -> None:
    settings = PersonalisationSettings.model_validate(personalisation([LOCAL_ACCOUNT]))
    assert settings.workers is None
    assert "workers" not in settings.model_dump(by_alias=True, exclude_none=True)


@pytest.mark.parametrize(
    ("account", "destination", "alias"),
    [
        (LOCAL_ACCOUNT, "local", None),
        (LOCAL_ACCOUNT | {"worker": "local"}, "local", None),
        (LOCAL_ACCOUNT | {"worker": "container"}, "container", None),
        (LOCAL_ACCOUNT | {"worker": "container:analysis"}, "container", None),
        (REMOTE_ACCOUNT, "ssh", "build-box"),
        (REMOTE_ACCOUNT | {"worker": "ssh:container"}, "ssh", "container"),
        (REMOTE_ACCOUNT | {"worker": "ssh:local"}, "ssh", "local"),
    ],
)
def test_account_placement_records_match_the_schema(account: dict[str, JsonValue], destination: str, alias: str | None) -> None:
    data = personalisation([account], [{"id": name, "identity": IDENTITY} for name in ("local", "container", "build-box")])
    settings = PersonalisationSettings.model_validate(data)
    assert (placement(settings.agents[0]), ssh_alias(settings.agents[0])) == (destination, alias)
    assert schema_problems(data) == 0
    assert validate_text("personalisation", json.dumps(data)) == []


@pytest.mark.parametrize(("selector", "name"), [("container", None), ("container:analysis", "analysis"), ("container:analysis-2", "analysis-2"), ("container:com0", "com0")])
def test_container_selector_is_preserved_without_an_ssh_alias(selector: str, name: str | None) -> None:
    data = personalisation([LOCAL_ACCOUNT | {"worker": selector}])
    settings = PersonalisationSettings.model_validate(data)
    assert schema_problems(data) == 0
    assert parse_worker(selector) == ("container", None)
    resolved = resolve_worker(settings, settings.agents[0].worker)
    assert (resolved.kind, resolved.alias, resolved.identity, resolved.selector) == ("container", None, None, selector)
    assert container_name(resolved.selector) == name


@pytest.mark.parametrize(
    ("selector", "message"),
    [
        ("container:con", "Use a lowercase container name starting with a letter."),
        ("container:lpt9", "Use a lowercase container name starting with a letter."),
        ("container:default", "Use container for Legion's default container."),
    ],
)
def test_settings_refuse_reserved_named_container_selectors(selector: str, message: str) -> None:
    data = personalisation([LOCAL_ACCOUNT | {"worker": selector}])
    assert validate_text("personalisation", json.dumps(data)) == [f"$: agents[0].worker: Value error, {message}; run legion setup to update your settings"]
    assert schema_problems(data) == 1


@pytest.mark.parametrize("selector", ["container:", "container:Bad_Name", "container:-analysis", "ssh:container"])
def test_container_name_requires_a_valid_container_suffix(selector: str) -> None:
    assert container_name(selector) is None
    assert parse_worker(selector)[0] == "ssh"


@pytest.mark.parametrize("alias", ["container", "local"])
def test_old_reserved_alias_binding_requires_qualification(alias: str) -> None:
    data = personalisation([REMOTE_ACCOUNT | {"worker": alias}], [{"id": alias, "identity": IDENTITY}])
    assert validate_text("personalisation", json.dumps(data)) == [f"Account claude-remote used SSH worker {alias}. Set its worker to ssh:{alias} to keep that binding."]


def test_qualified_alias_requires_ssh_enrollment() -> None:
    data = personalisation([REMOTE_ACCOUNT | {"worker": "ssh:container"}])
    assert validate_text("personalisation", json.dumps(data)) == ["agents: account 'claude-remote' names unknown worker 'container'"]


@pytest.mark.parametrize("value", [True, False, None])
def test_guest_is_rejected_by_presence_with_account_specific_guidance(value: bool | None) -> None:
    data = personalisation([LOCAL_ACCOUNT | {"guest": value}])
    issues = validate_text("personalisation", json.dumps(data))
    expected = (
        "Remove guest from local account claude-a."
        if value is False
        else "Account claude-a uses the removed guest setting. Remove the old account record and re-add it with legion account add claude claude-a --container default. Keep its folder."
    )
    assert issues == [expected]
    assert schema_problems(data) > 0


@pytest.mark.parametrize("value", ["standard", "contained", None, False])
def test_project_security_level_is_rejected_by_presence(value: str | bool | None) -> None:
    data = {"schemaVersion": 1, "securityLevel": value}
    assert validate_text("project", json.dumps(data)) == ["Remove securityLevel from project.json. Choose where a member runs with its account's worker."]
    assert not Draft7Validator(json.loads(generated_schemas()["project.schema.json"])).is_valid(data)


@pytest.mark.parametrize(
    ("account", "expected"),
    [
        (REMOTE_ACCOUNT | {"configDir": "~/x"}, "agents.0: Value error, an account on a worker does not allow configDir"),
        (REMOTE_ACCOUNT | {"command": "x"}, "agents.0: Value error, an account on a worker does not allow command"),
        (REMOTE_ACCOUNT | {"provider": FOUNDRY_PROVIDER}, "agents.0: Value error, an account on a worker does not allow provider"),
        ({"id": "claude-a", "tool": "claude"}, "agents.0.configDir: Field required"),
        (REMOTE_ACCOUNT | {"worker": "container"}, "agents.0.configDir: Field required"),
        (REMOTE_ACCOUNT | {"worker": "container:analysis"}, "agents.0.configDir: Field required"),
        (LOCAL_ACCOUNT | {"worker": "container", "provider": FOUNDRY_PROVIDER}, "agents.0: Value error, an account on a container does not allow provider"),
        (LOCAL_ACCOUNT | {"worker": "container", "command": "wrapper"}, "agents.0: Value error, an account on a container does not allow command"),
    ],
)
def test_account_folder_rules_follow_the_worker(account: dict[str, JsonValue], expected: str) -> None:
    data = personalisation([account], [{"id": "build-box", "identity": IDENTITY}])
    with pytest.raises(ValidationError) as error:
        PersonalisationSettings.model_validate(data)
    assert problems(error) == [expected]
    assert schema_problems(data) > 0


@pytest.mark.parametrize("identity", ["", "5B1E" + "0" * 28, "5b1e", "5b1e" + "0" * 29, "g" * 32])
def test_worker_identity_is_32_lowercase_hex(identity: str) -> None:
    with pytest.raises(ValidationError):
        PersonalisationSettings.model_validate(personalisation([], [{"id": "build-box", "identity": identity}]))


def test_worker_id_uses_the_name_grammar() -> None:
    with pytest.raises(ValidationError):
        PersonalisationSettings.model_validate(personalisation([], [{"id": "Build Box", "identity": IDENTITY}]))
