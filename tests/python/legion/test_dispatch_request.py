from typing import Any

import pytest
from pydantic import ValidationError

from legion.services.dispatch import Request


@pytest.mark.parametrize(
    ("changes", "error"),
    [
        ({}, None),
        ({"mode": "build", "commit": None}, "build dispatches require worktree"),
        ({"commit": None}, "review dispatches require commit"),
        ({"resume": "prior"}, "resuming a review requires worktree"),
    ],
)
def test_omitting_worktree_requires_a_fresh_review_at_a_commit(changes: dict[str, Any], error: str | None) -> None:
    inputs = {
        "id": "review",
        "mode": "review",
        "repo": "repo",
        "brief": "repo/.legion/temp/brief.md",
        "report": "repo/.legion/temp/report.md",
        "account": "claude-a",
        "intent": "Review the latest changes.",
        "commit": "HEAD",
        **changes,
    }
    if error is None:
        assert Request.model_validate(inputs).worktree is None
    else:
        with pytest.raises(ValidationError, match=error):
            Request.model_validate(inputs)
