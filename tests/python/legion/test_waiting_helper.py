import subprocess
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock

import pytest
from process_ready import timeout_after_ready

import waiting


def test_eventually_returns_first_truthy_result_without_extra_delay(monkeypatch: pytest.MonkeyPatch) -> None:
    sleeps: list[float] = []
    values = iter(["", "ready", "too late"])
    monkeypatch.setattr(waiting, "time", SimpleNamespace(monotonic=lambda: sum(sleeps), sleep=sleeps.append))

    assert waiting.eventually(lambda: next(values), "result") == "ready"
    assert len(sleeps) == 1


def test_eventually_scales_default_timeout_in_ci_and_names_condition(monkeypatch: pytest.MonkeyPatch) -> None:
    elapsed = 0.0

    def advance(seconds: float) -> None:
        nonlocal elapsed
        elapsed += seconds

    monkeypatch.setenv("CI", "true")
    monkeypatch.setenv("LEGION_TEST_WAIT_FACTOR", "1.5")
    monkeypatch.setattr(waiting, "time", SimpleNamespace(monotonic=lambda: elapsed, sleep=advance))

    with pytest.raises(AssertionError, match=r"Timed out after 90s waiting for child exit"):
        waiting.eventually(lambda: False, "child exit")
    assert elapsed == 90


def test_startup_watchdog_reports_the_scaled_deadline(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("CI", "true")
    monkeypatch.delenv("LEGION_TEST_WAIT_FACTOR", raising=False)
    monkeypatch.setattr(waiting, "time", SimpleNamespace(monotonic=Mock(side_effect=[0.0, 120.0])))
    timeout_after_ready(monkeypatch, tmp_path / "child.ready")

    with pytest.raises(waiting.WaitTimeoutError, match=r"Timed out after 120s waiting for child readiness marker child.ready"):
        subprocess.Popen.communicate(Mock(args=["fake-child"]))


def test_ci_false_keeps_the_default_deadline(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("CI", "false")
    monkeypatch.delenv("LEGION_TEST_WAIT_FACTOR", raising=False)
    monkeypatch.setattr(waiting, "time", SimpleNamespace(monotonic=Mock(side_effect=[0.0, 120.0])))

    with pytest.raises(waiting.WaitTimeoutError, match=r"Timed out after 60s waiting for child exit"):
        waiting.eventually(lambda: False, "child exit")
