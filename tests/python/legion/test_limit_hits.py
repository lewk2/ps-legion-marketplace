import json
import time
from datetime import UTC, datetime
from pathlib import Path

import pytest
from container_fakes import Containers
from legion.core._limit_hit import Hit
from legion.core._skill_limits import load_limits, load_skill
from legion.services.dispatch import collect as collect_run
from test_contained import CONTAINED_WAIT, configure_guest
from test_contained import containers as containers_fixture
from test_dispatch import SESSION, DispatchBench, git
from test_dispatch import dispatch as dispatch_fixture

dispatch = dispatch_fixture
containers = containers_fixture

CODEX_HIT = "ERROR: You've hit your usage limit. Upgrade to Pro, or try again at 8:52 PM.\n"
DATED_CODEX_HIT = "ERROR: You've hit your usage limit. Try again at Dec 25th, 2099 8:52 PM.\n"
COPILOT_HIT = "Error: You have exceeded your monthly quota.\n"


def assert_nothing_saved(home: Path) -> None:
    assert not (home / ".legion" / "temp" / "limits").exists()


@pytest.mark.integration
def test_codex_hit_is_confirmed_at_exit_and_stays_a_run_event(dispatch: DispatchBench) -> None:
    (dispatch.temp / "emit-err").write_text(DATED_CODEX_HIT, encoding="utf-8")
    dispatch.start("first", tool="codex")
    result = dispatch.wait("first")
    reset = datetime(2099, 12, 25, 20, 52).astimezone(UTC)
    line = f"limit reached on codex-a, resets {reset.isoformat(sep=' ')}"
    assert_nothing_saved(dispatch.home)
    assert result.returncode == 1
    assert f"failed: first exit 0 after 0 min: {line}" in result.stdout
    (dispatch.temp / "emit-err").unlink()
    assert dispatch.start("second", tool="codex")["guest_check_pending"]
    assert dispatch.wait("second").returncode == 0


@pytest.mark.integration
def test_copilot_terminal_quota_diagnostic_fails_the_run_without_a_reset(dispatch: DispatchBench) -> None:
    (dispatch.temp / "emit-err").write_text(COPILOT_HIT, encoding="utf-8")
    (dispatch.temp / "fail").touch()
    dispatch.start("first", tool="copilot")
    result = dispatch.wait("first")
    assert result.returncode == 1
    assert "limit reached on copilot-a, resets unknown" in result.stdout
    assert_nothing_saved(dispatch.home)


@pytest.mark.integration
def test_copilot_quota_blocks_a_zero_exit(dispatch: DispatchBench) -> None:
    before = git(dispatch.worktree, "rev-parse", "HEAD")
    (dispatch.temp / "emit-err").write_text(COPILOT_HIT, encoding="utf-8")
    (dispatch.temp / "commit").touch()
    dispatch.start("first", tool="copilot")
    result = dispatch.wait("first")
    assert result.returncode == 1, result.stdout
    assert "limit reached on copilot-a, resets unknown" in result.stdout
    assert git(dispatch.worktree, "rev-parse", "HEAD") == before
    assert_nothing_saved(dispatch.home)


@pytest.mark.integration
def test_claude_rejected_window_does_not_end_the_work(dispatch: DispatchBench) -> None:
    reset = int(time.time()) + 3600
    event = {"type": "rate_limit_event", "rate_limit_info": {"status": "rejected", "resetsAt": reset, "rateLimitType": "five_hour"}}
    (dispatch.temp / "emit-out").write_text(json.dumps(event) + "\n", encoding="utf-8")
    dispatch.start("first", tool="claude")
    result = dispatch.wait("first")
    assert result.returncode == 0
    assert result.stdout.startswith("done: first")
    assert "limit reached" not in result.stdout
    assert_nothing_saved(dispatch.home)


@pytest.mark.integration
def test_contained_guest_hit_is_read_in_the_guest_zone_and_blocks_the_import(dispatch: DispatchBench, containers: Containers) -> None:
    agent = configure_guest(dispatch, tool="codex")
    (containers.state / "emit-err").write_text(DATED_CODEX_HIT, encoding="utf-8")
    dispatch.start("boxed", account=agent.id)
    result = dispatch.wait("boxed", CONTAINED_WAIT)
    reset = datetime(2099, 12, 25, 20, 52, tzinfo=UTC)
    line = f"limit reached on {agent.id}, resets {reset.isoformat(sep=' ')}"
    assert_nothing_saved(dispatch.home)
    assert result.returncode == 1, result.stdout
    assert line in result.stdout
    assert git(dispatch.worktree, "log", "-1", "--format=%s") == "initial"
    collect_run(dispatch.home, "boxed", codex_thread=SESSION)
    operations = [call[3] for call in containers.calls() if call[:2] == ["docker", "--host"]]
    assert operations.count("stop") == operations.count("rm") == 1
    assert operations.index("stop") < operations.index("rm")
    assert not list(containers.state.glob("*.container"))


@pytest.mark.integration
def test_a_hit_printed_on_stdout_is_not_read_as_a_hit(dispatch: DispatchBench) -> None:
    (dispatch.temp / "emit-out").write_text(CODEX_HIT, encoding="utf-8")
    dispatch.start("first", tool="codex")
    result = dispatch.wait("first")
    assert result.returncode == 0
    assert "limit reached" not in result.stdout
    assert_nothing_saved(dispatch.home)


def test_codex_hit_with_a_stated_date_names_that_date() -> None:
    assert load_limits("codex").stderr_hit(DATED_CODEX_HIT, datetime.now(UTC), None, None) == Hit(datetime(2099, 12, 25, 20, 52).astimezone(UTC))


@pytest.mark.parametrize("stated", ["Feb 31st, 2099", "Foo 3rd, 2099"])
def test_codex_hit_with_an_invalid_stated_date_has_an_unknown_reset(stated: str) -> None:
    line = f"ERROR: You've hit your usage limit. Try again at {stated} 8:52 PM.\n"
    assert load_limits("codex").stderr_hit(line, datetime.now(UTC), None, None) == Hit(None)


def test_copilot_quota_line_is_a_hit_without_a_reset() -> None:
    assert load_limits("copilot").stderr_hit(COPILOT_HIT, datetime.now(UTC), None, None) == Hit(None)


@pytest.mark.parametrize(
    ("tool", "line"),
    [
        ("codex", "ERROR: request failed with 429 Too Many Requests\n"),
        ("codex", "the member went on working\n"),
        ("copilot", CODEX_HIT),
    ],
)
def test_generic_errors_and_other_text_are_not_hits(tool: str, line: str) -> None:
    assert load_limits(tool).stderr_hit(line, datetime.now(UTC), None, None) is None


def test_only_the_last_nonempty_codex_stderr_line_counts() -> None:
    now = datetime(2026, 12, 11, 20, 53, tzinfo=UTC)
    hit = load_limits("codex").stderr_hit(CODEX_HIT, now, UTC, None)
    assert hit == Hit(datetime(2026, 12, 12, 20, 52, tzinfo=UTC))
    assert load_limits("codex").stderr_hit("  \n", now, UTC, hit) == hit
    assert load_limits("codex").stderr_hit("the member went on working\n", now, UTC, hit) is None


@pytest.mark.parametrize(
    "event",
    [
        {"type": "rate_limit_event", "rate_limit_info": {"status": "allowed_warning", "resetsAt": 4102444800}},
        {"type": "assistant", "message": "Claude AI usage limit reached|4102444800"},
    ],
)
def test_claude_warnings_and_quoted_text_are_not_hits(event: dict[str, object]) -> None:
    hits: list[Hit] = []
    load_skill("claude", "stream.py", "OutputStream").OutputStream(hits.append).read([(json.dumps(event) + "\n").encode()])
    assert hits == []


def test_claude_rejected_window_is_a_hit_that_does_not_end_the_work() -> None:
    reset = int(time.time()) + 3600
    event = {"type": "rate_limit_event", "rate_limit_info": {"status": "rejected", "resetsAt": reset, "rateLimitType": "five_hour"}}
    hits: list[Hit] = []
    load_skill("claude", "stream.py", "OutputStream").OutputStream(hits.append).read([(json.dumps(event) + "\n").encode()])
    assert hits == [Hit(datetime.fromtimestamp(reset, UTC), terminal=False)]


def test_claude_error_result_with_a_quota_rejection_is_a_terminal_hit() -> None:
    reset = int(time.time()) + 3600
    result = {"type": "result", "is_error": True, "result": f"Claude AI usage limit reached|{reset}"}
    hits: list[Hit] = []
    load_skill("claude", "stream.py", "OutputStream").OutputStream(hits.append).read([(json.dumps(result) + "\n").encode()])
    assert hits == [Hit(datetime.fromtimestamp(reset, UTC))]
