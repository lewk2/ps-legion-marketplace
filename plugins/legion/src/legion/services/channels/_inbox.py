import os
import re
import sys
import time
import uuid
from collections.abc import Iterator
from datetime import (
    UTC,
    datetime,
    timedelta,
)
from pathlib import Path

from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
)

from legion.services.accounts._accounts import AccountError, get_tool
from legion.services.accounts._account_command import account_command
from legion.services.accounts._launchers import LauncherError
from legion.services.foundry._az import AzAccessToken, check_token
from legion.services.repository._repository import RepositoryError, requesting_launch_id
from legion.core import _settings_io
from legion.core._home import check_guardian_id, inbox_root
from legion.core._launch_record import read_guardian_launch, read_registered_guardian_launch, read_thread
from legion.core._run import run_command
from legion.core._skill_limits import tool_label
from legion.core._stop_event import awake_launches

NUDGE_TIMEOUT_SECONDS = 15
# Characters that another cmd.exe pass, such as the one inside a .cmd program (an npm shim), could change in a quoted argument.
CMD_CHANGES = re.compile(r'[%!^"]')


# One inbox file: {"from": ..., "text": ..., "at": ...}.
class InboxMessage(BaseModel):
    model_config = ConfigDict(strict=True, validate_by_name=True)
    sender: str = Field(validation_alias="from", serialization_alias="from")
    text: str
    at: str


def _inbox_path(guardian: str, home: Path) -> Path:
    check_guardian_id(guardian)
    return inbox_root(home) / guardian


def _pending_files(inbox: Path) -> Iterator[Path]:
    return (item for item in (inbox / "new").glob("*.json") if not item.name.startswith(".") and item.is_file())


def has_pending(guardian: str, home: Path) -> bool:
    return next(_pending_files(_inbox_path(guardian, home)), None) is not None


def send(recipient: str, sender: str, text: str, home: Path) -> None:
    inbox = _inbox_path(recipient, home)
    new = inbox / "new"
    new.mkdir(parents=True, exist_ok=True)
    (inbox / "done").mkdir(exist_ok=True)
    name = f"{time.time_ns():020d}-{uuid.uuid4().hex}.json"
    temporary = new / f".{name}.tmp"
    message = InboxMessage(sender=sender, text=text, at=datetime.now(UTC).isoformat())
    try:
        with temporary.open("x", encoding="utf-8") as stream:
            stream.write(message.model_dump_json(by_alias=True))
        temporary.rename(new / name)
    finally:
        temporary.unlink(missing_ok=True)
    print(name, flush=True)
    _nudge(recipient, sender, home)


def read(guardian: str, home: Path) -> None:
    inbox = _inbox_path(guardian, home)
    done = inbox / "done"
    cutoff = (datetime.now(UTC) - timedelta(days=7)).timestamp()
    for item in done.glob("*.json"):
        if not item.name.startswith(".") and item.is_file() and item.stat().st_mtime < cutoff:
            item.unlink()
    messages = sorted(_pending_files(inbox))
    if not messages:
        print("inbox: empty")
        return
    done.mkdir(parents=True, exist_ok=True)
    for item in messages:
        try:
            message = InboxMessage.model_validate_json(item.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            print(f"warning: skipped unreadable inbox file {item.name}", file=sys.stderr, flush=True)
        else:
            # The sender is one line and the body is indented, so message text cannot fake a header.
            body = "\n".join(f"    {line}" for line in message.text.splitlines() or [""])
            print(f"from: {' '.join(message.sender.split())}\nat: {message.at}\ntext:\n{body}\n", flush=True)
        item.rename(done / item.name)


def read_caller(home: Path) -> None:
    launch = read_guardian_launch(home, requesting_launch_id())
    if launch is None:
        raise RepositoryError("inbox read needs a Guardian session. Run it from the overseer session, or name the repository with --repo <root>.")
    read(launch.guardian, home)


def _nudge(recipient: str, sender: str, home: Path) -> None:
    target = next(((key, launch_id) for guardian, key, launch_id in awake_launches(home) if guardian == recipient), None)
    if target is None:
        return
    key, launch_id = target
    launch = read_registered_guardian_launch(home, launch_id, recipient, key)
    if launch is None:
        return
    session = read_thread(home, launch_id)
    if not session:
        return
    try:
        template = get_tool(launch.tool).inbox_queue_args
        if not template or _queue_pointer(launch.account, session, sender, home, template):
            return
    except (AccountError, OSError, ValueError):
        pass
    print(f"warning: inbox message saved; {tool_label(launch.tool)} nudge failed.", file=sys.stderr)


def _queue_pointer(account: str, session: str, sender: str, home: Path, template: list[str]) -> bool:
    pointer = f"New legion inbox message from {' '.join(sender.split())}; read it as the legion-overseer inbox reference describes (inbox.md)."
    values = {"{session}": session, "{pointer}": pointer}
    arguments = [values.get(arg, arg) for arg in template]
    # A .cmd program reads its arguments in a second cmd.exe pass on Windows, so text that pass could change is not sent.
    if os.name == "nt" and any(CMD_CHANGES.search(argument) for argument in arguments):
        return False
    # Preparing the account and queueing share one deadline; a Foundry account never starts an interactive az login here.
    deadline = time.monotonic() + NUDGE_TIMEOUT_SECONDS

    def token() -> AzAccessToken:
        remaining = min(NUDGE_TIMEOUT_SECONDS, deadline - time.monotonic())
        if remaining <= 0:
            raise ValueError("the nudge deadline has passed")
        return check_token(login=False, timeout=remaining)

    try:
        agent = next((item for item in _settings_io.load(home).agents if item.id == account), None)
        if agent is None:
            return False
        command = account_command(agent, home, token_check=token)
        remaining = min(NUDGE_TIMEOUT_SECONDS, deadline - time.monotonic())
        if remaining <= 0:
            return False
        words = command.words(arguments)
        result = run_command(words[0], words[1:], timeout=remaining, env=command.environment())
    except (AccountError, LauncherError, _settings_io.SettingsError, OSError, ValueError):
        return False
    return result.exit_code == 0
