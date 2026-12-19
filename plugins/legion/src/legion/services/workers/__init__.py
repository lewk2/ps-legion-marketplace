# SSH worker transport and identity bindings.

from legion.core._settings_models import Agent
from legion.services.workers._ssh import (
    Call,
    Failure,
    Reply,
    WorkerError,
    check_config,
    classify,
    connect,
    run,
)

__all__ = ["Call", "Failure", "Reply", "WorkerError", "binding", "check_config", "classify", "connect", "run"]

# A read-only account lookup before the worker has an enrolled identity.
UNENROLLED = "0" * 32
ADMIN_REFUSAL = "Legion does not run as an administrator on a worker; use a dedicated login."


def binding(identity: str, agent: Agent) -> str:
    # What fingerprints, resume and limits evidence bind to, together with the tool: the machine's identity and the account.
    return f"worker:{identity}:{agent.id}"
