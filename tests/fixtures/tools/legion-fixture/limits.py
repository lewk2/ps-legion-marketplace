"""Sample wire commands used by the fourth-tool rehearsal."""

import time
from datetime import datetime, tzinfo

from legion.core._limit_hit import Hit
from legion.services.limits.limit_probes import LimitRow, Measurement
from legion.services.limits.limit_probes._stdio import Stdio

CONFIG_ENV = "SAMPLE_HOME"
LABEL = TITLE = "Sample Studio"
ICON = "🟩"
BAR_WINDOWS = (("meter",), None, None)
BAR_SCOPES = {"studio": None}
ARGUMENTS = ("meter", "--json")
FRAMED = False
PROBE_IDENTITY_PREFIXES = ("SAMPLE_PROBE_",)


def read_pipe(pipe: Stdio) -> Measurement:
    value = pipe.receive().get("percent_used")
    rows = [LimitRow(window="meter", used=f"{value}%")] if type(value) is int else []
    return Measurement(rows, time.time(), {})


def stderr_hit(line: str, _now: datetime, zone: tzinfo | None, previous: Hit | None) -> Hit | None:
    if line.startswith("meter closed until "):
        return Hit(datetime.fromisoformat(line.removeprefix("meter closed until ")).replace(tzinfo=zone))
    return previous


def unavailable_model(stderr: bytes) -> bool:
    return stderr.startswith(b"studio rejected model: ")
