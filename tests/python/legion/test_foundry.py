import json
import os
import stat
import sys
from collections.abc import Callable
from typing import Any, Optional
from contextlib import AbstractContextManager
from pathlib import Path

import pytest
from cli_runner import run
from launcher_fakes import write_executable

from legion.services.accounts import _accounts
from legion.core import _settings_io
from legion.core._home import settings_path
from legion.core._settings_models import (
    Agent,
    Deployment,
    Provider,
    ToolDescriptor,
)
from legion.core._settings_io import SettingsError
from legion.core._validate import load_descriptors
from legion.services.accounts import _launch
from legion.services.foundry import (
    _az,
    _discovery,
    configure,
    provider_file,
    recipe,
)
from legion.services.foundry._az import AzAccessToken
from legion.services.foundry._discovery import (
    DiscoveredDeployment,
    FoundryDiscovery,
    standard,
)


def codex_agent(folder: Path) -> Agent:
    provider = Provider(kind="foundry", endpoint="https://example.test", default="gpt-4", deployments=[Deployment(name="gpt-4")])
    return Agent.model_validate({"id": "codex-a", "tool": "codex", "configDir": str(folder), "provider": provider.model_dump(by_alias=True, exclude_none=True)})


def claude_agent(folder: Path) -> Agent:
    provider = Provider(kind="foundry", endpoint="https://example.test", default="m", deployments=[Deployment(name="m")])
    return Agent.model_validate({"id": "claude-a", "tool": "claude", "configDir": str(folder), "provider": provider.model_dump(by_alias=True, exclude_none=True)})


@pytest.mark.parametrize(("tool", "filename", "original"), [("codex", "config.toml", b'theme = "dark"\n'), ("claude", "settings.json", b'{"theme":"dark"}\n')])
def test_config_write_preserves_symlink_and_updates_target(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, tool: str, filename: str, original: bytes) -> None:
    folder = tmp_path / "account"
    folder.mkdir()
    target = tmp_path / "owner-config"
    target.write_bytes(original)
    link = folder / filename
    linked = True
    try:
        link.symlink_to(target)
    except (OSError, NotImplementedError):
        linked = False
        original_resolve = Path.resolve

        def resolve(candidate: Path, *args: Any, **kwargs: Any) -> Path:
            return target if candidate == link else original_resolve(candidate, *args, **kwargs)

        monkeypatch.setattr(Path, "resolve", resolve)
    monkeypatch.setattr(_az, "az", lambda: Path("fixture-az"))
    agent = codex_agent(folder) if tool == "codex" else claude_agent(folder)
    assert configure(agent, tmp_path, recipe(tool))
    if linked:
        assert link.is_symlink()
    assert target.read_bytes() != original
    if linked:
        assert link.read_bytes() == target.read_bytes()


def test_foundry_add_discovers_before_settings_lock(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    home = tmp_path / "home"
    home.mkdir()
    events: list[str] = []

    def discover(*_args: object) -> _discovery.FoundryDiscovery:
        events.append("discover")
        return _discovery.FoundryDiscovery(source="management", error="", deployments=[_discovery.DiscoveredDeployment(name="gpt-4", model="gpt-4")])

    original_writer = _settings_io.writer

    def writer(home_path: Path, *, require_existing: bool = True) -> AbstractContextManager[None]:
        events.append("lock")
        return original_writer(home_path, require_existing=require_existing)

    monkeypatch.setattr(_discovery, "discover", discover)
    monkeypatch.setattr(_settings_io, "writer", writer)
    monkeypatch.setattr(_accounts, "check_new_id", lambda *_args: None)
    _accounts.add_foundry(home, "claude-a", "claude", "https://example.test", ["gpt-4"], "gpt-4", [], False, False)
    assert events[:2] == ["discover", "lock"]


def test_foundry_repeat_add_never_discovers(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    home = tmp_path / "home"
    path = settings_path(home)
    path.parent.mkdir(parents=True)
    path.write_text(
        json.dumps(
            {
                "schemaVersion": 1,
                "agents": [
                    {
                        "id": "codex-a",
                        "tool": "codex",
                        "configDir": str(home / "folder"),
                        "provider": {"kind": "foundry", "endpoint": "https://example.test", "default": "gpt-4", "deployments": [{"name": "gpt-4"}]},
                    }
                ],
                "channels": [],
            }
        ),
        encoding="utf-8",
    )

    monkeypatch.setattr(_discovery, "discover", lambda *_args: pytest.fail("repeat add ran discovery"))
    assert _accounts.add_foundry(home, "codex-a", "codex", "https://example.test", ["gpt-4"], "gpt-4", [], False, False) == ["skip: account codex-a (already done)"]


@pytest.mark.parametrize(
    "content",
    [
        b"# keep\nmodel = 'old'\n",
        b"\xef\xbb\xbfmodel = 'old'\r\n",
        b"prompt = '''[model_providers.legion-foundry]'''\n",
        b"prompt = '''\n[model_providers.legion-foundry]\n'''\nmodels = [\n  'keep',\n]\n",
        b"[model_providers.'legion-foundry']\nbase_url = 'old' # keep\n",
    ],
)
def test_codex_toml_preserves_unmanaged_text(tmp_path: Path, content: bytes, monkeypatch: pytest.MonkeyPatch) -> None:

    home = tmp_path / "home"
    folder = home / "config"
    folder.mkdir(parents=True)
    config = folder / "config.toml"
    config.write_bytes(content)
    monkeypatch.setattr(_az, "az", lambda: Path("fixture-az"))
    agent = codex_agent(folder)
    assert configure(agent, home, recipe(agent.tool))
    result = config.read_bytes()
    if b"prompt" in content:
        assert b"[model_providers.legion-foundry]" in result
        assert b"prompt = '''" in result
    else:
        assert b"model =" in result
    assert result.startswith(b"\xef\xbb\xbf") == content.startswith(b"\xef\xbb\xbf")
    assert (b"\r\n" in result) == (b"\r\n" in content)
    assert not configure(agent, home, recipe(agent.tool))
    assert config.read_bytes() == result


def test_invalid_toml_refused(tmp_path: Path) -> None:

    home = tmp_path / "home"
    folder = home / "config"
    folder.mkdir(parents=True)
    (folder / "config.toml").write_text("broken = [", encoding="utf-8")
    agent = codex_agent(folder)
    with pytest.raises(ValueError, match=r"config\.toml is not valid TOML"):
        configure(agent, home, recipe(agent.tool))


@pytest.mark.parametrize(
    ("make_agent", "filename", "expected"),
    [
        (claude_agent, "settings.json", b'{\n  "modelPicker": {\n    "replaceBuiltInOptions": true,\n    "options": [\n      {\n        "model": "m",\n        "label": "m"\n      }\n    ]\n  }\n}\n'),
        (
            codex_agent,
            "config.toml",
            (
                b'model = "gpt-4"\nmodel_provider = "legion-foundry"\n\n[model_providers.legion-foundry]\n'
                b'base_url = "https://example.test/openai/v1"\nwire_api = "responses"\n\n[model_providers.legion-foundry.auth]\n'
                b'command = "fixture-az"\nargs = ["account", "get-access-token", "--resource", "https://cognitiveservices.azure.com", "--query", "accessToken", "-o", "tsv"]\n'
                b"refresh_interval_ms = 1800000\n"
            ),
        ),
    ],
)
def test_foundry_account_config_bytes(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, make_agent: Callable[[Path], Agent], filename: str, expected: bytes) -> None:
    monkeypatch.setattr(_az, "az", lambda: Path("fixture-az"))
    agent = make_agent(tmp_path)
    assert configure(agent, tmp_path, recipe(agent.tool))
    assert (tmp_path / filename).read_bytes() == expected


@pytest.mark.parametrize("argument", ["--help", "--version", "--account", "--"])
def test_run_forwards_tool_flags(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, argument: str) -> None:
    seen: list[str] = []

    def fake_run(_account: str, arguments: list[str], _home: Path) -> int:
        seen.extend(arguments)
        return 0

    monkeypatch.setattr(_launch, "run_account", fake_run)
    assert run(["--home", str(tmp_path), "run", "--account", "codex-a", "--", argument]) == 0
    assert seen == [argument]


def test_standard_compares_missing_numeric_part_as_zero() -> None:
    descriptor = next(item for item in load_descriptors(ToolDescriptor, "tool.json") if item.id == "codex")
    deployments = [DiscoveredDeployment(name="gpt-sol-4", model="gpt-sol"), DiscoveredDeployment(name="gpt-sol-4-0", model="gpt-sol")]
    with pytest.raises(ValueError, match="unresolved"):
        standard(deployments, descriptor)


def test_standard_tokens_ignore_case() -> None:
    descriptor = next(item for item in load_descriptors(ToolDescriptor, "tool.json") if item.id == "codex")
    deployments = [
        DiscoveredDeployment(name="GPT-SOL-5", model="GPT-SOL"),
        DiscoveredDeployment(name="gpt-other-9", model="gpt-other"),
        DiscoveredDeployment(name="gpt-fable-sol-10", model="gpt-fable"),
    ]
    assert standard(deployments, descriptor) == ("GPT-SOL-5", [])


def test_standard_claude_chooses_aliases_and_sonnet_default() -> None:
    descriptor = next(item for item in load_descriptors(ToolDescriptor, "tool.json") if item.id == "claude")
    deployments = [
        DiscoveredDeployment(name="claude-opus-4", model="claude-opus"),
        DiscoveredDeployment(name="claude-sonnet-5", model="claude-sonnet"),
        DiscoveredDeployment(name="claude-haiku-3", model="claude-haiku"),
        DiscoveredDeployment(name="claude-fable-99", model="claude-fable"),
    ]
    assert standard(deployments, descriptor) == (
        "claude-sonnet-5",
        ["claude-opus-4=opus", "claude-sonnet-5=sonnet", "claude-haiku-3=haiku"],
    )


def test_token_login_retries_once_and_reports_last_error(monkeypatch: pytest.MonkeyPatch) -> None:
    calls = 0

    def token(_timeout: Optional[float] = None) -> AzAccessToken:
        nonlocal calls
        calls += 1
        raise ValueError(f"token error {calls}")

    monkeypatch.setattr(_az, "token", token)
    monkeypatch.setattr(_az, "az", lambda: Path("/fake/az"))
    monkeypatch.setattr(_az.subprocess, "run", lambda *_args, **_kwargs: None)
    with pytest.raises(ValueError, match="token error 2"):
        _az.check_token()
    assert calls == 2


def test_invalid_foundry_alias_does_not_write_tool_config(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    home = tmp_path / "home"
    home.mkdir()
    discovery = FoundryDiscovery(
        source="management",
        error="",
        deployments=[
            DiscoveredDeployment(name="claude-opus-1", model="claude-opus"),
            DiscoveredDeployment(name="claude-opus-2", model="claude-opus"),
        ],
    )
    monkeypatch.setattr(_discovery, "discover", lambda *_args: discovery)
    with pytest.raises(SettingsError, match="alias"):
        _accounts.add_foundry(home, "claude-a", "claude", "https://example.test", ["claude-opus-1", "claude-opus-2"], "claude-opus-1", ["claude-opus-1=opus", "claude-opus-2=opus"], False, False)
    assert not (home / ".legion" / "agents" / "claude-a" / "settings.json").exists()


def test_provider_file_is_exclusive(tmp_path: Path) -> None:
    fresh = tmp_path / "provider.json"
    fresh.write_bytes(b"existing")
    with pytest.raises(FileExistsError), provider_file((fresh, b"fixture")):
        pytest.fail("opened an existing provider file")
    assert fresh.read_bytes() == b"existing"


@pytest.mark.skipif(os.name == "nt", reason="POSIX mode bits")
def test_provider_file_starts_private(tmp_path: Path) -> None:
    path = tmp_path / "provider.json"
    with provider_file((path, b"fixture")):
        assert stat.S_IMODE(path.stat().st_mode) == 0o600


def test_run_missing_settings_is_one_line(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    assert run(["--home", str(tmp_path), "run", "--account", "missing", "--"]) == 1
    captured = capsys.readouterr()
    assert captured.out == ""
    assert captured.err == f'No legion settings yet at "{tmp_path / ".legion/configuration/personalisation.json"}". Run legion account add <tool> to add an account.\n'


def test_discovery_walks_default_then_subscription_and_filters_literal_prefix(monkeypatch: pytest.MonkeyPatch) -> None:
    descriptor = next(item for item in load_descriptors(ToolDescriptor, "tool.json") if item.id == "codex")
    calls: list[list[str]] = []

    def az_call(arguments: list[str]) -> str:
        calls.append(arguments)
        if arguments[:3] == ["cognitiveservices", "account", "list"] and "--subscription" not in arguments:
            return "[]"
        if arguments[:2] == ["account", "list"]:
            return "sub-a\n"
        if arguments[:3] == ["cognitiveservices", "account", "list"]:
            return '[{"name":"resource","resourceGroup":"group"}]'
        return '[{"name":"one","properties":{"model":{"name":"GPT-4"}}},{"name":"two","properties":{"model":{"name":"claude-4"}}}]'

    monkeypatch.setattr(_discovery, "check_token", lambda: None)
    monkeypatch.setattr(_discovery, "call", az_call)
    result = _discovery.discover("https://resource.example.test", descriptor)
    assert [(item.name, item.model) for item in result.deployments] == [("one", "GPT-4")]
    assert result.source == "management"
    assert calls[-1][-2:] == ["--subscription", "sub-a"]


def test_discovery_joins_az_errors(monkeypatch: pytest.MonkeyPatch) -> None:
    descriptor = next(item for item in load_descriptors(ToolDescriptor, "tool.json") if item.id == "codex")

    def az_call(arguments: list[str]) -> str:
        if arguments[:2] == ["account", "list"]:
            raise ValueError("subscription error")
        raise ValueError("account error")

    monkeypatch.setattr(_discovery, "check_token", lambda: None)
    monkeypatch.setattr(_discovery, "call", az_call)
    result = _discovery.discover("https://resource.example.test", descriptor)
    assert result.source == "none"
    assert result.error == "account error\nsubscription error"


def test_endpoint_normalizes_host_and_drops_path() -> None:
    assert _discovery.endpoint_url("https://RESOURCE.Example.TEST:443/project") == "https://resource.example.test"


@pytest.mark.integration
def test_discovery_uses_fake_az_and_walks_subscriptions(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    bin_folder = tmp_path / "bin"
    logs = tmp_path / "logs"
    bin_folder.mkdir()
    logs.mkdir()
    answers = {
        "account get-access-token --resource https://cognitiveservices.azure.com -o json": {"stdout": '{"accessToken":"fake","expires_on":4102444800}'},
        "cognitiveservices account list -o json": {"stdout": "[]"},
        "account list --query [].id -o tsv": {"stdout": "sub-a\n"},
        "cognitiveservices account list -o json --subscription sub-a": {"stdout": '[{"name":"resource","resourceGroup":"group"}]'},
        "cognitiveservices account deployment list --name resource --resource-group group -o json --subscription sub-a": {"stdout": '[{"name":"gpt-4","properties":{"model":{"name":"GPT-4"}}}]'},
    }
    answers_path = tmp_path / "answers.json"
    answers_path.write_text(json.dumps(answers), encoding="utf-8")
    monkeypatch.setenv("PATH", str(bin_folder))
    monkeypatch.setenv("LEGION_FAKE_LOG", str(logs))
    monkeypatch.setenv("LEGION_FAKE_AZ_ANSWERS", str(answers_path))
    if sys.platform == "win32":
        monkeypatch.setenv("PATHEXT", ".COM;.EXE;.BAT;.CMD")
    write_executable(bin_folder, "az", {})
    descriptor = next(item for item in load_descriptors(ToolDescriptor, "tool.json") if item.id == "codex")
    result = _discovery.discover("https://resource.example.test", descriptor)
    assert [(item.name, item.model) for item in result.deployments] == [("gpt-4", "GPT-4")]
    calls = [json.loads(line)["arguments"] for line in (logs / "az.jsonl").read_text(encoding="utf-8").splitlines()]
    assert calls[-1][-2:] == ["--subscription", "sub-a"]


def test_models_uses_fresh_settings_after_discovery(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    home = tmp_path / "home"
    path = settings_path(home)
    path.parent.mkdir(parents=True)
    data = {
        "schemaVersion": 1,
        "agents": [
            {
                "id": "claude-a",
                "tool": "claude",
                "configDir": str(home / "config"),
                "provider": {"kind": "foundry", "endpoint": "https://example.test", "default": "claude-a", "deployments": [{"name": "claude-a", "alias": "opus"}]},
            }
        ],
        "channels": [],
    }
    path.write_text(json.dumps(data), encoding="utf-8")

    def discover(*_args: object) -> FoundryDiscovery:
        data["agents"][0]["provider"]["deployments"][0]["alias"] = "sonnet"
        path.write_text(json.dumps(data), encoding="utf-8")
        return FoundryDiscovery(source="management", error="", deployments=[DiscoveredDeployment(name="claude-a", model="claude-a")])

    monkeypatch.setattr(_discovery, "discover", discover)
    _accounts.models(home, "claude-a", ["claude-a"], "claude-a", None, False, False)
    assert json.loads(path.read_text(encoding="utf-8"))["agents"][0]["provider"]["deployments"][0]["alias"] == "sonnet"


def test_tool_without_foundry_support_is_refused_before_az(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    fourth = next(item for item in load_descriptors(ToolDescriptor, "tool.json") if item.id == "codex").model_copy(update={"id": "fourth", "foundry": None})
    monkeypatch.setattr(_accounts, "get_tool", lambda _tool_id: fourth)
    monkeypatch.setattr(_discovery, "discover", lambda *_args: pytest.fail("az ran"))
    with pytest.raises(_accounts.AccountError, match="tool 'fourth' does not support Foundry"):
        _accounts.add_foundry(tmp_path, "fourth-a", "fourth", "https://example.test", ["m"], "m", [], False, False)


def test_codex_config_that_already_says_the_same_is_left_alone_in_any_quote_style(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    home = tmp_path / "home"
    folder = home / "config"
    folder.mkdir(parents=True)
    monkeypatch.setattr(_az, "az", lambda: Path("fixture-az"))
    agent = codex_agent(folder)
    assert configure(agent, home, recipe(agent.tool))
    config = folder / "config.toml"
    text = config.read_text(encoding="utf-8")
    text = text.replace('model = "gpt-4"', "model = 'gpt-4'")
    start = text.index("args = [")
    end = text.index("]", start) + 1
    text = text[:start] + 'args = [\n  "account",\n  "get-access-token",\n  "--resource",\n  "https://cognitiveservices.azure.com",\n  "--query",\n  "accessToken",\n  "-o",\n  "tsv",\n]' + text[end:]
    config.write_bytes(text.encode("utf-8"))
    assert not configure(agent, home, recipe(agent.tool))
    assert config.read_bytes() == text.encode("utf-8")


@pytest.mark.parametrize("newline", ["\n", "\r\n"])
def test_claude_settings_with_a_byte_order_mark_keep_it_and_are_not_rewritten_when_unchanged(tmp_path: Path, newline: str) -> None:
    home = tmp_path / "home"
    folder = home / "config"
    folder.mkdir(parents=True)
    agent = claude_agent(folder)
    path = folder / "settings.json"
    path.write_bytes(b"\xef\xbb\xbf" + b'{"theme": "dark"}' + newline.encode())
    assert configure(agent, home, recipe(agent.tool))
    written = path.read_bytes()
    assert written.startswith(b"\xef\xbb\xbf")
    assert (b"\r\n" in written) == (newline == "\r\n")
    assert not configure(agent, home, recipe(agent.tool))
    assert path.read_bytes() == written


def test_claude_settings_that_are_not_json_are_refused_and_left_as_they_are(tmp_path: Path) -> None:
    folder = tmp_path / "config"
    folder.mkdir()
    (folder / "settings.json").write_text("[1]", encoding="utf-8")
    agent = claude_agent(folder)
    with pytest.raises(ValueError, match=r"settings\.json is not valid JSON; fix or remove it"):
        configure(agent, tmp_path, recipe(agent.tool))
    assert (folder / "settings.json").read_text(encoding="utf-8") == "[1]"
