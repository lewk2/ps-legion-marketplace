import hashlib
import os
from pathlib import Path

from legion.core import _settings_io
from legion.core._home import home_path, resolve_directory
from legion.core._settings_models import Agent, ResolvedWorker, resolve_worker
from legion.services import workers


def account_binding(home: Path, agent: Agent, worker: ResolvedWorker) -> str:
    if worker.identity is not None:
        # An SSH alias repointed at another machine starts clean.
        return hashlib.sha256(f"{worker.alias}:{workers.binding(worker.identity, agent)}:{agent.tool}".encode()).hexdigest()
    folder = resolve_directory(home_path(agent.config_dir, home))
    bound = agent.model_copy(update={"config_dir": os.path.normcase(str(folder))})
    profile = bound.model_dump_json(exclude={"id", "worker"})
    return hashlib.sha256(f"{worker.kind}:{profile}".encode()).hexdigest()


def matches_account_binding(home: Path, agent: Agent, worker_identity: str | None) -> bool:
    settings = _settings_io.load_unchecked(home)
    return agent in settings.agents and (worker_identity is None or resolve_worker(settings, agent.worker).identity == worker_identity)
