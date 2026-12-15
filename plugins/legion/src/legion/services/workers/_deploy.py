# Plan and apply the host's SSH deployment step.

import json
import re
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import asdict, dataclass, replace
from pathlib import Path
from uuid import uuid4

from legion.core import _settings_io
from legion.core._apply import Say
from legion.core._exchange_archive import EXCHANGE_TOOLS
from legion.core._plugin import PLUGIN_ROOT
from legion.core._run import display_command
from legion.core._settings_models import (
    PersonalisationSettings,
    Worker,
    WorkerSystem,
    resolve_worker,
)
from legion.core._skill_limits import tool_label
from legion.core._validate import placement_refusal
from legion.services.accounts._accounts import get_tool
from legion.services.dispatch import DispatchError, dispatch_lock, read_dispatches
from legion.services.dispatch._journal import unsettled
from legion.services.installation import _tool_install, _uv_tool
from legion.services.installation._update import compare_versions
from legion.services.workers import WorkerError, _setup, _ssh

_PART_NAMES = {"uv": "uv", "python": "Python", "legion": "Legion", "git": "Git", "plugin": "Legion plugin"}
_STEP = re.compile(
    rb"legion-step (guard|admin|identity|runs|policy|curl|copilot-prerequisites|uv|python|legion|git|plugin|claude|codex|copilot) "
    rb"(installed|updated|refreshed|skip|ready|missing|refused|failed)(?: ([0-9]{1,9}(?:\.[0-9]{1,9}){1,4}(?:\.windows\.[0-9]{1,9})?(?:-[a-zA-Z0-9.-]{1,40})?))?\r?\n"
)
_LOCKED = "another deploy or dispatch is being admitted on this machine; try again when it ends."
_HOLDING = "worker {w} still holds runs; collect them from the host that started them. For an abandoned run, delete its folder under ~/.legion/run/remote on the worker once nothing runs there."
_NO_CURL = "worker {w}: curl is missing; install it on the worker, then run this again."
_COPILOT_REQUIREMENTS = "Copilot CLI requires Node.js 22 or later and npm on PATH, with a writable npm global install folder and its bin folder on PATH."
_NO_COPILOT_PREREQUISITES = "worker {w}: " + _COPILOT_REQUIREMENTS + ' Set these up for the worker login, for example with `npm config set prefix "$HOME/.local"`, then run deploy again.'
_POLICY = "worker {w}: Windows blocked Legion's installer (execution policy or application control); ask its administrator to allow it for this login."
_RECOVERY = "Wait a few minutes, then run the same command again."
_INCOMPLETE = "worker {w}: preparation stopped before it finished; the worker may still be finishing. " + _RECOVERY


class GuardRefusalError(WorkerError):
    pass


@dataclass(frozen=True)
class Prepared:
    hello: _setup.Hello
    installed_components: bool
    refreshed: tuple[str, ...] = ()


@dataclass(frozen=True)
class Target:
    alias: str
    probe: _ssh.SystemProbe
    before: _setup.Hello
    record: Worker | None
    accounts: dict[str, str]
    tools: list[str]
    ref: str

    @property
    def protocol(self) -> int | None:
        return self.before.protocol

    def binding(self) -> list[str]:
        return [json.dumps([asdict(self.probe), asdict(self.before), self.record.model_dump() if self.record else None, self.accounts, self.tools, self.ref], sort_keys=True)]

    def needs_prepare(self, tool: str) -> bool:
        version = self.before.version
        return (
            self.record is None
            or self.record.os is None
            or self.protocol != int(_setup.PROTOCOL)
            or version is None
            or compare_versions(version, _uv_tool.plugin_version(PLUGIN_ROOT)) < 0
            or not self.before.programs.get(tool)
        )

    def summary(self, prepared: Prepared) -> str:
        before = self.before
        after = prepared.hello
        targets = ["legion", *self.tools]
        versions = {"legion": before.version, **before.versions}
        current = {"legion": after.version, **after.versions}
        versions_match = all(current.get(key) is not None and versions.get(key) == current.get(key) for key in targets)
        if versions_match and before.protocol == after.protocol and not prepared.installed_components and not prepared.refreshed:
            labels = [f"{_part_name(key)} {current.get(key) or 'version unavailable'}" for key in targets]
            return f"skip: worker {self.alias} (already current: {', '.join(labels)})"
        prior = f"{before.version or 'unavailable'} → " if before.version != after.version else ""
        legion = f"Legion {prior}{after.version} (protocol {after.protocol})"
        tools = [f"{tool_label(key, full=True)} {versions.get(key) or 'unavailable'} → {current.get(key) or 'unavailable'}" for key in self.tools if versions.get(key) != current.get(key)]
        refreshed = f" Refreshed with the official installer: {', '.join(prepared.refreshed)}." if prepared.refreshed else ""
        return f"worker {self.alias} updated: {', '.join([legion, *tools])}.{refreshed}"

    def line(self) -> str:
        before = self.before
        lines = []
        if self.record is None:
            lines.append("Record a new shared Legion identity on the worker and this machine.")
        elif self.record.os is None:
            lines.append("Use the recorded Legion identity to finish enrolling the worker on both ends.")
        else:
            lines.append("Verify the worker using the shared Legion identity.")
        lines.append("Check uv and Python and install either if missing.")
        if before.protocol is None:
            lines.append(f"Install Legion ({self.ref} track).")
        else:
            lines.append(f"Verify and refresh Legion ({self.ref} track).")
        if self.accounts:
            lines.append(f"Refresh the Legion plugin for accounts {', '.join(self.accounts)}.")
        if self.probe.system == "windows":
            lines.append("Check Git and install MinGit in the user's home if needed.")
        for tool in self.tools:
            name = tool_label(tool, full=True)
            if before.programs.get(tool):
                lines.append(f"Refresh {name} with its official installer and check the resulting version.")
            elif tool in before.programs:
                lines.append(f"Install {name} with its official installer.")
            else:
                lines.append(f"Install or refresh {name} with its official installer.")
            if tool == "copilot":
                if self.probe.system == "windows":
                    lines.append("Copilot CLI uses the official per-user MSI on Windows.")
                else:
                    commands = _tool_install.install_commands(_tool_install.find_recipe(tool), self.probe.system)
                    lines.append(_COPILOT_REQUIREMENTS)
                    lines.extend(f"After approval, Legion runs {display_command(command)}." for command in commands)
        return "\n".join(lines)

    @contextmanager
    def locked(self, home: Path, tools: list[str], *, account_tool: str | None = None) -> Iterator[None]:
        try:
            with dispatch_lock(home):
                current = inspect(home, _settings_io.load_or_empty(home), self.alias, tools, self.ref, locked=True, account_tool=account_tool)
                if current != self:
                    operation = "add" if account_tool is not None else "deploy"
                    raise WorkerError(f"The {operation} plan changed. Review the current plan before applying.")
                yield
        except DispatchError as error:
            if str(error) == "another dispatch is being admitted; try again":
                raise WorkerError(_LOCKED) from None
            raise

    def prepare(self, home: Path, say: Say) -> Prepared:
        # Apply inside the dispatch lock. A lost reply leaves admission disabled.
        alias, record = self.alias, self.record
        system = self.probe.system
        script = (PLUGIN_ROOT / "bootstrap" / ("install.ps1" if system == "windows" else "install.sh")).read_text(encoding="utf-8")
        pending = Worker.model_validate({"id": alias, "identity": record.identity if record is not None else uuid4().hex})
        _record(home, self, record, pending)
        say(f"Preparing {alias} (this can take several minutes)...")
        reply = _ssh.send_bootstrap(alias, system, script, pending.identity, "verify" if self.accounts else "enroll", self.tools, self.ref, progress=lambda line: _say_step(self, line, say))
        try:
            installed, refreshed = _read_reply(self, reply)
        except GuardRefusalError:
            _record(home, self, pending, record)
            raise
        try:
            after = _setup.deploy_hello(alias, system, recorded=True)
            if after.identity == pending.identity and self.tools:
                after = _setup.with_versions(alias, system, after)
        except _setup.WorkerConnectionError:
            raise
        except WorkerError:
            raise WorkerError(_INCOMPLETE.format(w=alias)) from None
        if after.protocol != int(_setup.PROTOCOL) or after.identity != pending.identity or after.version is None or not all(after.programs.get(tool) for tool in ["git", *self.tools]):
            raise WorkerError(_INCOMPLETE.format(w=alias))
        _record(home, self, pending, pending.model_copy(update={"os": system}))
        if record is None:
            say(f"enrolled: worker {alias}")
        return Prepared(after, installed, refreshed)


def _accounts(settings: PersonalisationSettings, alias: str) -> dict[str, str]:
    return {agent.id: agent.tool for agent in settings.agents if resolve_worker(settings, agent.worker).alias == alias}


def _refuse_unlisted_accounts(alias: str, system: WorkerSystem, identity: str, accounts: dict[str, str]) -> None:
    # Apply refreshes the accounts the worker holds; this check compares the ready accounts it lists, for a worker already on this protocol.
    differing: set[str] = set()
    for tool in EXCHANGE_TOOLS:
        if placement_refusal(get_tool(tool), "ssh", system):
            continue
        listed = _setup.ask_json(alias, system, "accounts", identity, tool, step="looking for worker accounts").get("accounts")
        if not isinstance(listed, list) or not all(isinstance(name, str) for name in listed):
            raise WorkerError(_setup.NOT_UNDERSTOOD.format(w=alias))
        known = {name for name, account_tool in accounts.items() if account_tool == tool}
        differing |= known.symmetric_difference(listed)
    if differing:
        raise WorkerError(f"worker {alias} and this machine list different accounts: {', '.join(sorted(differing))}; add or remove them so both agree, then run this again.")


def _refuse_runs(home: Path, alias: str, accounts: dict[str, str], *, locked: bool) -> None:
    if not accounts:
        return
    runs = {row.id for row in read_dispatches(home, include_finished=True) if row.account in accounts}
    if locked:
        runs.update(run for account in accounts for run in unsettled(home, account=account))
    if runs:
        raise WorkerError(f"worker {alias} has runs to settle: {', '.join(sorted(runs))}; collect them, then run this again.")


def inspect(home: Path, settings: PersonalisationSettings, alias: str, tools: list[str], ref: str = "release", *, locked: bool = False, account_tool: str | None = None) -> Target:
    _ssh._checked_worker(alias)
    record = _setup.enrolled_worker(settings, alias)
    tool = get_tool(account_tool) if account_tool else None
    system = record.os if record else None
    if tool is not None and (reason := placement_refusal(tool, "ssh", system)):
        raise WorkerError(reason)
    if record is not None and any(worker.id != alias and worker.identity == record.identity for worker in settings.workers or ()):
        raise WorkerError(_setup.OTHER_HOST.format(w=alias))
    accounts = _accounts(settings, alias)
    if account_tool is None:
        _refuse_runs(home, alias, accounts, locked=locked)
    probe = _ssh.probe(alias)
    if record is not None and record.os is not None and record.os != probe.system:
        raise WorkerError(_setup.DIFFERENT_MACHINE.format(w=alias))
    if tool is not None and system is None and (reason := placement_refusal(tool, "ssh", probe.system)):
        raise WorkerError(reason)
    if probe.system != "windows" and probe.git_version is None:
        raise WorkerError(_setup.NO_GIT.format(w=alias))
    before = _setup.Hello()
    if probe.launcher_present is not False:
        before = _setup.deploy_hello(alias, probe.system, recorded=record is not None)
    if before.protocol is not None and before.protocol > int(_setup.PROTOCOL):
        raise WorkerError(f"worker {alias} speaks exchange protocol {before.protocol}; update Legion on this machine first, then run this again.")
    # A protocol refusal supplies no identity. The bootstrap guard checks it before writing.
    if before.version is not None:
        if record is None and before.identity is not None:
            raise WorkerError(_setup.OTHER_HOST.format(w=alias))
        if record is not None and before.identity != record.identity and (before.identity is not None or record.os is not None or accounts):
            raise WorkerError(_setup.DIFFERENT_MACHINE.format(w=alias))
    if account_tool is None and record is not None and before.protocol == int(_setup.PROTOCOL) and before.identity == record.identity and record.os is not None:
        _refuse_unlisted_accounts(alias, probe.system, record.identity, accounts)
    target = Target(alias, probe, before, record, accounts, sorted(set(accounts.values()) | set(tools)), ref)
    if account_tool is not None and target.needs_prepare(account_tool):
        _refuse_runs(home, alias, accounts, locked=locked)
    if target.tools:
        target = replace(target, before=_setup.with_versions(alias, probe.system, before))
    return target


def _record(home: Path, target: Target, previous: Worker | None, entry: Worker | None) -> None:
    with _settings_io.writer(home, require_existing=False):
        settings = _settings_io.load_or_empty(home)
        if _setup.enrolled_worker(settings, target.alias) != previous or _accounts(settings, target.alias) != target.accounts:
            raise WorkerError(f"worker {target.alias} changed; preview again.")
        if entry is not None and any(worker.id != entry.id and worker.identity == entry.identity for worker in settings.workers or ()):
            raise WorkerError(_setup.OTHER_HOST.format(w=target.alias))
        if previous != entry:
            entries = [worker if worker.id != target.alias else entry for worker in settings.workers or ()]
            if previous is None and entry is not None:
                entries.append(entry)
            settings.workers = [worker for worker in entries if worker is not None] or None
            _settings_io.save_locked(home, settings)


def _read_reply(target: Target, reply: _ssh.Reply) -> tuple[bool, tuple[str, ...]]:
    alias = target.alias
    if reply.failure == "host key not trusted":
        raise WorkerError(_ssh.setup_failure(alias, "preparing the worker", reply.failure))
    if reply.failure in ("cannot connect", "connection timeout", "ssh failed", "bootstrap timeout"):
        diagnostic = _ssh.setup_failure(alias, "preparing the worker", reply.failure)
        raise WorkerError(f"{diagnostic} The worker may still be finishing. {_RECOVERY}")
    if len(reply.out) > _ssh.BOOTSTRAP_LIMIT or reply.failure is not None:
        raise WorkerError(_INCOMPLETE.format(w=alias))
    installed = False
    refreshed: list[str] = []
    ready = False
    lines = reply.out.splitlines(keepends=True)
    refusals = {"admin": _setup.ADMIN, "guard": _INCOMPLETE, "identity": _setup.DIFFERENT_MACHINE if target.record else _setup.OTHER_HOST, "runs": _HOLDING, "policy": _POLICY, "git": _setup.NO_GIT}
    missing = {"git": _setup.NO_GIT, "curl": _NO_CURL, "copilot-prerequisites": _NO_COPILOT_PREREQUISITES}
    for match in filter(None, map(_STEP.fullmatch, lines)):
        part, status = match[1].decode(), match[2].decode()
        ready |= part == "guard" and status == "ready"
        reason = refusals.get(part) if status == "refused" else missing.get(part) if status == "missing" else None
        if reason is not None:
            raise (WorkerError if ready else GuardRefusalError)(reason.format(w=alias))
        name = _part_name(part)
        if status == "failed" and name is not None:
            raise WorkerError(f"worker {alias}: preparing {name} failed; run this again, and check HTTPS access from there if it repeats.")
        if status == "refreshed":
            if name is None:
                raise WorkerError(_INCOMPLETE.format(w=alias))
            refreshed.append(name)
        installed |= part in ("uv", "git", "plugin") and status in ("installed", "updated")
    if reply.policy_blocked and target.probe.system == "windows":
        raise (WorkerError if ready else GuardRefusalError)(_POLICY.format(w=alias))
    if not re.search(rb"(?m)^legion-deploy done\r?\n", reply.out) or reply.code:
        raise WorkerError(_INCOMPLETE.format(w=alias))
    return installed, tuple(refreshed)


def _part_name(part: str) -> str | None:
    return tool_label(part, full=True) if part in EXCHANGE_TOOLS else _PART_NAMES.get(part)


def _say_step(target: Target, line: bytes, say: Say) -> None:
    match = _STEP.fullmatch(line)
    if match is None:
        return
    part, status = match[1].decode(), match[2].decode()
    name = _part_name(part)
    if name is None or (part == "legion" and match[3] is None):
        return
    alias = target.alias
    version = f" {match[3].decode()}" if match[3] is not None else ""
    if part == "git" and status == "ready":
        return
    if status == "skip":
        say(f"skip: {name}{version} on {alias} (already done)")
    elif status == "refreshed":
        say(f"{alias}: {name}{version} refreshed with its official installer")
    elif status in ("installed", "updated", "ready"):
        say(f"{alias}: {name}{version} {status}")
