import importlib.util
import json
import os
import shutil
import subprocess
import sys
import time
from pathlib import Path
from typing import Any
from unittest.mock import Mock, call

import pytest
from waiting import eventually

from legion.core._process import process_started_at


RUNNER = Path(__file__).resolve().parents[1] / "integration" / "run.py"
SPEC = importlib.util.spec_from_file_location("integration_runner", RUNNER)
assert SPEC
assert SPEC.loader
runner = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(runner)


def test_listing_parses_json_with_disabled_entries() -> None:
    entry = {"plugin": {"listing": {"format": "json", "idField": "id", "enabledField": "enabled"}}}
    output = '[{"id":"legion@ps-legion-marketplace","enabled":false}]'
    assert runner.listed(entry, output, include_disabled=True)
    assert not runner.listed(entry, output)
    assert runner.listed(entry, '[{"id":"legion@ps-legion-marketplace","enabled":false},{"id":"legion@ps-legion-marketplace","enabled":true}]')


def test_listing_compares_the_whole_plugin_id() -> None:
    entry = {"plugin": {"listing": {"format": "json", "idField": "id", "enabledField": "enabled"}}}
    assert not runner.listed(entry, '[{"id":"extra-legion@ps-legion-marketplace","enabled":true}]')
    assert not runner.listed(entry, '[{"id":"legion@ps-legion-marketplace-extra","enabled":true}]')
    assert runner.listed(entry, '[{"id":"legion@ps-legion-marketplace","enabled":true}]')


def test_listing_ignores_rows_without_a_boolean_enabled_value() -> None:
    entry = {"plugin": {"listing": {"format": "json", "idField": "id", "enabledField": "enabled"}}}
    output = json.dumps([{"id": "legion@ps-legion-marketplace", **fields} for fields in ({}, {"enabled": None}, {"enabled": "true"}, {"enabled": 1})])
    assert not runner.listed(entry, output, include_disabled=True)
    assert not runner.listed(entry, output)


def test_listing_uses_the_requested_codex_marketplace(tmp_path: Path) -> None:
    instance = make_runner(tmp_path)
    folder = instance.folder("codex")
    instance.cli = Mock(return_value='{"installed":[{"pluginId":"wiki@llm-wiki","enabled":true}],"available":[]}')

    assert instance.listing("codex", folder, wanted="wiki@llm-wiki")
    instance.cli.assert_called_once_with("codex", ["plugin", "list", "--json", "--marketplace", "llm-wiki"], folder)


def test_copilot_listing_matches_name_and_marketplace(tmp_path: Path) -> None:
    entry = make_runner(tmp_path).catalog["copilot"]
    output = '[{"name":"wiki","marketplace":"other","enabled":true},{"name":"wiki","marketplace":"llm-wiki","enabled":false}]'

    assert not runner.listed(entry, output, wanted="wiki@llm-wiki")
    assert runner.listed(entry, output, include_disabled=True, wanted="wiki@llm-wiki")
    assert runner.listed(entry, output, wanted="wiki@other")


@pytest.mark.parametrize("listing", ["", '[{"name":"browser-use","marketplace":"","enabled":false}]'])
def test_install_first_reports_copilot_probe_and_failing_listing(tmp_path: Path, listing: str) -> None:
    instance = make_runner(tmp_path)
    instance.not_tested = {"claude": "unused in this test", "codex": "unused in this test"}
    instance.versions["copilot"] = ("1.0.129", "copilot")
    skip = "skip: copilot (timed out verifying the Copilot CLI version on PATH)"
    instance.install_legion = Mock(return_value=f"{skip}\nLegion installed.")
    instance.check_tool = Mock()
    instance.listing_output = Mock(return_value=listing)

    with pytest.raises(AssertionError) as error:
        instance.install_first()

    headline = str(error.value).splitlines()[0]
    assert "CLI 1.0.129" in headline
    assert skip in headline
    assert "plugin list exited 0" in headline
    assert ("empty output" in headline) is (not listing)
    if listing:
        assert listing in str(error.value)
    instance.listing_output.assert_called_once_with("copilot", instance.folder("copilot"))


@pytest.mark.integration
@pytest.mark.parametrize(("current", "expected"), [("0.17.0", "0.17.1"), ("0.17.1-rc.1+build", "0.17.2")])
def test_stage_candidate_commits_distinct_versions_only_in_the_fixture(tmp_path: Path, current: str, expected: str) -> None:
    instance = make_runner(tmp_path)
    source = instance.new_repo("source")
    instance.checkout = source
    manifests = ["plugin.json", ".claude-plugin/plugin.json", ".codex-plugin/plugin.json"]
    for name in manifests:
        path = source / "plugins/legion" / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps({"name": "legion", "version": current}), encoding="utf-8")
    lockfile = "plugins/legion/uv.lock"
    (source / lockfile).write_text("original lock\n", encoding="utf-8")
    instance.run(["git", "-C", str(source), "add", "."])
    instance.run(["git", "-C", str(source), "commit", "--quiet", "-m", "add manifests"])

    source_head = instance.run(["git", "-C", str(source), "rev-parse", "HEAD"])
    candidate = instance.work / "candidate"
    instance.run(["git", "clone", "--quiet", str(source), str(candidate)])
    release = instance.run(["git", "-C", str(candidate), "rev-parse", "HEAD"])
    run_git = instance.run
    lock_calls = []

    def run(argv: list[str]) -> str:
        if argv[0] == "git":
            return run_git(argv)
        lock_calls.append(argv)
        (candidate / lockfile).write_text("candidate lock\n", encoding="utf-8")
        return ""

    instance.run = run
    assert instance.stage_candidate(candidate, current, "8.2.1") == expected
    assert lock_calls == [[str(instance.uv), "lock", "--project", str(candidate / "plugins/legion"), "--upgrade-package", "click<8.2.1"]]
    assert instance.run(["git", "-C", str(candidate), "rev-parse", "HEAD^"]) == release
    for name in manifests:
        relative = f"plugins/legion/{name}"
        assert json.loads(instance.run(["git", "-C", str(candidate), "show", f"HEAD:{relative}"]))["version"] == expected
        assert json.loads((source / relative).read_text(encoding="utf-8"))["version"] == current
    assert instance.run(["git", "-C", str(candidate), "show", f"HEAD:{lockfile}"]) == "candidate lock"
    assert (source / lockfile).read_text(encoding="utf-8") == "original lock\n"
    assert instance.run(["git", "-C", str(source), "rev-parse", "HEAD"]) == source_head
    assert not instance.run(["git", "-C", str(source), "status", "--porcelain"])


def test_report_writes_all_evidence_and_omits_failed_benchmark(tmp_path: Path) -> None:
    cases = [runner.Case("install", False, "passed", 1.25, "", "ok"), runner.Case("install", True, "failed", 0.5, "repeat failed", "failure")]
    runner.write_report(tmp_path, "linux", cases, ["git: 2.0"], "claude 1.0")
    assert (tmp_path / "integration-linux.xml").exists()
    assert 'name="install (repeat)"' in (tmp_path / "integration-linux.xml").read_text(encoding="utf-8")
    assert [entry["name"] for entry in json.loads((tmp_path / "integration-bench-linux.json").read_text(encoding="utf-8"))] == ["linux / install"]
    assert "| install | 1.250 | 0.500 | failed |" in (tmp_path / "summary.md").read_text(encoding="utf-8")


@pytest.mark.integration
def test_pwsh_trap_records_an_attempt(tmp_path: Path) -> None:
    instance = make_runner(tmp_path)
    with pytest.raises(AssertionError, match="a command called pwsh"), instance.without_pwsh():
        subprocess.run([sys.executable, "-c", "import shutil, subprocess; subprocess.run([shutil.which('pwsh')], check=False)"], env=instance.env, capture_output=True, check=False)
    assert (instance.work / "pwsh-trap/called").exists()


def make_runner(tmp_path: Path) -> Any:
    uv = tmp_path / "fixture-uv"
    uv.write_bytes(b"fixture uv")
    uv.chmod(0o755)
    return runner.Runner(Path(__file__).resolve().parents[2], tmp_path / "home", tmp_path / "results", False, uv=str(uv))


def test_nested_runners_isolate_uv_state(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    inherited = tmp_path / "inherited"
    uv_folders = {"UV_TOOL_DIR": "uv-tools", "UV_TOOL_BIN_DIR": ".local/bin", "UV_CACHE_DIR": "uv-cache"}
    for variable in (*uv_folders, "UV_INSTALL_DIR", "XDG_BIN_HOME"):
        monkeypatch.setenv(variable, str(inherited))
    parent = make_runner(tmp_path)
    children = [parent.nested(parent.checkout, parent.work / name / "home") for name in ("update", "knowledge")]

    for instance in [parent, *children]:
        for variable, relative in uv_folders.items():
            assert instance.env[variable] == str(instance.home / relative)
        assert instance.uv.parent == instance.home / ".local/bin"
        assert instance.tool_dir == instance.home / "uv-tools"
        assert Path(instance.command("uv")) == instance.uv
        assert instance.env["UV_PYTHON_DOWNLOADS"] == "never"
        assert "UV_INSTALL_DIR" not in instance.env
        assert "XDG_BIN_HOME" not in instance.env
        assert instance.uv.read_bytes() == b"fixture uv"

    for child in children:
        assert child.env["PATH"].split(os.pathsep) == [str(child.uv.parent), *parent.client_path.split(os.pathsep)]
    children[0].uv.write_bytes(b"changed copy")
    assert parent.uv.read_bytes() == children[1].uv.read_bytes() == b"fixture uv"
    assert not inherited.exists()


def test_nested_runner_finds_clients_installed_in_parent_uv_bin(tmp_path: Path) -> None:
    parent = make_runner(tmp_path)
    claude = parent.uv.with_name("claude.exe" if runner.WINDOWS else "claude")
    claude.touch(mode=0o755)
    parent.versions["claude"] = ("1.2.3", parent.command("claude"))

    child = parent.nested(parent.checkout, parent.work / "update" / "home")

    assert Path(child.command("claude")) == claude
    assert Path(child.command("uv")) == child.uv


def test_wait_tool_version_waits_for_the_handover_to_clear_stop(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    instance = make_runner(tmp_path)
    executable = instance.uv.with_name("legion.exe" if runner.WINDOWS else "legion")
    executable.touch()
    receipt = instance.tool_dir / "legion/uv-receipt.toml"
    receipt.parent.mkdir(parents=True)
    receipt.touch()
    stop = instance.home / ".legion/run/stop"
    stop.parent.mkdir(parents=True)
    stop.touch()
    instance.tool_version = Mock(return_value="1.2.4")
    instance.legion_executable = Mock(return_value=executable)
    log = instance.home / ".legion/temp/uv-tool.log"
    log.parent.mkdir(parents=True)
    log.write_text("Installing Legion 1.2.4...\n", encoding="utf-8")
    pauses: list[float] = []

    def advance(seconds: float) -> None:
        pauses.append(seconds)
        if stop.exists():
            stop.unlink()
        else:
            log.write_text("Installing Legion 1.2.4...\nLegion updated.\n", encoding="utf-8")

    monkeypatch.setattr(runner.time, "sleep", advance)
    instance.wait_tool_version("1.2.4", handover=True)

    assert len(pauses) == 2
    assert not stop.exists()


def test_report_accepts_empty_and_control_character_messages(tmp_path: Path) -> None:
    runner.write_report(tmp_path, "linux", [runner.Case("x", False, "failed", 0, "\x1b[31mwrong\x08\x1b[0m", ""), runner.Case("x", True, "skipped", 0, "", "")], [])
    xml = (tmp_path / "integration-linux.xml").read_text(encoding="utf-8")
    assert 'message="wrong"' in xml
    assert "\x08" not in xml
    assert "\x1b" not in xml
    assert "skipped:" in (tmp_path / "summary.md").read_text(encoding="utf-8")


def test_command_path_survives_trap(tmp_path: Path) -> None:
    instance = make_runner(tmp_path)
    folder = instance.uv.parent
    (folder / ("vendor.cmd" if os.name == "nt" else "vendor")).write_text("@echo off\n" if os.name == "nt" else "#!/bin/sh\n", encoding="utf-8")
    if os.name != "nt":
        (folder / "vendor").chmod(0o755)
    with instance.without_pwsh():
        assert Path(instance.command("vendor")).parent == folder
    with instance.without_pwsh():
        assert Path(instance.command("vendor")).parent == folder


@pytest.mark.parametrize(("new_version", "new_command"), [("2.0.0", "old"), ("1.0.0", "new")])
def test_repeat_version_reports_both_values(tmp_path: Path, new_version: str, new_command: str) -> None:
    instance = make_runner(tmp_path)
    instance.versions["claude"] = ("1.0.0", "old")
    instance.install_tool = lambda _tool: "skip: tool (already done)"
    instance.command = lambda _name: new_command
    instance.run = lambda _argv, **_kwargs: new_version
    with pytest.raises(AssertionError, match=f"{new_version}.*{new_command}"):
        instance.install_cli("claude", True)


def test_repeat_snapshot_reports_omitted_count() -> None:
    with pytest.raises(AssertionError, match="5 more paths omitted"):
        runner.unchanged({}, {str(i): "new" for i in range(25)})


def test_windows_zip_retry_uses_exact_exit_code(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    instance = make_runner(tmp_path)
    monkeypatch.setattr(runner, "WINDOWS", True)
    calls = []

    def fail(*args: str) -> str:
        calls.append(args)
        raise RuntimeError("uv exited 20")

    instance.legion = fail
    with pytest.raises(RuntimeError, match="exited 20"):
        instance.install_tool("uv")
    assert len(calls) == 1


def test_steps_keep_first_repeat_order(tmp_path: Path) -> None:
    instance = make_runner(tmp_path)
    names = [name for name, _ in instance.steps()]
    assert names == [
        "bootstrap",
        "install-cli-claude",
        "install-cli-codex",
        "install-cli-copilot",
        "install-legion",
        "update-legion",
        "setup",
        "add",
        "remove",
        "repo-private",
        "repo-shared",
        "channel",
        "foundry-launch",
        "copilot-image",
        "no-pwsh",
        "uninstall",
        "reinstall",
        "update-uv-tool",
        "purge",
        "knowledge-setup",
        "knowledge-uninstall",
        "knowledge-declined",
        "knowledge-off",
        "knowledge-purge",
    ]


@pytest.mark.parametrize(("step", "choice"), [("declined", "--no-knowledge"), ("off", "--knowledge")])
def test_knowledge_setup_restores_checkout_after_uninstall(tmp_path: Path, step: str, choice: str) -> None:
    instance = make_runner(tmp_path)
    accounts = [(tool, instance.home / ".legion/agents" / f"wiki-{tool}") for tool in runner.TOOLS]
    instance.wiki_accounts = lambda: accounts
    installed = set()

    def legion(*args: str) -> str:
        if args[0] == "install":
            assert args == ("install", "--source", str(instance.checkout), "--ref", "release", "--yes")
            installed.update(accounts)
        if args == ("setup", choice, "--yes"):
            assert installed == set(accounts), "setup would install missing Legion copies from GitHub"
        if args[0] == "status":
            return json.dumps({"ok": True, "data": {"knowledge": {"state": "declined"}}, "warnings": [], "error": None})
        return ""

    instance.legion = legion
    instance.listing = lambda tool, folder: (tool, folder) in installed
    for name in ("manual_wiki", "check_wiki", "check_wiki_removed", "check_uninstalled", "check_tool_removed"):
        setattr(instance, name, Mock())
    (instance.home / ".legion/knowledge").mkdir(parents=True)
    pointer = instance.home / ".config/llm-wiki/config.json"
    pointer.parent.mkdir(parents=True)
    pointer.write_text('{"hub_path":"~/.legion/knowledge"}', encoding="utf-8")

    getattr(instance, f"knowledge_{step}")(False)


@pytest.mark.parametrize("refused", [False, True])
def test_update_first_reinstalls_a_tool_then_repeat_is_stable(tmp_path: Path, refused: bool) -> None:
    instance = make_runner(tmp_path)
    expected = json.loads((instance.checkout / "plugins/legion/plugin.json").read_text(encoding="utf-8"))["version"]
    calls = []
    owner_calls = []
    instance.active = lambda: ["codex"]
    instance.targets["codex"] = (str(instance.checkout), "release")
    if refused:
        instance.not_tested["claude"] = "claude refuses a local marketplace folder"
    instance.cli = lambda tool, args, _folder=None: calls.append((tool, tuple(args))) or ""
    instance.listing = lambda *_args, **_kwargs: False
    repeat_output = f"Checking the update source...\nChecking Codex marketplaces...\n{runner.UPDATE_NO_CHANGES}"

    def legion(*args: str, **kwargs: bool) -> str:
        calls.append((args, kwargs))
        owner_calls.append(args)
        if refused:
            output = f"Installing the Codex plugin for {instance.folder('codex')}...\n" if len(owner_calls) == 1 else ""
            raise RuntimeError(
                f"legion exited 1\n{output}Claude (stock) failed: this tool does not support this local marketplace. Use its published source.\n"
                "Update incomplete. Earlier steps may have succeeded. Run legion update again."
            )
        if len(owner_calls) == 1:
            return f"Installing the Codex plugin for {instance.folder('codex')}...\nLegion updated."
        return repeat_output

    instance.legion = legion
    instance.version = lambda _tool, _folder: expected
    instance.installed_source_matches = lambda _tool, _folder: True
    instance.home_snapshot = Mock(return_value={"settings": "same"})
    instance.check_tool = Mock()
    instance.update(False)
    instance.update(True)
    assert calls[:2] == [("codex", tuple(instance.catalog["codex"]["plugin"][name])) for name in ("uninstall", "marketplaceRemove")]
    assert calls[2:] == [(("update", "--source", str(instance.checkout), "--yes"), {"owner": True})] * 2
    assert instance.home_snapshot.call_args_list == [call(update=True), call(update=True)]
    assert instance.check_tool.call_args_list == [call(expected), call(expected)]
    instance.legion = Mock(return_value=f"Planned changes\n{repeat_output}")
    with pytest.raises(AssertionError, match="Planned changes"):
        instance.update(True)


def test_update_rejects_a_release_instead_of_the_checkout(tmp_path: Path) -> None:
    instance = make_runner(tmp_path)
    expected = json.loads((instance.checkout / "plugins/legion/plugin.json").read_text(encoding="utf-8"))["version"]
    instance.active = lambda: ["codex"]
    instance.targets["codex"] = (str(instance.checkout), "release")
    instance.cli = lambda *_args, **_kwargs: ""
    instance.listing = lambda *_args, **_kwargs: False
    instance.legion = lambda *_args, **_kwargs: f"Installing the Codex plugin for {instance.folder('codex')}...\nLegion updated."
    instance.version = lambda _tool, _folder: expected
    instance.installed_source_matches = lambda _tool, _folder: False
    with pytest.raises(AssertionError, match="update did not keep the PR checkout source"):
        instance.update(False)


def test_published_source_repeat_keeps_the_selected_source_and_ref(tmp_path: Path) -> None:
    instance = make_runner(tmp_path)
    expected = json.loads((instance.checkout / "plugins/legion/plugin.json").read_text(encoding="utf-8"))["version"]
    instance.active = lambda: ["claude"]
    instance.targets["claude"] = (runner.MARKETPLACE, "main")
    instance.cli = Mock(return_value="")
    instance.listing = lambda *_args, **_kwargs: False
    calls = []
    instance.legion = lambda *args, **kwargs: (
        calls.append((args, kwargs))
        or (f"Installing the Claude plugin for {instance.folder('claude')}...\nLegion updated." if len(calls) == 1 else f"Checking Claude marketplaces...\n{runner.UPDATE_NO_CHANGES}")
    )
    instance.version = lambda _tool, _folder: expected
    instance.installed_source_matches = lambda _tool, _folder: True
    instance.home_snapshot = Mock(return_value={"settings": "same"})
    instance.check_tool = Mock()
    instance.update(False)
    instance.update(True)
    assert calls == [(("update", "--source", runner.MARKETPLACE, "--ref", "main", "--yes"), {"owner": True})] * 2
    assert instance.cli.call_args_list == [call("claude", instance.catalog["claude"]["plugin"][name]) for name in ("uninstall", "marketplaceRemove")]
    assert instance.home_snapshot.call_args_list == [call(update=True), call(update=True)]
    assert instance.check_tool.call_args_list == [call(expected), call(expected)]


@pytest.mark.parametrize("copilot_updates", [True, False])
def test_update_uv_tool_repeats_on_the_upgraded_fixture_then_purges(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, copilot_updates: bool) -> None:
    instance = make_runner(tmp_path)
    instance.versions["copilot"] = ("1.0.129", "copilot")
    root = instance.work / "p3"
    release = root / "release"
    plugin = release / "plugins/legion"
    current, candidate = "1.2.3", "1.2.4"
    skip = "skip: copilot (timed out verifying the Copilot CLI version on PATH)"
    initial_pin, candidate_pin = "8.2.1", "8.2.0"
    status = {"settings": {"path": str(root / "home/.legion/configuration/personalisation.json")}}
    clone = ["git", "clone", "--quiet", "--no-local", "--depth", "1", "--config", "core.longpaths=true", str(instance.checkout), str(release)]
    branch = ["git", "-C", str(release), "switch", "--quiet", "-C", "stable"]

    def run_git(argv: list[str]) -> str:
        if argv == clone:
            plugin.mkdir(parents=True)
            (plugin / "plugin.json").write_text(json.dumps({"version": current}), encoding="utf-8")
            shutil.copyfile(instance.checkout / "plugins/legion/tools.json", plugin / "tools.json")
        else:
            assert argv == branch
        return ""

    instance.run = Mock(side_effect=run_git)
    nested = instance.nested
    children = []

    def manifests(tool: str, _folder: Path) -> list[Path]:
        manifest = root / tool / "plugin.json"
        manifest.parent.mkdir()
        manifest.write_text(json.dumps({"version": candidate}), encoding="utf-8")
        return [manifest]

    def prepare_child(checkout: Path, home: Path) -> Any:
        child = nested(checkout, home)
        child.click_pin = Mock(side_effect=[initial_pin, candidate_pin])
        child.installed_click = Mock(side_effect=[initial_pin, candidate_pin])
        child.install_legion = Mock()
        child.cli = Mock()
        child.version = Mock(side_effect=[current] * len(runner.TOOLS) + [candidate, candidate, candidate if copilot_updates else current])
        child.stage_candidate = Mock(return_value=candidate)
        update_result = "Legion command replacement scheduled. Check the log before restarting." if runner.WINDOWS else "Legion updated."
        if not copilot_updates:
            update_result = f"{skip}\n{update_result}"
        answer = {"ok": True, "data": status, "warnings": [], "error": None}
        child.legion = Mock(side_effect=[update_result, json.dumps(answer), runner.UPDATE_NO_CHANGES, "removed"])
        child.uv_tool_snapshot = Mock(return_value={"state": "candidate"})
        child.check_tool = Mock()
        child.wait_tool_version = Mock()
        child.legion_executable = Mock(return_value=child.uv.with_name("legion.exe" if runner.WINDOWS else "legion"))
        child.plugin_manifests = Mock(side_effect=manifests)
        child.run = Mock(side_effect=[json.dumps(status)] + [json.dumps({"additionalContext": "you are a legion member"})] * len(runner.TOOLS))
        child.check_codex_mcp = Mock()
        child.check_tool_removed = Mock()
        child.check_uninstalled = Mock()
        child.listing = Mock(return_value=False)
        children.append(child)
        return child

    instance.nested = Mock(side_effect=prepare_child)

    def run_wait(argv: list[str], **kwargs: Any) -> subprocess.CompletedProcess[str]:
        (child,) = children
        assert call("uninstall", "--purge", "--yes", owner=True) not in child.legion.call_args_list
        assert argv == [str(child.legion_executable.return_value), "wait", "missing-id", "--timeout", "0"]
        assert kwargs["env"] == child.env
        return subprocess.CompletedProcess(argv, 2, "", "unknown dispatch missing-id\n")

    wait = Mock(side_effect=run_wait)
    monkeypatch.setattr(subprocess, "run", wait)
    if not copilot_updates:
        with pytest.raises(AssertionError) as error:
            instance.update_uv_tool(False)
        assert f"copilot did not update to {candidate}, found {current} (CLI 1.0.129)" in str(error.value)
        assert skip in str(error.value).splitlines()[0]
        children[0].wait_tool_version.assert_not_called()
        return
    instance.update_uv_tool(False)
    children[0].check_tool_removed.assert_not_called()
    instance.update_uv_tool(True)
    wait.assert_called_once()

    [child] = children
    assert instance.run.call_args_list == [call(clone), call(branch)]
    instance.nested.assert_called_once_with(release, root / "home")
    child.cli.assert_called_once_with("copilot", [word.replace("{source}", release.as_posix()) for word in child.catalog["copilot"]["plugin"]["marketplaceAdd"]])
    child.install_legion.assert_called_once_with(runner.MARKETPLACE)
    assert child.version.call_args_list == [call(tool, child.folder(tool)) for tool in runner.TOOLS] * 2
    child.stage_candidate.assert_called_once_with(release, current, initial_pin)
    assert child.check_tool.call_args_list == [call(current), call(candidate)]
    child.wait_tool_version.assert_called_once_with(candidate, handover=runner.WINDOWS)
    assert child.installed_click.call_count == 2
    update = call("update", "--yes", owner=True)
    assert child.legion.call_args_list == [update, call("status", "--json", owner=True), update, call("uninstall", "--purge", "--yes", owner=True)]
    assert child.uv_tool_snapshot.call_count == 2
    assert child.run.call_args_list[0].args[0][-1] == str(child.legion_executable.return_value)
    assert [entry.args[0][-3] for entry in child.run.call_args_list[1:]] == [str(root / tool / "hooks/session_start.py") for tool in runner.TOOLS]
    child.check_codex_mcp.assert_called_once_with()
    child.check_tool_removed.assert_called_once_with()
    assert child.check_uninstalled.call_args_list == [call(tool, child.folder(tool)) for tool in runner.TOOLS]


def test_installed_source_check_rejects_different_plugin_bytes(tmp_path: Path) -> None:
    instance = make_runner(tmp_path)
    root = instance.folder("codex") / instance.catalog["codex"]["plugin"]["installedRoot"] / "1.2.3"
    source = root / "hooks/session_start.py"
    source.parent.mkdir(parents=True)
    (root / "plugin.json").write_text('{"name":"legion","version":"1.2.3"}', encoding="utf-8")
    source.write_bytes((instance.checkout / "plugins/legion/hooks/session_start.py").read_bytes())
    for metadata in (".codex-plugin", ".claude-plugin"):
        sibling = root / metadata
        sibling.mkdir()
        (sibling / "plugin.json").write_text('{"name":"legion"}', encoding="utf-8")
    assert instance.installed_source_matches("codex", instance.folder("codex"))
    source.write_text("release copy", encoding="utf-8")
    assert not instance.installed_source_matches("codex", instance.folder("codex"))


def test_no_ci_writes_nothing(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("CI", raising=False)
    monkeypatch.setattr(sys, "argv", [str(RUNNER), "--out", str(tmp_path / "out"), "--home-root", str(tmp_path / "home")])
    with pytest.raises(SystemExit):
        runner.main()
    assert not (tmp_path / "out").exists()


@pytest.mark.parametrize(("tool", "runtime"), [("codex", "tmp/arg0-linux/codex-arg0-test/file"), ("copilot", "logs/process-123-456.log"), ("copilot", "logs/.process-123-456.log.lock")])
def test_snapshot_excludes_cli_runtime_files(tmp_path: Path, tool: str, runtime: str) -> None:
    instance = make_runner(tmp_path)
    path = instance.folder(tool) / runtime
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("one", encoding="utf-8")
    first = instance.home_snapshot()
    path.write_text("two", encoding="utf-8")
    assert instance.home_snapshot() == first


@pytest.mark.parametrize("settings_changed", [False, True], ids=["log-locks-only", "settings-changed"])
def test_install_repeat_with_copilot_log_locks(tmp_path: Path, settings_changed: bool) -> None:
    instance = make_runner(tmp_path)
    copilot = instance.folder("copilot")
    logs = copilot / "logs"
    logs.mkdir(parents=True)
    settings = copilot / "settings.json"
    settings.write_text("{}", encoding="utf-8")
    instance.state["snapshot"] = instance.home_snapshot()

    def install(*_args: str) -> str:
        (logs / ".process-123-456.log.lock").touch()
        (logs / ".process-124-457.log.lock").touch()
        if settings_changed:
            settings.write_text('{"extraKnownMarketplaces": {}}', encoding="utf-8")
        return runner.INSTALLATION_NO_CHANGES

    instance.legion = Mock(side_effect=install)
    if settings_changed:
        with pytest.raises(AssertionError) as error:
            instance.install_repeat()
        assert str(error.value).splitlines()[1:] == ["changed: .copilot/settings.json"]
    else:
        assert instance.install_repeat() == runner.INSTALLATION_NO_CHANGES
    instance.legion.assert_called_once_with("install", "--source", str(instance.checkout), "--ref", "release", "--yes")


@pytest.mark.parametrize(("tool", "runtime"), [("codex", "tmp/arg0-linux/codex-arg0-test/apply_patch"), ("copilot", "logs/process-123-456.log")])
def test_snapshot_excludes_account_runtime_but_detects_account_changes(tmp_path: Path, tool: str, runtime: str) -> None:
    instance = make_runner(tmp_path)
    account = instance.home / ".legion/agents" / f"{tool}1"
    settings = instance.home / ".legion/configuration/personalisation.json"
    settings.parent.mkdir(parents=True)
    settings.write_text(json.dumps({"agents": [{"id": f"{tool}1", "tool": tool, "configDir": str(account)}]}), encoding="utf-8")
    runtime_path = account / runtime
    stable = account / "config.toml"
    runtime_path.parent.mkdir(parents=True)
    runtime_path.write_text("one", encoding="utf-8")
    stable.write_text("one", encoding="utf-8")
    first = instance.home_snapshot()
    runtime_path.write_text("two", encoding="utf-8")
    assert instance.home_snapshot() == first
    stable.write_text("two", encoding="utf-8")
    with pytest.raises(AssertionError, match=rf"changed: .legion/agents/{tool}1/config.toml"):
        runner.unchanged(first, instance.home_snapshot())


@pytest.mark.parametrize("purge", [False, True], ids=["uninstall", "purge"])
def test_full_uninstall_uses_owner_then_project_command_and_keeps_uv(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, purge: bool) -> None:
    instance = make_runner(tmp_path)
    legion_home = instance.home / ".legion"
    for name in ("configuration", "agents"):
        (legion_home / name).mkdir(parents=True)
    executable = instance.uv.with_name("legion.exe" if runner.WINDOWS else "legion")
    executable.touch()
    environment = instance.tool_dir / "legion"
    environment.mkdir(parents=True)
    instance.targets_for_uninstall = Mock(return_value=[])
    instance.active = list
    instance.cli = Mock(return_value="")
    args = ["uninstall", *(["--purge"] if purge else []), "--yes"]
    uv = str(instance.uv)
    owner_command = [str(executable), *args]
    project_command = [uv, "run", "--project", str(instance.checkout / "plugins/legion"), "--frozen", "--quiet", "legion", "--home", str(instance.home), *args]

    def run(argv: list[str], *, env: dict[str, str] | None = None, answers: str | None = None, cwd: Path | None = None) -> str:
        assert answers is None
        assert cwd is None
        assert Path(argv[0]).is_file()
        if argv == owner_command:
            executable.unlink()
            environment.rmdir()
            if purge:
                shutil.rmtree(legion_home)
            return "removed"
        if argv == project_command:
            assert env is not None
            assert env["UV_PROJECT_ENVIRONMENT"] == str(instance.work / "python-env")
            assert env["PATH"].split(os.pathsep)[0] == str(instance.uv.parent)
            return f"skip: {'purge' if purge else 'uninstall'} (already done)"
        if argv == [uv, "tool", "dir", "--bin"]:
            return str(instance.uv.parent)
        if argv == [uv, "tool", "list"]:
            return ""
        if argv == [uv, "--version"]:
            return "uv fixture version"
        pytest.fail(f"unexpected command: {argv}")

    instance.run = Mock(side_effect=run)
    wait_gone = Mock(wraps=runner.wait_gone)
    monkeypatch.setattr(runner, "wait_gone", wait_gone)
    action = instance.purge if purge else instance.uninstall
    assert action(False) == "removed"
    assert action(True) == f"skip: {'purge' if purge else 'uninstall'} (already done)"
    tool_check = [[uv, "tool", "dir", "--bin"], [uv, "tool", "list"], [uv, "--version"]]
    assert [entry.args[0] for entry in instance.run.call_args_list] == [tool_check[0], owner_command, *tool_check, project_command, *tool_check]
    removed_paths = [call(executable, environment)]
    assert wait_gone.call_args_list == ([call(legion_home), *removed_paths] if purge else removed_paths) * 2
    assert instance.targets_for_uninstall.call_args_list == ([call(all_tools=True)] if purge else [call()])
    assert instance.uv.read_bytes() == b"fixture uv"
    assert not executable.exists()
    assert not environment.exists()
    assert legion_home.is_dir() is not purge


@pytest.mark.parametrize("uv_works", [False, True], ids=["broken-uv", "legion-still-listed"])
def test_full_uninstall_rejects_invalid_uv_state(tmp_path: Path, uv_works: bool) -> None:
    instance = make_runner(tmp_path)
    instance.legion = Mock(return_value="skip: uninstall (already done)")

    def run(argv: list[str]) -> str:
        assert argv[0] == str(instance.uv)
        if argv[1:] == ["tool", "dir", "--bin"]:
            return str(instance.uv.parent)
        if argv[1:] == ["tool", "list"]:
            return "legion v1.2.3" if uv_works else ""
        assert argv[1:] == ["--version"]
        raise RuntimeError("fixture uv cannot run")

    instance.run = run
    if uv_works:
        with pytest.raises(AssertionError, match="uv still lists legion after uninstall"):
            instance.uninstall(True)
    else:
        with pytest.raises(RuntimeError, match="uv cannot run"):
            instance.uninstall(True)


@pytest.mark.parametrize("text", ["codex exited 1\nlocal directory source is not supported", "claude exited 1\nlocal directory source is not supported"])
def test_local_refusal_only_skips_its_cli(tmp_path: Path, text: str) -> None:
    instance = make_runner(tmp_path)

    def install(_source: str) -> str:
        raise RuntimeError("Results:\ncodex  /cfg  failed: " + text.replace("\n", " "))

    def cli(tool: str, _args: list[str], folder: Path) -> str:
        plugin = {"id": "legion@ps-legion-marketplace", "name": "legion", "marketplace": "ps-legion-marketplace", "enabled": True}
        return json.dumps([plugin] if folder == instance.folder(tool) else [])

    instance.install_legion = install
    instance.cli = cli
    expected = json.loads((instance.checkout / "plugins/legion/plugin.json").read_text(encoding="utf-8"))["version"]
    instance.version = Mock(return_value=expected)
    instance.check_tool = Mock()
    instance.legion = Mock(return_value="")
    instance.home_snapshot = dict
    if text.startswith("codex"):
        instance.install_first()
        assert list(instance.not_tested) == ["codex"]
        assert instance.version.call_args_list == [call(tool, instance.folder(tool)) for tool in runner.TOOLS if tool != "codex"]
        instance.check_tool.assert_called_once_with(expected)
    else:
        with pytest.raises(AssertionError, match=r"codex .*claude exited"):
            instance.install_first()
        assert not instance.not_tested


@pytest.mark.parametrize("moved", [False, True])
def test_source_fallback_rejects_other_or_moving_main(tmp_path: Path, moved: bool) -> None:
    instance = make_runner(tmp_path)
    instance.fallback = True

    def install(source: str, _ref: str = "release") -> str:
        if source == str(instance.checkout):
            raise RuntimeError("Results:\ncodex  /cfg  failed: codex exited 1 local directory source is not supported")
        return "installed"

    instance.install_legion = install
    hashes = iter(["a", "a" if moved else "b", "b"])
    instance.run = lambda _argv, **_kwargs: next(hashes)
    with pytest.raises(AssertionError, match=r"needs main to match|main moved"):
        instance.install_first()


def test_purge_rejects_a_leftover_marketplace(tmp_path: Path) -> None:
    instance = make_runner(tmp_path)
    instance.legion = lambda *_args, **_kwargs: "skip: purge (already done)"
    instance.check_tool_removed = Mock()
    instance.listing = lambda _tool, _folder, kind="plugin", **_kwargs: kind == "marketplace"
    instance.cli = lambda *_args: ""
    folder = instance.folder("copilot")
    folder.mkdir(parents=True)
    instance.state["purge_targets"] = [("copilot", folder)]
    with pytest.raises(AssertionError, match="marketplace remains"):
        instance.purge(True)


def test_version_orders_semantic_parts(tmp_path: Path) -> None:
    instance = make_runner(tmp_path)
    root = instance.folder("claude") / instance.catalog["claude"]["plugin"]["installedRoot"]
    for name in ("0.9.0", "0.10.0"):
        path = root / name / "plugin.json"
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps({"name": "legion", "version": name}), encoding="utf-8")
    assert instance.version("claude", instance.folder("claude")) == "0.10.0"


@pytest.mark.parametrize("kind", ["disabled", "remote"])
def test_copilot_version_requires_enabled_local_marketplace(tmp_path: Path, kind: str) -> None:
    instance = make_runner(tmp_path)
    folder = instance.folder("copilot")
    checkout = instance.checkout
    folder.mkdir(parents=True)
    (folder / "settings.json").write_text(
        json.dumps(
            {
                "enabledPlugins": {"legion@ps-legion-marketplace": kind != "disabled"},
                "extraKnownMarketplaces": {"ps-legion-marketplace": {"source": {"source": "remote" if kind == "remote" else "directory", "path": str(checkout)}}},
            }
        ),
        encoding="utf-8",
    )
    assert instance.version("copilot", folder) is None


def test_copilot_published_fallback_reads_installed_manifest(tmp_path: Path) -> None:
    instance = make_runner(tmp_path)
    folder = instance.folder("copilot")
    folder.mkdir(parents=True)
    (folder / "settings.json").write_text(
        json.dumps(
            {"enabledPlugins": {"legion@ps-legion-marketplace": True}, "extraKnownMarketplaces": {"ps-legion-marketplace": {"source": {"source": "remote", "path": "BlackGad/ps-legion-marketplace"}}}}
        ),
        encoding="utf-8",
    )
    manifest = folder / "installed-plugins/ps-legion-marketplace/legion/plugin.json"
    manifest.parent.mkdir(parents=True)
    manifest.write_text('{"name":"legion","version":"0.16.0"}', encoding="utf-8")
    assert instance.version("copilot", folder) == "0.16.0"


def test_listing_runs_outside_checkout(tmp_path: Path) -> None:
    instance = make_runner(tmp_path)
    seen = []
    instance.command = lambda name: name
    instance.run = lambda _argv, **kwargs: seen.append(kwargs.get("cwd")) or ""
    instance.cli("claude", ["plugin", "list"])
    assert seen == [instance.work]


def test_private_repeat_needs_exact_skip(tmp_path: Path) -> None:
    instance = make_runner(tmp_path)
    repo = instance.work / "repo-a"
    repo.mkdir()
    for name in ("configuration/project.json", "configuration/workflow.md", "scripts/index.md", "scripts/check-task.ps1", "state/handoff/.gitkeep"):
        path = repo / ".legion" / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.touch()
    instance.legion = Mock(return_value="skip: unrelated")
    instance.commit_count = lambda _path: 1
    instance.run = lambda *_args, **_kwargs: ""
    instance.state["inner_commits"] = 1
    with pytest.raises(AssertionError, match="Private orchestration"):
        instance.repository("private", True)
    instance.legion.assert_called_with("validate", owner=True, cwd=repo)


@pytest.mark.skipif(sys.platform != "win32", reason="winget changes the Windows saved PATH")
def test_command_finds_winget_alias_on_saved_path(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    instance = make_runner(tmp_path)
    folder = tmp_path / "winget-links"
    folder.mkdir()
    (folder / "claude.cmd").write_text("@echo off\r\necho fixture-version\r\n", encoding="utf-8")
    instance.env["PATH"] = str(tmp_path / "empty")
    monkeypatch.setattr(runner, "windows_saved_path_folders", lambda: [folder])
    assert Path(instance.command("claude")).parent == folder


MARKETPLACES = ".claude/plugins/known_marketplaces.json"


def marketplaces(source: str = "/repo", stamp: str = "2026-11-25T11:42:18.839Z", **extra: Any) -> str:
    entry = {"source": {"source": "directory", "path": source}, "installLocation": source, "lastUpdated": stamp, **extra}
    return json.dumps({"ps-legion-marketplace": entry, "other": {"source": {"source": "github"}, "lastUpdated": "a"}})


def update_snapshot(tmp_path: Path, content: str) -> dict[str, str]:
    instance = make_runner(tmp_path)
    path = instance.home / MARKETPLACES
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(content, encoding="utf-8")
    return instance.home_snapshot(update=True)


def test_update_snapshot_ignores_only_the_marketplace_last_updated_timestamp(tmp_path: Path) -> None:
    first = update_snapshot(tmp_path, marketplaces())
    assert update_snapshot(tmp_path, marketplaces(stamp="2026-11-25T11:43:00.000Z")) == first
    # The original snapshot keeps seeing the timestamp.
    instance = make_runner(tmp_path)
    assert instance.home_snapshot() != first


@pytest.mark.parametrize(
    "content",
    [
        marketplaces(source="/other"),
        marketplaces(installLocation="/elsewhere"),
        marketplaces(extra="new"),
        json.dumps({"renamed": {"source": {"source": "github"}}}),
        marketplaces().replace('"other"', '"other2"'),
    ],
)
def test_update_snapshot_still_detects_other_marketplace_changes(tmp_path: Path, content: str) -> None:
    first = update_snapshot(tmp_path, marketplaces())
    with pytest.raises(AssertionError, match=rf"changed: {MARKETPLACES}"):
        runner.unchanged(first, update_snapshot(tmp_path, content))


def test_update_snapshot_keeps_malformed_marketplaces_visible(tmp_path: Path) -> None:
    first = update_snapshot(tmp_path, "{not json")
    assert update_snapshot(tmp_path, "{not json") == first
    with pytest.raises(AssertionError, match=rf"changed: {MARKETPLACES}"):
        runner.unchanged(first, update_snapshot(tmp_path, "{not json!"))
    with pytest.raises(AssertionError, match=rf"changed: {MARKETPLACES}"):
        runner.unchanged(update_snapshot(tmp_path, marketplaces()), update_snapshot(tmp_path, "[1]"))


def test_update_snapshot_still_detects_other_claude_config_changes(tmp_path: Path) -> None:
    first = update_snapshot(tmp_path, marketplaces())
    instance = make_runner(tmp_path)
    (instance.home / ".claude/plugins/installed_plugins.json").write_text("{}", encoding="utf-8")
    with pytest.raises(AssertionError, match=r"added: .claude/plugins/installed_plugins.json"):
        runner.unchanged(first, instance.home_snapshot(update=True))


def test_codex_inventory_requires_connected_legion_with_status() -> None:
    listed = {"name": "legion", "runtimeStatus": "connected", "tools": {"status": {}, "limits": {}}}
    assert runner.codex_legion_server([{"name": "other", "runtimeStatus": "connected", "tools": {"status": {}}}, listed]) == listed
    assert runner.codex_legion_server([]) is None
    assert runner.codex_legion_server([{**listed, "tools": {"limits": {}}}]) is None
    assert runner.codex_legion_server([{**listed, "runtimeStatus": "failed"}]) is None


def test_codex_member_listing_must_show_legion_absent_or_disabled() -> None:
    legion = {"name": "legion", "runtimeStatus": "connected", "tools": {"limits": {}}}
    assert runner.codex_member_legion_problem([]) is None
    assert runner.codex_member_legion_problem([{"name": "other", "runtimeStatus": "connected"}]) is None
    assert runner.codex_member_legion_problem([{**legion, "runtimeStatus": "disabled"}]) is None
    assert "started the legion MCP server" in str(runner.codex_member_legion_problem([legion]))
    assert "still starting" in str(runner.codex_member_legion_problem([{**legion, "runtimeStatus": "starting"}]))
    assert "failed (failed)" in str(runner.codex_member_legion_problem([{**legion, "runtimeStatus": "failed"}]))


FAKE_APP_SERVER = """
import json, sys
lists = 0
for line in sys.stdin:
    message = json.loads(line)
    if "id" not in message:
        continue
    method = message["method"]
    if method == "thread/start":
        result = {"thread": {"id": "t1"}}
    elif method == "mcpServerStatus/list":
        assert message["params"] == {"threadId": "t1", "serverName": "legion"}
        lists += 1
        listed = [{"name": "legion", "runtimeStatus": "connected", "tools": {"status": {}}}]
        result = {"data": listed if lists >= LISTS_BEFORE_LEGION else []}
    else:
        result = {}
    print(json.dumps({"id": message["id"], "result": result}), flush=True)
"""


FAKE_MEMBER_SERVER = """
import json, sys
for line in sys.stdin:
    message = json.loads(line)
    if "id" not in message:
        continue
    result = {"thread": {"id": "t1"}} if message["method"] == "thread/start" else {}
    if message["method"] == "mcpServerStatus/list":
        result = {"data": [{"name": "legion", "runtimeStatus": STATUS}]}
    print(json.dumps({"id": message["id"], "result": result}), flush=True)
"""


def probe(tmp_path: Path, script: str, seconds: float) -> list[dict[str, Any]]:
    return runner.probe_codex_mcp([sys.executable, "-c", script], os.environ.copy(), tmp_path, seconds)


@pytest.mark.integration
def test_codex_probe_asks_for_legion_and_returns_its_status(tmp_path: Path) -> None:
    servers = probe(tmp_path, "LISTS_BEFORE_LEGION = 1" + FAKE_APP_SERVER, 30)
    assert runner.codex_legion_server(servers) == servers[0]


@pytest.mark.integration
def test_codex_probe_fails_when_app_server_exits(tmp_path: Path) -> None:
    with pytest.raises(AssertionError, match="closed its output"):
        probe(tmp_path, "", 30)


@pytest.mark.integration
def test_codex_probe_fails_on_unreadable_output(tmp_path: Path) -> None:
    with pytest.raises(AssertionError, match="JSONDecodeError"):
        probe(tmp_path, "print('not json', flush=True); import time; time.sleep(60)", 30)


@pytest.mark.integration
def test_codex_probe_stops_at_one_deadline_and_ends_the_process_tree(tmp_path: Path) -> None:
    # The fake ignores closed stdin and keeps a child alive, like an npm shim around a native server.
    pid_file = tmp_path / "child.pid"
    script = f"""
import subprocess, sys, time
child = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(120)"])
open({str(pid_file)!r}, "w").write(str(child.pid))
for line in sys.stdin:
    print('{{"method": "noise"}}', flush=True)
time.sleep(120)
"""
    start = time.monotonic()
    with pytest.raises(AssertionError, match="timed out"):
        probe(tmp_path, script, 2)
    assert time.monotonic() - start < 40
    child_pid = int(pid_file.read_text(encoding="utf-8"))
    eventually(lambda: process_started_at(child_pid) is None, f"probe child {child_pid} to exit", timeout=5)


@pytest.mark.integration
def test_codex_probe_retries_until_legion_appears(tmp_path: Path) -> None:
    assert runner.codex_legion_server(probe(tmp_path, "LISTS_BEFORE_LEGION = 3" + FAKE_APP_SERVER, 30)) is not None


@pytest.mark.integration
@pytest.mark.parametrize(
    ("status", "problem"),
    [("disabled", None), ("connected", "started the legion MCP server"), ("failed", "failed (failed)"), ("starting", "still starting")],
)
def test_codex_member_probe_judges_the_listed_legion_server(tmp_path: Path, status: str, problem: str | None) -> None:
    start = time.monotonic()
    servers = probe(tmp_path, f"STATUS = {status!r}" + FAKE_MEMBER_SERVER, 3)
    reason = runner.codex_member_legion_problem(servers)
    assert (reason is None) if problem is None else (problem in str(reason))
    # A listed server that has settled ends the probe at once; only a starting one waits out the limit.
    assert (time.monotonic() - start < 3) == (status != "starting")
