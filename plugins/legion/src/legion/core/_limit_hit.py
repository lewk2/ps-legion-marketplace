from dataclasses import dataclass
from datetime import UTC, datetime


@dataclass(frozen=True)
class Hit:
    reset_at: datetime | None
    # A terminal hit ends the work; a rejected window event alone does not.
    terminal: bool = True


def epoch_reset(seconds: float) -> datetime | None:
    try:
        return datetime.fromtimestamp(seconds, UTC)
    except (OverflowError, OSError, ValueError):
        return None
