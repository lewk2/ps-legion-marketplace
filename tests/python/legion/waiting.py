import os
import time
from collections.abc import Callable
from math import isfinite


class WaitTimeoutError(AssertionError):
    pass


# Return the first truthy result, including values the caller needs for further assertions.
def eventually[T](check: Callable[[], T], condition: str, *, timeout: float = 60) -> T:
    on_ci = os.getenv("CI", "").casefold() not in ("", "false", "0")
    factor = float(os.getenv("LEGION_TEST_WAIT_FACTOR", "2" if on_ci else "1"))
    if not isfinite(factor) or factor <= 0:
        raise ValueError("LEGION_TEST_WAIT_FACTOR must be a finite positive number")
    seconds = timeout * factor
    deadline = time.monotonic() + seconds
    while True:
        value = check()
        if value:
            return value
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            raise WaitTimeoutError(f"Timed out after {seconds:g}s waiting for {condition}")
        time.sleep(min(0.05, remaining))
