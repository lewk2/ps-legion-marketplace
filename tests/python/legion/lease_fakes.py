import json
from pathlib import Path
from uuid import uuid4

import pytest

from legion.core._home import run_folder
from legion.core._launch_record import launch_path, publish_launch
from legion.core._lease_record import lease_path


def register_launch(home: Path, tool: str = "claude", account: str = "owner", *, repo: Path | None = None, guardian: str = "fixture-guardian") -> str:
    launch_id = uuid4().hex
    folder = run_folder(home)
    folder.mkdir(parents=True, exist_ok=True)
    receipt = {"tool": tool, "account": account, "launchId": launch_id}
    if guardian:
        receipt.update(guardian=guardian, repo=str((repo or home).resolve()))
    (folder / f"{launch_id}.launch").write_text(json.dumps(receipt), encoding="utf-8")
    return launch_id


def write_lease(repo: Path, **fields: object) -> Path:
    data = {"tool": "codex", "account": "owner", "launchId": uuid4().hex, **fields}
    path = lease_path(repo)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data), encoding="utf-8")
    return path


def authorize(repo: Path, monkeypatch: pytest.MonkeyPatch, letter: str = "a", *, home: Path | None = None) -> None:
    # Publish a Guardian launch receipt for the repository and run as that Guardian.
    launch_id = letter * 32
    publish_launch(launch_path(home or repo.parent, launch_id), "codex", f"codex-{letter}", guardian=f"guardian-{letter}", repo=repo, channel="")
    monkeypatch.setenv("LEGION_LAUNCH_ID", launch_id)
