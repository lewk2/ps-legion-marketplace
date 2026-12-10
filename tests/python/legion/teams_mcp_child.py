import asyncio
import json
import logging
import os
import sys
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from teams_fakes import FakeApp, activity, patch_socket_app

from legion.cli import main


def serve(fixture: Path) -> None:
    (fixture / "worker.pid").write_text(str(os.getpid()), encoding="ascii")

    class App(FakeApp):
        async def start(self, *, port: int) -> None:
            print("sensitive fixture SDK print")
            self.socket_mode.status = "ready"
            self.handlers["ready"](SimpleNamespace())
            (fixture / "ready").touch()
            while not (fixture / "dm").is_file():
                await asyncio.sleep(0.01)
            await self.message(activity(id="123", text="Hello from Teams", service_url="https://wrong.invalid", reply_to_id="another-thread"))
            await asyncio.Event().wait()

        async def send(self, conversation_id: str, text: Any) -> object:
            assert self.options["service_url"] == "https://smba.trafficmanager.net/teams"
            sent = fixture / "sent.json"
            if sent.is_file():
                logging.getLogger("microsoft_teams.apps").error("sensitive fixture SDK log")
                raise ValueError("sensitive fixture SDK exception")
            sent.write_text(json.dumps([conversation_id, text.text]), encoding="utf-8")
            return SimpleNamespace(id="fixture-confirmation")

        async def stop(self) -> None:
            (fixture / "stopped").touch()

    def fake_vault(_home: Path, _channel: str) -> str:
        (fixture / "vault").touch()
        return "fake-vault-secret"

    with pytest.MonkeyPatch.context() as patch:
        patch_socket_app(patch, App, fake_vault)
        exit_code = main.main(["teams", "channel"], standalone_mode=False)
        assert "legion.mcp.server" not in sys.modules
        raise SystemExit(exit_code)


if __name__ == "__main__":
    serve(Path(sys.argv[1]))
