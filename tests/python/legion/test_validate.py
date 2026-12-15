import json
import shutil
import subprocess
import sys
from pathlib import Path
from typing import Any

import pytest
from cli_runner import run
from jsonschema import Draft7Validator
from pydantic import ValidationError

from legion.core import _home, _validate
from legion.core._settings_models import PersonalisationSettings, ToolDescriptor

if sys.platform == "win32":
    import _winapi

REPO = Path(__file__).resolve().parents[3]
FIXTURES = REPO / "tests" / "fixtures"
RECORDED = json.loads((FIXTURES / "validate" / "old-behaviour.json").read_text(encoding="utf-8"))
OWNER = FIXTURES / "personalisation" / "valid-owner.json"
FOUNDRY = FIXTURES / "personalisation" / "valid-foundry.json"
SUFFIX = "; run legion setup to update your settings"
OLD_CHANNEL_ROWS = "Replace accounts in each channel row with its guardian in personalisation.json, then run legion validate."


def test_agy_rejects_second_registration() -> None:
    first = {"id": "reviewer", "tool": "agy", "configDir": "~/first"}
    second = {"id": "another", "tool": "agy", "configDir": "~/second"}
    data = {"schemaVersion": 1, "agents": [first, second], "channels": []}
    with pytest.raises(ValidationError, match="only one agy"):
        PersonalisationSettings.model_validate(data)
    assert "only one agy" in _validate.validate_text("personalisation", json.dumps(data))[0]


@pytest.mark.parametrize(
    "options",
    [
        {"command": "custom"},
        {"provider": {"kind": "foundry", "endpoint": "https://example.org", "deployments": [{"name": "model"}], "default": "model"}},
        {"worker": "container"},
        {"worker": "build-box"},
    ],
)
def test_agy_requires_stock_local_registration(options: dict[str, Any]) -> None:
    agent = {"id": "reviewer", "tool": "agy", **options}
    if options.get("worker") != "build-box":
        agent["configDir"] = "~/reviewer"
    data = {"schemaVersion": 1, "agents": [agent], "channels": []}
    assert _validate.validate_text("personalisation", json.dumps(data), references=False)
    schema = json.loads((REPO / "plugins/legion/schemas/personalisation.schema.json").read_bytes())
    assert not Draft7Validator(schema).is_valid(data)


def test_agy_discovery_rejects_duplicate_ids(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    agent = {"id": "reviewer", "tool": "agy", "configDir": "~/.legion/agents/reviewer"}
    settings = json.dumps({"schemaVersion": 1, "agents": [agent], "channels": []})
    assert _validate.validate_text("personalisation", settings) == []
    source = REPO / "plugins/legion/skills/legion-agy"
    for name in ("legion-agy", "legion-copy"):
        shutil.copytree(source, tmp_path / "skills" / name)
    monkeypatch.setattr(_validate, "PLUGIN_ROOT", tmp_path)
    with pytest.raises(ValueError, match="duplicate tool id 'agy'"):
        _validate.load_descriptors(ToolDescriptor, "tool.json")
    with pytest.raises(ValueError, match="duplicate tool id 'agy'"):
        _validate.load_tool_descriptor("agy")


def test_old_rows_give_the_line_first_and_keep_schema_issues() -> None:
    path = FIXTURES / "validate" / "old-channel-rows.json"
    issues = _validate.validate("personalisation", path)
    assert issues[0] == OLD_CHANNEL_ROWS
    assert len(issues) == 3
    assert issues[1].startswith("$: channels[1].guardian: ")
    assert issues[2] == "$: extra: Extra inputs are not permitted" + SUFFIX

    data = json.loads(path.read_text(encoding="utf-8"))
    del data["extra"]
    for row, guardian in zip(data["channels"][:2], ("keeper-a", "keeper-b"), strict=True):
        del row["accounts"]
        row["guardian"] = guardian
    assert _validate.validate_text("personalisation", json.dumps(data)) == ["unknown channel kind 'unknown'"]
    assert _validate.validate_text("personalisation", '{"schemaVersion":1,"agents":[],"channels":[]}') == []


def test_two_rows_of_one_kind_for_one_guardian_are_reported() -> None:
    row = {"kind": "telegram", "target": "1", "guardian": "keeper"}
    data = {"schemaVersion": 1, "agents": [], "channels": [row | {"id": "first"}, row | {"id": "second"}]}
    assert _validate.validate_text("personalisation", json.dumps(data)) == ["channel 'second': Guardian keeper already owns telegram channel 'first'"]


def write_bom_crlf(path: Path) -> Path:
    text = OWNER.read_text(encoding="utf-8").replace("\r\n", "\n").replace("\n", "\r\n")
    path.write_bytes(b"\xef\xbb\xbf" + text.encode("utf-8"))
    return path


# A tool case is the real descriptor with one edit: the value at a JSON pointer path, or no property there.
def edited_descriptor(case: dict[str, Any]) -> Any:
    data = json.loads((REPO / "plugins" / "legion" / "skills" / f"legion-{case['tool']}" / "tool.json").read_text(encoding="utf-8"))
    if "path" not in case:
        return data
    *parents, last = case["path"].split("/")[1:]
    target = data
    for key in parents:
        target = target[int(key)] if isinstance(target, list) else target[key]
    key = int(last) if isinstance(target, list) else last
    if "value" in case:
        target[key] = case["value"]
    else:
        del target[key]
    return data


@pytest.mark.parametrize("case", RECORDED["validate"], ids=lambda case: case["name"])
def test_verdict_and_semantic_messages_match_the_recorded_old_run(case: dict[str, Any]) -> None:
    issues = _validate.validate(case["kind"], REPO / case["path"])
    assert (1 if issues else 0) == case["exit"]
    if not case["output"] or not case["output"][0].startswith("$:"):
        assert issues == case["output"]
        return
    assert len(issues) == len(case["output"])
    for issue in issues:
        assert issue.startswith("$: ")
        assert issue.endswith(SUFFIX)
        assert "\n" not in issue
        assert "  " not in issue
    if case["name"] == "invalid-version":
        assert "schemaVersion" in issues[0]


def test_every_schema_problem_is_one_framed_line_with_its_location() -> None:
    assert _validate.validate("personalisation", FIXTURES / "validate" / "invalid-schema-multi.json") == [
        f"$: {problem}{SUFFIX}"
        for problem in (
            "schemaVersion: Input should be less than or equal to 1",
            "agents[0].id: String should match pattern '^[a-z][a-z0-9-]*$'",
            "agents[0].configDir: Field required",
            "extra: Extra inputs are not permitted",
        )
    ]


def test_a_broken_descriptor_is_one_framed_line(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    skill = tmp_path / "skills" / "legion-broken"
    skill.mkdir(parents=True)
    (skill / "tool.json").write_text('{"schemaVersion": 1}', encoding="utf-8")
    monkeypatch.setattr(_validate, "PLUGIN_ROOT", tmp_path)
    (issue,) = _validate.validate("personalisation", OWNER)
    assert issue.startswith("$: ")
    assert "ToolDescriptor" in issue
    assert issue.endswith(SUFFIX)


def test_bom_with_crlf_is_accepted(tmp_path: Path) -> None:
    assert _validate.validate("personalisation", write_bom_crlf(tmp_path / "bom-crlf.json")) == []


def test_missing_file_is_one_framed_line(tmp_path: Path) -> None:
    (issue,) = _validate.validate("personalisation", tmp_path / "no-such-file.json")
    assert issue.startswith("$: ")
    assert "no-such-file.json" in issue
    assert issue.endswith(SUFFIX)


def test_duplicate_key_names_the_key() -> None:
    (issue,) = _validate.validate("project", FIXTURES / "validate" / "duplicate-key.json")
    assert "schemaVersion" in issue


@pytest.mark.parametrize(
    "change",
    [
        lambda provider: provider.update(kind="bedrock"),
        lambda provider: provider.update(endpoint=provider["endpoint"] + "/anthropic/"),
        lambda provider: provider.update(deployments=[]),
        lambda provider: provider.update(extra="no"),
        lambda provider: provider["deployments"][0].update(extra="no"),
        lambda provider: provider["deployments"][0].update(alias="other"),
    ],
    ids=["kind", "endpoint", "no-deployments", "extra", "deployment-extra", "alias"],
)
def test_invalid_provider_shape_is_rejected(tmp_path: Path, change: Any) -> None:
    data = json.loads(FOUNDRY.read_text(encoding="utf-8"))
    change(data["agents"][5]["provider"])
    path = tmp_path / "invalid-shape.json"
    path.write_text(json.dumps(data), encoding="utf-8")
    assert _validate.validate("personalisation", path)


@pytest.mark.parametrize("case", RECORDED["tool"], ids=lambda case: case["name"])
def test_tool_schema_verdicts_match_the_recorded_old_run(case: dict[str, Any]) -> None:
    try:
        ToolDescriptor.model_validate_json(json.dumps(edited_descriptor(case)))
        valid = True
    except ValidationError:
        valid = False
    assert valid == case["valid"]


@pytest.mark.parametrize("case", RECORDED["tool"], ids=lambda case: case["name"])
def test_published_tool_schema_matches_the_recorded_verdicts(case: dict[str, Any]) -> None:
    schema = json.loads((REPO / "plugins/legion/schemas/tool.schema.json").read_text(encoding="utf-8"))
    Draft7Validator.check_schema(schema)
    assert Draft7Validator(schema).is_valid(edited_descriptor(case)) == case["valid"]


@pytest.mark.integration
def test_cli_validates_home_without_a_repository(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]) -> None:
    settings = _home.settings_path(tmp_path)
    settings.parent.mkdir(parents=True)
    shutil.copyfile(OWNER, settings)
    _home.create_guardian(tmp_path, "keeper", "# Keeper\n")
    monkeypatch.chdir(tmp_path)

    assert run(["--home", str(tmp_path), "validate"]) == 0
    assert capsys.readouterr().out == ""


@pytest.mark.integration
def test_cli_prints_issues_from_all_locations(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]) -> None:
    home, repo = tmp_path / "home", tmp_path / "repo"
    settings = _home.settings_path(home)
    settings.parent.mkdir(parents=True)
    shutil.copyfile(FIXTURES / "personalisation" / "invalid-duplicate.json", settings)
    (home / ".legion/guardians/missing-profile").mkdir(parents=True)
    project = repo / ".legion/configuration/project.json"
    project.parent.mkdir(parents=True)
    project.write_text('{"schemaVersion": 42}', encoding="utf-8")
    subfolder = repo / "nested"
    subfolder.mkdir()
    git = shutil.which("git")
    assert git
    subprocess.run([git, "-C", str(repo), "init", "--quiet"], check=True)
    monkeypatch.chdir(subfolder)

    assert run(["--home", str(home), "validate"]) == 1
    report = capsys.readouterr().out.splitlines()
    assert "agents: duplicate id 'codex-a'" in report
    assert "missing-profile/profile.md is missing" in report
    assert any("schemaVersion:" in line for line in report)


@pytest.mark.integration
def test_validate_cli_prints_the_line_then_unrelated_issues_on_stdout(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]) -> None:
    home, repo = tmp_path / "home", tmp_path / "repo"
    settings = _home.settings_path(home)
    settings.parent.mkdir(parents=True)
    shutil.copyfile(FIXTURES / "validate" / "old-channel-rows.json", settings)
    (home / ".legion/guardians/missing-profile").mkdir(parents=True)
    project = repo / ".legion/configuration/project.json"
    project.parent.mkdir(parents=True)
    project.write_text('{"schemaVersion": 42}', encoding="utf-8")
    git = shutil.which("git")
    assert git
    subprocess.run([git, "-C", str(repo), "init", "--quiet"], check=True)
    monkeypatch.chdir(repo)
    originals = {path: path.read_bytes() for path in (settings, project)}

    assert run(["--home", str(home), "validate"]) == 1
    output = capsys.readouterr()
    assert output.err == ""
    line, guardian_schema, extra_schema, profile, project_schema = output.out.splitlines()
    assert line == OLD_CHANNEL_ROWS
    assert guardian_schema.startswith("$: channels[1].guardian: ")
    assert extra_schema == "$: extra: Extra inputs are not permitted" + SUFFIX
    assert profile == "missing-profile/profile.md is missing"
    assert project_schema.startswith("$: schemaVersion:")
    assert {path: path.read_bytes() for path in originals} == originals


@pytest.mark.integration
def test_validate_names_a_row_whose_guardian_profile_is_missing(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]) -> None:
    home = tmp_path / "alternate"
    default = tmp_path / "default"
    monkeypatch.setenv("LEGION_HOME", str(default))
    monkeypatch.chdir(tmp_path)
    _home.create_guardian(default, "keeper", "# Keeper")
    profile = _home.create_guardian(home, "keeper", "# Keeper")
    settings = _home.settings_path(home)
    settings.parent.mkdir(parents=True)
    row = {"id": "main", "kind": "telegram", "target": "1", "guardian": "keeper"}
    text = json.dumps({"schemaVersion": 1, "agents": [], "channels": [row]})
    settings.write_text(text, encoding="utf-8")
    assert run(["--home", str(home), "validate"]) == 0
    assert capsys.readouterr().out == ""

    profile.unlink()
    assert _validate.validate_text("personalisation", text) == []
    assert _validate.validate("personalisation", settings) == []
    assert run(["--home", str(home), "validate"]) == 1
    output = capsys.readouterr()
    assert output.err == ""
    assert output.out.splitlines() == ["keeper/profile.md is missing", "channel 'main': Guardian 'keeper' does not exist"]

    assert run(["--home", str(home), "status", "--json"]) == 0
    status = json.loads(capsys.readouterr().out)
    assert [(channel["id"], channel["guardian"]) for channel in status["channels"]] == [("main", "keeper")]


@pytest.mark.parametrize(("option", "value"), [("--kind", "personalisation"), ("--path", "personalisation.json")])
def test_cli_rejects_legacy_selectors(capsys: pytest.CaptureFixture[str], option: str, value: str) -> None:
    assert run(["validate", option, value]) == 2
    error = capsys.readouterr().err
    assert "No such option" in error
    assert option in error


@pytest.mark.integration
@pytest.mark.parametrize("home_source", ["flag", "default", "session"])
def test_personalisation_validation_checks_guardians_in_the_selected_home(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str], home_source: str) -> None:
    settings = tmp_path / ".legion/configuration/personalisation.json"
    settings.parent.mkdir(parents=True)
    shutil.copyfile(OWNER, settings)
    guardians = tmp_path / ".legion/guardians"
    (guardians / "missing-profile").mkdir(parents=True)
    (guardians / "Bad-ID").mkdir()
    (guardians / "stray.txt").touch()
    if home_source == "session":
        monkeypatch.setenv("LEGION_HOME", str(tmp_path))
    else:
        monkeypatch.delenv("LEGION_HOME", raising=False)
        monkeypatch.setenv("USERPROFILE" if sys.platform == "win32" else "HOME", str(tmp_path))
    if home_source == "flag":
        monkeypatch.setenv("LEGION_HOME", str(tmp_path / "other-home"))
    monkeypatch.chdir(tmp_path)
    assert run((["--home", str(tmp_path)] if home_source == "flag" else []) + ["validate"]) == 1
    lines = capsys.readouterr().out.splitlines()
    assert len(lines) == 2
    assert any("Bad-ID" in line and "id" in line for line in lines)
    assert any("missing-profile" in line and "profile.md" in line for line in lines)


@pytest.mark.integration
def test_personalisation_validation_refuses_a_linked_guardians_folder(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    settings = tmp_path / ".legion/configuration/personalisation.json"
    settings.parent.mkdir(parents=True)
    shutil.copyfile(OWNER, settings)
    outside = tmp_path / "outside"
    outside.mkdir()
    guardians = tmp_path / ".legion/guardians"
    if sys.platform == "win32":
        _winapi.CreateJunction(str(outside), str(guardians))
    else:
        guardians.symlink_to(outside, target_is_directory=True)
    assert run(["--home", str(tmp_path), "validate"]) == 1
    assert capsys.readouterr().out.splitlines() == ["guardians is a link; use a real folder"]


def test_command_is_accepted_for_a_subscription_account_and_refused_with_a_provider(tmp_path: Path) -> None:
    data = json.loads(FOUNDRY.read_text(encoding="utf-8"))
    path = tmp_path / "command.json"
    path.write_text(json.dumps(data), encoding="utf-8")
    assert _validate.validate("personalisation", path) == []
    data["agents"][5]["command"] = "~/bin/claude"
    path.write_text(json.dumps(data), encoding="utf-8")
    assert _validate.validate("personalisation", path) == ["agents[5]: command is only for subscription accounts"]


WORKER_SETTINGS = {"schemaVersion": 1, "channels": [], "workers": [{"id": "build-box", "identity": "5b1e" + "0" * 28}]}


def worker_issues(agents: list[dict[str, Any]], **changes: Any) -> list[str]:
    return _validate.validate_text("personalisation", json.dumps({**WORKER_SETTINGS, "agents": agents, **changes}))


def test_remote_account_must_name_a_known_worker_and_a_supported_tool() -> None:
    remote = {"id": "claude-remote", "tool": "claude", "worker": "build-box"}
    assert worker_issues([remote]) == []
    assert worker_issues([remote | {"worker": "other-box"}]) == ["agents: account 'claude-remote' names unknown worker 'other-box'"]


@pytest.mark.parametrize("system", ["linux", "windows", "macos"])
def test_copilot_worker_settings_refuse_an_unproven_system(system: str) -> None:
    remote = {"id": "copilot-a", "tool": "copilot", "worker": "build-box"}
    assert worker_issues([remote], workers=[WORKER_SETTINGS["workers"][0] | {"os": system}]) == [
        f"agents: account 'copilot-a': Copilot sign-in storage has not been verified on SSH workers running {system}."
    ]


def test_worker_ids_are_unique() -> None:
    workers = [*WORKER_SETTINGS["workers"], {"id": "build-box", "identity": "a" * 32}]
    assert worker_issues([], workers=workers) == ["workers: duplicate id 'build-box'"]
