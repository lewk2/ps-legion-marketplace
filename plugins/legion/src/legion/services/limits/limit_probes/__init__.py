from legion.core._skill_limits import CLEANUP_SECONDS, PROBE_SECONDS
from legion.services.limits._models import LimitRow
from legion.services.limits.limit_probes._shared import (
    Measurement,
    ThrottledError,
    probe,
    probe_account_environment,
    probe_environment,
    probe_stdio,
)
from legion.services.limits.limit_probes._stdio import ProbeError

__all__ = [
    "CLEANUP_SECONDS",
    "LimitRow",
    "LimitsError",
    "Measurement",
    "PROBE_SECONDS",
    "ProbeError",
    "ThrottledError",
    "probe",
    "probe_account_environment",
    "probe_environment",
    "probe_stdio",
]


class LimitsError(Exception):
    pass
