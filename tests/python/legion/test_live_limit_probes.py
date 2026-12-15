import hashlib
import http.client
import json
import os
import subprocess
import sys
import time
from contextlib import nullcontext
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any, NoReturn

import fake_agy
import pytest
from launcher_fakes import LIMITS_FAKE_CLI, only_on_path, write_executable

from legion.core import _run
from legion.core._process import process_started_at
from legion.core._run import _native_command
from legion.core._settings_models import Agent
from legion.core._skill_limits import load_limits
from legion.services.accounts._account_command import AccountCommand, account_command
from legion.services.dispatch import _tool_version
from legion.services.limits import check_account
from legion.services.limits.limit_probes import (
    Measurement,
    ProbeError,
    ThrottledError,
    probe,
    probe_account_environment,
    probe_stdio,
)
from legion.services.limits.limit_probes import _stdio
from waiting import eventually


@pytest.fixture
def agy(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Agent:
    fake_agy.install(tmp_path)
    only_on_path(monkeypatch, tmp_path)
    monkeypatch.setattr(_tool_version, "run_command", lambda *_args, **_kwargs: _run.RunResult(exit_code=0, output="1.5.30", error="", timed_out=False))
    return Agent.model_validate({"id": "agy-a", "tool": "agy", "configDir": "~/.legion/agents/agy-a"})


def agy_usage(groups: object, status: str = "SUCCESS") -> str:
    return json.dumps({"status": status, "command": {"data": {"groups": groups}}, "response": "private diagnostic"})


def test_agy_probe_shares_deadline_and_skips_new_windows(agy: Agent, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    buckets = [{"window": "daily"}, {"window": "5h", "remaining_fraction": 0, "reset_time": "2099-01-01T03:00:00+03:00"}]
    output = agy_usage([{"name": "Group", "buckets": buckets}])
    command = account_command(agy, tmp_path)
    now = 10.0
    calls = []

    def version(_program: str, args: list[str], *_args: object, **_kwargs: object) -> _run.RunResult:
        nonlocal now
        calls.append(args)
        now += 2
        return _run.RunResult(exit_code=0, output="1.5.30", error="", timed_out=False)

    def usage(program: str, args: list[str], timeout: float, env: dict[str, str], cwd: Path, *, stdout_limit: int) -> _run.RunResult:
        calls.append(args)
        assert program == str(command.program)
        assert cwd == tmp_path
        assert 0 < timeout <= 3
        assert 0 < stdout_limit <= _stdio.MAX_REPLY
        assert "GOOGLE_PROJECT" not in env
        assert "GH_USER" not in env
        assert env["KEPT"] == "yes"
        return _run.RunResult(exit_code=0, output=output, error="", timed_out=False)

    monkeypatch.setenv("GOOGLE_PROJECT", "fixture")
    monkeypatch.setenv("GH_USER", "fixture")
    monkeypatch.setenv("KEPT", "yes")
    monkeypatch.setattr(time, "monotonic", lambda: now)
    monkeypatch.setattr(_tool_version, "run_command", version)
    monkeypatch.setattr(_run, "run_command", usage)
    result = probe("agy", command, tmp_path, 15)
    assert [(row.limit_id, row.window, row.left, row.reset_at) for row in result.rows] == [("Group", "5h", "0%", datetime(2099, 1, 1, tzinfo=UTC))]
    assert result.identity is None
    assert result.blocks == {}
    with pytest.raises(ProbeError, match="check timed out"):
        probe("agy", command, tmp_path, 13)
    assert calls == [["--version"], ["usage", "--json"], ["--version"]]


def test_probe_filters_other_tools_identity_prefixes(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    for name in ("GEMINI_PROJECT", "Google_Project", "AGY_CONFIG", "GITHUB_USER"):
        monkeypatch.setenv(name, "fixture")
    monkeypatch.setenv("KEPT", "yes")
    command = AccountCommand(tmp_path / "codex", [], {"CODEX_HOME": str(tmp_path), "AGY_HOME": "fixture"})
    env = probe_account_environment(command, "CODEX_HOME", tmp_path)
    assert not any(key.upper().startswith(("GEMINI_", "GOOGLE_", "AGY_", "GITHUB_")) for key in env)
    assert env["KEPT"] == "yes"
    assert env["CODEX_HOME"] == str(tmp_path)


AGY_BUCKET = {"window": "weekly", "remaining_fraction": 1}
AGY_GROUP = {"name": "A", "buckets": [AGY_BUCKET]}
AGY_VALID = agy_usage([AGY_GROUP])


def agy_buckets(*buckets: object) -> str:
    return agy_usage([{"name": "A", "buckets": buckets}])


@pytest.mark.parametrize(
    ("output", "failure"),
    [
        (AGY_VALID, "old version"),
        (AGY_VALID, "nonzero"),
        (AGY_VALID, "timeout"),
        ("private diagnostic", None),
        (agy_usage([AGY_GROUP], "ERROR"), None),
        ('{"status":"SUCCESS","groups":[]}', None),
        (agy_usage([]), None),
        (agy_usage([AGY_GROUP, None]), None),
        (agy_usage([AGY_GROUP, AGY_GROUP]), None),
        (agy_usage([AGY_GROUP | {"name": " "}]), None),
        (agy_usage([AGY_GROUP | {"name": "A\nB"}]), None),
        (agy_usage([AGY_GROUP, {"name": "B", "buckets": {}}]), None),
        (agy_usage([AGY_GROUP, {"name": "B", "buckets": []}]), None),
        (agy_buckets(AGY_BUCKET, {}), None),
        (agy_buckets(AGY_BUCKET, AGY_BUCKET), None),
        (agy_buckets({"window": "daily"}), None),
        *((agy_buckets(AGY_BUCKET | {"remaining_fraction": value}), None) for value in (None, True, "0.5", -0.01, 1.01, float("nan"), float("inf"))),
    ],
)
def test_agy_invalid_usage_is_unknown(agy: Agent, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, output: str, failure: str | None) -> None:
    if failure == "old version":
        monkeypatch.setattr(_tool_version, "run_command", lambda *_args, **_kwargs: _run.RunResult(exit_code=0, output="1.5.29", error="", timed_out=False))
    result = _run.RunResult(exit_code=int(failure == "nonzero"), output=output, error="", timed_out=failure == "timeout")
    monkeypatch.setattr(_run, "run_command", lambda *_args, **_kwargs: result)
    with pytest.raises(ProbeError) as error:
        probe("agy", account_command(agy, tmp_path), tmp_path, time.monotonic() + 5)
    report = check_account(tmp_path, agy)
    assert report.state == "unknown"
    assert report.reset_at is None
    assert report.reason == error.value.reason == ("check timed out" if failure == "timeout" else "check failed")


def claude_account(folder: Path, token: str, **fields: object) -> AccountCommand:
    folder.mkdir()
    (folder / ".credentials.json").write_text(json.dumps({"claudeAiOauth": {"accessToken": token, **fields}}), encoding="utf-8")
    return AccountCommand(folder / "unused", [], {"CLAUDE_CONFIG_DIR": str(folder)})


def claude_read(command: AccountCommand) -> Measurement:
    reader = load_limits("claude")
    return reader.measurement(reader.read_usage(command.set_env["CLAUDE_CONFIG_DIR"], time.monotonic() + 5, command.words(reader.RENEWAL_ARGUMENTS)))


def test_claude_stdio_reports_missing_login(tmp_path: Path) -> None:
    command = AccountCommand(tmp_path / "unused", [], {"CLAUDE_CONFIG_DIR": ""})
    with pytest.raises(ProbeError, match=r"^account identity unavailable$"):
        probe("claude", command, tmp_path, time.monotonic() + 5)


@pytest.mark.integration
@pytest.mark.parametrize("cleanup", ["time.sleep(10)", "sys.exit(255)"])
def test_in_time_reading_survives_process_cleanup(tmp_path: Path, cleanup: str) -> None:
    reply = json.dumps({"status": 200, "body": json.dumps({"five_hour": {"utilization": 12}})})
    script = f"import sys, time\nprint({reply!r}, flush=True)\n{cleanup}"
    result = probe_stdio("claude", [sys.executable, "-I", "-c", script], os.environ, tmp_path, time.monotonic() + 2, wait_for_exit=True, unreachable_exit_code=255)
    assert result.rows[0].left == "88%"


@pytest.fixture
def copilot_stdio(tmp_path: Path) -> tuple[list[str], dict[str, str]]:
    reader = load_limits("copilot")
    words = [sys.executable, "-E", str(LIMITS_FAKE_CLI), *reader.ARGUMENTS]
    environment = {key: os.environ[key] for key in ("SYSTEMROOT", "WINDIR") if key in os.environ}
    environment.update(
        COPILOT_HOME=str(tmp_path / "profile"),
        LEGION_FAKE_NAME="copilot",
        LEGION_FAKE_LOG=str(tmp_path),
        LEGION_FAKE_METADATA=str(tmp_path / "reply.json"),
    )
    return words, environment


class LoginPipe:
    framed = True

    def __init__(self, reply: dict[str, object]) -> None:
        self.requests: list[dict[str, object]] = []
        self.replies = iter([{"jsonrpc": "2.0", "id": 1, **reply}])

    def send(self, request: dict[str, object]) -> None:
        self.requests.append(request)

    def receive(self) -> dict[str, object]:
        return next(self.replies)


@pytest.mark.parametrize(
    ("reply", "identity", "error"),
    [
        ({"result": {"isAuthenticated": True, "authType": "oauth", "login": " Sample-User ", "host": "https://GitHub.com/"}}, ("github.com", "sample-user"), None),
        ({"result": {"isAuthenticated": False}}, None, None),
        ({"result": {"isAuthenticated": True, "authType": "gh-cli", "login": "sample-user"}}, None, "account identity unavailable"),
        ({"result": {}}, None, "account identity unavailable"),
        ({"error": {"code": -32603, "message": "private diagnostics"}}, None, "check failed"),
    ],
)
def test_copilot_login_interprets_auth_status(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, reply: dict[str, object], identity: tuple[str, str] | None, error: str | None) -> None:
    pipe = LoginPipe(reply)
    monkeypatch.setattr(_stdio, "open_stdio", lambda *_args, **_kwargs: nullcontext(pipe))
    check = load_limits("copilot").check_login_stdio
    deadline = time.monotonic() + 5
    if error is None:
        assert check([], {}, tmp_path, deadline) == identity
    else:
        with pytest.raises(ProbeError, match=f"^{error}$"):
            check([], {}, tmp_path, deadline)
    assert pipe.requests == [{"jsonrpc": "2.0", "id": 1, "method": "auth.getStatus", "params": {}}]


@pytest.mark.integration
def test_copilot_login_checks_only_auth_status(tmp_path: Path, copilot_stdio: tuple[list[str], dict[str, str]]) -> None:
    reply = {"result": {"isAuthenticated": True, "authType": "oauth", "login": "sample-user"}}
    (tmp_path / "reply.json").write_text(json.dumps({"auth.getStatus": reply}), encoding="utf-8")
    words, environment = copilot_stdio
    assert load_limits("copilot").check_login_stdio(words, environment, tmp_path, time.monotonic() + 5) == ("github.com", "sample-user")
    [request] = (tmp_path / "copilot.requests.jsonl").read_text(encoding="utf-8").splitlines()
    assert json.loads(request)["method"] == "auth.getStatus"


@pytest.mark.integration
@pytest.mark.parametrize("end", ["timeout", "stop", "cancel"])
def test_copilot_login_ends_its_process_tree(tmp_path: Path, copilot_stdio: tuple[list[str], dict[str, str]], end: str) -> None:
    (tmp_path / "reply.json").write_text('{"auth.getStatus":"hang"}', encoding="utf-8")
    pid_file = tmp_path / "grandchild.pid"

    def stopped() -> bool:
        ready = pid_file.with_suffix(".ready").exists()
        if ready and end == "cancel":
            raise KeyboardInterrupt
        return ready and end == "stop"

    words, environment = copilot_stdio
    check = load_limits("copilot").check_login_stdio
    deadline = time.monotonic() + (3 if end == "timeout" else 15)
    if end == "cancel":
        with pytest.raises(KeyboardInterrupt):
            check(words, environment, tmp_path, deadline, stop_requested=stopped)
    else:
        reason = "check timed out" if end == "timeout" else "check failed"
        with pytest.raises(ProbeError, match=f"^{reason}$"):
            check(words, environment, tmp_path, deadline, stop_requested=stopped)
    [line] = (tmp_path / "copilot.jsonl").read_text(encoding="utf-8").splitlines()
    assert pid_file.with_suffix(".ready").is_file()
    for pid in (json.loads(line)["pid"], int(pid_file.read_text(encoding="utf-8"))):
        eventually(lambda pid=pid: process_started_at(pid) is None, f"fake Copilot process {pid} to exit", timeout=5)


class Response:
    def __init__(self, status: int, data: object = None, **headers: str) -> None:
        self.status = status
        self.data = data
        self.headers = headers

    def read(self, size: int) -> bytes:
        return json.dumps(self.data).encode()[:size]

    def getheader(self, name: str) -> str | None:
        return self.headers.get(name)

    def close(self) -> None:
        pass


@pytest.fixture(autouse=True)
def keychain_miss_on_mac(monkeypatch: pytest.MonkeyPatch) -> None:
    if sys.platform == "darwin":
        real_run = subprocess.run

        def run(words: list[str], **kwargs: Any) -> subprocess.CompletedProcess[Any]:
            if words[0] == "/usr/bin/security":
                return subprocess.CompletedProcess(words, 44)
            return real_run(words, **kwargs)

        monkeypatch.setattr(subprocess, "run", run)


@pytest.fixture
def endpoint(monkeypatch: pytest.MonkeyPatch) -> tuple[list[Response | OSError], list[tuple[str, str]]]:
    responses: list[Response | OSError] = []
    requests: list[tuple[str, str]] = []

    class Connection:
        def __init__(self, host: str, *, timeout: float, context: object) -> None:
            assert host == "api.anthropic.com"
            assert 0 < timeout <= 5
            assert context is not None

        def request(self, method: str, path: str, *, headers: dict[str, str]) -> None:
            assert method == "GET"
            assert headers["anthropic-beta"] == "oauth-2025-04-20"
            assert headers["Content-Type"] == "application/json"
            requests.append((path, headers["Authorization"]))

        def getresponse(self) -> Response:
            response = responses.pop(0)
            if isinstance(response, OSError):
                raise response
            return response

        def close(self) -> None:
            pass

    monkeypatch.setattr(http.client, "HTTPSConnection", Connection)
    return responses, requests


def test_claude_reads_each_selected_login_and_each_response(tmp_path: Path, endpoint: tuple[list[Response | OSError], list[tuple[str, str]]], capsys: pytest.CaptureFixture[str]) -> None:
    responses, requests = endpoint
    first = claude_account(tmp_path / "a", "fixture-a")
    second = claude_account(tmp_path / "b", "fixture-b")
    reset = datetime.now(UTC) + timedelta(hours=1)
    responses.extend(
        [
            Response(
                200,
                {
                    "five_hour": {"utilization": 11, "resets_at": reset.isoformat()},
                    "seven_day": None,
                    "seven_day_sonnet": {"utilization": 100, "resets_at": reset.isoformat()},
                    "limits": [
                        {"kind": "five_hour", "group": "account", "percent": 99},
                        {"kind": "session", "group": "model", "model": "claude-sonnet", "percent": 100, "resets_at": reset.isoformat()},
                        {"kind": "sk-fixture-secret", "group": "person@example.test", "model": "/private/home", "percent": 33, "resets_at": "raw server body"},
                    ],
                    "ignored": "fixture-a",
                },
            ),
            Response(200, {"five_hour": {"utilization": 22}}),
            Response(200, {"five_hour": {"utilization": 33}}),
        ]
    )
    before = time.time()
    initial = claude_read(first)
    assert before <= initial.observed_at <= time.time()
    assert [(row.window, row.limit_id, row.used, row.reset_at) for row in initial.rows] == [
        ("five_hour", None, "11%", reset),
        ("seven_day_sonnet", None, "100%", reset),
        ("session", "model/claude-sonnet", "100%", reset),
        ("paid", None, "unknown", None),
    ]
    assert initial.blocks == {"sonnet": reset, "claude-sonnet": reset}
    assert claude_read(first).rows[0].used == "22%"
    assert claude_read(second).rows[0].used == "33%"
    assert requests == [("/api/oauth/usage", f"Bearer {token}") for token in ("fixture-a", "fixture-a", "fixture-b")]
    assert capsys.readouterr() == ("", "")
    assert sorted(path.relative_to(tmp_path).as_posix() for path in tmp_path.rglob("*")) == ["a", "a/.credentials.json", "b", "b/.credentials.json"]


def test_claude_exhausted_account_limit_row_blocks_every_model(tmp_path: Path, endpoint: tuple[list[Response | OSError], list[tuple[str, str]]]) -> None:
    responses, _ = endpoint
    account = claude_account(tmp_path / "a", "fixture-a")
    reset = datetime.now(UTC) + timedelta(hours=1)
    responses.append(Response(200, {"limits": [{"kind": "session", "group": "account", "percent": 100, "resets_at": reset.isoformat()}]}))

    assert claude_read(account).blocks == {None: reset}


@pytest.mark.parametrize(
    ("extra", "spend", "reported_percent", "left", "status", "amounts"),
    [
        ({"is_enabled": False}, None, None, "-", "paid usage off", (None, None, None)),
        ({"is_enabled": True}, None, None, "unknown", "paid usage unknown", (None, None, None)),
        (None, "broken", None, "unknown", "paid usage unknown", (None, None, None)),
        (None, None, None, "unknown", "paid usage unknown", (None, None, None)),
        (
            {"is_enabled": True},
            {"used": (1875, "USD", 2), "limit": (7500, "USD", 2)},
            26,
            "75%",
            "-",
            ("USD", "18.75", "75"),
        ),
        (
            {"is_enabled": True, "spend_limit_reached": True},
            {"used": (7500, "USD", 2), "limit": (7500, "USD", 2)},
            100,
            "0%",
            "spend limit reached",
            ("USD", "75", "75"),
        ),
        (
            {"is_enabled": True, "spend_limit_reached": True},
            {"used": (1875, "USD", 2)},
            None,
            "unknown",
            "spend limit reached",
            ("USD", "18.75", None),
        ),
        (None, {"used": (1875, "USD", 2), "limit": (7500, "EUR", 2)}, 25, "unknown", "limit unknown", ("USD", "18.75", None)),
        (None, {"used": (-1, "USD", 2), "limit": (7500, "USD", 2)}, 25, "unknown", "paid usage unknown", ("USD", None, "75")),
        (None, {"used": (1, "USD", 9), "limit": (10, "USD", 9)}, 10, "90%", "-", ("USD", "0.000000001", "0.00000001")),
    ],
)
def test_claude_paid_spend_preserves_the_window_and_block(
    tmp_path: Path,
    endpoint: tuple[list[Response | OSError], list[tuple[str, str]]],
    extra: object,
    spend: object,
    reported_percent: int | None,
    left: str,
    status: str,
    amounts: tuple[str | None, str | None, str | None],
) -> None:
    responses, requests = endpoint
    account = claude_account(tmp_path / "a", "fixture-a")
    reset = datetime.now(UTC) + timedelta(hours=1)
    if isinstance(spend, dict):
        spend = {"enabled": True, "percent": reported_percent} | {name: {"amount_minor": amount, "currency": currency, "exponent": exponent} for name, (amount, currency, exponent) in spend.items()}
    responses.append(Response(200, {"five_hour": {"utilization": 100, "resets_at": reset.isoformat()}, "extra_usage": extra, "spend": spend}))

    reading = claude_read(account)
    assert reading.blocks == {None: reset}
    window, paid = reading.rows
    assert (window.window, window.left) == ("five_hour", "0%")
    assert (paid.window, paid.left, paid.status) == ("paid", left, status)
    assert (paid.unit, paid.used_amount, paid.limit_amount) == amounts
    assert requests == [("/api/oauth/usage", "Bearer fixture-a")]


@pytest.mark.parametrize("reported", [{}, {"percent": 26.01}, {"percent": 101}, {"percent": -0.1}, {"percent": "25"}])
def test_claude_requires_a_corroborated_paid_percent(
    tmp_path: Path,
    endpoint: tuple[list[Response | OSError], list[tuple[str, str]]],
    reported: dict[str, object],
) -> None:
    responses, _ = endpoint
    account = claude_account(tmp_path / "a", "fixture-a")
    spend = {
        "enabled": True,
        "used": {"amount_minor": 1875, "currency": "USD", "exponent": 2},
        "limit": {"amount_minor": 7500, "currency": "USD", "exponent": 2},
        **reported,
    }
    responses.append(Response(200, {"five_hour": {"utilization": 10}, "spend": spend}))

    window, paid = claude_read(account).rows
    assert window.left == "90%"
    assert (paid.left, paid.status, paid.unit, paid.used_amount) == ("unknown", "paid usage unknown", "USD", "18.75")


def test_claude_paid_usage_cannot_make_unknown_windows_current(
    tmp_path: Path,
    endpoint: tuple[list[Response | OSError], list[tuple[str, str]]],
) -> None:
    responses, _ = endpoint
    account = claude_account(tmp_path / "a", "fixture-a")
    responses.append(Response(200, {"five_hour": {"utilization": 101}, "spend": {"enabled": False}}))
    agent = Agent.model_validate({"id": "claude-a", "tool": "claude", "configDir": str(account.set_env["CLAUDE_CONFIG_DIR"])})

    report = check_account(tmp_path, agent, guest_probe=lambda _deadline: claude_read(account))
    window, paid = report.rows
    assert (window.left, paid.window, paid.left) == ("unknown", "paid", "-")
    assert report.state == "unknown"


def test_claude_omits_empty_windows_and_merges_account_aliases(tmp_path: Path, endpoint: tuple[list[Response | OSError], list[tuple[str, str]]]) -> None:
    responses, _ = endpoint
    account = claude_account(tmp_path / "a", "fixture-a")
    session_reset = datetime.now(UTC) + timedelta(hours=1)
    weekly_reset = session_reset + timedelta(days=2)
    responses.append(
        Response(
            200,
            {
                "five_hour": {"utilization": 11, "resets_at": session_reset.isoformat()},
                "seven_day": {"utilization": 22, "resets_at": weekly_reset.isoformat()},
                "seven_day_oauth_apps": None,
                "seven_day_opus": None,
                "seven_day_sonnet": {},
                "seven_day_cowork": {"utilization": None, "resets_at": None},
                "limits": [
                    None,
                    {"kind": "daily_cowork", "group": "account", "percent": None, "resets_at": None},
                    {"kind": "weekly_apps", "group": "account"},
                    {"kind": "session", "group": "session", "percent": 11, "resets_at": session_reset.isoformat()},
                    {"kind": "weekly", "percent": 22, "resets_at": weekly_reset.isoformat()},
                    {"kind": "weekly_all", "group": "weekly", "percent": 22, "resets_at": weekly_reset.isoformat()},
                ],
            },
        )
    )

    assert [(row.window, row.used, row.reset_at) for row in claude_read(account).rows] == [
        ("five_hour", "11%", session_reset),
        ("seven_day", "22%", weekly_reset),
        ("paid", "unknown", None),
    ]


def test_claude_keeps_named_windows_with_different_scopes_and_unreadable_values(tmp_path: Path, endpoint: tuple[list[Response | OSError], list[tuple[str, str]]]) -> None:
    responses, _ = endpoint
    account = claude_account(tmp_path / "a", "fixture-a")
    reset = datetime.now(UTC) + timedelta(days=2)
    responses.append(
        Response(
            200,
            {
                "seven_day": {"utilization": 22},
                "seven_day_fable": {"utilization": "unreadable", "resets_at": reset.isoformat()},
                "limits": [
                    {"kind": "weekly", "group": "model", "model": "claude-sonnet", "percent": 30},
                    {"kind": "weekly", "group": "weekly", "scope": {"surface": {"display_name": "OAuth Apps"}}, "percent": 35},
                    {"kind": "extended_weekly", "group": "workspace", "resets_at": reset.isoformat()},
                    {"kind": "daily_tools", "percent": 42},
                    {"kind": "weekly", "group": "account", "resets_at": reset.isoformat()},
                ],
            },
        )
    )

    assert [(row.window, row.limit_id, row.used, row.reset_at) for row in claude_read(account).rows] == [
        ("seven_day", None, "22%", reset),
        ("seven_day_fable", None, "unknown", reset),
        ("weekly", "model/claude-sonnet", "30%", None),
        ("weekly", "weekly/oauth-apps", "35%", None),
        ("extended_weekly", "workspace", "unknown", reset),
        ("daily_tools", None, "42%", None),
        ("paid", None, "unknown", None),
    ]


@pytest.mark.parametrize(
    ("response", "reason"),
    [
        (Response(401, "private diagnostic"), "check unauthorized"),
        (Response(403, "private diagnostic"), "check access denied"),
        (Response(429, "private diagnostic", **{"Retry-After": "30"}), "check throttled"),
        (Response(302, Location="https://example.invalid"), "check failed"),
        (OSError("private diagnostic"), "check offline"),
    ],
)
def test_claude_reports_only_the_current_check_failure(tmp_path: Path, endpoint: tuple[list[Response | OSError], list[tuple[str, str]]], response: Response | OSError, reason: str) -> None:
    responses, requests = endpoint
    responses.extend([Response(200, {"five_hour": {"utilization": 41}}), response])
    account = claude_account(tmp_path / "a", "fixture-a")
    assert claude_read(account).rows[0].used == "41%"
    with pytest.raises(ProbeError, match=f"^{reason}$") as raised:
        claude_read(account)
    if isinstance(raised.value, ThrottledError):
        assert raised.value.retry_at is not None
        assert 29 < raised.value.retry_at - time.time() <= 30
    assert len(requests) == 2


@pytest.mark.parametrize(
    ("fields", "reason"),
    [
        ({"expiresAt": 1}, "account login expired"),
        ({"scopes": ["user:inference"]}, "check access denied"),
    ],
)
def test_claude_checks_the_selected_credential_before_connecting(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, fields: dict[str, object], reason: str) -> None:
    def unexpected_request(*_args: object, **_kwargs: object) -> NoReturn:
        pytest.fail("the probe should reject the credential locally")

    monkeypatch.setattr(http.client, "HTTPSConnection", unexpected_request)
    account = claude_account(tmp_path / "a", "fixture-a", **fields)
    with pytest.raises(ProbeError, match=f"^{reason}$"):
        claude_read(account)


@pytest.mark.parametrize(("stage", "calls"), [("spent", ["keychain"]), ("renewal", ["keychain", "claude"]), ("reread", ["keychain", "claude", "keychain"])])
def test_claude_renewal_timeout_reports_check_timed_out(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, stage: str, calls: list[str]) -> None:
    command = [str(tmp_path / "fake-claude"), "-p", "/usage"]
    seen: list[str] = []

    def run(words: list[str], *, timeout: float, **_kwargs: object) -> subprocess.CompletedProcess[bytes]:
        assert 0 <= timeout < 0.1
        if words == command:
            seen.append("claude")
            if stage == "renewal":
                raise subprocess.TimeoutExpired(words, timeout)
            return subprocess.CompletedProcess(words, 0)
        assert words[0] == "/usr/bin/security"
        if seen:
            seen.append("keychain")
            raise subprocess.TimeoutExpired(words, timeout)
        seen.append("keychain")
        return subprocess.CompletedProcess(words, 0, b'{"claudeAiOauth":{"accessToken":"stale-fixture","expiresAt":1}}')

    reader = load_limits("claude")
    with monkeypatch.context() as setup:
        setup.setattr(sys, "platform", "darwin")
        setup.setattr(time, "monotonic", lambda: 10.0)
        setup.setattr(subprocess, "run", run)
        setup.setattr(http.client, "HTTPSConnection", lambda *_args, **_kwargs: pytest.fail("unexpected usage request"))
        deadline = 10.0 if stage == "spent" else 10.05
        assert reader.read_usage(str(tmp_path), deadline, command) == {"error": "check timed out"}
    assert seen == calls


@pytest.mark.integration
def test_claude_rereads_the_renewed_login_before_the_usage_request(tmp_path: Path, endpoint: tuple[list[Response | OSError], list[tuple[str, str]]], monkeypatch: pytest.MonkeyPatch) -> None:
    responses, requests = endpoint
    responses.append(Response(200, {"five_hour": {"utilization": 27}}))
    account = claude_account(tmp_path / "a", "stale-fixture", expiresAt=1)
    program = write_executable(tmp_path, "claude-renew", {"LEGION_FAKE_RENEW": "1", "LEGION_FAKE_LOG": str(tmp_path)})
    config = account.set_env["CLAUDE_CONFIG_DIR"]
    monkeypatch.setenv("CLAUDE_CONFIG_DIR", config)
    reader = load_limits("claude")
    command = _native_command(str(program), ["-p", "/usage", "--output-format", "json", "--no-session-persistence", "--strict-mcp-config"])
    reading = reader.measurement(reader.read_usage(config, time.monotonic() + 5, command))
    assert reading.rows[0].left == "73%"
    assert requests == [("/api/oauth/usage", "Bearer renewed-fixture")]
    assert len((tmp_path / "claude.jsonl").read_text(encoding="utf-8").splitlines()) == 1


def test_claude_uses_the_selected_keychain_service(tmp_path: Path, endpoint: tuple[list[Response | OSError], list[tuple[str, str]]], monkeypatch: pytest.MonkeyPatch) -> None:
    responses, requests = endpoint
    responses.append(Response(200, {"five_hour": {"utilization": 22}}))
    folder = tmp_path / "a"
    command = claude_account(folder, "file-fixture")
    suffix = hashlib.sha256(str(folder).encode()).hexdigest()[:8]

    def security(words: list[str], **kwargs: object) -> subprocess.CompletedProcess[bytes]:
        assert words == ["/usr/bin/security", "find-generic-password", "-s", f"Claude Code-credentials-{suffix}", "-w"]
        assert all("keychain-fixture" not in word and "file-fixture" not in word for word in words)
        assert kwargs["stdout"] == subprocess.PIPE
        assert kwargs["stderr"] == subprocess.DEVNULL
        return subprocess.CompletedProcess(words, 0, b'{"claudeAiOauth":{"accessToken":"keychain-fixture"}}')

    with monkeypatch.context() as setup:
        setup.setattr(sys, "platform", "darwin")
        setup.setattr(subprocess, "Popen", lambda *_args, **_kwargs: pytest.fail("unexpected process launch"))
        setup.setattr(subprocess, "run", security)
        assert claude_read(command).rows[0].used == "22%"
    assert requests == [("/api/oauth/usage", "Bearer keychain-fixture")]


@pytest.mark.parametrize("headers", [{}, {"Retry-After": "0"}])
def test_claude_throttle_with_no_future_hint_makes_one_request(tmp_path: Path, endpoint: tuple[list[Response | OSError], list[tuple[str, str]]], headers: dict[str, str]) -> None:
    responses, requests = endpoint
    responses.append(Response(429, **headers))
    command = claude_account(tmp_path / "a", "fixture-a")
    with pytest.raises(ThrottledError, match=r"^check throttled$") as raised:
        claude_read(command)
    assert raised.value.retry_at is None
    assert len(requests) == 1
