from typing import Any

import pytest
from pydantic import ValidationError

from legion.services.dispatch import Request


@pytest.mark.parametrize(
    ("key", "valid"),
    [
        ("20261217-094500-c3d4/2.1", True),
        ("x/2", False),
        ("20261217-094500-c3d4/0", False),
        ("20261217-094500-c3d42", False),
        ("20261332-094500-c3d4/2", False),
    ],
)
def test_task_key_validates_milestone_and_number(key: str, valid: bool) -> None:
    inputs = {
        "id": "review",
        "mode": "review",
        "repo": "repo",
        "brief": "repo/.legion/temp/brief.md",
        "report": "repo/.legion/temp/report.md",
        "account": "claude-a",
        "intent": "Review the roadmap task.",
        "commit": "HEAD",
        "task_key": key,
    }
    if valid:
        assert Request.model_validate(inputs).model_dump().get("task_key") == key
    else:
        with pytest.raises(ValidationError, match="task_key"):
            Request.model_validate(inputs)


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
