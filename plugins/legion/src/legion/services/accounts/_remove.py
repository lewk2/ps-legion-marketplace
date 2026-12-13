from pathlib import Path

from legion.core import _settings_io
from legion.core._settings_models import UnknownWorkerError, WorkerSystem, resolve_worker
from legion.services.accounts._accounts import AccountError, _find
from legion.services.dispatch import _journal
from legion.services.limits import _pool
from legion.services.workers import WorkerError, _setup


def _remove_on_worker(home: Path, account: str, name: str, identity: str | None, system: WorkerSystem | None, forget: bool) -> str:
    unsettled = _journal.unsettled(home, account=account)
    if unsettled:
        raise AccountError(f"account {account} has runs to settle on {name}: {', '.join(unsettled)}.")
    unreachable = f"account {account} is still set up on {name}; remove it there yourself if you no longer need it."
    if identity is None or system is None:
        if not forget:
            raise AccountError(f"worker {name} is not prepared yet; run legion remote deploy {name} first, or add --forget to forget account {account} here (it stays set up on the worker).")
        return unreachable
    try:
        _setup.ask(name, system, "account-remove", identity, account)
    except _setup.WorkerConnectionError as error:
        if not forget:
            raise AccountError(f"{error} Account {account} is kept here; run this again when the worker answers, or add --forget if the worker is lost for good.") from None
        return unreachable
    except WorkerError as error:
        if not forget:
            raise AccountError(str(error)) from None
        return unreachable
    return f"Config folder kept on worker {name}."


def remove(home: Path, account: str, *, forget: bool = False) -> list[str]:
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
            line = _remove_on_worker(home, account, error.alias, None, None, True)
            worker = None
        else:
            if worker.alias is not None:
                line = _remove_on_worker(home, account, worker.alias, worker.identity, worker.system, forget)
            else:
                if worker.kind == "container" and (unsettled := _journal.unsettled(home, account=account)):
                    raise AccountError(f"account {account} has container runs to settle: {', '.join(unsettled)}.")
                line = f"Config folder kept at {agent.config_dir}."
        settings.agents = [other for other in settings.agents if other.id != account]
        _settings_io.save_locked(home, settings)
        if worker is not None:
            _pool.forget(home, agent, worker)
        return [line]
