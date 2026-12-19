import io
import json
import subprocess
from importlib.util import module_from_spec, spec_from_file_location
from pathlib import Path
from types import ModuleType
from zipfile import ZipFile

import pytest


@pytest.fixture
def finder() -> ModuleType:
    path = Path(__file__).resolve().parents[3] / "tools/flaky.py"
    spec = spec_from_file_location("flaky", path)
    assert spec is not None
    assert spec.loader is not None
    module = module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class GitHub:
    def __init__(self, monkeypatch: pytest.MonkeyPatch, finder: ModuleType, tmp_path: Path) -> None:
        self.runs: dict[str, list[dict]] = {"integration.yml": [], "tests.yml": [], "stress.yml": []}
        self.commit_dates: dict[str, str] = {}
        self.artifacts: dict[int, list[dict]] = {}
        self.archives: dict[int, bytes] = {}
        self.requests: list[str] = []
        monkeypatch.setattr(finder, "TEMP", tmp_path)
        monkeypatch.setattr(finder.subprocess, "run", self.call)

    def add_run(self, run_id: int, sha: str, branch: str = "main", pr: int | None = None, workflow: str = "integration.yml", event: str | None = None, created: str = "2026-01-01T00:00:00Z") -> None:
        self.runs[workflow].insert(
            0,
            {
                "id": run_id,
                "head_sha": sha,
                "head_branch": branch,
                "event": event or ("pull_request" if pr else "push"),
                "pull_requests": [{"number": pr, "head": {"sha": sha}}] if pr else [],
                "html_url": f"https://example.test/runs/{run_id}",
                "created_at": created,
            },
        )

    def add_xml(self, run_id: int, name: str, xml: str, *, expired: bool = False) -> None:
        artifact_id = len(self.archives) + 1
        self.artifacts.setdefault(run_id, []).append(
            {"id": artifact_id, "name": name, "expired": expired, "created_at": f"2026-01-{run_id:02}T12:{artifact_id:02}:00Z"},
        )
        archive = io.BytesIO()
        with ZipFile(archive, "w") as zipped:
            zipped.writestr("nested/junit.xml", xml)
        self.archives[artifact_id] = archive.getvalue()

    def call(self, command: list[str], **kwargs: object) -> subprocess.CompletedProcess[bytes]:
        assert kwargs["capture_output"] is True
        if command[1:3] == ["repo", "view"]:
            return subprocess.CompletedProcess(command, 0, b'{"nameWithOwner":"o/r","defaultBranchRef":{"name":"main"}}', b"")
        assert command[:2] == ["gh", "api"]
        endpoint = command[2]
        self.requests.append(endpoint)
        parts = endpoint.split("/")
        if parts[3] == "commits":
            data = {"commit": {"committer": {"date": self.commit_dates[parts[4]]}}}
        elif parts[4] == "workflows":
            data = {"workflow_runs": self.runs[parts[5]]}
        elif parts[4] == "runs":
            data = [{"artifacts": self.artifacts.get(int(parts[5]), [])}]
        else:
            return subprocess.CompletedProcess(command, 0, self.archives[int(parts[5])], b"")
        return subprocess.CompletedProcess(command, 0, json.dumps(data).encode(), b"")


def test_same_sha_rerun_and_cross_system_counts(finder: ModuleType, monkeypatch: pytest.MonkeyPatch, tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    github = GitHub(monkeypatch, finder, tmp_path)
    github.add_run(1, "same")
    github.add_run(2, "other")
    github.add_xml(1, "integration-Windows", '<testsuite><testcase classname="integration.windows" name="setup"><failure message="first&#10;details"/></testcase></testsuite>')
    github.add_xml(1, "integration-Windows", '<testsuite><testcase classname="integration.windows" name="setup"/></testsuite>')
    github.add_xml(
        2,
        "integration-Linux",
        '<testsuites><testsuite><testcase classname="integration.linux" name="setup"/>'
        '<testcase time="0.01"/>'
        '<testcase name="once"><error>first line\ntrace</error></testcase><testcase name="once"><skipped/></testcase></testsuite></testsuites>',
    )
    github.add_xml(2, "process-Linux-all", "<broken", expired=True)
    github.add_run(3, "missing")

    assert finder.main(["--integration-only", "--json"]) == 0
    output = capsys.readouterr()
    result = json.loads(output.out)
    assert "Downloading" in output.err
    assert result["workflows"]["integration.yml"] == {"runs": 3, "runs_with_junit": 2, "artifacts_with_junit": 3, "expired_artifacts": 1, "errors": 0}
    assert result["tests"] == [
        {
            "test_id": "integration::setup",
            "status": "FLAKY",
            "failures": 1,
            "runs": 3,
            "systems": {"integration-Linux": {"passes": 1, "failures": 0}, "integration-Windows": {"passes": 1, "failures": 1}},
            "last_failure_url": "https://example.test/runs/1",
            "message": "first",
        },
        {
            "test_id": "once",
            "status": "ONCE",
            "failures": 1,
            "runs": 1,
            "systems": {"integration-Linux": {"passes": 0, "failures": 1}},
            "last_failure_url": "https://example.test/runs/2",
            "message": "first line",
        },
    ]
    assert not any("/tests.yml/" in request for request in github.requests)
    assert list(tmp_path.rglob("*.zip"))


def test_unrelated_prs_need_distinct_sha_and_a_main_pass_on_the_same_system(finder: ModuleType, monkeypatch: pytest.MonkeyPatch, tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    github = GitHub(monkeypatch, finder, tmp_path)
    github.add_run(5, "main", event="workflow_dispatch")
    github.add_xml(5, "process-Windows-rest", '<testsuite><testcase name="dispatch_flake"/></testsuite>')
    for run_id in (6, 7):
        github.add_run(run_id, f"sha-{run_id}", f"branch-{run_id}", run_id, event="workflow_dispatch")
        github.add_xml(run_id, "process-Windows-rest", '<testsuite><testcase name="dispatch_flake"><failure/></testcase></testsuite>')
    github.add_run(1, "main", workflow="tests.yml")
    github.add_xml(1, "python-Windows", '<testsuite><testcase classname="mod" name="flake"/><testcase classname="mod" name="same_pr"/></testsuite>')
    github.add_xml(1, "python-Linux", '<testsuite><testcase classname="mod" name="different_os"/></testsuite>')
    for run_id, pr in [(2, 12), (3, 12), (4, 13)]:
        github.add_run(run_id, f"sha-{run_id}", f"branch-{run_id}", pr, "tests.yml")
        cases = "".join(f'<testcase classname="mod" name="{name}"><failure message="failure {run_id}"/></testcase>' for name in ("flake", "different_os"))
        if pr == 12:
            cases += '<testcase classname="mod" name="same_pr"><failure message="a consistent failure"/></testcase>'
        github.add_xml(run_id, "python-Windows", f"<testsuite>{cases}</testsuite>")

    assert finder.main(["--limit", "4"]) == 0
    output = capsys.readouterr()
    assert "per_page=4" in github.requests[0]
    assert "FLAKY | mod::flake" in output.out
    assert "failure 4" in output.out
    assert "https://example.test/runs/4" in output.out
    assert "FLAKY | dispatch_flake" in output.out
    for test_id in ("mod::same_pr", "mod::different_os"):
        line = next(line for line in output.out.splitlines() if test_id in line)
        assert "FAILED" in line


def test_invalid_junit_is_reported_without_discarding_good_results(finder: ModuleType, monkeypatch: pytest.MonkeyPatch, tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    github = GitHub(monkeypatch, finder, tmp_path)
    github.add_run(1, "main")
    github.add_xml(1, "process-Windows-rest", "<broken")
    github.add_xml(1, "process-Linux-all", '<testsuite><testcase name="failed"><failure/></testcase></testsuite>')

    assert finder.main(["--json"]) == 1
    output = capsys.readouterr()
    result = json.loads(output.out)
    assert result["tests"][0]["test_id"] == "failed"
    assert result["workflows"]["integration.yml"]["errors"] == 1
    assert "process-Windows-rest" in output.err


def test_since_counts_only_runs_from_a_date_or_a_commit(finder: ModuleType, monkeypatch: pytest.MonkeyPatch, tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    github = GitHub(monkeypatch, finder, tmp_path)
    github.commit_dates["fix"] = "2026-03-01T00:00:00Z"
    github.add_run(1, "old", workflow="stress.yml", event="workflow_dispatch", created="2026-02-01T00:00:00Z")
    github.add_xml(1, "stress-Linux", '<testsuite><testcase name="old_failure"><failure/></testcase></testsuite>')
    github.add_run(2, "fix", workflow="stress.yml", event="workflow_dispatch", created="2026-03-02T00:00:00Z")
    github.add_xml(2, "stress-Linux", '<testsuite><testcase name="old_failure"/></testsuite>')

    for since in ("fix", "2026-03-01"):
        assert finder.main(["--workflow", "stress.yml", "--since", since]) == 0
        output = capsys.readouterr()
        assert "old_failure" not in output.out
        assert "Result: zero failures, JUnit in 1/1 runs" in output.err

    assert finder.main(["--workflow", "stress.yml"]) == 0
    assert "old_failure" in capsys.readouterr().out


def test_stress_failure_is_reported_and_no_junit_is_not_called_clean(finder: ModuleType, monkeypatch: pytest.MonkeyPatch, tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    github = GitHub(monkeypatch, finder, tmp_path)
    github.add_run(1, "main", workflow="stress.yml", event="workflow_dispatch")
    assert finder.main(["--workflow", "stress.yml"]) == 0
    assert "zero failures" not in capsys.readouterr().err

    github.add_xml(1, "stress-Windows", '<testsuite><testcase name="slow"><failure message="boom"/></testcase></testsuite>')
    assert finder.main(["--workflow", "stress.yml"]) == 0
    output = capsys.readouterr()
    assert "slow" in output.out
    assert "Result: 1 tests failed" in output.err
