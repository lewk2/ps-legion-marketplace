import re
from datetime import UTC, datetime
from typing import Annotated, Literal

from pydantic import (
    AfterValidator,
    AwareDatetime,
    BaseModel,
    ConfigDict,
    FiniteFloat,
    computed_field,
)


def _utc(value: datetime) -> datetime:
    try:
        return value.astimezone(UTC)
    except OverflowError as error:
        raise ValueError("reset is outside the supported UTC range") from error


ResetTime = Annotated[AwareDatetime, AfterValidator(_utc)]
CheckFailure = Literal[
    "check timed out",
    "check rejected by the tool",
    "check stopped",
    "could not send the probe request",
    "could not run the probe",
    "could not prepare the probe",
    "account changed during the check",
    "unreadable reply",
    "tool missing",
    "not signed in",
    "check unauthorized",
    "check access denied",
    "check offline",
    "check throttled",
    "account identity unavailable",
    "sign-in verification failed",
    "account login expired",
    "no limit readout",
    "container check unavailable",
    "worker unreachable",
]


class LimitRow(BaseModel):
    model_config = ConfigDict(frozen=True)

    window: str = "-"
    used: str = "unknown"
    status: str = "-"
    reset_at: ResetTime | None = None
    limit_id: str | None = None
    window_role: Literal["primary", "secondary"] | None = None
    window_minutes: int | None = None
    unit: str | None = None
    used_amount: str | None = None
    limit_amount: str | None = None
    left_amount: str | None = None

    @computed_field
    @property
    def left(self) -> str:
        if not re.fullmatch(r"-?\d{1,9}%", self.used):
            return "-" if self.used == "-" else "unknown"
        return f"{min(100, max(0, 100 - int(self.used.removesuffix('%'))))}%"

    @computed_field
    @property
    def resets(self) -> str:
        if self.reset_at is not None:
            return reset_label(self.reset_at)
        return "-" if self.used == "-" else "unknown"


class LimitSnapshot(BaseModel):
    model_config = ConfigDict(frozen=True)

    state: Literal["current", "unlimited", "unknown"]
    observed_at: FiniteFloat | None = None
    rows: list[LimitRow]
    reset_at: ResetTime | None = None
    reason: CheckFailure | None = None

    @property
    def display_reason(self) -> str | None:
        return self.rows[0].status if self.reason == "sign-in verification failed" and self.rows else self.reason


def reset_label(reset_at: datetime) -> str:
    return reset_at.astimezone(UTC).isoformat(sep=" ")


def limit_reached_line(account: str, reset_at: datetime | None) -> str:
    return f"limit reached on {account}, resets {reset_label(reset_at) if reset_at else 'unknown'}"
