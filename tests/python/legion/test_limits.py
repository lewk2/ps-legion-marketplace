import base64
import hmac
import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
from contextlib import ExitStack
from datetime import (
    UTC,
    datetime,
    timedelta,
)
from pathlib import Path
from typing import Any

import fake_agy
import pytest
from app_fakes import make_link
from cli_runner import run
from conftest import REPO
from launcher_fakes import LIMITS_FAKE_CLI, write_executable

from legion.core._home import (
    create_guardian,
    home_path,
    resolve_directory,
    same_path,
)
from legion.core._process import process_started_at
from legion.core._settings_io import load
from legion.core._settings_models import Agent, ResolvedWorker, resolve_worker
from legion.services.channels import _overseer
from legion.services import limits as limit_service
from legion.services.accounts._account_command import account_command
from legion.services.limits.limit_probes import (
    LimitsError,
    LimitRow,
    Measurement,
    ProbeError,
    ThrottledError,
    probe,
)
from legion.services.limits import (
    AccountLimits,
    CopilotLogin,
    account_limits,
    bars_lines,
    check_account,
    check_copilot_login,
    copilot_login_refusal,
    limits,
    report_lines,
)
from legion.services.limits._pool import enroll_identity
from legion.services.limits._backoff import retry_deadline, save_retry_deadline
from legion.services.limits._models import LimitSnapshot
from waiting import eventually

FIXTURES = REPO / "tests" / "fixtures" / "limits"
SESSION_ID = "0a1b2c3d-4e5f-4a6b-8c7d-9e0f1a2b3c4d"
CONFIG_ENVIRONMENT = {"claude": "CLAUDE_CONFIG_DIR", "codex": "CODEX_HOME", "copilot": "COPILOT_HOME"}
FOUNDRY = {"kind": "foundry", "endpoint": "https://my-resource.cognitiveservices.azure.com", "default": "model-a", "deployments": [{"name": "model-a"}]}


class Bench:
    def __init__(self, root: Path, monkeypatch: pytest.MonkeyPatch) -> None:
        self.monkeypatch = monkeypatch
        self.home = root / "home"
        self.path = root / "bin"
        self.logs = root / "logs"
        self.azure = root / "azure"
        for folder in (self.home, self.path, self.logs, self.azure):
            folder.mkdir(parents=True)
        for name in [name for name in os.environ if name.startswith("LEGION_FAKE_")]:
            monkeypatch.delenv(name)
        # Only the fakes can be found: the real PATH is gone.
        monkeypatch.setenv("PATH", str(self.path))
        monkeypatch.setenv("LEGION_FAKE_LOG", str(self.logs))
        monkeypatch.setenv("LEGION_FAKE_HOME", str(self.home))
        monkeypatch.setenv("AZURE_CONFIG_DIR", str(self.azure))
        # The stock CLIs; legion's account launch sets each account's config folder itself.
        for name in ("git", "az", *CONFIG_ENVIRONMENT):
            write_executable(self.path, name, {})

    def config(self, account: str) -> Path:
        return self.home / ".legion" / "agents" / account

    def fake(self, **settings: str) -> None:
        for name, value in settings.items():
            self.monkeypatch.setenv(f"LEGION_FAKE_{name}", value)

    def calls(self, name: str) -> list[dict[str, Any]]:
        log = self.logs / f"{name}.jsonl"
        if not log.is_file():
            return []
        return [json.loads(line) for line in log.read_text(encoding="utf-8").splitlines()]

    def metadata(self, tool: str, replies: dict[str, object]) -> None:
        fixture = self.logs.parent / f"{tool}-metadata.json"
        fixture.write_text(json.dumps(replies), encoding="utf-8")
        self.fake(**{f"{tool.upper()}_METADATA": str(fixture)})

    def requests(self, tool: str) -> list[dict[str, Any]]:
        return self.calls(f"{tool}.requests")


@pytest.fixture
def bench(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Bench:
    return Bench(tmp_path, monkeypatch)


@pytest.mark.parametrize("selection", [[], [""], [" "], ["nobody"], ["claude-a", "nobody"], ["claude-a", ""]])
def test_limits_prevalidates_whole_selection_without_probes(bench: Bench, selection: list[str]) -> None:
    write_settings(bench.home, ACCOUNTS)
    expected = "name at least one account" if not selection else f"unknown account '{selection[-1]}'"
    with pytest.raises(LimitsError, match=expected):
        limits(bench.home, selection)
    assert [bench.calls(name) for name in ("claude", "codex", "copilot", "az", "git")] == [[], [], [], [], []]


@pytest.mark.parametrize("selection", ["ab", "a", b"ab"])
def test_limits_rejects_scalar_selection_without_probes(bench: Bench, selection: Any) -> None:
    write_settings(bench.home, [{"id": account, "tool": "claude", "configDir": f"~/{account}"} for account in ("a", "b")])

    with pytest.raises(LimitsError, match="pass account ids as a list or tuple"):
        limits(bench.home, selection)
    assert not list(bench.logs.iterdir())


@pytest.mark.parametrize("interface", ["service", "text", "json", "manual"])
def test_limits_rejects_duplicate_configured_ids_without_probes(bench: Bench, interface: str, capsys: pytest.CaptureFixture[str]) -> None:
    # The second definition would change a subscription check into a provider check.
    agents = [ACCOUNTS[2], ACCOUNTS[0], {**ACCOUNTS[3], "id": "claude-a"}]
    write_settings(bench.home, agents)
    if interface == "service":
        with pytest.raises(LimitsError, match="duplicate account id 'claude-a'"):
            limits(bench.home, ["copilot-a", "claude-a"])
    else:
        words = [] if interface == "manual" else ["--id", "copilot-a", "--id", "claude-a"]
        if interface == "json":
            words.append("--json")
        assert run(["--home", str(bench.home), "limits", *words]) == 1
        assert "duplicate account id 'claude-a'" in capsys.readouterr().err
    assert not list(bench.logs.iterdir())


@pytest.mark.integration
def test_limits_returns_rows_per_account_in_requested_order(bench: Bench) -> None:
    write_settings(bench.home, ACCOUNTS)
    reports = limits(bench.home, ["copilot-a", "claude-a"])
    assert [(item.account, item.tool) for item in reports] == [("copilot-a", "copilot"), ("claude-a", "claude")]
    assert [item.reason for item in reports] == ["check failed", "account identity unavailable"]
    assert [len(bench.calls(name)) for name in ("claude", "codex", "copilot", "az")] == [0, 0, 1, 0]


@pytest.mark.parametrize(
    "words",
    [
        ["--json"],
        ["--id", ""],
        ["--id", " "],
        ["--json", "--id", ""],
        ["--id", "claude-a", "--id", ""],
        ["--id", "claude-a", "--id", "nobody"],
        ["--json", "--id", "claude-a", "--id", "nobody"],
    ],
)
def test_automated_cli_rejects_missing_or_invalid_selection_before_probes(bench: Bench, words: list[str]) -> None:
    write_settings(bench.home, ACCOUNTS)
    assert run(["--home", str(bench.home), "limits", *words]) == 1
    assert not list(bench.logs.iterdir())


@pytest.mark.integration
@pytest.mark.parametrize(("environment", "value"), [("LEGION_ROLE", "member"), ("LEGION_TASK", "task.md")])
def test_bare_text_cli_lists_every_account_in_any_role(bench: Bench, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str], environment: str, value: str) -> None:
    write_settings(bench.home, ACCOUNTS)
    monkeypatch.setenv(environment, value)
    assert run(["--home", str(bench.home), "limits"]) == 0
    output = capsys.readouterr().out
    assert any(line.startswith("🟠 a ") for line in output.splitlines())
    assert any(line.startswith("⚫ a ") for line in output.splitlines())


@pytest.mark.integration
def test_cli_limits_json_repeatable_id(bench: Bench, capsys: pytest.CaptureFixture[str]) -> None:
    write_settings(bench.home, ACCOUNTS)
    expected = limits(bench.home, ["copilot-a", "claude-a"])
    assert run(["--home", str(bench.home), "limits", "--id", "copilot-a", "--id", "claude-a", "--json"]) == 0
    assert json.loads(capsys.readouterr().out) == [item.model_dump(mode="json") for item in expected]
    assert [len(bench.calls(name)) for name in ("claude", "codex", "copilot", "az")] == [0, 0, 2, 0]


@pytest.mark.integration
def test_cli_repeated_account_gets_one_check(bench: Bench, capsys: pytest.CaptureFixture[str]) -> None:
    write_settings(bench.home, ACCOUNTS)
    assert run(["--home", str(bench.home), "limits", "--id", "codex-a", "--id", "codex-a", "--json"]) == 0
    first, second = json.loads(capsys.readouterr().out)
    assert first == second
    assert len(bench.calls("codex")) == 1


def test_cli_limits_help_describes_metadata_read(capsys: pytest.CaptureFixture[str]) -> None:
    assert run(["limits", "--help"]) == 0
    output = " ".join(capsys.readouterr().out.split())
    for text in (
        "quota",
        "without a model turn",
        "one check per account",
        "--id",
        "--details",
        "--json",
        "bare text call selects all accounts",
        "MCP tool require explicit",
    ):
        assert text in output
    assert "--ping" not in output
    assert "--timeout" not in output


def assert_disposable_folder(folder: str) -> None:
    assert Path(folder).name.startswith("legion-limits-")
    assert same_path(resolve_directory(Path(folder).parent), resolve_directory(Path(tempfile.gettempdir())))
    assert not Path(folder).exists()


@pytest.mark.integration
def test_fake_cli_does_not_log_inherited_secret_or_read_external_provider(bench: Bench, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    external = tmp_path / "external-provider.json"
    external.write_text("private-provider-content", encoding="utf-8")
    monkeypatch.setenv("COPILOT_HOME", str(bench.config("copilot-a")))
    monkeypatch.setenv("COPILOT_PROVIDERS_CONFIG", str(external))
    monkeypatch.setenv("UNRELATED_SECRET", "private-environment-content")
    monkeypatch.setenv("LEGION_FAKE_NAME", "copilot")
    subprocess.run([sys.executable, str(LIMITS_FAKE_CLI)], input="", text=True, check=True)
    [call] = bench.calls("copilot")
    assert "private-environment-content" not in json.dumps(call)
    assert call["providers"] is None


@pytest.mark.parametrize(
    ("used", "left"),
    [("38%", "62%"), ("0%", "100%"), ("100%", "0%"), ("120%", "0%"), ("-5%", "100%"), ("unknown", "unknown"), ("-", "-")],
)
def test_left_is_what_the_used_percent_leaves(used: str, left: str) -> None:
    assert LimitRow(used=used).left == left


def test_json_row_has_used_and_left() -> None:
    assert LimitRow(window="5h", used="38%").model_dump(mode="json") == {
        "window": "5h",
        "used": "38%",
        "left": "62%",
        "resets": "unknown",
        "status": "-",
        "reset_at": None,
        "limit_id": None,
        "window_role": None,
        "window_minutes": None,
        "unit": None,
        "used_amount": None,
        "limit_amount": None,
        "left_amount": None,
    }


def test_limits_table_rounds_resets_without_losing_json_precision() -> None:
    block_reset = datetime.fromisoformat("2026-12-08T00:00:30+02:00")
    claude_reset = datetime.fromisoformat("2026-12-07T09:59:59.549914+00:00")
    codex_reset = datetime.fromisoformat("2026-12-10T09:14:29.999999+00:00")
    claude_row = LimitRow(used="100%", reset_at=claude_reset)
    claude = AccountLimits(account="claude-a", tool="claude", running=0, state="current", reset_at=block_reset, rows=[claude_row])
    codex = AccountLimits(account="codex-a", tool="codex", running=0, state="current", rows=[LimitRow(used="38%", reset_at=codex_reset)])

    *_, claude_line, codex_line = report_lines([claude, codex])
    assert claude_line.endswith("2026-12-07 10:00 UTC out until 2026-12-07 22:01 UTC")
    assert codex_line.endswith("2026-12-10 09:14 UTC -")

    payload = json.loads(claude.model_dump_json())
    assert payload["reset_at"] == "2026-12-07T22:00:30Z"
    assert payload["rows"][0]["reset_at"] == "2026-12-07T09:59:59.549914Z"
    assert payload["rows"][0]["resets"] == "2026-12-07 09:59:59.549914+00:00"


def test_limits_table_shows_paid_status_on_a_blocked_account() -> None:
    reset = datetime(2026, 2, 1, 10, tzinfo=UTC)
    report = AccountLimits(
        account="codex-a",
        tool="codex",
        running=0,
        state="current",
        reset_at=reset,
        rows=[LimitRow(window="5h", used="100%", reset_at=reset), LimitRow(window="paid", used="-", status="no cap")],
    )

    *_, window, paid = report_lines([report])
    assert window.endswith("out until 2026-02-01 10:00 UTC")
    assert paid.endswith("no cap")


@pytest.mark.integration
def test_agy_usage_1_5_30(bench: Bench) -> None:
    fake_agy.install(bench.path)
    bench.monkeypatch.setenv("FAKE_AGY_USAGE", str(FIXTURES / "agy-usage.json"))
    write_settings(bench.home, [{"id": "agy-a", "tool": "agy", "configDir": "~/.legion/agents/agy-a"}])
    [report] = limits(bench.home, ["agy-a"])
    assert report.state == "current"
    assert report.pool is report.plan is report.reset_at is None
    assert json.loads((Path.home() / "fake-agy.log").read_bytes()) == ["usage", "--json"]
    assert [(row.limit_id, row.window, row.used, row.reset_at) for row in report.rows] == [
        ("Gemini Models", "weekly", "4%", datetime(2026, 12, 20, 9, 50, 35, tzinfo=UTC)),
        ("Gemini Models", "5h", "3%", datetime(2026, 12, 15, 5, 15, 38, tzinfo=UTC)),
        ("Claude and GPT models", "weekly", "0%", None),
        ("Claude and GPT models", "5h", "0%", None),
    ]
    assert [" ".join(line.split()[4:]) for line in report_lines([report])[3:]] == [
        "Gemini Models/weekly 96% 2026-12-20 09:51 UTC -",
        "Gemini Models/5h 97% 2026-12-15 05:16 UTC -",
        "Claude and GPT models/weekly 100% unknown -",
        "Claude and GPT models/5h 100% unknown -",
    ]
    assert bars_lines([report])[1] == "🟢 a        █████ 97  █████ 96"


@pytest.mark.parametrize(
    ("first", "second", "cells"),
    [
        ((30, 90), (80, 10), "████░ 80  █░░░░ 10"),
        ((30, 90), (80, 30), "██░░░ 30  █████ 90"),
        ((30, 90), (0, 100), "░░░░░ 0   █████ 100"),
        ((30, 90), (None, 10), "  —       █░░░░ 10"),
        ((None, None), (None, None), "  ?         ?"),
    ],
)
def test_agy_bars_keep_one_group(first: tuple[int | None, ...], second: tuple[int | None, ...], cells: str) -> None:
    rows = [
        LimitRow(limit_id=group, window=window, used=f"{100 - left}%")
        for group, values in (("first", first), ("second", second))
        for window, left in zip(("5h", "weekly"), values, strict=True)
        if left is not None
    ]
    report = AccountLimits(account="agy-a", tool="agy", running=2, state="current" if rows else "unknown", rows=rows or [LimitRow()])
    assert bars_lines([report, report])[1] == f"🟢 a        {cells} ▶2"


def test_cli_limits_displays_bars_for_the_selected_pools(bench: Bench, capsys: pytest.CaptureFixture[str]) -> None:
    pool = ["codex-personal", "codex-linux", "codex-third"]
    reports = [
        AccountLimits(
            account="claude-team",
            tool="claude",
            running=0,
            state="current",
            rows=[
                LimitRow(window="five_hour", used="22%"),
                LimitRow(window="seven_day_opus", used="100%"),
                LimitRow(window="seven_day", used="18%"),
                LimitRow(window="paid", used="-"),
            ],
        ),
        AccountLimits(
            account="claude-personal",
            tool="claude",
            running=0,
            state="current",
            rows=[
                LimitRow(window="session", limit_id="session", used="36%"),
                LimitRow(window="weekly_all", limit_id="account", used="32%"),
            ],
        ),
        AccountLimits(
            account="codex-team",
            tool="codex",
            running=0,
            state="current",
            rows=[
                LimitRow(window="5h", limit_id="model-a", used="0%"),
                LimitRow(window="7d", limit_id="codex", used="5%"),
            ],
        ),
        AccountLimits(
            account="codex-personal",
            tool="codex",
            running=0,
            pool=pool,
            state="current",
            rows=[
                LimitRow(window="5h", limit_id="codex", used="45%"),
                LimitRow(window="7d", limit_id="codex", used="18%"),
            ],
        ),
        AccountLimits(account="codex-linux", tool="codex", running=0, pool=pool, state="unknown", rows=[LimitRow()], reason="worker unreachable"),
        AccountLimits(
            account="copilot-personal",
            tool="copilot",
            running=0,
            state="current",
            rows=[
                LimitRow(window="included", used="100%"),
                LimitRow(window="paid", used="9%"),
            ],
        ),
    ]
    bench.monkeypatch.setattr(limit_service, "limits", lambda *_args, **_kwargs: reports)
    assert run(["--home", str(bench.home), "limits", *[arg for report in reports for arg in ("--id", report.account)]]) == 0
    assert capsys.readouterr().out.splitlines() == [
        "            5 hours   week      month",
        "🟠 team     ████░ 78  ████░ 82",
        "🟠 personal ███░░ 64  ███░░ 68",
        "🔵 team       —       █████ 95",
        "🔵 personal ███░░ 55  ████░ 82",
        "   ↳ shared by linux, third",
        "⚫ personal   —         —       ░░░░░ 0",
        "   ↳ paid: █████ 91",
    ]


def test_cli_limits_displays_unknown_windows_and_running_members(bench: Bench, capsys: pytest.CaptureFixture[str]) -> None:
    pool = ["codex-a", "codex-b"]
    reports = [
        AccountLimits(account="codex-b", tool="codex", running=1, pool=pool, state="unknown", rows=[LimitRow()], reason="worker unreachable"),
        AccountLimits(account="codex-a", tool="codex", running=2, pool=pool, state="unknown", rows=[LimitRow()], reason="check timed out"),
        AccountLimits(account="copilot-a", tool="copilot", running=0, state="unknown", rows=[LimitRow()], reason="check failed"),
    ]
    bench.monkeypatch.setattr(limit_service, "limits", lambda *_args, **_kwargs: reports)
    assert run(["--home", str(bench.home), "limits", "--id", "codex-b", "--id", "codex-a", "--id", "copilot-a"]) == 0
    assert capsys.readouterr().out.splitlines() == [
        "            5 hours   week      month",
        "🔵 b          ?         ? ▶3",
        "   ↳ shared by a",
        "   ↳ worker unreachable",
        "⚫ a          ?         ?         ?",
        "   ↳ check failed",
    ]


def test_cli_limits_uses_the_first_current_reading_in_a_pool(bench: Bench, capsys: pytest.CaptureFixture[str]) -> None:
    pool = ["codex-a", "codex-b", "codex-c"]
    offline = AccountLimits(account="codex-a", tool="codex", running=1, pool=pool, state="unknown", rows=[LimitRow()], reason="worker unreachable")
    current = AccountLimits(account="codex-b", tool="codex", running=2, pool=pool, state="current", rows=[LimitRow(window="5h", used="40%")])
    later = AccountLimits(account="codex-c", tool="codex", running=0, pool=pool, state="current", rows=[LimitRow(window="5h", used="20%")])
    bench.monkeypatch.setattr(limit_service, "limits", lambda *_args, **_kwargs: [offline, current, later, current])
    assert run(["--home", str(bench.home), "limits", "--id", "codex-a", "--id", "codex-b", "--id", "codex-c", "--id", "codex-b"]) == 0
    assert capsys.readouterr().out.splitlines()[1:] == [
        "🔵 b        ███░░ 60    — ▶3",
        "   ↳ shared by a, c",
    ]


def test_cli_limits_displays_copilot_session_weekly_and_included_budgets(bench: Bench, capsys: pytest.CaptureFixture[str]) -> None:
    report = AccountLimits(
        account="copilot-a",
        tool="copilot",
        running=0,
        state="current",
        rows=[LimitRow(window="session", used="30%"), LimitRow(window="weekly", used="40%"), LimitRow(window="included", used="20%")],
    )
    bench.monkeypatch.setattr(limit_service, "limits", lambda *_args, **_kwargs: [report])
    assert run(["--home", str(bench.home), "limits", "--id", "copilot-a"]) == 0
    assert capsys.readouterr().out.splitlines()[1] == "⚫ a        ████░ 70  ███░░ 60  ████░ 80"


def test_cli_limits_wraps_between_account_names(bench: Bench, capsys: pytest.CaptureFixture[str]) -> None:
    account = "codex-my-very-long-account-name-for-the-build-box-x"
    pool = [account, "codex-alpha-one", "codex-beta-two", "codex-gamma-three"]
    report = AccountLimits(account=account, tool="codex", running=0, pool=pool, state="current", rows=[LimitRow(window="7d", used="20%")])
    bench.monkeypatch.setattr(limit_service, "limits", lambda *_args, **_kwargs: [report])
    assert run(["--home", str(bench.home), "limits", "--id", account]) == 0
    assert capsys.readouterr().out.splitlines()[1:] == [
        "🔵 my-very-long-account-name-for-the-build-box-x",
        "              —       ████░ 80",
        "   ↳ shared by alpha-one, beta-two,",
        "     gamma-three",
    ]


def test_cli_limits_shows_when_an_account_block_ends_in_local_time(bench: Bench, capsys: pytest.CaptureFixture[str]) -> None:
    reset = datetime(2026, 2, 1, 10, 23, tzinfo=UTC)
    report = AccountLimits(
        account="codex-a",
        tool="codex",
        running=0,
        state="current",
        reset_at=reset,
        rows=[LimitRow(window="5h", used="100%", reset_at=reset)],
    )
    bench.monkeypatch.setattr(limit_service, "limits", lambda *_args, **_kwargs: [report])
    assert run(["--home", str(bench.home), "limits", "--id", "codex-a"]) == 0
    assert capsys.readouterr().out.splitlines()[1:] == [
        "🔵 a        ░░░░░ 0     —",
        f"   ↳ out until {reset.astimezone():%H:%M}",
    ]


@pytest.mark.parametrize(("used", "expected"), [("100%", "░░░░░ 0"), ("99%", "█░░░░ 1"), ("91%", "█░░░░ 9"), ("90%", "█░░░░ 10"), ("50%", "███░░ 50"), ("0%", "█████ 100")])
def test_cli_limits_rounds_half_cells_up(bench: Bench, capsys: pytest.CaptureFixture[str], used: str, expected: str) -> None:
    report = AccountLimits(account="claude-a", tool="claude", running=0, state="current", rows=[LimitRow(window="5h", used=used)])
    bench.monkeypatch.setattr(limit_service, "limits", lambda *_args, **_kwargs: [report])
    assert run(["--home", str(bench.home), "limits", "--id", "claude-a"]) == 0
    assert capsys.readouterr().out.splitlines()[1] == f"🟠 a        {expected:<9}   —"


def test_cli_limits_details_prints_the_existing_table(bench: Bench, capsys: pytest.CaptureFixture[str]) -> None:
    report = AccountLimits(account="codex-a", tool="codex", running=2, state="current", plan="plus", rows=[LimitRow(window="5h", used="20%")])
    bench.monkeypatch.setattr(limit_service, "limits", lambda *_args, **_kwargs: [report])
    assert run(["--home", str(bench.home), "limits", "--id", "codex-a", "--details"]) == 0
    assert capsys.readouterr().out.splitlines() == [
        "",
        "Account Tool  Running Plan Window Left Resets at Status",
        "------- ----  ------- ---- ------ ---- --------- ------",
        "codex-a codex 2       plus 5h     80%  unknown   -",
    ]


def test_account_folder_starts_at_the_home_root(tmp_path: Path) -> None:
    assert same_path(resolve_directory(home_path("~/.legion/agents/codex-a", tmp_path)), resolve_directory(tmp_path / ".legion/agents/codex-a"))
    assert same_path(resolve_directory(home_path("~\\agents", tmp_path)), resolve_directory(tmp_path / "agents"))
    assert same_path(resolve_directory(home_path(str(tmp_path / "elsewhere"), tmp_path)), resolve_directory(tmp_path / "elsewhere"))


def write_settings(home: Path, agents: list[dict[str, Any]]) -> None:
    file = home / ".legion" / "configuration" / "personalisation.json"
    file.parent.mkdir(parents=True, exist_ok=True)
    file.write_text(json.dumps({"schemaVersion": 1, "agents": agents, "channels": []}), encoding="utf-8")


ACCOUNTS = [
    {"id": "claude-a", "tool": "claude", "configDir": "~/.legion/agents/claude-a"},
    {"id": "codex-a", "tool": "codex", "configDir": "~/.legion/agents/codex-a"},
    {"id": "copilot-a", "tool": "copilot", "configDir": "~/.legion/agents/copilot-a"},
    {"id": "foundry-a", "tool": "claude", "configDir": "~/.legion/agents/foundry-a", "provider": FOUNDRY},
]

CODEX_ACCOUNT = {"result": {"account": {"type": "chatgpt", "email": "member@example.test", "planType": "plus"}}}
COPILOT_AUTH = {"result": {"isAuthenticated": True, "authType": "oauth", "login": "sample-user"}}


def codex_replies(reply: object, *, account: object = CODEX_ACCOUNT) -> dict[str, object]:
    return {"initialize": {"result": {"userAgent": "fake"}}, "account/read": account, "account/rateLimits/read": reply}


def copilot_quota(name: str, **fields: object) -> dict[str, object]:
    return {
        "provider": {"id": "copilot", "kind": "copilot"},
        "quotaId": name,
        "compatibilityKey": name,
        "observationKind": "account_snapshot",
        "quantityKind": "authoritative_budget",
        "unit": "requests",
        "acquisitionStatus": "succeeded",
        "observedAt": "now",
        **fields,
    }


def copilot_replies(quotas: list[dict[str, object]], **snapshots: object) -> dict[str, object]:
    return {
        "auth.getStatus": COPILOT_AUTH,
        "session.create": {"result": {}},
        "session.quota.refresh": {"result": {"providerQuotas": quotas, "snapshots": snapshots}},
        "session.delete": {"result": {"success": True}},
    }


def explicit_limits(bench: Bench, capsys: pytest.CaptureFixture[str], account: str) -> dict[str, Any]:
    assert run(["--home", str(bench.home), "limits", "--id", account, "--json"]) == 0
    output = capsys.readouterr()
    [result] = json.loads(output.out)
    assert "member@example.test" not in output.out + output.err
    assert "sample-user" not in output.out + output.err
    assert "private diagnostic" not in output.out + output.err
    return result


@pytest.mark.integration
@pytest.mark.parametrize("legacy", [False, True])
def test_explicit_codex_reads_metadata_only(bench: Bench, capsys: pytest.CaptureFixture[str], legacy: bool) -> None:
    write_settings(bench.home, ACCOUNTS)
    reset = int(time.time()) + 600
    window = {"usedPercent": 12, "windowDurationMins": 300, "resetsAt": reset}
    bucket = {"limitId": "codex", "primary": window, "secondary": window | {"usedPercent": 40, "windowDurationMins": 10080}}
    data = {"rateLimits": bucket, "observedAt": time.time() - 3600}
    if not legacy:
        data["rateLimits"] = {"primary": window | {"usedPercent": 99}}
        data["rateLimitsByLimitId"] = {"codex": bucket, "fast": {"primary": window | {"usedPercent": 75}}}
    bench.metadata("codex", codex_replies({"result": data}))
    before = time.time()
    bench.monkeypatch.setenv("OPENAI_API_KEY", "ambient-decoy")
    result = explicit_limits(bench, capsys, "codex-a")
    assert result["state"] == "current"
    assert before <= result["observed_at"] <= time.time()
    assert [(row["limit_id"], row["window"], row["window_role"], row["window_minutes"], row["left"]) for row in result["rows"]] == [
        ("codex", "5h", "primary", 300, "88%"),
        ("codex", "7d", "secondary", 10080, "60%"),
        *([] if legacy else [("fast", "5h", "primary", 300, "25%")]),
        (None, "paid", None, None, "unknown"),
    ]
    assert datetime.fromisoformat(result["rows"][0]["reset_at"]).timestamp() == reset
    assert result["rows"][0]["resets"] == datetime.fromtimestamp(reset, UTC).isoformat(sep=" ")
    requests = bench.requests("codex")
    assert [request["method"] for request in requests] == ["initialize", "initialized", "account/read", "account/rateLimits/read"]
    assert requests[0]["params"]["capabilities"]["experimentalApi"] is True
    assert requests[1] == {"method": "initialized"}
    assert requests[2]["params"] == {"refreshToken": False}
    assert requests[3] == {"id": 3, "method": "account/rateLimits/read", "params": {"excludeResetCreditDetails": True}}
    [call] = bench.calls("codex")
    assert call["arguments"] == ["app-server", "--listen", "stdio://"]
    assert call["ambient_auth"] == []
    assert same_path(resolve_directory(Path(call["config"]["CODEX_HOME"])), resolve_directory(bench.config("codex-a")))
    assert_disposable_folder(call["folder"])
    pid = call["pid"]
    eventually(lambda: process_started_at(pid) is None, f"fake Codex process {pid} to exit", timeout=5)
    assert bench.calls("git") == []


@pytest.mark.integration
@pytest.mark.parametrize(("used", "limit_id", "blocked"), [(100, "codex", True), (99.6, "codex", False), (100, "fast", False)])
def test_codex_only_blocks_the_account_bucket(bench: Bench, used: float, limit_id: str, blocked: bool) -> None:
    reset = int(time.time()) + 600
    bench.metadata("codex", codex_replies({"result": {"rateLimits": {"limitId": limit_id, "primary": {"usedPercent": used, "resetsAt": reset}}}}))
    result = direct_probe(bench, 1)
    assert (None in result.blocks) == blocked


def direct_probe(bench: Bench, account: int, seconds: float = 5) -> Measurement:
    agent = Agent.model_validate(ACCOUNTS[account])
    return probe(agent.tool, account_command(agent, bench.home), bench.home, time.monotonic() + seconds)


@pytest.mark.integration
@pytest.mark.parametrize(
    ("credits", "spend_control", "left", "status", "balance"),
    [
        ({"hasCredits": True, "balance": "17.250"}, False, "-", "no cap", "17.25"),
        ({"hasCredits": False, "unlimited": False, "balance": None}, False, "-", "no credits", None),
        ({"hasCredits": False, "unlimited": False, "balance": "0"}, False, "-", "no credits", None),
        ({"hasCredits": True, "balance": "17.25"}, True, "0%", "spend limit reached", None),
        ({"hasCredits": True, "balance": "NaN"}, False, "unknown", "paid usage unknown", None),
        (None, False, "unknown", "paid usage unknown", None),
    ],
)
def test_codex_paid_balance_and_spend_control(bench: Bench, credits: object, spend_control: bool, left: str, status: str, balance: str | None) -> None:
    write_settings(bench.home, ACCOUNTS)
    reset = int(time.time()) + 600
    bucket = {"primary": {"usedPercent": 100, "resetsAt": reset}, "credits": credits, "spendControlReached": spend_control}
    bench.metadata("codex", codex_replies({"result": {"rateLimitsByLimitId": {"codex": bucket}}}))

    [report] = limits(bench.home, ["codex-a"])
    assert report.reset_at == datetime.fromtimestamp(reset, UTC)
    window, paid = report.rows
    assert window.left == "0%"
    assert (paid.window, paid.left, paid.status) == ("paid", left, status)
    assert (paid.unit, paid.used_amount, paid.limit_amount, paid.left_amount) == ("credits" if balance else None, None, None, balance)


@pytest.mark.integration
@pytest.mark.parametrize("tool", ["codex", "copilot"])
def test_paid_usage_cannot_make_unknown_windows_current(bench: Bench, tool: str) -> None:
    write_settings(bench.home, ACCOUNTS)
    if tool == "codex":
        bucket = {"primary": {"windowDurationMins": 300}, "credits": {"hasCredits": True, "balance": "17.25"}}
        bench.metadata(tool, codex_replies({"result": {"rateLimits": bucket}}))
        paid_left = "-"
    else:
        budget = {"entitlement": 240, "overage": 16, "overageLimit": 320, "overageAllowedWhenExhausted": True}
        bench.metadata(tool, copilot_replies([copilot_quota("premium_interactions", budgetMetadata=budget)]))
        paid_left = "95%"

    [report] = limits(bench.home, [f"{tool}-a"])
    window, paid = report.rows
    assert (window.left, paid.window, paid.left) == ("unknown", "paid", paid_left)
    assert report.state == "unknown"


@pytest.mark.integration
def test_codex_paid_balance_alone_is_not_a_limit_readout(bench: Bench) -> None:
    write_settings(bench.home, ACCOUNTS)
    bench.metadata("codex", codex_replies({"result": {"rateLimits": {"credits": {"hasCredits": True, "balance": "17.25"}}}}))

    [report] = limits(bench.home, ["codex-a"])
    assert (report.state, report.reason) == ("unknown", "no limit readout")
    assert all(row.window != "paid" for row in report.rows)


@pytest.mark.integration
def test_codex_changes_only_the_bucket_returned_by_each_call(bench: Bench) -> None:
    reset = int(time.time()) + 600
    for used in (100, 3):
        buckets = {"codex": {"primary": {"usedPercent": 12}}, "fast": {"primary": {"usedPercent": used, "resetsAt": reset}}}
        bench.metadata("codex", codex_replies({"result": {"rateLimitsByLimitId": buckets}}))
        result = direct_probe(bench, 1)
        assert [(row.limit_id, row.used) for row in result.rows] == [("codex", "12%"), ("fast", f"{used}%"), (None, "unknown")]
        assert result.blocks == ({"fast": datetime.fromtimestamp(reset, UTC)} if used == 100 else {})
    bench.metadata("codex", codex_replies({"error": {"code": -32000}}))
    with pytest.raises(ProbeError, match=r"^check failed$"):
        direct_probe(bench, 1)


@pytest.mark.integration
@pytest.mark.parametrize("tool", ["codex", "copilot"])
def test_successful_limits_rows_keep_private_diagnostics_out_of_output(bench: Bench, capsys: pytest.CaptureFixture[str], tool: str) -> None:
    write_settings(bench.home, ACCOUNTS)
    private = ("sk-fixture-secret", "person@example.test", "/private/home", "raw server body")
    if tool == "codex":
        buckets = {name: {"primary": {"usedPercent": 20}} for name in private}
        bench.metadata(tool, codex_replies({"result": {"rateLimitsByLimitId": buckets}}))
    else:
        bench.metadata(tool, copilot_replies([copilot_quota(private[0], budgetMetadata={"entitlement": 100, "remainingPercentage": 80})]))
    args = ["--home", str(bench.home), "limits", "--id", f"{tool}-a"]
    assert run(args) == 0
    text_output = capsys.readouterr()
    assert run([*args, "--json"]) == 0
    json_output = capsys.readouterr()
    for diagnostic in private:
        assert diagnostic not in text_output.out + text_output.err + json_output.out + json_output.err
    [result] = json.loads(json_output.out)
    assert result["state"] == "current"
    assert [row["left"] for row in result["rows"]] == ["80%"] * (4 if tool == "codex" else 1) + ["unknown"]


@pytest.mark.integration
@pytest.mark.parametrize(
    ("entitlement", "overage", "permitted", "remaining", "estimated", "blocked", "status"),
    [
        (300, False, False, 0, False, True, "-"),
        (300, False, False, 0.4, False, False, "-"),
        (-1, False, False, 0, False, False, "unlimited"),
        (300, True, False, 0, False, False, "overage enabled"),
        (300, False, True, 0, False, False, "usage allowed"),
        (300, False, False, 0, True, False, "reset estimated"),
        (None, False, False, 0, False, False, "entitlement unknown"),
    ],
)
def test_copilot_reads_fresh_quota_without_messages(
    bench: Bench,
    entitlement: int | None,
    overage: bool,
    permitted: bool,
    remaining: float,
    estimated: bool,
    blocked: bool,
    status: str,
) -> None:
    reset_ms = int((time.time() + 3600) * 1000)
    reset = datetime.fromtimestamp(reset_ms / 1000, UTC)
    bench.monkeypatch.setenv("GH_TOKEN", "ambient-decoy")
    bench.metadata(
        "copilot",
        copilot_replies(
            [copilot_quota("premium_interactions")],
            premium_interactions={
                "entitlementRequests": entitlement,
                "isUnlimitedEntitlement": entitlement == -1,
                "overageAllowedWithExhaustedQuota": overage,
                "usageAllowedWithExhaustedQuota": permitted,
                "remainingPercentage": remaining,
                "resetDateEpochMs": reset_ms,
                "resetDateEstimated": estimated,
            },
        ),
    )
    result = direct_probe(bench, 2)
    assert result.blocks == ({None: reset} if blocked else {})
    row, paid = result.rows
    assert row.window == "included"
    assert paid.left == ("unknown" if overage else "-")
    assert row.status == status
    assert row.left == ("0%" if entitlement == 300 else "unknown")
    assert row.reset_at == (None if estimated or entitlement == -1 else reset)
    requests = bench.requests("copilot")
    assert [request["method"] for request in requests] == ["auth.getStatus", "session.create", "session.quota.refresh", "session.delete"]
    assert requests[0]["params"] == {}
    assert requests[2]["params"] == requests[3]["params"] == {"sessionId": requests[1]["params"]["sessionId"]}
    [call] = bench.calls("copilot")
    assert call["arguments"] == ["--headless", "--no-auto-update", "--stdio"]
    assert same_path(resolve_directory(Path(call["config"]["COPILOT_HOME"])), resolve_directory(bench.config("copilot-a")))
    assert call["ambient_auth"] == []
    assert same_path(resolve_directory(Path(call["gh_config"])), resolve_directory(Path(call["folder"])))
    pid = call["pid"]
    # On Windows the probe waits for the cmd.exe wrapper, and the fake runs as its descendant.
    eventually(lambda: process_started_at(pid) is None, f"fake Copilot process {pid} to exit", timeout=5)


@pytest.mark.integration
@pytest.mark.parametrize(
    ("unit", "cap", "snapshot", "left", "paid_status", "paid_limit"),
    [
        ("ai_credits", 320.0, False, "95%", "-", "320"),
        ("requests", 320.0, True, "95%", "-", "320"),
        ("ai_credits", 0, False, "unknown", "no budget set", None),
        ("ai_credits", None, False, "unknown", "paid usage unknown", None),
        ("ai_credits", "320", False, "unknown", "paid usage unknown", None),
    ],
)
def test_copilot_paid_amounts_use_one_budget(
    bench: Bench,
    unit: str,
    cap: float | str | None,
    snapshot: bool,
    left: str,
    paid_status: str,
    paid_limit: str | None,
) -> None:
    reset_ms = int((time.time() + 3600) * 1000)
    if snapshot:
        reply = copilot_replies(
            [copilot_quota("premium_interactions", unit=unit)],
            premium_interactions={
                "entitlementRequests": 240,
                "usedRequests": 240.0,
                "remainingPercentage": 0,
                "overage": 16.0,
                "overageEntitlement": cap,
                "overageAllowedWithExhaustedQuota": True,
                "resetDateEpochMs": reset_ms,
            },
        )
    else:
        reply = copilot_replies(
            [
                copilot_quota(
                    "premium_interactions",
                    unit=unit,
                    budgetMetadata={
                        "entitlement": 240,
                        "consumed": 240.0,
                        "remainingPercentage": 0,
                        "overage": 16.0,
                        "overageLimit": cap,
                        "overageAllowedWhenExhausted": True,
                        "resetAtEpochMs": reset_ms,
                    },
                ),
            ],
            premium_interactions={"overageEntitlement": 640},
        )
    bench.metadata("copilot", reply)
    write_settings(bench.home, ACCOUNTS)

    [report] = limits(bench.home, ["copilot-a"])
    included, paid = report.rows
    assert report.reset_at is None
    assert (included.window, included.left, included.status) == ("included", "0%", "overage enabled")
    assert paid.reset_at is None
    assert (included.unit, included.used_amount, included.limit_amount) == (unit, "240", "240")
    assert (paid.window, paid.left, paid.status) == ("paid", left, paid_status)
    assert (paid.unit, paid.used_amount, paid.limit_amount) == (unit, "16", paid_limit)
    assert included.reset_at == datetime.fromtimestamp(reset_ms / 1000, UTC)


@pytest.mark.integration
def test_copilot_amounts_keep_integer_precision_and_expand_exponents(bench: Bench) -> None:
    write_settings(bench.home, ACCOUNTS)
    budget = {"entitlement": 9007199254740993, "consumed": 0, "remainingPercentage": 100, "overage": 1e-9, "overageAllowedWhenExhausted": True}
    bench.metadata("copilot", copilot_replies([copilot_quota("premium_interactions", budgetMetadata=budget)]))

    [report] = limits(bench.home, ["copilot-a"])
    included, paid = report.rows
    assert (included.limit_amount, included.used_amount, paid.used_amount) == ("9007199254740993", "0", "0.000000001")


@pytest.mark.integration
def test_copilot_rejects_retained_and_unproven_windows(bench: Bench) -> None:
    quota = {"entitlement": 100, "remainingPercentage": 31}
    plan = copilot_quota("premium_interactions", budgetMetadata=quota)
    session = copilot_quota("session", budgetMetadata=quota | {"remainingPercentage": 47})
    weekly = copilot_quota("weekly", budgetMetadata=quota | {"remainingPercentage": 59})
    bench.metadata("copilot", copilot_replies([plan, session, weekly]))
    assert [(row.window, row.left) for row in direct_probe(bench, 2).rows] == [("included", "31%"), ("session", "47%"), ("weekly", "59%"), ("paid", "unknown")]
    stale_at = (datetime.now(UTC) - timedelta(minutes=1)).isoformat()
    bench.metadata(
        "copilot",
        copilot_replies(
            [
                plan | {"observedAt": stale_at},
                session | {"acquisitionStatus": "failed"},
                weekly | {"observationKind": "admission_state"},
            ]
        ),
    )
    assert [(row.window, row.left) for row in direct_probe(bench, 2).rows] == [("session", "unknown"), ("weekly", "unknown"), ("paid", "unknown")]
    bench.metadata("copilot", copilot_replies([plan, session | {"observedAt": stale_at}, weekly | {"quantityKind": "advisory_balance"}]))
    assert [(row.window, row.left) for row in direct_probe(bench, 2).rows] == [("included", "31%"), ("session", "unknown"), ("weekly", "unknown"), ("paid", "unknown")]


@pytest.mark.integration
@pytest.mark.parametrize("method", ["auth.getStatus", "session.create", "session.quota.refresh"])
def test_copilot_timeout_reports_the_shared_reason(bench: Bench, method: str) -> None:
    bench.metadata("copilot", copilot_replies([]) | {method: "hang"})
    with pytest.raises(ProbeError, match=r"^check timed out$") as raised:
        direct_probe(bench, 2, seconds=2)
    assert LimitSnapshot(state="unknown", rows=[], reason=raised.value.reason).reason == raised.value.reason


@pytest.mark.integration
@pytest.mark.parametrize(
    ("reply", "reason"),
    [
        ("bogus-json", "check failed"),
        ({"error": {"code": -32000, "data": {"status": 401}}}, "check unauthorized"),
        ({"error": {"code": 403, "message": "private diagnostic"}}, "check access denied"),
        ({"result": {"rateLimits": []}}, "no limit readout"),
        ("X" * (257 * 1024), "check failed"),
    ],
)
def test_explicit_failed_reply_is_unknown_with_its_reason(bench: Bench, capsys: pytest.CaptureFixture[str], reply: object, reason: str) -> None:
    write_settings(bench.home, ACCOUNTS)
    bench.metadata("codex", codex_replies(reply))
    result = explicit_limits(bench, capsys, "codex-a")
    assert (result["state"], result["reason"], result["observed_at"]) == ("unknown", reason, None)
    assert result["rows"][0]["left"] == "unknown"


@pytest.mark.integration
@pytest.mark.parametrize("account", [None, {"type": "chatgpt"}, {"type": "apiKey"}])
def test_explicit_codex_does_not_read_quota_without_bound_identity(bench: Bench, capsys: pytest.CaptureFixture[str], account: object) -> None:
    write_settings(bench.home, ACCOUNTS)
    bench.metadata("codex", codex_replies({}, account={"result": {"account": account}}))
    assert explicit_limits(bench, capsys, "codex-a")["reason"] == "account identity unavailable"
    assert [request["method"] for request in bench.requests("codex")] == ["initialize", "initialized", "account/read"]


@pytest.mark.integration
def test_explicit_copilot_does_not_use_fallback_identity(bench: Bench, capsys: pytest.CaptureFixture[str]) -> None:
    write_settings(bench.home, ACCOUNTS)
    bench.metadata("copilot", {"auth.getStatus": {"result": {"isAuthenticated": True, "authType": "gh-cli", "login": "sample-user"}}})
    assert explicit_limits(bench, capsys, "copilot-a")["reason"] == "account identity unavailable"
    assert [request["method"] for request in bench.requests("copilot")] == ["auth.getStatus"]


@pytest.mark.integration
def test_explicit_provider_backoff_only_delays_the_next_check(bench: Bench, capsys: pytest.CaptureFixture[str]) -> None:
    write_settings(bench.home, ACCOUNTS)
    now = time.time()
    bench.monkeypatch.setattr(time, "time", lambda: now)
    bench.metadata("codex", codex_replies({"error": {"code": 429, "data": {"headers": {"Retry-After": "30"}}}}))
    for _ in range(2):
        result = explicit_limits(bench, capsys, "codex-a")
        assert (result["reason"], result["observed_at"], result["reset_at"]) == ("check throttled", None, None)
    assert len(bench.calls("codex")) == 1
    now += 30
    assert explicit_limits(bench, capsys, "codex-a")["reason"] == "check throttled"
    assert len(bench.calls("codex")) == 2


@pytest.mark.integration
@pytest.mark.parametrize(("expiry", "exit_code", "reason"), [(1, 0, "account login expired"), (1, 1, "account login expired"), (4102444800000, 0, "check access denied")])
def test_explicit_claude_runs_only_the_selected_client_and_only_on_expiry(bench: Bench, capsys: pytest.CaptureFixture[str], expiry: int, exit_code: int, reason: str) -> None:
    selected = write_executable(bench.path, "claude-selected", {"LEGION_FAKE_NAME": "selected", "LEGION_FAKE_EXIT": str(exit_code)})
    write_settings(bench.home, [{**ACCOUNTS[0], "command": str(selected)}])
    folder = bench.config("claude-a")
    folder.mkdir(parents=True)
    credentials = {"claudeAiOauth": {"accessToken": "test-fixture", "expiresAt": expiry, "scopes": []}}
    (folder / ".credentials.json").write_text(json.dumps(credentials), encoding="utf-8")
    assert explicit_limits(bench, capsys, "claude-a")["reason"] == reason
    assert not bench.calls("claude")
    if expiry == 1:
        [call] = bench.calls("selected")
        assert call["arguments"] == ["-p", "/usage", "--output-format", "json", "--no-session-persistence", "--strict-mcp-config"]
        assert call["stdin"] == ""
        assert same_path(Path(call["config"]["CLAUDE_CONFIG_DIR"]), folder)
    else:
        assert not bench.calls("selected")


@pytest.mark.integration
def test_copilot_answers_after_more_than_five_seconds_of_shared_budget(bench: Bench) -> None:
    write_settings(bench.home, ACCOUNTS)
    quota = copilot_quota("weekly", budgetMetadata={"entitlement": 100, "remainingPercentage": 42})
    bench.metadata("copilot", copilot_replies([quota]))
    agent = Agent.model_validate(ACCOUNTS[2])
    monotonic = time.monotonic

    def cold_probe(deadline: float) -> Measurement:
        # Simulate six seconds spent before the client can answer, while running the fake exchange at normal speed.
        bench.monkeypatch.setattr(time, "monotonic", lambda: monotonic() + 6)
        return probe(agent.tool, account_command(agent, bench.home), bench.home, deadline)

    reading = check_account(bench.home, agent, guest_probe=cold_probe)
    assert (reading.state, reading.rows[0].left) == ("current", "42%")


@pytest.mark.integration
def test_explicit_metadata_timeout_ends_process_tree(bench: Bench, capsys: pytest.CaptureFixture[str]) -> None:
    bench.monkeypatch.setattr(limit_service, "PROBE_SECONDS", 3)
    write_settings(bench.home, ACCOUNTS)
    bench.metadata("codex", codex_replies("hang"))
    start = time.monotonic()
    result = explicit_limits(bench, capsys, "codex-a")
    assert (result["reason"], result["state"], result["observed_at"]) == ("check timed out", "unknown", None)
    assert 2.5 <= time.monotonic() - start < 4.5
    [call] = bench.calls("codex")
    pid = call["pid"]
    eventually(lambda: process_started_at(pid) is None, f"fake Codex process {pid} to exit", timeout=5)
    grandchild = wait_for_fixture_pid(bench.logs / "grandchild.pid")
    eventually(lambda: process_started_at(grandchild) is None, f"fake CLI grandchild {grandchild} to exit", timeout=5)
    assert_disposable_folder(call["folder"])


def wait_for_fixture_pid(path: Path) -> int:
    assert path.with_suffix(".ready").exists()
    return int(path.read_text(encoding="utf-8"))


def test_explicit_foundry_and_guest_do_not_launch_any_client(bench: Bench, capsys: pytest.CaptureFixture[str]) -> None:
    guest = {**ACCOUNTS[1], "id": "codex-guest", "worker": "container", "configDir": "~/.legion/agents/codex-guest"}
    write_settings(bench.home, [ACCOUNTS[3], guest])
    foundry = explicit_limits(bench, capsys, "foundry-a")
    assert foundry["rows"][0]["status"] == "pay per use · current deployment headroom unknown"
    assert explicit_limits(bench, capsys, "codex-guest")["reason"] == "container check unavailable"
    assert not list(bench.logs.iterdir())


@pytest.mark.integration
def test_failed_limits_check_is_unknown_without_private_diagnostics(bench: Bench, tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    write_settings(bench.home, ACCOUNTS)
    error = tmp_path / "failure.txt"
    error.write_text("private diagnostic", encoding="utf-8")
    bench.fake(CODEX_STDOUT="", CODEX_STDERR=str(error), CODEX_EXIT="1")
    args = ["--home", str(bench.home), "limits", "--id", "codex-a"]
    assert run(args) == 0
    output = capsys.readouterr().out
    assert "private diagnostic" not in output
    assert "last seen" not in output
    assert run([*args, "--json"]) == 0
    output = capsys.readouterr().out
    assert "private diagnostic" not in output
    [result] = json.loads(output)
    assert result["reason"] == "check failed"
    assert (result["state"], result["observed_at"], result["rows"][0]["left"]) == ("unknown", None, "unknown")
    assert not (bench.home / ".legion/temp/limits").exists()


def measurement(used: str, blocked_until: datetime | None = None) -> Measurement:
    return Measurement([LimitRow(window="5h", used=used, reset_at=blocked_until)], time.time(), {None: blocked_until} if blocked_until else {})


def test_every_check_is_its_own_live_answer_and_leaves_no_saved_capacity(bench: Bench) -> None:
    write_settings(bench.home, ACCOUNTS)
    agent = Agent.model_validate(ACCOUNTS[1])
    reset = datetime.now(UTC) + timedelta(hours=1)
    answers: list[Measurement | Exception] = [measurement("100%", reset), measurement("20%"), ProbeError("check failed"), measurement("100%", datetime.now(UTC) - timedelta(seconds=1))]
    seen = []
    for answer in answers:

        def guest_probe(_deadline: float, answer: Measurement | Exception = answer) -> Measurement:
            if isinstance(answer, Exception):
                raise answer
            return answer

        result = check_account(bench.home, agent, guest_probe=guest_probe)
        seen.append((result.state, result.reset_at, result.rows[0].left, result.reason))
    assert seen == [("current", reset, "0%", None), ("current", None, "80%", None), ("unknown", None, "unknown", "check failed"), ("current", None, "0%", None)]
    assert not (bench.home / ".legion/temp/limits").exists()


def test_a_server_backoff_alone_is_kept_and_reports_the_check_as_throttled(bench: Bench) -> None:
    write_settings(bench.home, ACCOUNTS)
    agent = Agent.model_validate(ACCOUNTS[1])
    retry_at = time.time() + 60

    def throttled(_deadline: float) -> Measurement:
        raise ThrottledError(retry_at)

    first = check_account(bench.home, agent, guest_probe=throttled)
    assert (first.reason, first.state, first.observed_at) == ("check throttled", "unknown", None)
    assert retry_deadline(bench.home, agent) == retry_at
    # While the server's time has not passed, the next check is refused without asking.
    assert check_account(bench.home, agent, guest_probe=lambda _deadline: measurement("10%")).reason == "check throttled"
    assert [path.parent.name for path in (bench.home / ".legion/temp/limits").rglob("*") if path.is_file()] == ["retry"]


@pytest.mark.integration
def test_bare_limits_reads_all_subscription_accounts(bench: Bench, capfd: pytest.CaptureFixture[str]) -> None:
    write_settings(bench.home, ACCOUNTS)
    assert run(["--home", str(bench.home), "limits"]) == 0
    captured = capfd.readouterr()
    assert captured.out.splitlines()[0].split() == ["5", "hours", "week", "month"]
    assert "deployment headroom unknown" in captured.out
    assert all(any(line.startswith(prefix) for line in captured.out.splitlines()) for prefix in ("🟠 a ", "🔵 a ", "⚫ a ", "🟠 foundry-a"))
    assert "Checking limits for codex-a" in captured.err
    assert [len(bench.calls(name)) for name in ("claude", "codex", "copilot", "az", "git")] == [0, 1, 1, 0, 0]


@pytest.mark.integration
def test_limits_counts_members_on_one_account_under_two_awake_guardians(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    home = tmp_path / "home"
    git = shutil.which("git")
    assert git is not None
    write_settings(home, [{**ACCOUNTS[2], "command": sys.executable}])
    release = tmp_path / "release"
    ready: list[Path] = []
    wrappers: list[subprocess.Popen[str]] = []
    with ExitStack() as children:
        try:
            for guardian in ("first", "second"):
                repo = tmp_path / guardian
                project = repo / ".legion/configuration/project.json"
                project.parent.mkdir(parents=True)
                project.write_text('{"schemaVersion":1}', encoding="utf-8")
                subprocess.run([git, "-C", str(repo), "init", "--quiet"], check=True)
                create_guardian(home, guardian, f"# {guardian}\n")
                marker = repo / "member-ready"
                ready.append(marker)
                member = f"from pathlib import Path\nimport time\nPath({str(marker)!r}).touch()\nwhile not Path({str(release)!r}).exists(): time.sleep(0.05)"
                member_command = [sys.executable, "-m", "legion.cli", "--home", str(home), "run", "--account", "copilot-a", "--", "-c", member]
                tool = f"import os, subprocess, sys; sys.exit(subprocess.call({member_command!r}, env=os.environ | {{'LEGION_ROLE': 'member'}}))"
                launch = _overseer.Launch(account="copilot-a", home=str(home), arguments=["-c", tool], guardian=guardian, assign=True)
                payload = base64.urlsafe_b64encode(launch.model_dump_json().encode()).decode()
                wrapper = children.enter_context(
                    subprocess.Popen(
                        [sys.executable, "-m", _overseer.__name__, str(repo), payload],
                        cwd=repo,
                        stdout=subprocess.PIPE,
                        stderr=subprocess.PIPE,
                        text=True,
                    )
                )
                wrappers.append(wrapper)

            def wrappers_ready() -> bool:
                if all(path.exists() for path in ready):
                    return True
                assert all(wrapper.poll() is None for wrapper in wrappers), "wrapper exited before becoming ready"
                return False

            eventually(wrappers_ready, "all limit wrappers to publish readiness")
            assert run(["--home", str(home), "limits"]) == 0
            assert next(line for line in capsys.readouterr().out.splitlines() if line.startswith("⚫ a ")).endswith("▶2")
            assert run(["--home", str(home), "limits", "--id", "copilot-a", "--json"]) == 0
            assert json.loads(capsys.readouterr().out)[0]["running"] == 2
        finally:
            release.touch()
            for wrapper in wrappers:
                _, errors = wrapper.communicate(timeout=20)
                assert wrapper.returncode == 0, errors
    assert limits(home, ["copilot-a"])[0].running == 0


@pytest.mark.integration
def test_account_rename_keeps_no_reading_to_move(bench: Bench, capsys: pytest.CaptureFixture[str]) -> None:
    write_settings(bench.home, ACCOUNTS)
    bench.metadata("codex", codex_replies({"result": {"rateLimits": {"primary": {"usedPercent": 69}}}}))
    assert explicit_limits(bench, capsys, "codex-a")["rows"][0]["left"] == "31%"
    command = ["--home", str(bench.home)]
    assert run([*command, "account", "rename", "codex-a", "codex-b"]) == 0
    capsys.readouterr()
    bench.metadata("codex", codex_replies({"error": {"code": -32000}}))
    after = explicit_limits(bench, capsys, "codex-b")
    assert (after["state"], after["observed_at"], after["rows"][0]["left"]) == ("unknown", None, "unknown")
    assert len(bench.calls("codex")) == 2
    assert after["pool"] == ["codex-b"]


def member_run(bench: Bench, tool: str, *arguments: str) -> subprocess.CompletedProcess[str]:
    bench.monkeypatch.setenv("LEGION_ROLE", "member")
    return subprocess.run(
        [sys.executable, "-m", "legion.cli", "--home", str(bench.home), "run", "--account", f"{tool}-a", "--", *arguments],
        cwd=bench.home,
        input="work\n",
        capture_output=True,
        encoding="utf-8",
        timeout=30,
        check=False,
    )


@pytest.mark.integration
def test_codex_member_saves_no_limits(bench: Bench) -> None:
    write_settings(bench.home, ACCOUNTS)
    bench.fake(CODEX_SESSION=str(FIXTURES / "codex-session.jsonl"), SESSION_ID=SESSION_ID, CONCURRENT="1")
    result = member_run(bench, "codex", "exec", "-")
    assert result.returncode == 0, result.stderr
    assert not (bench.home / ".legion/temp/limits").exists()
    assert [call["arguments"] for call in bench.calls("codex")] == [["exec", "-"]]
    assert bench.calls("git") == []


@pytest.mark.integration
@pytest.mark.parametrize("unified_windows", [True, False], ids=["unified-windows", "single-window"])
def test_claude_member_stream_leaves_readable_fallback_and_saves_no_limits(bench: Bench, tmp_path: Path, unified_windows: bool) -> None:
    write_settings(bench.home, ACCOUNTS)
    stream = tmp_path / "stream.jsonl"
    session = "0a1b2c3d-4e5f-4a6b-8c7d-9e0f1a2b3c4d"
    if unified_windows:
        events = (FIXTURES / "claude-stream.jsonl").read_text(encoding="utf-8")
    else:
        events = json.dumps({"type": "rate_limit_event", "rate_limit_info": {"status": "allowed_warning", "utilization": 0.69}}) + "\n"
    final_result = json.dumps({"type": "result", "result": "# Finished\n\nChecked the changes ✓.", "session_id": session})
    stream.write_text(events + final_result + "\n", encoding="utf-8")
    bench.fake(CLAUDE_STDOUT=str(stream))
    result = member_run(bench, "claude", "-p", "--output-format", "stream-json", "--verbose")
    assert result.returncode == 0, result.stderr
    assert result.stdout == "# Finished\n\nChecked the changes ✓.\n"
    assert f"legion: session id {session}" in result.stderr
    assert not (bench.home / ".legion/temp/limits").exists()
    assert len(bench.calls("claude")) == 1


@pytest.mark.parametrize(
    ("agents", "words", "message"),
    [
        (None, [], 'No legion settings yet at "{path}". Run legion account add <tool> to add an account.'),
        (ACCOUNTS, ["--id", "nobody"], "unknown account 'nobody'"),
        (ACCOUNTS, ["--id", "Claude-A"], "unknown account 'Claude-A'"),
    ],
    ids=["no settings", "unknown account", "account names are exact"],
)
def test_limits_errors_exit_one(bench: Bench, capsys: pytest.CaptureFixture[str], agents: list[dict[str, Any]] | None, words: list[str], message: str) -> None:
    if agents is not None:
        write_settings(bench.home, agents)
    assert run(["--home", str(bench.home), "limits", *words]) == 1
    captured = capsys.readouterr()
    assert (captured.out, captured.err) == ("", message.format(path=bench.home / ".legion/configuration/personalisation.json") + "\n")
    assert bench.calls("claude") == []


def test_limits_with_unreadable_settings_exits_one(bench: Bench, capsys: pytest.CaptureFixture[str]) -> None:
    write_settings(bench.home, [{"id": "claude-a"}])
    assert run(["--home", str(bench.home), "limits"]) == 1
    assert capsys.readouterr().err.startswith("legion settings are not valid: ")


def test_limits_without_accounts_says_to_add_one(bench: Bench, capsys: pytest.CaptureFixture[str]) -> None:
    write_settings(bench.home, [])
    assert run(["--home", str(bench.home), "limits"]) == 0
    assert capsys.readouterr().out == "No accounts yet; run legion account add.\n"


@pytest.mark.parametrize("words", [["claude-a"], ["--id", "claude-a", "codex-a"], ["--yes"], ["--ping"], ["--timeout", "8"]], ids=["positional id", "extra positional", "a flag", "ping", "timeout"])
def test_limits_takes_at_most_one_named_account_and_no_other_flags(bench: Bench, words: list[str]) -> None:
    write_settings(bench.home, ACCOUNTS)
    assert run(["--home", str(bench.home), "limits", *words]) == 2
    assert bench.calls("claude") == []


REMOTE_ACCOUNTS = [{"id": "claude-remote", "tool": "claude", "worker": "build-box"}, {"id": "claude-second", "tool": "claude", "worker": "build-box"}]


def write_remote_settings(home: Path, identity: str, agents: list[dict[str, Any]] = REMOTE_ACCOUNTS) -> None:
    file = home / ".legion" / "configuration" / "personalisation.json"
    file.parent.mkdir(parents=True, exist_ok=True)
    file.write_text(json.dumps({"schemaVersion": 1, "agents": agents, "channels": [], "workers": [{"id": "build-box", "identity": identity}]}), encoding="utf-8")


def test_remote_backoff_belongs_to_the_worker_identity_the_account_and_the_tool(bench: Bench) -> None:
    first, second = (Agent.model_validate(account) for account in REMOTE_ACCOUNTS)
    write_remote_settings(bench.home, "a" * 32)
    first_retry = time.time() + 3600
    save_retry_deadline(bench.home, first, first_retry, worker_identity="a" * 32)
    assert retry_deadline(bench.home, first) == first_retry
    # Another account on the same worker has no backoff of its own yet.
    assert retry_deadline(bench.home, second) is None
    # An alias pointed at another machine starts clean, and its backoff never replaces the first machine's.
    write_remote_settings(bench.home, "b" * 32)
    assert retry_deadline(bench.home, first) is None
    other_retry = time.time() + 7200
    save_retry_deadline(bench.home, first, other_retry, worker_identity="b" * 32)
    assert retry_deadline(bench.home, first) == other_retry
    write_remote_settings(bench.home, "a" * 32)
    assert retry_deadline(bench.home, first) == first_retry


def test_local_and_container_backoff_belong_to_the_destination(bench: Bench) -> None:
    local = ACCOUNTS[1]
    container = {**local, "worker": "container"}
    local_agent, container_agent = (Agent.model_validate(row) for row in (local, container))
    write_settings(bench.home, [local])
    local_retry = time.time() + 3600
    save_retry_deadline(bench.home, local_agent, local_retry)
    write_settings(bench.home, [container])
    assert retry_deadline(bench.home, container_agent) is None
    container_retry = time.time() + 7200
    save_retry_deadline(bench.home, container_agent, container_retry)
    assert retry_deadline(bench.home, container_agent) == container_retry
    assert retry_deadline(bench.home, local_agent) == local_retry


def test_a_remote_account_without_a_probe_is_unknown(bench: Bench) -> None:
    agent = Agent.model_validate(REMOTE_ACCOUNTS[0])
    write_remote_settings(bench.home, "a" * 32)
    result = check_account(bench.home, agent)
    assert (result.state, result.reason, result.reset_at) == ("unknown", "worker unreachable", None)
    assert not list(bench.logs.iterdir())


@pytest.mark.integration
@pytest.mark.parametrize("cleanup", ["hang", {"error": {"code": -32000}}])
def test_copilot_keeps_a_reading_when_session_cleanup_fails(bench: Bench, cleanup: object) -> None:
    quota = copilot_quota("weekly", budgetMetadata={"entitlement": 100, "remainingPercentage": 42})
    bench.metadata("copilot", copilot_replies([quota]) | {"session.delete": cleanup})
    reading = direct_probe(bench, 2)
    assert [(row.window, row.left) for row in reading.rows] == [("weekly", "42%"), ("paid", "unknown")]
    assert bench.requests("copilot")[-1]["method"] == "session.delete"


CODEX_MATE = {**ACCOUNTS[1], "id": "codex-mate", "configDir": "~/.legion/agents/codex-mate"}


def codex_pool_reply(bench: Bench, *, email: str = "member@example.test", plan: str = "plus", used: int = 20, workspace_id: str | None = None) -> None:
    account: dict[str, object] = {"account": {"type": "chatgpt", "email": email, "planType": plan}}
    if workspace_id is not None:
        account["workspaceRouting"] = {"chatgptAccountId": workspace_id, "accountRoutingOverride": "NO_CONSTRAINT", "backendOrigin": "https://example.test"}
    bench.metadata("codex", codex_replies({"result": {"rateLimits": {"primary": {"usedPercent": used}}}}, account={"result": account}))


@pytest.mark.integration
def test_codex_pool_json_and_text(bench: Bench, capsys: pytest.CaptureFixture[str]) -> None:
    write_settings(bench.home, [ACCOUNTS[1], CODEX_MATE])
    codex_pool_reply(bench)
    command = ["--home", str(bench.home), "limits"]
    assert run([*command, "--id", "codex-mate", "--id", "codex-a", "--json"]) == 0
    reports = json.loads(capsys.readouterr().out)
    assert [row["account"] for row in reports] == ["codex-mate", "codex-a"]
    assert [row["pool"] for row in reports] == [["codex-a", "codex-mate"]] * 2
    assert [row["plan"] for row in reports] == ["plus", "plus"]
    assert all(row["rows"][0]["left"] == "80%" for row in reports)
    assert run([*command, "--details"]) == 0
    table = capsys.readouterr().out
    assert "Plan" in table.splitlines()[1].split()
    assert [line.split()[3] for line in table.splitlines() if line.startswith("codex-")] == ["plus", "-", "-"]
    assert table.count("80%") == 1
    assert "same pool as codex-a" in table
    assert len(bench.calls("codex")) == 4
    first, second = (AccountLimits.model_validate(report) for report in reversed(reports))
    different = second.model_copy(update={"rows": [second.rows[0].model_copy(update={"used": "25%"}), *second.rows[1:]]})
    table = "\n".join(report_lines([first, different]))
    assert "80%" in table
    assert "75%" in table
    assert "same pool as" not in table
    assert table.count("plus") == 1
    table = "\n".join(report_lines([first.model_copy(update={"plan": None}), second]))
    assert "same pool as codex-a" in table
    assert "plus" not in table


@pytest.mark.integration
@pytest.mark.parametrize(("email", "plan"), [("other@example.test", "plus"), ("member@example.test", "team")])
def test_codex_pool_distinguishes_email_and_plan(bench: Bench, email: str, plan: str) -> None:
    write_settings(bench.home, [ACCOUNTS[1], CODEX_MATE])
    codex_pool_reply(bench)
    assert limits(bench.home, ["codex-a"])[0].pool == ["codex-a"]
    codex_pool_reply(bench, email=email, plan=plan)
    assert limits(bench.home, ["codex-mate"])[0].pool == ["codex-mate"]


@pytest.mark.integration
def test_codex_pool_distinguishes_workspaces(bench: Bench) -> None:
    write_settings(bench.home, [ACCOUNTS[1], CODEX_MATE])
    codex_pool_reply(bench, plan="team", workspace_id="workspace-one", used=100)
    assert limits(bench.home, ["codex-a"])[0].pool == ["codex-a"]
    codex_pool_reply(bench, plan="team", workspace_id="workspace-two")
    [mate] = limits(bench.home, ["codex-mate"])
    assert mate.pool == ["codex-mate"]
    assert mate.rows[0].left == "80%"
    codex_pool_reply(bench, plan="team", workspace_id="workspace-one")
    assert limits(bench.home, ["codex-mate"])[0].pool == ["codex-a", "codex-mate"]


@pytest.mark.integration
def test_copilot_pool_matches_login_and_distinguishes_host(bench: Bench) -> None:
    mate = {**ACCOUNTS[2], "id": "copilot-mate", "configDir": "~/.legion/agents/copilot-mate"}
    write_settings(bench.home, [ACCOUNTS[2], mate])
    quota = copilot_quota("weekly", budgetMetadata={"entitlement": 100, "remainingPercentage": 42})
    replies = copilot_replies([quota])
    bench.metadata("copilot", replies)
    [reading] = limits(bench.home, ["copilot-a"])
    assert (reading.pool, reading.plan) == (["copilot-a"], None)
    for host, expected in [("https://github.com", ["copilot-a", "copilot-mate"]), ("https://github.example.test", ["copilot-mate"])]:
        auth = {"result": {"isAuthenticated": True, "authType": "oauth", "login": "SAMPLE-USER", "host": host}}
        bench.metadata("copilot", {**replies, "auth.getStatus": auth})
        assert limits(bench.home, ["copilot-mate"])[0].pool == expected


@pytest.fixture
def copilot_pin_account(bench: Bench) -> tuple[Agent, ResolvedWorker]:
    write_settings(bench.home, [ACCOUNTS[2]])
    settings = load(bench.home)
    [agent] = settings.agents
    return agent, resolve_worker(settings, agent.worker)


def test_copilot_login_compares_only_the_enrolled_identity(bench: Bench, copilot_pin_account: tuple[Agent, ResolvedWorker]) -> None:
    agent, worker = copilot_pin_account
    identity = ("github.com", "sample-user")
    save_retry_deadline(bench.home, agent, time.time() + 60)
    retry_at = retry_deadline(bench.home, agent)
    assert retry_at is not None
    before = time.monotonic()

    def login(deadline: float) -> tuple[str, str]:
        assert before + 30 <= deadline <= time.monotonic() + 30
        return identity

    assert check_copilot_login(bench.home, agent, worker, login) == "no pin"
    assert check_copilot_login(bench.home, agent, worker, lambda _: None) == "signed out"
    assert enroll_identity(bench.home, agent, worker, identity)
    assert check_copilot_login(bench.home, agent, worker, login) == "pinned"
    for other in [("github.example.test", identity[1]), (identity[0], "other-user")]:
        assert check_copilot_login(bench.home, agent, worker, lambda _, other=other: other) == "other identity"

    def failed(_: float) -> tuple[str, str]:
        raise ThrottledError(time.time() + 120)

    assert check_copilot_login(bench.home, agent, worker, failed) == "failed"
    assert retry_deadline(bench.home, agent) == retry_at
    storage = bench.home / ".legion/temp/limits"
    [pin] = (storage / "identity").iterdir()
    key_path = storage / "pool-key"
    key = key_path.read_bytes()
    assert len(key) == 32
    assert pin.read_bytes() == hmac.digest(key, json.dumps(["copilot", *identity]).encode("ascii"), "sha256").hex()[:16].encode("ascii")
    assert not (storage / "pool").exists()

    replacement = ("github.com", "other-user")
    assert enroll_identity(bench.home, agent, worker, replacement)
    assert key_path.read_bytes() == key
    assert check_copilot_login(bench.home, agent, worker, login) == "other identity"
    assert check_copilot_login(bench.home, agent, worker, lambda _: replacement) == "pinned"
    pin.write_bytes(b"invalid fingerprint")
    assert check_copilot_login(bench.home, agent, worker, lambda _: replacement) == "failed"
    assert not enroll_identity(bench.home, agent, worker, None)
    assert not pin.exists()
    assert check_copilot_login(bench.home, agent, worker, login) == "no pin"


def test_enrolling_copilot_identity_reports_a_malformed_pool_key(bench: Bench, copilot_pin_account: tuple[Agent, ResolvedWorker]) -> None:
    agent, worker = copilot_pin_account
    storage = bench.home / ".legion/temp/limits"
    storage.mkdir(parents=True)
    key_path = storage / "pool-key"
    key_path.touch()

    with pytest.raises(ValueError, match=r"the quota pool key is malformed \(limits/pool-key must contain 32 bytes\)"):
        enroll_identity(bench.home, agent, worker, ("github.com", "sample-user"))

    assert key_path.stat().st_size == 0
    assert not (storage / "identity").exists()


def test_enrolling_copilot_identity_refuses_a_linked_pool_key(bench: Bench, copilot_pin_account: tuple[Agent, ResolvedWorker]) -> None:
    agent, worker = copilot_pin_account
    storage = bench.home / ".legion/temp/limits"
    target = bench.home / "outside-limits"
    target.mkdir()
    make_link(storage / "pool-key", target)

    assert not enroll_identity(bench.home, agent, worker, ("github.com", "sample-user"))
    assert not (storage / "identity").exists()
    assert list(target.iterdir()) == []


@pytest.mark.parametrize(
    ("result", "description"),
    [
        ("pinned", None),
        ("no pin", "account copilot-a has no verified Copilot sign-in"),
        ("signed out", "account copilot-a is signed out of Copilot"),
        ("other identity", "account copilot-a is signed in to Copilot as a different identity"),
        ("failed", "could not verify Copilot sign-in for account copilot-a"),
    ],
)
def test_copilot_login_refusals(result: CopilotLogin, description: str | None) -> None:
    assert copilot_login_refusal("copilot-a", result) == (f"{description}; run legion account signin copilot-a" if description else None)


@pytest.mark.integration
def test_local_and_ssh_accounts_share_a_pool(bench: Bench) -> None:
    remote = {"id": "codex-remote", "tool": "codex", "worker": "build-box"}
    write_remote_settings(bench.home, "a" * 32, [ACCOUNTS[1], remote])
    codex_pool_reply(bench, email="MEMBER@example.test")

    def remote_probe(worker: ResolvedWorker, agent: Agent, _deadline: float) -> Measurement:
        assert (worker.identity, agent.id) == ("a" * 32, "codex-remote")
        return Measurement([LimitRow(window="primary", used="20%")], time.time(), {}, identity=["member@example.test", "plus"])

    results = limits(bench.home, ["codex-remote", "codex-a"], remote_probe=remote_probe)
    assert [report.pool for report in results] == [["codex-a", "codex-remote"]] * 2


@pytest.mark.integration
def test_subscription_pool_keeps_personal_values_out_of_output_and_files(bench: Bench, capsys: pytest.CaptureFixture[str]) -> None:
    write_settings(bench.home, ACCOUNTS)
    workspace_id = "workspace-one"
    codex_pool_reply(bench, workspace_id=workspace_id)
    bench.metadata("copilot", copilot_replies([copilot_quota("weekly", budgetMetadata={"entitlement": 100, "remainingPercentage": 42})]))
    org = "00000000-0000-0000-0000-100000000001"
    claude = Agent.model_validate(ACCOUNTS[0])
    check_account(
        bench.home,
        claude,
        guest_probe=lambda _: Measurement([LimitRow(window="five_hour", used="20%")], time.time(), {}, identity=[org, "member@example.test"], plan="max"),
    )
    assert run(["--home", str(bench.home), "limits", "--id", "codex-a", "--id", "copilot-a", "--id", "claude-a", "--json"]) == 0
    output = capsys.readouterr()
    storage = bench.home / ".legion/temp/limits"
    records = {path.read_bytes() for path in (storage / "pool").iterdir()}
    key = (storage / "pool-key").read_bytes()
    assert len(key) == 32
    identities = [["codex", "member@example.test", "plus", workspace_id], ["copilot", "github.com", "sample-user"], ["claude", org, "member@example.test"]]
    fingerprints = [hmac.digest(key, json.dumps(identity).encode("ascii"), "sha256").hex()[:16].encode("ascii") for identity in identities]
    assert records == {fingerprints[0] + b"\nplus", fingerprints[1], fingerprints[2] + b"\nmax"}
    contents = [output.out.encode(), output.err.encode(), *(path.read_bytes() for path in bench.home.rglob("*") if path.is_file())]
    assert all(value not in data for data in contents for value in (b"member@example.test", b"sample-user", org.encode(), workspace_id.encode()))
    assert all(value not in output.out.encode() + output.err.encode() for value in fingerprints)


@pytest.mark.integration
def test_pool_memory_and_account_lifecycle(bench: Bench, capsys: pytest.CaptureFixture[str]) -> None:
    remote = {"id": "codex-remote", "tool": "codex", "worker": "build-box"}
    accounts = [ACCOUNTS[1], CODEX_MATE, remote]
    write_remote_settings(bench.home, "a" * 32, accounts)
    codex_pool_reply(bench)
    reading = explicit_limits(bench, capsys, "codex-a")
    assert (reading["pool"], reading["plan"]) == (["codex-a"], "plus")
    assert explicit_limits(bench, capsys, "codex-mate")["pool"] == ["codex-a", "codex-mate"]
    table = report_lines(limits(bench.home, ["codex-mate"]))
    assert any("pool: codex-a" in line for line in table)
    files = bench.home / ".legion/temp/limits/pool"
    command = ["--home", str(bench.home), "account"]
    assert run([*command, "signin", "codex-a"]) == 0
    assert len(list(files.iterdir())) == 1
    bench.metadata("codex", codex_replies({"error": {"code": -32000}}))
    capsys.readouterr()
    signed_in = explicit_limits(bench, capsys, "codex-a")
    assert (signed_in["pool"], signed_in["plan"]) == (None, None)
    assert run([*command, "remove", "codex-mate"]) == 0
    assert not list(files.iterdir())
    capsys.readouterr()
    write_remote_settings(bench.home, "a" * 32, [ACCOUNTS[1], remote])
    checked = limits(
        bench.home,
        ["codex-remote"],
        remote_probe=lambda *_: Measurement([LimitRow(window="primary", used="20%")], time.time(), {}, identity=["member@example.test", "plus"]),
    )
    assert checked[0].pool == ["codex-remote"]
    write_remote_settings(bench.home, "b" * 32, [ACCOUNTS[1], remote])
    codex_pool_reply(bench)
    assert explicit_limits(bench, capsys, "codex-a")["pool"] == ["codex-a"]
    assert limits(bench.home, ["codex-remote"])[0].pool is None


@pytest.mark.integration
def test_failed_and_throttled_checks_keep_pool_but_report_unknown_capacity(bench: Bench) -> None:
    write_settings(bench.home, [ACCOUNTS[1], CODEX_MATE])
    codex_pool_reply(bench)
    expected = ["codex-a", "codex-mate"]
    assert limits(bench.home, expected)[0].pool == expected
    bench.metadata("codex", codex_replies({"error": {"code": -32000}}))
    failed = limits(bench.home, ["codex-a"])[0]
    assert (failed.pool, failed.plan, failed.state, failed.rows[0].left) == (expected, "plus", "unknown", "unknown")
    save_retry_deadline(bench.home, Agent.model_validate(ACCOUNTS[1]), time.time() + 60)
    codex_pool_reply(bench)
    delayed, mate = limits(bench.home, expected)
    assert (delayed.pool, delayed.state, delayed.reason, delayed.rows[0].left) == (expected, "unknown", "check throttled", "unknown")
    assert (mate.pool, mate.state) == (expected, "current")
    table = "\n".join(report_lines([delayed, mate]))
    assert "check throttled" in table
    assert "80%" in table
    assert [line.split()[3] for line in table.splitlines() if line.startswith("codex-")] == ["-", "plus", "-"]
    assert len(bench.calls("codex")) == 4


def test_foundry_subscription_pool_is_unknown(bench: Bench, capsys: pytest.CaptureFixture[str]) -> None:
    write_settings(bench.home, [ACCOUNTS[3]])
    result = explicit_limits(bench, capsys, "foundry-a")
    assert result["pool"] is None
    assert result["plan"] is None
    assert not (bench.home / ".legion/temp/limits/pool-key").exists()


@pytest.mark.parametrize("placement", ["local", "container"])
def test_self_hosted_codex_limits(bench: Bench, placement: str, capsys: pytest.CaptureFixture[str]) -> None:
    account = {**ACCOUNTS[1], "worker": placement}
    write_settings(bench.home, [account])
    profile = bench.config("codex-a")
    profile.mkdir(parents=True)
    (profile / "config.toml").write_text(
        'model = "model-a"\nmodel_provider = "self_hosted"\n[model_providers.self_hosted]\nbase_url = "http://127.0.0.1:19000/v1"\nwire_api = "responses"\nrequires_openai_auth = false\n',
        encoding="utf-8",
    )
    [reading] = limits(bench.home, ["codex-a"])
    assert (reading.state, reading.reason, reading.reset_at, reading.pool, reading.plan) == ("unlimited", None, None, None, None)
    assert report_lines([reading]) == [
        "",
        "Account Tool  Running Plan Window Left Resets at Status",
        "------- ----  ------- ---- ------ ---- --------- ------",
        "codex-a codex 0       -    -      -    -         local · no limit",
    ]
    assert bars_lines([reading]) == ["            5 hours   week      month", "🔵 a        local · no limit"]
    result = explicit_limits(bench, capsys, "codex-a")
    assert (result["state"], result["rows"][0]["status"], result["pool"], result["plan"]) == ("unlimited", "local · no limit", None, None)
    assert not bench.calls("codex")


def test_unlimited_codex_reading_preserves_remembered_pool(bench: Bench) -> None:
    write_settings(bench.home, [ACCOUNTS[1], CODEX_MATE])
    agent, mate = (Agent.model_validate(row) for row in (ACCOUNTS[1], CODEX_MATE))
    quota = Measurement([LimitRow(window="5h", used="20%")], time.time(), {}, identity=["member@example.test", "plus"], plan="plus")
    check_account(bench.home, agent, guest_probe=lambda _: quota)
    mate_reading = check_account(bench.home, mate, guest_probe=lambda _: quota)
    pool = ["codex-a", "codex-mate"]
    assert account_limits(bench.home, mate, mate_reading).pool == pool

    profile = bench.config("codex-a")
    profile.mkdir(parents=True)
    config = profile / "config.toml"
    config.write_text(
        'model_provider = "custom"\n[model_providers.custom]\nbase_url = "http://127.0.0.1:19000/v1"\nrequires_openai_auth = false\n',
        encoding="utf-8",
    )
    [reading] = limits(bench.home, ["codex-a"])
    assert (reading.state, reading.pool, reading.plan) == ("unlimited", None, None)

    config.write_text('model_provider = "openai"\n', encoding="utf-8")
    anonymous_quota = Measurement(quota.rows, quota.observed_at, {})
    subscription = check_account(bench.home, agent, guest_probe=lambda _: anonymous_quota)
    restored = account_limits(bench.home, agent, subscription)
    assert (restored.state, restored.pool, restored.plan) == ("current", pool, "plus")


@pytest.mark.parametrize(
    "credential",
    [
        'env_key = "EXAMPLE_API_KEY"',
        'auth = {command = "example-auth"}',
        'experimental_bearer_token = "example-token"',
        'http_headers = {"Authorization" = "Bearer example-token"}',
        'env_http_headers = {"api-key" = "EXAMPLE_API_KEY"}',
        'query_params = {key = "example-token"}',
        'query_params = {api-version = "example-version"}',
        'gateway_oauth = {credential_export = {command = "example-auth"}}',
        'aws = {profile = "example-profile"}',
        'credential_file = "/example/application-credentials.json"',
    ],
    ids=["env-key", "auth-command", "bearer-token", "http-headers", "env-http-headers", "query-key", "query-version", "gateway-oauth", "aws", "credential-file"],
)
def test_credentialed_codex_provider_is_not_unlimited(bench: Bench, credential: str) -> None:
    write_settings(bench.home, [ACCOUNTS[1]])
    profile = bench.config("codex-a")
    profile.mkdir(parents=True)
    (profile / "config.toml").write_text(
        f'model_provider = "custom"\n[model_providers.custom]\nbase_url = "http://127.0.0.1:19000/v1"\nrequires_openai_auth = false\n{credential}\n',
        encoding="utf-8",
    )
    bench.metadata("codex", codex_replies({"error": {"code": -32000}}, account={"result": {"account": {"type": "apiKey"}}}))
    [reading] = limits(bench.home, ["codex-a"])
    assert (reading.state, reading.pool, reading.plan) == ("unknown", None, None)


@pytest.mark.parametrize("url_setting", ["", 'base_url = ""', 'base_url = " "', "base_url = 1"], ids=["missing", "empty", "blank", "non-string"])
def test_codex_provider_without_base_url_is_unknown(bench: Bench, url_setting: str) -> None:
    write_settings(bench.home, [ACCOUNTS[1]])
    profile = bench.config("codex-a")
    profile.mkdir(parents=True)
    (profile / "config.toml").write_text(f'model_provider = "custom"\n[model_providers.custom]\n{url_setting}\n', encoding="utf-8")
    bench.metadata("codex", codex_replies({"error": {"code": -32000}}, account={"result": {"account": {"type": "apiKey"}}}))
    [reading] = limits(bench.home, ["codex-a"])
    assert reading.state == "unknown"


@pytest.mark.parametrize(
    ("provider", "override"),
    [
        ("openai", 'base_url = "https://example.test/v1"\nmodel_catalog_url = "https://api.openai.com/v1/models"'),
        ("amazon-bedrock", 'base_url = "https://example.test/v1"'),
        ("amazon-bedrock-runtime", 'base_url = "https://example.test/v1"'),
        ("gcp", 'base_url = "https://example.test/v1"\nproject_id = "example-project"'),
    ],
)
def test_builtin_codex_provider_override_keeps_authenticated_probe(bench: Bench, provider: str, override: str) -> None:
    write_settings(bench.home, [ACCOUNTS[1]])
    profile = bench.config("codex-a")
    profile.mkdir(parents=True)
    (profile / "config.toml").write_text(f'model_provider = "{provider}"\n[model_providers.{provider}]\n{override}\n', encoding="utf-8")
    codex_pool_reply(bench)
    [reading] = limits(bench.home, ["codex-a"])
    assert reading.state == "current"


@pytest.mark.parametrize(("root_provider", "profile_provider", "expected"), [("custom", "openai", "current"), ("openai", "custom", "unlimited")])
def test_active_codex_profile_selects_provider(bench: Bench, root_provider: str, profile_provider: str, expected: str) -> None:
    write_settings(bench.home, [ACCOUNTS[1]])
    agent = Agent.model_validate(ACCOUNTS[1])
    profile = bench.config("codex-a")
    profile.mkdir(parents=True)
    (profile / "config.toml").write_text(
        f"""\
profile = "work"
model_provider = "{root_provider}"
[profiles.work]
model_provider = "{profile_provider}"
[model_providers.custom]
base_url = "http://127.0.0.1:19000/v1"
requires_openai_auth = false
""",
        encoding="utf-8",
    )
    quota = Measurement([LimitRow(window="5h", used="20%")], time.time(), {}, identity=["member@example.test", "plus"], plan="plus")
    reading = check_account(bench.home, agent, guest_probe=lambda _: quota)
    assert reading.state == expected


@pytest.mark.parametrize("profile_settings", ["", 'profile = "work"\n[profiles.work]\nmodel = "model-a"\n'], ids=["root", "profile-fallback"])
def test_vllm_provider_without_openai_auth_flag_is_unlimited(bench: Bench, profile_settings: str) -> None:
    write_settings(bench.home, [ACCOUNTS[1]])
    profile = bench.config("codex-a")
    profile.mkdir(parents=True)
    (profile / "config.toml").write_text(
        f'model_provider = "vllm"\n{profile_settings}[model_providers.vllm]\nbase_url = "http://127.0.0.1:19000/v1"\nwire_api = "responses"\nquery_params = {{}}\n',
        encoding="utf-8",
    )
    assert limits(bench.home, ["codex-a"])[0].state == "unlimited"


@pytest.mark.parametrize(("selected", "flag"), [("unused", "false"), ("custom", "true"), ("custom", '"false"')])
def test_other_codex_profiles_keep_the_subscription_check(bench: Bench, selected: str, flag: str) -> None:
    agent = Agent.model_validate(ACCOUNTS[1])
    write_settings(bench.home, [ACCOUNTS[1]])
    profile = bench.config("codex-a")
    profile.mkdir(parents=True)
    (profile / "config.toml").write_text(
        f'model_provider = "{selected}"\n[model_providers.custom]\nbase_url = "http://127.0.0.1:19000/v1"\nrequires_openai_auth = {flag}\n',
        encoding="utf-8",
    )
    quota = Measurement([LimitRow(window="5h", used="20%")], time.time(), {}, identity=["member@example.test", "plus"], plan="plus")
    reading = check_account(bench.home, agent, guest_probe=lambda _deadline: quota)
    report = account_limits(bench.home, agent, reading)
    assert (report.state, report.rows[0].left, report.pool, report.plan) == ("current", "80%", ["codex-a"], "plus")


def test_foundry_keeps_pay_per_use_with_a_self_hosted_codex_profile(bench: Bench) -> None:
    write_settings(bench.home, [{**ACCOUNTS[1], "provider": FOUNDRY}])
    profile = bench.config("codex-a")
    profile.mkdir(parents=True)
    (profile / "config.toml").write_text(
        'model_provider = "custom"\n[model_providers.custom]\nbase_url = "http://127.0.0.1:19000/v1"\nrequires_openai_auth = false\n',
        encoding="utf-8",
    )
    [report] = limits(bench.home, ["codex-a"])
    assert (report.state, report.rows[0].status, report.pool, report.plan) == ("unknown", "pay per use · current deployment headroom unknown", None, None)
    assert not bench.calls("codex")


@pytest.mark.integration
def test_renamed_account_keeps_subscription_pool(bench: Bench, capsys: pytest.CaptureFixture[str]) -> None:
    write_settings(bench.home, [ACCOUNTS[1], CODEX_MATE])
    codex_pool_reply(bench)
    assert limits(bench.home, ["codex-a", "codex-mate"])[0].pool == ["codex-a", "codex-mate"]
    assert run(["--home", str(bench.home), "account", "rename", "codex-a", "codex-renamed"]) == 0
    capsys.readouterr()
    bench.metadata("codex", codex_replies({"error": {"code": -32000}}))
    assert explicit_limits(bench, capsys, "codex-renamed")["pool"] == ["codex-renamed", "codex-mate"]
