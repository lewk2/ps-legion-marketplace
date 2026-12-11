from pathlib import Path

from legion.core import _settings_io
from legion.core._settings_models import UnknownWorkerError, WorkerSystem, resolve_worker
from legion.services.accounts._accounts import AccountError, _find
from legion.services.dispatch import _journal
from legion.services.workers import WorkerError, _setup


def _remove_on_worker(home: Path, account: str, name: str, identity: str | None, system: WorkerSystem | None) -> str:
    unsettled = _journal.unsettled(home, account=account)
    if unsettled:
        raise AccountError(f"account {account} has runs to settle on {name}: {', '.join(unsettled)}.")
    unreachable = f"account {account} is still set up on {name}; remove it there yourself if you no longer need it."
    if identity is None or system is None:
        return unreachable
    try:
        _setup.ask(name, system, "account-remove", identity, account)
    except _setup.WorkerConnectionError:
        return unreachable
    except WorkerError as error:
        raise AccountError(str(error)) from None
    return f"Config folder kept on worker {name}."


def remove(home: Path, account: str) -> list[str]:
    # Dispatch reservation uses the same writer lock, so it cannot race the unsettled check and deletion.
    with _settings_io.writer(home):
        settings = _settings_io.load_unchecked(home)
        agent = _find(settings, account)
        if agent is None:
            return [f"skip: account remove {account} (already done)"]
        try:
            worker = resolve_worker(settings, agent.worker)
        except UnknownWorkerError as error:
            # Removal can repair a record whose enrollment is missing.
            line = _remove_on_worker(home, account, error.alias, None, None)
        else:
            if worker.alias is not None:
                line = _remove_on_worker(home, account, worker.alias, worker.identity, worker.system)
            else:
                if worker.kind == "container" and (unsettled := _journal.unsettled(home, account=account)):
                    raise AccountError(f"account {account} has container runs to settle: {', '.join(unsettled)}.")
                line = f"Config folder kept at {agent.config_dir}."
        settings.agents = [other for other in settings.agents if other.id != account]
        _settings_io.save_locked(home, settings)
        return [line]
