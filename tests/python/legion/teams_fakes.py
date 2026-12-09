import json
import os
import subprocess
from collections.abc import Callable
from pathlib import Path
from types import SimpleNamespace

import pytest

from legion.core import _home
from legion.core._atomic_write import atomic_write_bytes
from legion.core._settings_models import Channel
from legion.services.channels import _teams


def write_teams_binding(home: Path, channel: Channel) -> Path:
    binding = {
        "schemaVersion": 1,
        "key": channel.target,
        "clientId": "fixture-client",
        "tenantId": "fixture-tenant",
        "senderId": "fixture-sender",
        "conversationId": "fixture-conversation",
    }
    folder = _home.channel_folder("channels/teams", channel.id, home)
    folder.mkdir(mode=0o700, parents=True, exist_ok=True)
    atomic_write_bytes(folder / "binding.json", json.dumps(binding).encode("utf-8"), keep_mode=False)
    return folder


def store_secret(home: Path, channel_id: str, values: dict[tuple[str, str], str], secret: str) -> None:
    service = f"legion:teams:{os.path.normcase(str(_home.resolve_directory(home)))}:{channel_id}"
    values[service, "client-secret"] = secret


def patch_probe(monkeypatch: pytest.MonkeyPatch, run: Callable[..., object]) -> None:
    monkeypatch.setattr(_teams, "subprocess", SimpleNamespace(run=run, DEVNULL=subprocess.DEVNULL, TimeoutExpired=subprocess.TimeoutExpired))
