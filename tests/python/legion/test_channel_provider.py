from pathlib import Path

import pytest

from legion.core import _plugin, _validate
from legion.services.channels._provider import load_provider


def test_channel_provider_comes_from_packaged_skill(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.chdir(tmp_path)
    monkeypatch.syspath_prepend(str(tmp_path))
    (tmp_path / "provider.py").write_text("raise AssertionError", encoding="utf-8")
    provider = load_provider("teams")
    assert provider is load_provider("teams")
    assert Path(provider.__file__ or "").parent == _plugin.PLUGIN_ROOT / "skills/legion-teams"
    assert callable(provider.listen)
    assert callable(provider.send)
    assert callable(provider.react)


def test_channel_provider_supports_another_packaged_listener(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(_plugin, "PLUGIN_ROOT", tmp_path)
    folder = tmp_path / "skills/legion-fixture"
    tools = folder / "references/tools"
    tools.mkdir(parents=True)
    descriptor = folder / "channel.json"
    descriptor.write_text('{"schemaVersion":1,"id":"fixture"}', encoding="utf-8")
    (tools / "codex.md").write_text('~~~json\n{"attach":[],"listener":true,"receiverPidFile":"test.pid"}\n~~~', encoding="utf-8")
    (folder / "provider.py").write_text("listen = send = react = str", encoding="utf-8")
    channel = _validate.read_channel(descriptor)
    assert channel.tools["codex"].listener
    assert load_provider(channel.id).listen is str


@pytest.mark.parametrize("kind", ["../teams", "teams/../../outside", "telegram", "unknown", "TEAMS"])
def test_channel_provider_rejects_invalid_or_unregistered_kind(kind: str) -> None:
    with pytest.raises(_plugin.PackagedToolsError):
        load_provider(kind)


@pytest.mark.parametrize("problem", ["different-id", "broken-json", "missing-provider", "incomplete-provider", "linked-provider", "linked-descriptor"])
def test_channel_provider_requires_matching_safe_files(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, problem: str) -> None:
    monkeypatch.setattr(_plugin, "PLUGIN_ROOT", tmp_path)
    folder = tmp_path / "skills/legion-fixture"
    folder.mkdir(parents=True)
    descriptor = folder / "channel.json"
    descriptor.write_text('{"schemaVersion":1,"id":"fixture"}', encoding="utf-8")
    script = folder / "provider.py"
    script.write_text("raise AssertionError('executed untrusted code')", encoding="utf-8")
    if problem == "different-id":
        descriptor.write_text('{"schemaVersion":1,"id":"other"}', encoding="utf-8")
    elif problem == "broken-json":
        descriptor.write_text("{", encoding="utf-8")
    elif problem == "incomplete-provider":
        script.write_text("listen = None", encoding="utf-8")
    elif problem == "missing-provider":
        script.unlink()
    else:
        source = script if problem == "linked-provider" else descriptor
        target = source.rename(tmp_path / source.name)
        try:
            source.symlink_to(target)
        except OSError:
            pytest.skip("symlinks unavailable")
    with pytest.raises(_plugin.PackagedToolsError):
        load_provider("fixture")
