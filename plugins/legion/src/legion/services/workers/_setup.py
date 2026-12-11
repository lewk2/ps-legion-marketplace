# Worker setup, removal and sign-in on the host. Every worker call goes through the one ssh builder and ends in one plain line.

import json
import re
import subprocess
from collections.abc import Iterable
from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import cast

from legion.core import _exchange_archive, _home, _settings_io
from legion.core._generated import owner_shell_literal
from legion.core._run import display_command
from legion.core._settings_models import (
    PersonalisationSettings,
    Worker,
    WorkerSystem,
    resolve_worker,
)
from legion.services.workers import (
    WorkerError,
    connect,
    run,
)
from legion.services.workers._ssh import (
    FAILURES,
    _checked_worker,
    setup_failure,
)

PROTOCOL = str(_exchange_archive.EXCHANGE_PROTOCOL)
STEP_SECONDS = 30
DIFFERENT_MACHINE = "worker {w} now reaches a different machine or login; settle its runs, then legion remote remove {w} and add it again."
_FREE_LOGIN = " When no other host uses this login, delete ~/.legion/run/remote/identity on the worker."
OTHER_HOST = "worker {w} is managed by another Legion host or alias; Legion manages a login from one host only."
ADMIN = "worker {w}: the SSH login is an administrator; use a dedicated standard login (see Remote workers in the reference)."
NO_GIT = "worker {w}: Git is missing; install it there as an administrator (Ubuntu: sudo apt install git; macOS: xcode-select --install), then run this again."
_NOT_UNDERSTOOD = "worker {w}: the worker gave an answer this Legion does not understand."
# The refusals the worker's entry prints, in the words it uses. Anything else is never shown, because it is the worker's text.
_REFUSALS = {
    "Legion does not run as an administrator on a worker; use a dedicated login.": "worker {w}: Legion does not run as an administrator on a worker; use a dedicated login.",
    "this worker operating system is not supported": "worker {w}: Legion workers on this operating system are not supported yet.",
    "account is not a stock worker account in its own folder": "worker {w}: the account is not a stock worker account in its own folder.",
}
_PROTOCOL_REFUSAL = re.compile(r"exchange protocol [0-9]{1,9} expected, worker speaks ([0-9]{1,9}); update Legion on the side that is older\.")
VERSION = re.compile(r"[0-9]{1,9}(?:\.[0-9]{1,9}){1,4}(?:-[a-zA-Z0-9.-]{1,40})?")
_PROGRAM_MISSING = re.compile(r"the (claude|codex) program is not installed on this worker")
_ACCOUNT_STEPS = {"account": "checking the worker profile", "accounts": "looking for worker profiles", "account-add": "preparing the worker profile"}


class WorkerConnectionError(WorkerError):
    pass


class WorkerProgramMissingError(WorkerError):
    pass


def _refusal(worker: str, output: bytes) -> WorkerError:
    text = output.decode("utf-8", errors="replace").strip()
    if text == "worker identity does not match":
        return WorkerError(DIFFERENT_MACHINE.format(w=worker))
    if text in _REFUSALS:
        return WorkerError(_REFUSALS[text].format(w=worker))
    if _PROTOCOL_REFUSAL.fullmatch(text):
        return WorkerError(f"worker {worker}: {text}")
    missing = _PROGRAM_MISSING.fullmatch(text)
    if missing:
        return WorkerProgramMissingError(f"worker {worker}: the {missing[1]} program is not installed there; install it for this login first.")
    return WorkerError(f"worker {worker}: the worker refused the request.")


def ask(worker: str, system: WorkerSystem | None, verb: str, *operands: str, stdin: bytes = b"") -> bytes:
    # The reply of a verb that succeeded; every other outcome is one plain line.
    reply = run(worker, system, verb, PROTOCOL, *operands, stdin=stdin, timeout=STEP_SECONDS)
    if reply.failure is not None:
        if reply.failure == "legion not found":
            raise WorkerError(FAILURES[reply.failure].format(w=worker))
        step = _ACCOUNT_STEPS.get(verb)
        message = setup_failure(worker, step, reply.failure) if step else FAILURES[reply.failure].format(w=worker)
        raise WorkerConnectionError(message)
    if reply.code:
        raise _refusal(worker, reply.out)
    return reply.out


def read_hello(output: bytes, *, legacy: bool = False) -> dict[str, object] | None:
    for line in output.splitlines():
        try:
            answer = json.loads(line)
        except ValueError:
            continue
        if not isinstance(answer, dict) or not {"protocol", "os", "root", "identity"} <= answer.keys():
            continue
        programs = answer.get("programs")
        if legacy or (
            isinstance(answer.get("version"), str) and isinstance(programs, dict) and programs.keys() == {"claude", "codex", "git"} and all(type(value) is bool for value in programs.values())
        ):
            return answer
    return None


def ask_json(worker: str, system: WorkerSystem | None, verb: str, *operands: str) -> dict[str, object]:
    try:
        answer = json.loads(ask(worker, system, verb, *operands))
    except ValueError:
        raise WorkerError(_NOT_UNDERSTOOD.format(w=worker)) from None
    if not isinstance(answer, dict):
        raise WorkerError(_NOT_UNDERSTOOD.format(w=worker))
    return answer


def enrolled_worker(settings: PersonalisationSettings, alias: str) -> Worker | None:
    return next((entry for entry in settings.workers or () if entry.id == alias), None)


def free_login_hint(workers: Iterable[Worker], identity: str | None = None) -> str:
    return "" if any(identity is None or worker.identity == identity for worker in workers) else _FREE_LOGIN


@dataclass(frozen=True)
class Hello:
    protocol: int | None = None
    version: str | None = None
    identity: str | None = None
    programs: dict[str, bool] = field(default_factory=dict)
    versions: dict[str, str] = field(default_factory=dict)


def deploy_hello(worker: str, system: WorkerSystem, *, recorded: bool, unknown_identity_hint: str = "") -> Hello:
    invalid_identity = (DIFFERENT_MACHINE if recorded else OTHER_HOST + unknown_identity_hint).format(w=worker)
    reply = run(worker, system, "hello", PROTOCOL, stdin=b"", timeout=STEP_SECONDS)
    if reply.failure == "legion not found":
        return Hello()
    if reply.failure is not None:
        raise WorkerConnectionError(setup_failure(worker, "checking Legion on the worker", reply.failure))
    if reply.code:
        text = reply.out.decode("utf-8", errors="replace")
        for line in text.splitlines():
            if match := _PROTOCOL_REFUSAL.fullmatch(line):
                protocol = int(match[1])
                if 0 < protocol < int(PROTOCOL):
                    return _legacy_hello(worker, system, protocol, invalid_identity)
                if protocol > int(PROTOCOL):
                    return Hello(protocol=protocol)
            if line == "Legion does not run as an administrator on a worker; use a dedicated login.":
                raise WorkerError(ADMIN.format(w=worker))
            if line in ("worker identity file is invalid", "worker run path contains a link"):
                raise WorkerError(invalid_identity)
        raise _refusal(worker, reply.out)
    hello = read_hello(reply.out)
    if hello is None:
        raise WorkerError(_NOT_UNDERSTOOD.format(w=worker))
    protocol = hello.get("protocol")
    version = hello.get("version")
    if type(protocol) is not int or not 0 < protocol <= 999999999 or not isinstance(version, str) or not VERSION.fullmatch(version):
        raise WorkerError(_NOT_UNDERSTOOD.format(w=worker))
    identity = _hello_identity(worker, system, hello, invalid_identity)
    return Hello(protocol, version, identity, cast(dict[str, bool], hello["programs"]))


def with_versions(worker: str, system: WorkerSystem, hello: Hello) -> Hello:
    if hello.protocol != int(PROTOCOL):
        return hello
    reply = run(worker, system, "versions", PROTOCOL, hello.identity or "0" * 32, stdin=b"", timeout=STEP_SECONDS)
    if reply.failure is not None:
        raise WorkerConnectionError(setup_failure(worker, "checking tool versions on the worker", reply.failure))
    if reply.code:
        raise _refusal(worker, reply.out)
    try:
        versions = json.loads(reply.out)
    except ValueError:
        raise WorkerError(_NOT_UNDERSTOOD.format(w=worker)) from None
    if not isinstance(versions, dict):
        raise WorkerError(_NOT_UNDERSTOOD.format(w=worker))
    return replace(hello, versions={name: value for name, value in versions.items() if name in ("claude", "codex") and isinstance(value, str) and VERSION.fullmatch(value)})


def _legacy_hello(worker: str, system: WorkerSystem, protocol: int, invalid_identity: str) -> Hello:
    # Older hellos carry the identity, even before they advertise versions.
    reply = run(worker, system, "hello", str(protocol), stdin=b"", timeout=STEP_SECONDS)
    if reply.failure is not None:
        raise WorkerConnectionError(setup_failure(worker, "checking the older Legion on the worker", reply.failure))
    if reply.code:
        if reply.out.strip() == b"Legion does not run as an administrator on a worker; use a dedicated login.":
            raise WorkerError(ADMIN.format(w=worker))
        raise _refusal(worker, reply.out)
    hello = read_hello(reply.out, legacy=True)
    if hello is None or type(hello["protocol"]) is not int or hello["protocol"] != protocol:
        raise WorkerError(_NOT_UNDERSTOOD.format(w=worker))
    identity = _hello_identity(worker, system, hello, invalid_identity)
    return Hello(protocol=protocol, identity=identity)


def _hello_identity(worker: str, system: WorkerSystem, hello: dict[str, object], invalid_identity: str) -> str | None:
    identity = hello.get("identity")
    if hello.get("os") != system:
        raise WorkerError(DIFFERENT_MACHINE.format(w=worker))
    if identity is not None and (not isinstance(identity, str) or not re.fullmatch(r"[0-9a-f]{32}", identity) or identity == "0" * 32):
        raise WorkerError(invalid_identity)
    return identity


def remove(home: Path, worker: str) -> list[str]:
    _checked_worker(worker)
    # Nothing changes on the worker. Its accounts go first, so no run is left without its record.
    if not _home.settings_path(home).is_file():
        return [f"skip: worker {worker} (already done)"]
    with _settings_io.writer(home):
        settings = _settings_io.load(home)
        record = enrolled_worker(settings, worker)
        if record is None:
            return [f"skip: worker {worker} (already done)"]
        holding = [agent.id for agent in settings.agents if resolve_worker(settings, agent.worker).alias == worker]
        if holding:
            raise WorkerError(f"worker {worker} still has accounts: {', '.join(holding)}; remove them first.")
        settings.workers = [entry for entry in settings.workers or [] if entry.id != worker] or None
        hint = free_login_hint(settings.workers or (), record.identity)
        _settings_io.save_locked(home, settings)
    return [f"removed: worker {worker} (nothing was changed on the worker).{hint}"]


def signin_command(home: Path, account: str) -> str:
    command = "legion"
    if not _home.same_path(_home.full_path(home), Path.home()):
        command += f" --home {owner_shell_literal(str(home))}"
    return command + " " + display_command(["account", "signin", account])


def signin(home: Path, account: str) -> int:
    settings = _settings_io.load(home)
    agent = next((candidate for candidate in settings.agents if candidate.id == account), None)
    if agent is None:
        raise WorkerError(f"unknown account '{account}'")
    binding = resolve_worker(settings, agent.worker)
    if binding.kind == "local":
        raise WorkerError(f"account {account} runs on this machine; sign in with the tool's own login.")
    alias, identity = binding.alias, binding.identity
    if alias is None or identity is None:
        raise WorkerError(f"account {account} runs in a local container.")
    # The identity is checked here and again by the worker's own verb, before the account's program opens.
    state = ask_json(alias, binding.system, "account", identity, account)
    if state.get("state") != "ok" or state.get("tool") != agent.tool:
        raise WorkerError(f"account {account} on {alias} is not ready; run legion account add {agent.tool} {account} --remote {alias}.")
    call = connect(alias, binding.system, "signin", PROTOCOL, identity, account, interactive=True)
    code = subprocess.run(call.command, env=call.environment, check=False).returncode
    if code:
        print(f"Retry: {signin_command(home, account)}")
    else:
        print(f"Sign-in complete for account {account} on {alias}.")
        print("From a Legion session, dispatch and collect a small task to check the worker.")
    return code
