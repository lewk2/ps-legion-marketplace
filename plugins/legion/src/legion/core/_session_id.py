import re

# The member wire carries full UUIDs.
UUID = r"[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}"


def valid_session_id(value: str) -> bool:
    return re.fullmatch(UUID, value, re.IGNORECASE) is not None
