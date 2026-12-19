# Teams binding, OS vault and socket transport. The settings target is only the binding key.

import asyncio
import ctypes
import hashlib
import json
import logging
import os
import re
import stat
import subprocess
import sys
import threading
import time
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

from pydantic import StringConstraints

from legion.core import (
    _home,
    _run,
    _settings_io,
)
from legion.core._atomic_write import atomic_write_bytes
from legion.core._settings_models import (
    NAME_PATTERN,
    Channel,
    SchemaVersion,
    SettingsModel,
)
from legion.services.channels import _channel, _queue, _receivers

VAULT_CHECK_TIMEOUT = 10
MISSING_EXTRA = "Teams dependencies are missing; run legion setup --teams"
_VAULT_TIMEOUT = "Teams vault check for client secret timed out; check the OS vault and try again"
_VAULT_ACCOUNT = "client-secret"
_HEALTH_FILE = "health.json"
_SERVICE_URL = "https://smba.trafficmanager.net/teams"
_RECENT_ACTIVITIES = 1024
_LAUNCH_REFUSAL = "Teams authorization failed for the active launch"

type OnText = Callable[[str], Awaitable[None]]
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
    state = _channel._descriptor("teams").state
    if state is None or state.credential != "os-vault":
        raise TeamsError("Teams requires OS vault state in its channel descriptor")
    return _home.channel_folder(state.folder, channel_id, home)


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
    return _binding_path(home, channel_id).exists()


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


def _read_send_secret(home: Path, channel_id: str, deadline: float) -> str:
    result: Future[str] = Future()

    def read() -> None:
        try:
            result.set_result(read_secret(home, channel_id))
        except Exception as error:
            result.set_exception(error)

    # An OS vault call can block. The sender and interpreter can exit while the vault is busy.
    threading.Thread(target=read, daemon=True).start()
    try:
        return result.result(timeout=min(VAULT_CHECK_TIMEOUT, deadline - time.monotonic()))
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
    descriptors = _channel.descriptors()
    names = {name.casefold() for item in descriptors if item.id == "teams" for state in item.states.values() for name in (state.variable, *state.remove)}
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


# Read the live claim and socket health without probing the vault or SDK.
def receiver_status(home: Path, channel_id: str, launch_id: str | None) -> tuple[bool, HealthState]:
    try:
        paths = _channel.receiver_paths(folder(home, channel_id), _channel._descriptor("teams"))
        claims = [claim[0] for path in paths if (claim := _channel.read_receiver(path, home, strict=True)) is not None]
    except (_channel.ChannelError, OSError, ValueError):
        return False, "stale"
    if not claims:
        return False, "stopped"
    if len(claims) != 1 or launch_id is None:
        return True, "stale"
    try:
        record = _read_health(folder(home, channel_id) / _HEALTH_FILE, home)
        if record is not None and record.get("pid") == claims[0] and record.get("launch") == launch_id:
            state = record.get("state")
            if state == "ready":
                return True, "ready"
            if state == "disconnected":
                return True, "disconnected"
    except FileNotFoundError:
        return True, "starting"
    except (OSError, ValueError):
        pass
    return True, "stale"


def _read_health(path: Path, home: Path) -> dict[str, object] | None:
    if not _home.owner_path_safe(path, home) or not stat.S_ISREG(path.stat().st_mode):
        raise OSError
    with path.open("rb") as stream:
        data = stream.read(1025)
    if len(data) > 1024:
        raise ValueError
    record = json.loads(data)
    return record if isinstance(record, dict) else None


def remove_health(folder: Path, pid: int, home: Path, launch_id: str) -> None:
    path = folder / _HEALTH_FILE
    with suppress(OSError, ValueError):
        record = _read_health(path, home)
        if record is not None and record.get("pid") == pid and record.get("launch") == launch_id:
            path.unlink()


def _write_health(path: Path, home: Path, launch_id: str, state: Literal["ready", "disconnected"]) -> None:
    if not _home.owner_path_safe(path, home):
        raise OSError
    record = {
        "launch": launch_id,
        "pid": os.getpid(),
        "state": state,
        "since": datetime.now(UTC).isoformat(timespec="milliseconds"),
    }
    atomic_write_bytes(path, (json.dumps(record, separators=(",", ":")) + "\n").encode("utf-8"), keep_mode=False)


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


async def _receive(
    app: Any,
    binding: TeamsBinding,
    deliver: Callable[[PersonalMessage], Awaitable[None]],
    require_claim: Callable[[], None],
    write_health: Callable[[Literal["ready", "disconnected"]], None],
    *,
    channel: str,
) -> None:
    refusal: TeamsError | None = None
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

    async def on_message(context: Any) -> None:
        try:
            require_active()
        except TeamsError:
            return
        message = personal_message(context.activity, binding.tenant_id, sender_id=binding.sender_id, conversation_id=binding.conversation_id)
        if message is not None:
            await deliver(message)

    try:
        _track_health(app.socket_mode, require_active, write_health)
        app.on_message(on_message)
        available = True
        # Socket Mode dials out and ignores the port. Supplying it bypasses the SDK's PORT fallback.
        start = asyncio.create_task(app.start(port=3978))
        await start
    except asyncio.CancelledError as error:
        raise (refusal or error) from None
    finally:
        available = False
        await _stop_socket(app)
    # The SDK can handle cancellation and return from start normally.
    if refusal is not None:
        raise refusal


async def listen(
    home: Path,
    row: Channel,
    launch_id: str,
    pid_file: Path,
    require_owner: Callable[[], object],
    *,
    notify: OnText | None = None,
    on_claim: OnClaim | None = None,
) -> int:
    stage, failed = "binding", _receivers.REFUSED
    try:
        binding = read_binding(home, row)

        def require_claim() -> None:
            try:
                require_owner()
                if read_binding(home, row) != binding:
                    raise _launch_refusal("binding")
            except (_channel.ChannelError, _settings_io.SettingsError):
                raise _launch_refusal("receipt") from None
            identity = _channel.read_receiver(pid_file, home)
            if not identity or identity[0] != os.getpid():
                raise TeamsError("Teams receiver authorization failed for the PID claim")

        # Claude pushes directly. The Codex queue already suppresses duplicate records.
        pushed: deque[str] = deque(maxlen=_RECENT_ACTIVITIES)

        async def deliver(message: PersonalMessage) -> None:
            identifier = message.activity_id
            if notify is not None:
                if identifier in pushed:
                    return
                pushed.append(identifier)
                header = f"teams message_id={identifier}\n" if _message_id(identifier) else ""
                await notify(header + message.text)
                return
            queue = _home.message_folder(home, row.guardian, row.id)
            # Keep opaque provider IDs out of paths. Numeric activity IDs sort in message order.
            stem = f"{len(identifier):02d}-{identifier}" if _message_id(identifier) and len(identifier) <= 20 else hashlib.sha256(identifier.encode()).hexdigest()
            record = _queue.ChannelMessage(id=identifier, sender="teams", at=datetime.now(UTC).isoformat(), text=message.text, reply_to=None, files=[])
            try:
                stored = _queue.store(queue, f"{stem}.json", record)
            except OSError:
                print("Teams could not deliver the message", file=sys.stderr)
                return
            if stored:
                await asyncio.to_thread(_queue.nudge, home, row.guardian, row.id)

        if on_claim is not None:
            await on_claim(require_claim)
        require_claim()
        stage = "vault check"
        secret = read_secret(home, row.id)
        stage, failed = "socket delivery", 1
        with quiet_sdk():
            try:
                app = new_app(binding.client_id, binding.tenant_id, secret)
            finally:
                del secret
            require_claim()
            path = pid_file.parent / _HEALTH_FILE
            await _receive(app, binding, deliver, require_claim, lambda state: _write_health(path, home, launch_id, state), channel=row.id)
        return _receivers.STOPPED
    except TeamsError as error:
        print(error, file=sys.stderr)
        return _receivers.REFUSED
    except Exception:
        print(f"Teams receiver failed during {stage}", file=sys.stderr)
        return failed


_REACTIONS = {"👍": "like", "❤": "heart", "👀": "1f440_eyes", "✅": "2705_whiteheavycheckmark", "🚀": "launch", "📌": "1f4cc_pushpin"}


def _message_id(value: str) -> bool:
    return value.isascii() and value.isdecimal()


def write(home: Path, channel: Channel, deadline: float, *, message: str | None, text: str | None = None, fmt: str | None = None, emoji: str | None = None, launch_id: str | None = None) -> list[str]:
    if message is not None and not _message_id(message):
        raise TeamsError("Teams requires a numeric message ID")
    reaction = _REACTIONS.get(emoji.removesuffix("\ufe0f")) if emoji is not None else None
    if emoji is not None and not reaction:
        raise TeamsError("Teams does not accept this reaction")
    binding = read_binding(home, channel)

    async def deliver() -> list[str]:
        secret = _read_send_secret(home, channel.id, deadline)
        try:
            app = new_app(binding.client_id, binding.tenant_id, secret)
        finally:
            del secret
        if time.monotonic() >= deadline:
            raise TeamsError("Teams setup took too long")
        async with asyncio.timeout(deadline - time.monotonic()):
            await app.initialize()
            _, current = _channel.owned_channel(home, "channel_write", launch_id=launch_id)
            if current != channel or read_binding(home, current) != binding:
                raise _launch_refusal("changed during send")
            if time.monotonic() >= deadline:
                raise TimeoutError
            if reaction:
                await app.api.conversations.add_reaction(binding.conversation_id, message, reaction)
                return []
            api = import_module("microsoft_teams.api")
            payload = api.MessageActivityInput(text=text, text_format="markdown" if fmt == "markdown" else "plain")
            if message is not None:
                payload.prepend_quote(message)
            sent = await app.send(binding.conversation_id, payload)
            activity_id = getattr(sent, "id", None)
            if not isinstance(activity_id, str) or not activity_id.strip():
                raise TeamsError("Teams did not confirm delivery. The message may have arrived")
            return [activity_id]

    with quiet_sdk():
        try:
            return asyncio.run(deliver())
        except (TeamsError, _channel.ChannelError):
            raise
        except Exception:
            if reaction:
                raise TeamsError("Teams could not confirm the reaction") from None
            raise TeamsError("Teams send failed. The message may have arrived") from None
