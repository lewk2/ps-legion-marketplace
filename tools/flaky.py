"""Find flaky tests in GitHub Actions JUnit artifacts."""

import argparse
import json
import re
import subprocess
import sys
import tempfile
from collections import defaultdict
from concurrent.futures import ThreadPoolExecutor
from itertools import combinations
from pathlib import Path
from typing import NamedTuple
from xml.etree import ElementTree as ET
from zipfile import BadZipFile, ZipFile

TEMP = Path(__file__).resolve().parents[1] / ".legion/temp/flaky"
ARTIFACT_PREFIXES = {"integration.yml": ("integration-", "process-"), "tests.yml": ("python-",), "stress.yml": ("stress-",)}


class Run(NamedTuple):
    id: int
    sha: str
    url: str
    pull_request: int | None
    main: bool


class Result(NamedTuple):
    test_id: str
    system: str
    run: Run
    artifact_id: int
    timestamp: str
    failure: str | None


class GhError(Exception):
    pass


def gh(*args: str) -> bytes:
    command = ["gh", *args]
    result = subprocess.run(command, capture_output=True, check=False, timeout=90)  # noqa: S603 - Execute gh with separate arguments.
    if result.returncode:
        raise GhError(result.stderr.decode("utf-8", errors="replace").strip() or f"gh exited {result.returncode}")
    return result.stdout


def since_date(repo: str, since: str) -> str:
    """Return the ISO date a --since value starts at: a date as typed, a commit as its commit date."""
    if re.fullmatch(r"\d{4}-\d{2}-\d{2}.*", since):
        return since
    return json.loads(gh("api", f"{repo}/commits/{since}"))["commit"]["committer"]["date"]


def completed_runs(repo: str, workflow: str, limit: int, main: str, since: str = "") -> list[Run]:
    runs = []
    page_size = min(limit, 100)
    for page in range(1, (limit + page_size - 1) // page_size + 1):
        endpoint = f"{repo}/actions/workflows/{workflow}/runs?status=completed&per_page={page_size}&page={page}"
        batch = json.loads(gh("api", endpoint))["workflow_runs"]
        for row in batch[: limit - len(runs)]:
            if row["created_at"] < since:
                continue
            prs = [pr["number"] for pr in row["pull_requests"] if pr["head"]["sha"] == row["head_sha"]]
            pr = prs[0] if row["event"] in {"pull_request", "workflow_dispatch"} and len(prs) == 1 else None
            on_main = row["head_branch"] == main and row["event"] in {"push", "schedule", "workflow_dispatch"}
            runs.append(Run(row["id"], row["head_sha"], row["html_url"], pr, on_main))
        if len(batch) < page_size:
            break
    return runs


def junit_cases(archive: Path, system: str) -> dict[str, str | None] | None:
    cases = None
    with ZipFile(archive) as zipped:
        for member in sorted(zipped.namelist()):
            if not member.lower().endswith(".xml"):
                continue
            tree = ET.fromstring(zipped.read(member))  # noqa: S314 - GitHub Actions JUnit XML, with no external entities.
            if tree.tag not in {"testsuites", "testsuite"}:
                continue
            if cases is None:
                cases = {}
            for case in tree.iter("testcase"):
                name = case.get("name")
                if not name:
                    continue
                failure = case.find("failure")
                if failure is None:
                    failure = case.find("error")
                if failure is None and case.find("skipped") is not None:
                    continue
                classname = case.get("classname", "")
                # The installed-client harness puts the OS in the JUnit class.
                if system.startswith("integration-") and classname.startswith("integration."):
                    classname = "integration"
                test_id = f"{classname}::{name}" if classname else name
                if failure is None:
                    cases.setdefault(test_id, None)
                else:
                    details = (failure.get("message") or failure.text or "").strip()
                    cases[test_id] = details.splitlines()[0].strip() if details else ""
    return cases


def scan_run(repo: str, workflow: str, run: Run, folder: Path) -> tuple[list[Result], int, int, int]:
    results = []
    expired = 0
    errors = 0
    reports = 0
    endpoint = f"{repo}/actions/runs/{run.id}/artifacts?per_page=100"
    try:
        pages = json.loads(gh("api", endpoint, "--paginate", "--slurp"))
    except (OSError, subprocess.SubprocessError, ValueError, GhError) as error:
        print(f"{run.url}: {error}", file=sys.stderr, flush=True)
        return [], 0, 0, 1
    for page in pages:
        for artifact in page["artifacts"]:
            system = artifact["name"]
            if not system.startswith(ARTIFACT_PREFIXES[workflow]) or system == "integration-bench":
                continue
            if artifact["expired"]:
                expired += 1
                continue
            artifact_id = artifact["id"]
            try:
                archive = folder / f"{artifact_id}.zip"
                archive.write_bytes(gh("api", f"{repo}/actions/artifacts/{artifact_id}/zip"))
                cases = junit_cases(archive, system)
            except (OSError, subprocess.SubprocessError, ValueError, KeyError, RuntimeError, BadZipFile, ET.ParseError, GhError) as error:
                print(f"{run.url} {system} ({artifact_id}): {error}", file=sys.stderr, flush=True)
                errors += 1
                continue
            if cases is not None:
                reports += 1
                results.extend(Result(test_id, system, run, artifact_id, artifact["created_at"], message) for test_id, message in cases.items())
    return results, reports, expired, errors


def is_flaky(passes: list[Result], failures: list[Result]) -> bool:
    passing_artifacts: dict[str, set[int]] = defaultdict(set)
    for result in passes:
        passing_artifacts[result.run.sha].add(result.artifact_id)
    for result in failures:
        if result.run.sha and passing_artifacts[result.run.sha] - {result.artifact_id}:
            return True

    if any(result.run.main for result in passes):
        pr_failures = [(result.run.pull_request, result.run.sha) for result in failures if result.run.pull_request is not None and result.run.sha]
        return any(pr != other_pr and sha != other_sha for (pr, sha), (other_pr, other_sha) in combinations(pr_failures, 2))
    return False


def summarize(results: list[Result]) -> list[dict]:
    tests: dict[str, dict[str, list[Result]]] = defaultdict(lambda: defaultdict(list))
    for result in results:
        tests[result.test_id][result.system].append(result)
    rows = []
    for test_id, systems in tests.items():
        failures = [result for samples in systems.values() for result in samples if result.failure is not None]
        if not failures:
            continue
        last = max(failures, key=lambda result: (result.timestamp, result.artifact_id))
        by_system = {}
        flaky = False
        for system, samples in sorted(systems.items()):
            passes = [result for result in samples if result.failure is None]
            failed = [result for result in samples if result.failure is not None]
            by_system[system] = {"passes": len(passes), "failures": len(failed)}
            flaky |= is_flaky(passes, failed)
        rows.append(
            {
                "test_id": test_id,
                "status": "FLAKY" if flaky else "ONCE" if len(failures) == 1 else "FAILED",
                "failures": len(failures),
                "runs": sum(len(samples) for samples in systems.values()),
                "systems": by_system,
                "last_failure_url": last.run.url,
                "message": last.failure,
            }
        )
    return sorted(rows, key=lambda row: (-row["failures"], row["test_id"]))


def print_table(rows: list[dict]) -> None:
    print("Status | Test ID | Systems (fails/runs) | Fails/runs | Last failure run | First line")
    print("-------|---------|---------------------|------------|------------------|-----------")
    for row in rows:
        systems = ", ".join(f"{name} {counts['failures']}/{counts['failures'] + counts['passes']}" for name, counts in row["systems"].items())
        fields = [row["status"], row["test_id"], systems, f"{row['failures']}/{row['runs']}", row["last_failure_url"], row["message"] or ""]
        print(" | ".join(field.replace("\n", " ").replace("\r", " ").replace("|", r"\|") for field in fields))


def scan_workflow(repo: str, workflow: str, runs: list[Run], folder: Path) -> tuple[list[Result], dict[str, int]]:
    results = []
    coverage = {"runs": len(runs), "runs_with_junit": 0, "artifacts_with_junit": 0, "expired_artifacts": 0, "errors": 0}
    print(f"Downloading {workflow} JUnit from {len(runs)} completed runs", file=sys.stderr, flush=True)
    with ThreadPoolExecutor(max_workers=8) as pool:
        scans = pool.map(lambda run: scan_run(repo, workflow, run, folder), runs)
        for index, (samples, reports, expired, errors) in enumerate(scans, 1):
            results.extend(samples)
            coverage["runs_with_junit"] += int(reports > 0)
            coverage["artifacts_with_junit"] += reports
            coverage["expired_artifacts"] += expired
            coverage["errors"] += errors
            if index % 10 == 0 or index == len(runs):
                print(f"  {workflow}: checked {index}/{len(runs)} runs", file=sys.stderr, flush=True)
    return results, coverage


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--limit", type=int, default=100, help="completed runs per workflow (default: 100)")
    parser.add_argument("--repo", help="GitHub repository, e.g. OWNER/REPO (default: current checkout)")
    parser.add_argument("--integration-only", action="store_true", help="omit the unit tests workflow")
    parser.add_argument("--workflow", choices=list(ARTIFACT_PREFIXES), help="scan only this workflow, e.g. stress.yml")
    parser.add_argument("--since", help="count only runs created on or after this commit SHA's date or this date (YYYY-MM-DD)")
    parser.add_argument("--json", action="store_true", help="write JSON to stdout and progress to stderr")
    args = parser.parse_args(argv)
    if args.limit < 1:
        parser.error("--limit must be positive")

    try:
        repo_args = [args.repo] if args.repo else []
        repository = json.loads(gh("repo", "view", *repo_args, "--json", "nameWithOwner,defaultBranchRef"))
        repo = f"repos/{repository['nameWithOwner']}"
        default_branch = repository["defaultBranchRef"]["name"]
        TEMP.mkdir(parents=True, exist_ok=True)
        folder = Path(tempfile.mkdtemp(prefix="scan-", dir=TEMP))
        since = since_date(repo, args.since) if args.since else ""
        results = []
        workflows = {}
        # The stress workflow is scanned only on request: it runs on demand, not on every change.
        names = [args.workflow] if args.workflow else ["integration.yml"] if args.integration_only else ["integration.yml", "tests.yml"]
        for workflow in names:
            runs = completed_runs(repo, workflow, args.limit, default_branch, since)
            samples, coverage = scan_workflow(repo, workflow, runs, folder)
            results.extend(samples)
            workflows[workflow] = coverage
    except (OSError, subprocess.SubprocessError, ValueError, GhError) as error:
        print(f"Scan failed: {error}", file=sys.stderr)
        return 1

    rows = summarize(results)
    if args.json:
        print(json.dumps({"workflows": workflows, "tests": rows}, indent=2))
    else:
        print_table(rows)
    parsed = sum(counts["runs_with_junit"] for counts in workflows.values())
    listed = sum(counts["runs"] for counts in workflows.values())
    expired = sum(counts["expired_artifacts"] for counts in workflows.values())
    errors = sum(counts["errors"] for counts in workflows.values())
    flaky = sum(row["status"] == "FLAKY" for row in rows)
    if not rows and parsed:
        print(f"Result: zero failures, JUnit in {parsed}/{listed} runs, {expired} expired artifacts, {errors} errors.", file=sys.stderr)
        return int(errors > 0)
    print(f"Result: {len(rows)} tests failed ({flaky} flaky), JUnit in {parsed}/{listed} runs, {expired} expired artifacts, {errors} errors.", file=sys.stderr)
    return int(errors > 0)


if __name__ == "__main__":
    sys.exit(main())
