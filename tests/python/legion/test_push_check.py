from pathlib import Path

import pytest
from click.testing import CliRunner, Result

from legion.cli import main
from legion.core._run import run_command


def git(repo: Path, *args: str) -> str:
    result = run_command("git", ["-C", str(repo), *args])
    assert result.exit_code == 0, result.error
    return result.output.strip()


def commit(repo: Path, message: str, *args: str) -> str:
    git(repo, "commit", "--quiet", "--allow-empty", "-m", message, *args)
    return git(repo, "rev-parse", "--short", "HEAD")


@pytest.fixture
def repo(tmp_path: Path) -> Path:
    path = tmp_path / "code repo"
    path.mkdir()
    git(path, "init", "--quiet")
    git(path, "config", "user.name", "Fixture Author")
    git(path, "config", "user.email", "fixture@example.invalid")
    commit(path, "Base commit\n\nGenerated with an example tool")
    git(path, "tag", "base")
    return path


def check(repo: Path, *args: str, base: str = "base") -> Result:
    return CliRunner().invoke(main, ["check", "push", "--repo", str(repo), "--base", base, *args], catch_exceptions=False)


@pytest.mark.integration
def test_push_check_accepts_clean_range(repo: Path, tmp_path: Path) -> None:
    head = commit(repo, "Explain Co-Authored-By: trailers\n\nExamples can mention Generated with in prose.")
    body = tmp_path / "body.md"
    body.write_text("This PR updates our Generated with documentation.\n", encoding="utf-8")

    result = check(repo, "--body", str(body))

    assert result.exit_code == 0, result.output
    assert result.output == "push check: ok\n"
    assert git(repo, "rev-parse", "--short", "HEAD") == head
    assert body.read_text(encoding="utf-8") == "This PR updates our Generated with documentation.\n"


@pytest.mark.integration
def test_member_can_check_push(repo: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    commit(repo, "Member change")
    monkeypatch.setenv("LEGION_TASK", "task.md")

    result = check(repo)

    assert (result.exit_code, result.output) == (0, "push check: ok\n")


@pytest.mark.integration
def test_push_check_reports_all_commit_findings(repo: Path) -> None:
    trailer = commit(repo, "Change one\n\nCo-Authored-By: Example <example@example.invalid>\nco-authored-by: Another <another@example.invalid>")
    footer = commit(repo, "Change two\n\n🤖 Generated with an example tool")
    author = commit(repo, "Change three", "--author", "Foreign Author <foreign@example.invalid>")

    result = check(repo)

    assert result.exit_code == 1, result.output
    lines = result.output.splitlines()
    assert len(lines) == 4, lines
    assert sum(trailer in line and "Co-Authored-By:" in line for line in lines) == 2
    assert any(footer in line and "Generated with" in line for line in lines)
    assert any(author in line and "user.email" in line for line in lines)


@pytest.mark.integration
def test_push_check_reports_pr_body_footer(repo: Path, tmp_path: Path) -> None:
    body = tmp_path / "body.md"
    body.write_text("Summary\n\nGenerated with an example tool\n\n🤖 Generated with another tool\n", encoding="utf-8-sig")

    result = check(repo, "--body", str(body))

    assert result.exit_code == 1, result.output
    assert result.output.splitlines() == [
        "PR body line 3: Generated with footer",
        "PR body line 5: Generated with footer",
    ]


@pytest.mark.integration
@pytest.mark.parametrize("base", ["missing", "--all", "base..HEAD"])
def test_push_check_rejects_invalid_base(repo: Path, base: str) -> None:
    result = check(repo, base=base)

    assert result.exit_code == 1, result.output
    assert "Cannot resolve the base commit" in result.output


@pytest.mark.integration
def test_push_check_requires_configured_email(repo: Path) -> None:
    commit(repo, "Change")
    git(repo, "config", "--unset", "user.email")

    result = check(repo)

    assert result.exit_code == 1, result.output
    assert "Configure user.email" in result.output
