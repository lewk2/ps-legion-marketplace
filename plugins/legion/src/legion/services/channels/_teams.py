# Teams binding, OS vault and socket transport. The settings target is only the binding key.

import asyncio
import ctypes
import logging
import os
import re
import stat
import subprocess
import sys
import threading
from collections import deque
from collections.abc import Awaitable, Callable, Iterator
from concurrent.futures import Future
from contextlib import closing, contextmanager, suppress
from dataclasses import dataclass
from datetime import UTC, datetime
from enum import IntEnum
from importlib import import_module
from importlib.util import find_spec
from pathlib import Path
from typing import Annotated, Any, Literal
from uuid import uuid4

import psutil
from filelock import FileLock
from pydantic import StringConstraints

from legion.core import (
    _home,
    _run,
    _settings_io,
)
from legion.core._atomic_write import atomic_write_bytes
from legion.core._launch_record import GuardianLaunch
from legion.core._settings_models import (
    NAME_PATTERN,
    Channel,
    ChannelDescriptor,
    SchemaVersion,
    SettingsModel,
)
from legion.core._validate import load_descriptors
from legion.services.channels import _bridge, _inbox

VAULT_CHECK_TIMEOUT = 10
SEND_TIMEOUT = 10
MISSING_EXTRA = "Teams dependencies are missing; run legion setup --teams"
_VAULT_TIMEOUT = "Teams vault check for client secret timed out; check the OS vault and try again"
_VAULT_ACCOUNT = "client-secret"
RECEIVER_FILE = "receiver.json"
_SERVICE_URL = "https://smba.trafficmanager.net/teams"
_RECENT_ACTIVITIES = 1024
_LAUNCH_REFUSAL = "Teams authorization failed for the active launch"

type Reply = Callable[[str], Awaitable[None]]
type OnText = Callable[[str], Awaitable[None] | None]
type OnClaim = Callable[[Callable[[], None]], Awaitable[None]]
type HealthState = Literal["starting", "ready", "disconnected", "stale", "stopped"]


# Only fixed messages and status codes cross the probe boundary.
class CheckCode(IntEnum):
    READY = 0
    INVALID_BINDING = 3
    MISSING_EXTRA = 4
    UNSUPPORTED_VAULT = 5
    MISSING_SECRET = 6
    UNAVAILABLE_VAULT = 7


_VAULT_ERRORS = {
    CheckCode.INVALID_BINDING: "Teams binding is unavailable; check the channel binding",
    CheckCode.MISSING_EXTRA: MISSING_EXTRA,
    CheckCode.UNSUPPORTED_VAULT: "Teams vault check for client secret requires a supported OS vault",
    CheckCode.MISSING_SECRET: "Teams vault check could not find the client secret; restore it in the OS vault",
    CheckCode.UNAVAILABLE_VAULT: "Teams vault check for client secret failed; unlock or restore access to the OS vault",
}


class TeamsError(ValueError):
    def __init__(self, message: str, code: CheckCode = CheckCode.INVALID_BINDING) -> None:
        super().__init__(message)
        self.code = code


RoutingValue = Annotated[str, StringConstraints(min_length=1, pattern=r"^[^\s\x00-\x1f\x7f]+$")]


class TeamsBinding(SettingsModel):
    schema_version: SchemaVersion
    key: RoutingValue
    client_id: RoutingValue
    tenant_id: RoutingValue
    sender_id: RoutingValue
    conversation_id: RoutingValue


def installed() -> bool:
    try:
        return all(find_spec(module) is not None for module in ("keyring", "microsoft_teams.apps", "microsoft_teams.api"))
    except (ImportError, ValueError):
        return False


def folder(home: Path, channel_id: str) -> Path:
    if not re.fullmatch(NAME_PATTERN, channel_id):
        raise TeamsError("Teams binding has an invalid channel ID")
    return _home.channel_folder("channels/teams", channel_id, home)


def _binding_path(home: Path, channel_id: str) -> Path:
    path = folder(home, channel_id) / "binding.json"
    if not _home.owner_path_safe(path, home):
        raise TeamsError(f"Teams binding: {_home.link_refusal(path)}")
    return path


def binding_at(home: Path, channel_id: str) -> TeamsBinding | None:
    path = _binding_path(home, channel_id)
    try:
        mode = path.stat().st_mode
        if not stat.S_ISREG(mode):
            raise ValueError
        if os.name != "nt" and mode & 0o077:
            raise TeamsError(f"Teams binding for channel {channel_id} must be readable only by its owner")
        return TeamsBinding.model_validate_json(path.read_bytes())
    except FileNotFoundError:
        return None
    except TeamsError:
        raise
    except (OSError, ValueError):
        raise TeamsError(f"Teams binding for channel {channel_id} is unreadable or invalid; restore its verified binding") from None


def read_binding(home: Path, channel: Channel) -> TeamsBinding:
    binding = binding_at(home, channel.id)
    if binding is None:
        raise TeamsError(f"Teams binding for channel {channel.id} is missing; restore its verified binding")
    if binding.key != channel.target:
        raise TeamsError(f"Teams binding key for channel {channel.id} does not match settings; restore its verified binding")
    return binding


def write_binding(home: Path, channel_id: str, binding: TeamsBinding) -> None:
    path = _binding_path(home, channel_id)
    data = binding.model_dump_json(by_alias=True).encode("utf-8")
    atomic_write_bytes(path, data, keep_mode=False, verify=lambda: _home.owner_path_safe(path, home))


def remove_binding(home: Path, channel_id: str) -> None:
    _binding_path(home, channel_id).unlink(missing_ok=True)


def has_pairing_state(home: Path, channel_id: str) -> bool:
    if not re.fullmatch(NAME_PATTERN, channel_id):
        return False
    return _binding_path(home, channel_id).exists() or receiver_pid(folder(home, channel_id) / RECEIVER_FILE, home) is not None


def _service(home: Path, channel_id: str) -> str:
    folder(home, channel_id)  # Validate the same ID used to address the binding.
    return f"legion:teams:{os.path.normcase(str(_home.resolve_directory(home)))}:{channel_id}"


@contextmanager
def _keychain():
    # The pinned keyring backend uses Security.framework and can otherwise prompt.
    backend = import_module("keyring.backends.macOS")
    security = ctypes.CDLL("/System/Library/Frameworks/Security.framework/Security")
    get_allowed = security.SecKeychainGetUserInteractionAllowed
    set_allowed = security.SecKeychainSetUserInteractionAllowed
    get_allowed.argtypes = [ctypes.POINTER(ctypes.c_ubyte)]
    set_allowed.argtypes = [ctypes.c_ubyte]
    previous = ctypes.c_ubyte()
    if get_allowed(ctypes.byref(previous)) or set_allowed(0):
        raise TeamsError(_VAULT_ERRORS[CheckCode.UNAVAILABLE_VAULT], CheckCode.UNAVAILABLE_VAULT)
    try:
        yield backend.Keyring()
    finally:
        set_allowed(previous)


def _secret_service():
    secretstorage = import_module("secretstorage")
    backend = import_module("keyring.backends.SecretService")
    locked = import_module("keyring.errors").KeyringLocked

    class UnattendedSecretService(backend.Keyring):
        def get_preferred_collection(self):
            connection = secretstorage.dbus_init()
            try:
                # Address the default alias directly. get_default_collection can create a collection.
                collection = secretstorage.Collection(connection, "/org/freedesktop/secrets/aliases/default")
                self.unlock(collection)
                return collection
            except BaseException:
                connection.close()
                raise

        def unlock(self, item):
            if item.is_locked():
                raise locked()

        def delete_password(self, service, username):
            collection = self.get_preferred_collection()
            with closing(collection.connection):
                for item in collection.search_items(self._query(service, username)):
                    self.unlock(item)
                    item.delete()
                    return

    return UnattendedSecretService()


@contextmanager
def _vault(stage: str):
    if find_spec("keyring") is None:
        raise TeamsError(MISSING_EXTRA, CheckCode.MISSING_EXTRA)
    try:
        # Select OS backends directly. Keyring's configured and fallback backends are never used.
        if sys.platform == "darwin":
            with _keychain() as backend:
                yield backend
        elif sys.platform == "win32":
            yield import_module("keyring.backends.Windows").WinVaultKeyring()
        elif sys.platform == "linux":
            yield _secret_service()
        else:
            raise TeamsError(_VAULT_ERRORS[CheckCode.UNSUPPORTED_VAULT], CheckCode.UNSUPPORTED_VAULT)
    except TeamsError:
        raise
    except ImportError:
        raise TeamsError(_VAULT_ERRORS[CheckCode.UNSUPPORTED_VAULT], CheckCode.UNSUPPORTED_VAULT) from None
    except Exception:
        # The backend can include arbitrary content in an exception. Keep only the stage and field.
        raise TeamsError(f"Teams vault {stage} for client secret failed; unlock or restore access to the OS vault", CheckCode.UNAVAILABLE_VAULT) from None


def read_secret(home: Path, channel_id: str) -> str:
    service = _service(home, channel_id)
    settings = _settings_io.load(home)
    row = next((row for row in settings.channels if row.id == channel_id and row.kind == "teams"), None)
    if row is None:
        raise TeamsError("Teams binding is no longer registered")
    with _vault("check") as vault:
        secret = vault.get_password(service, _VAULT_ACCOUNT)
    if not secret:
        raise TeamsError(_VAULT_ERRORS[CheckCode.MISSING_SECRET], CheckCode.MISSING_SECRET)
    return secret


def _read_send_secret(home: Path, channel_id: str) -> str:
    result: Future[str] = Future()

    def read() -> None:
        try:
            result.set_result(read_secret(home, channel_id))
        except Exception as error:
            result.set_exception(error)

    # An OS vault call can block. The sender and interpreter can exit while the vault is busy.
    threading.Thread(target=read, daemon=True).start()
    try:
        return result.result(timeout=VAULT_CHECK_TIMEOUT)
    except TimeoutError:
        raise TeamsError(_VAULT_TIMEOUT, CheckCode.UNAVAILABLE_VAULT) from None


def store_secret(home: Path, channel_id: str, secret: str) -> None:
    service = _service(home, channel_id)
    with _vault("write") as vault:
        vault.set_password(service, _VAULT_ACCOUNT, secret)


def delete_secret(home: Path, channel_id: str) -> None:
    service = _service(home, channel_id)
    with _vault("delete") as vault:
        absent = import_module("keyring.errors").PasswordDeleteError
        with suppress(absent):
            vault.delete_password(service, _VAULT_ACCOUNT)


def delete_registered_secret(home: Path, channel_id: str) -> str | None:
    try:
        delete_secret(home, channel_id)
    except TeamsError as error:
        if error.code not in (CheckCode.MISSING_EXTRA, CheckCode.UNSUPPORTED_VAULT):
            raise
        return f'warning: A saved Teams secret may remain in the OS vault. Delete the entry "{_VAULT_ACCOUNT}" under service "{_service(home, channel_id)}" there.'
    return None


def check_credential(home: Path, channel_id: str) -> None:
    if not installed():
        raise TeamsError(MISSING_EXTRA, CheckCode.MISSING_EXTRA)
    settings = _settings_io.load(home)
    channel = next((row for row in settings.channels if row.id == channel_id and row.kind == "teams"), None)
    if channel is None:
        raise TeamsError("Teams binding is no longer registered")
    read_binding(home, channel)
    read_secret(home, channel_id)


def command_environment() -> dict[str, str]:
    descriptors = load_descriptors(ChannelDescriptor, "channel.json")
    names = {name.casefold() for item in descriptors if item.id == "teams" for state in (item.state or {}).values() for name in (state.variable, *state.remove)}
    return {name: value for name, value in _run.launch_environment().items() if name.casefold() not in names}


def vault_ready(home: Path, channel: Channel) -> None:
    if not installed():
        raise TeamsError(MISSING_EXTRA, CheckCode.MISSING_EXTRA)
    read_binding(home, channel)
    try:
        result = subprocess.run(
            [sys.executable, "-m", "legion.cli", "--home", str(home), "teams", "check", "--channel", channel.id],
            env=command_environment(),
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            timeout=VAULT_CHECK_TIMEOUT,
            check=False,
        )
    except subprocess.TimeoutExpired:
        raise TeamsError(_VAULT_TIMEOUT, CheckCode.UNAVAILABLE_VAULT) from None
    except OSError:
        raise TeamsError("Teams vault check for client secret could not start; run legion setup --teams", CheckCode.UNAVAILABLE_VAULT) from None
    if result.returncode != CheckCode.READY:
        try:
            code = CheckCode(result.returncode)
        except ValueError:
            code = CheckCode.UNAVAILABLE_VAULT
        raise TeamsError(_VAULT_ERRORS[code], code)


class _ReceiverClaim(SettingsModel):
    pid: int
    launch: str
    state: Literal["starting", "maintenance", "ready", "disconnected"]
    since: str | None = None


def _read_claim(path: Path, home: Path) -> _ReceiverClaim | None:
    if not _home.owner_path_safe(path, home):
        raise TeamsError(_home.link_refusal(path))
    try:
        if not stat.S_ISREG(path.stat().st_mode):
            raise ValueError
        with path.open("rb") as stream:
            data = stream.read(1025)
        if len(data) > 1024:
            raise ValueError
        return _ReceiverClaim.model_validate_json(data)
    except FileNotFoundError:
        return None
    except (OSError, ValueError):
        raise TeamsError(f"cannot read Teams receiver claim {path}") from None


def _live_claim(path: Path, home: Path) -> _ReceiverClaim | None:
    record = _read_claim(path, home)
    return record if record and _bridge.process_alive(record.pid) else None


def receiver_pid(path: Path, home: Path) -> int | None:
    return record.pid if (record := _live_claim(path, home)) else None


def _claim_lock(path: Path, home: Path) -> FileLock:
    lock = path.with_suffix(".lock")
    if not _home.owner_path_safe(lock, home):
        raise TeamsError(_home.link_refusal(lock))
    return FileLock(lock)


def _write_claim(path: Path, home: Path, record: _ReceiverClaim) -> None:
    atomic_write_bytes(path, record.model_dump_json(exclude_none=True).encode("utf-8"), keep_mode=False, verify=lambda: _home.owner_path_safe(path, home))


def claim_receiver(home: Path, channel_id: str, launch_id: str, require_owner: Callable[[], None] | None = None, *, state: Literal["starting", "maintenance"] = "starting") -> Path | None:
    path = folder(home, channel_id) / RECEIVER_FILE
    lock = _claim_lock(path, home)
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    with lock:
        if require_owner is not None:
            require_owner()
        if _live_claim(path, home):
            return None
        _write_claim(path, home, _ReceiverClaim(pid=os.getpid(), launch=launch_id, state=state))
    return path


def _owns_claim(path: Path, pid: int, home: Path, launch_id: str) -> bool:
    record = _read_claim(path, home)
    return record is not None and record.pid == pid and record.launch == launch_id


def release_receiver(path: Path, pid: int, home: Path, launch_id: str) -> None:
    if not path.is_file():
        return
    with suppress(OSError, TeamsError), _claim_lock(path, home):
        if _owns_claim(path, pid, home, launch_id):
            path.unlink()


@contextmanager
def reserve_receiver(home: Path, channel_id: str) -> Iterator[Callable[[], None]]:
    operation = uuid4().hex
    path = claim_receiver(home, channel_id, operation, state="maintenance")
    if path is None:
        raise TeamsError(f"Teams receiver for channel {channel_id} is still running; stop it first")
    pid = os.getpid()

    def verify() -> None:
        if not _owns_claim(path, pid, home, operation):
            raise TeamsError(f"Teams receiver claim for channel {channel_id} changed; run legion again")

    try:
        yield verify
    finally:
        release_receiver(path, pid, home, operation)


def receiver_observation(home: Path, channel_id: str, launch_id: str | None, *, pid: int | None = None) -> tuple[int | None, HealthState]:
    try:
        record = _live_claim(folder(home, channel_id) / RECEIVER_FILE, home)
    except TeamsError:
        return None, "stale"
    if record is None or record.state == "maintenance" or (pid is not None and record.pid != pid):
        return None, "stopped"
    return record.pid, record.state if record.launch == launch_id else "stale"


def receiver_status(home: Path, channel_id: str, launch_id: str | None, *, pid: int | None = None) -> tuple[bool, HealthState]:
    receiver, state = receiver_observation(home, channel_id, launch_id, pid=pid)
    return receiver is not None, state


def _write_health(path: Path, home: Path, launch_id: str, state: Literal["ready", "disconnected"]) -> None:
    pid = os.getpid()
    with _claim_lock(path, home):
        if not _owns_claim(path, pid, home, launch_id):
            raise OSError
        _write_claim(path, home, _ReceiverClaim(pid=pid, launch=launch_id, state=state, since=datetime.now(UTC).isoformat(timespec="milliseconds")))


@dataclass(frozen=True)
class PersonalMessage:
    activity_id: str
    sender_id: str
    conversation_id: str
    text: str


# Validate a socket activity. Pairing supplies only the tenant until it binds the DM.
def personal_message(activity: Any, tenant_id: str, *, sender_id: str | None = None, conversation_id: str | None = None) -> PersonalMessage | None:
    if getattr(activity, "type", None) != "message" or getattr(activity, "channel_id", None) != "msteams":
        return None
    conversation = getattr(activity, "conversation", None)
    if getattr(conversation, "conversation_type", None) != "personal" or getattr(conversation, "is_group", None) not in (False, None):
        return None
    conversation_tenant = getattr(conversation, "tenant_id", None)
    channel_tenant = getattr(getattr(getattr(activity, "channel_data", None), "tenant", None), "id", None)
    tenants = [value for value in (conversation_tenant, channel_tenant) if value is not None]
    if not tenants or not tenant_id or any(not isinstance(value, str) or value.casefold() != tenant_id.casefold() for value in tenants):
        return None
    sender = getattr(getattr(activity, "from_", None), "aad_object_id", None)
    chat = getattr(conversation, "id", None)
    activity_id = getattr(activity, "id", None)
    text = getattr(activity, "text", None)
    if not isinstance(sender, str) or not sender.strip() or (sender_id is not None and sender != sender_id):
        return None
    if not isinstance(chat, str) or not chat.strip() or (conversation_id is not None and chat != conversation_id):
        return None
    if not isinstance(activity_id, str) or not activity_id.strip() or not isinstance(text, str):
        return None
    text = text.replace("\r\n", "\n").replace("\r", "\n").strip()
    return PersonalMessage(activity_id, sender, chat, text) if text else None


def _launch_refusal(stage: str) -> TeamsError:
    return TeamsError(f"{_LAUNCH_REFUSAL}: {stage}")


def _launch_binding(home: Path, channel_id: str, repo: Path, launch_id: str, tool: str | None = None) -> tuple[psutil.Process, GuardianLaunch, TeamsBinding]:
    try:
        process, receipt, settings = _bridge.launch_owner(home, launch_id, repo, channel_id, _LAUNCH_REFUSAL, tool=tool)
    except _bridge.ClaimError as error:
        raise _launch_refusal(error.stage or "receipt") from None
    except _settings_io.SettingsError:
        raise _launch_refusal("account") from None
    except (OSError, ValueError):
        raise _launch_refusal("repository") from None
    row = next((row for row in settings.channels if row.id == channel_id and row.kind == "teams" and row.guardian == receipt.guardian), None)
    if row is None:
        raise _launch_refusal("channel row")
    try:
        return process, receipt, read_binding(home, row)
    except (OSError, ValueError):
        raise _launch_refusal("binding") from None


@contextmanager
def quiet_sdk() -> Iterator[None]:
    # Their exception and HTTP logs can include credentials, conversation IDs or URLs.
    names = ("microsoft_teams", "httpx", "httpx2", "httpcore", "httpcore2", "websockets", "msal", "urllib3")
    prefixes = tuple(f"{name}." for name in names)
    children = [name for name in list(logging.Logger.manager.loggerDict) if name.startswith(prefixes)]
    loggers = [logging.getLogger(name) for name in (*names, *children)]
    previous = [(logger.level, logger.disabled) for logger in loggers]
    try:
        for logger in loggers:
            # The SDK's HTTP client resets httpx2's level when it constructs a client.
            logger.disabled = True
            logger.setLevel(logging.CRITICAL + 1)
        yield
    finally:
        for logger, (level, disabled) in zip(loggers, previous, strict=True):
            logger.setLevel(level)
            logger.disabled = disabled


def new_app(client_id: str, tenant_id: str, secret: str) -> Any:
    previous = os.environ.get("PYTHON_DOTENV_DISABLED")
    os.environ["PYTHON_DOTENV_DISABLED"] = "1"
    try:
        sdk = import_module("microsoft_teams.apps")
        cloud = import_module("microsoft_teams.api.auth.cloud_environment")
    except ImportError:
        raise TeamsError(MISSING_EXTRA, CheckCode.MISSING_EXTRA) from None
    finally:
        if previous is None:
            os.environ.pop("PYTHON_DOTENV_DISABLED", None)
        else:
            os.environ["PYTHON_DOTENV_DISABLED"] = previous
    return sdk.App(
        client_id=client_id,
        client_secret=secret,
        tenant_id=tenant_id,
        cloud=cloud.PUBLIC,
        service_url=_SERVICE_URL,
        socket_mode=sdk.SocketModeOptions(),
    )


async def _send_confirmed(app: Any, binding: TeamsBinding, text: Any) -> None:
    try:
        sent = await app.send(binding.conversation_id, text)
        activity_id = getattr(sent, "id", None)
    except Exception:
        raise TeamsError("Teams send failed for message delivery") from None
    if not isinstance(activity_id, str) or not activity_id.strip():
        raise TeamsError("Teams send did not confirm message delivery")


def _track_health(
    socket_mode: Any,
    require_active: Callable[[bool], None],
    write_health: Callable[[Literal["ready", "disconnected"]], None],
) -> None:
    state: Literal["ready", "disconnected"] | None = None

    def change_health(_event: Any, terminal_disconnect: bool = False) -> None:
        nonlocal state
        try:
            require_active(terminal_disconnect)
        except TeamsError:
            return
        current = socket_mode.status
        if current in ("ready", "disconnected") and state != current:
            try:
                write_health(current)
            except OSError:
                print("Teams receiver health could not write status", file=sys.stderr)
            else:
                state = current

    def disconnected(event: Any) -> None:
        change_health(event, terminal_disconnect=getattr(event, "terminal", False) is True)

    socket_mode.events.on("ready", change_health)
    socket_mode.events.on("disconnected", disconnected)
    socket_mode.events.on("reconnected", change_health)


async def _stop_socket(app: Any) -> None:
    # A client can close stdio while the receiver is already stopping.
    stop = asyncio.create_task(app.stop())
    try:
        with suppress(Exception):
            await asyncio.shield(stop)
    except asyncio.CancelledError:
        with suppress(Exception):
            await stop
        raise


def _quoted_reply(message: PersonalMessage, text: str) -> Any:
    # Quote the accepted activity without letting its URL or thread metadata route the reply.
    if message.activity_id.isascii() and message.activity_id.isdecimal():
        api = import_module("microsoft_teams.api")
        return api.MessageActivityInput(text=text).prepend_quote(message.activity_id)
    quote = "\n".join(f"> {line}" for line in message.text.split("\n"))
    return f"{quote}\n\n{text}"


def _message_handler(binding: TeamsBinding, require_active: Callable[[], None], deliver: Callable[[PersonalMessage], Awaitable[None]]) -> Callable[[Any], Awaitable[None]]:
    recent: set[str] = set()
    order: deque[str] = deque()

    async def on_message(context: Any) -> None:
        try:
            require_active()
        except TeamsError:
            return
        message = personal_message(context.activity, binding.tenant_id, sender_id=binding.sender_id, conversation_id=binding.conversation_id)
        if message is None or message.activity_id in recent:
            return
        if len(order) == _RECENT_ACTIVITIES:
            recent.remove(order.popleft())
        order.append(message.activity_id)
        recent.add(message.activity_id)
        await deliver(message)

    return on_message


async def _receive(
    app: Any,
    binding: TeamsBinding,
    on_text: OnText,
    require_claim: Callable[[], None],
    write_health: Callable[[Literal["ready", "disconnected"]], None],
    *,
    channel: str,
    publish_reply: Callable[[Reply | None], None] | None,
) -> None:
    refusal: TeamsError | None = None
    latest: PersonalMessage | None = None
    available = False

    def require_active(terminal_disconnect: bool = False) -> None:
        nonlocal refusal
        if refusal is not None or not available:
            raise refusal or TeamsError("Teams receiver is unavailable")
        try:
            if terminal_disconnect:
                raise TeamsError(f"Teams receiver lost socket authorization. Repair the channel with legion --pair {channel} --kind teams")
            require_claim()
        except TeamsError as error:
            refusal = error
            start.cancel()
            raise

    async def reply(text: str) -> None:
        message = latest
        try:
            require_active()
        except TeamsError:
            raise TeamsError("Teams receiver is unavailable") from None

        payload = _quoted_reply(message, text) if message is not None else text
        async with asyncio.timeout(SEND_TIMEOUT):
            await _send_confirmed(app, binding, payload)

    async def deliver(message: PersonalMessage) -> None:
        nonlocal latest
        latest = message
        result = on_text(message.text)
        if result is not None:
            await result

    try:
        if publish_reply is not None:
            await app.initialize()
            require_claim()
        _track_health(app.socket_mode, require_active, write_health)
        app.on_message(_message_handler(binding, require_active, deliver))
        available = True
        if publish_reply is not None:
            publish_reply(reply)
        # Socket Mode dials out and ignores the port. Supplying it bypasses the SDK's PORT fallback.
        start = asyncio.create_task(app.start(port=3978))
        await start
    except asyncio.CancelledError as error:
        raise (refusal or error) from None
    finally:
        available = False
        if publish_reply is not None:
            publish_reply(None)
        await _stop_socket(app)
    # The SDK can handle cancellation and return from start normally.
    if refusal is not None:
        raise refusal


# Run a socket only for the live owner of the channel.
async def run(
    channel: str,
    repo: Path,
    launch_id: str,
    on_text: OnText,
    *,
    tool: str = "codex",
    home: Path | None = None,
    on_claim: OnClaim | None = None,
    publish_reply: Callable[[Reply | None], None] | None = None,
) -> int:
    root = _home.legion_home(home)
    repo = _home.resolve_directory(repo)
    claim = None
    stage, failed = "launch or PID claim", _bridge.REFUSED

    try:
        owner = _launch_binding(root, channel, repo, launch_id, tool)
        binding = owner[2]

        def require_owner() -> None:
            current = _launch_binding(root, channel, repo, launch_id, tool)
            if current != owner:
                raise _launch_refusal("registration" if current[:2] != owner[:2] else "binding")

        claim = claim_receiver(root, channel, launch_id, require_owner)
        if claim is None:
            print("Teams receiver claim is already held", file=sys.stderr)
            return _bridge.CONFLICT

        def require_claim() -> None:
            require_owner()
            if not _owns_claim(claim, os.getpid(), root, launch_id):
                raise TeamsError("Teams receiver authorization failed for the PID claim")

        if on_claim is not None:
            await on_claim(require_claim)
        require_claim()
        stage = "vault check"
        secret = read_secret(root, channel)
        stage, failed = "socket delivery", 1
        with quiet_sdk():
            try:
                app = new_app(binding.client_id, binding.tenant_id, secret)
            finally:
                del secret
            require_claim()
            await _receive(
                app,
                binding,
                on_text,
                require_claim,
                lambda state: _write_health(claim, root, launch_id, state),
                channel=channel,
                publish_reply=publish_reply,
            )
        return _bridge.STOPPED
    except TeamsError as error:
        print(error, file=sys.stderr)
        return _bridge.REFUSED
    except Exception:
        print(f"Teams receiver failed during {stage}", file=sys.stderr)
        return failed
    finally:
        if claim is not None:
            release_receiver(claim, os.getpid(), root, launch_id)


def bridge(channel: str, repo: Path, launch_id: str, *, home: Path | None = None) -> int:
    root = _home.legion_home(home)
    repo = _home.resolve_directory(repo)

    def deliver(text: str) -> None:
        _inbox.send(repo, "teams", text, home=root)

    try:
        return asyncio.run(run(channel, repo, launch_id, deliver, home=root))
    except KeyboardInterrupt:
        return _bridge.STOPPED


async def _send(home: Path, channel: str, text: str, launch: tuple[Path, str]) -> None:
    owner = _launch_binding(home, channel, *launch)
    _, receipt, binding = owner
    tool = receipt.lease.tool
    if not any(item.id == "teams" and tool in item.launch for item in load_descriptors(ChannelDescriptor, "channel.json")):
        raise _launch_refusal("account")
    secret = _read_send_secret(home, channel)
    with quiet_sdk():
        try:
            app = new_app(binding.client_id, binding.tenant_id, secret)
        finally:
            del secret
        async with asyncio.timeout(SEND_TIMEOUT):
            await app.initialize()
            try:
                current = _launch_binding(home, channel, *launch, tool)
            except TeamsError:
                current = None
            if current != owner:
                raise _launch_refusal("changed during send")
            await _send_confirmed(app, binding, text)


# Send plain text to the currently registered binding. Exit 0 requires confirmation.
def send(channel: str, text: str, *, home: Path | None = None, launch: tuple[Path, str]) -> int:
    try:
        if not text.strip():
            raise TeamsError("Teams send requires plain message text")
        asyncio.run(_send(_home.legion_home(home), channel, text, launch))
    except Exception as error:
        print(str(error) if isinstance(error, TeamsError) else "Teams send failed during message setup or delivery", file=sys.stderr)
        return 1
    return 0
