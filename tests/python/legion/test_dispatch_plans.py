# Plan scripts of the tool skills: request JSON in, argument list out.

import json
import os
import subprocess
import sys
from pathlib import (
    Path,
    PurePath,
    PurePosixPath,
    PureWindowsPath,
)
from typing import Any
from uuid import UUID

import pytest

from legion.services.runs._entry import run_layout

pytestmark = pytest.mark.integration

SKILLS = Path(__file__).resolve().parents[3] / "plugins" / "legion" / "skills"
SENTINEL = "LEGION_PLAN_PARENT_SENTINEL"


def refused_read(report: object) -> str:
    return f" If a read is refused, name the refused path in the report at {report}."


def run_plan(tool: str, request: object, raw: str | None = None) -> subprocess.CompletedProcess[str]:
    environment = {**os.environ, SENTINEL: "leaked"}
    return subprocess.run(
        [sys.executable, "-I", str(SKILLS / f"legion-{tool}" / "plan.py")],
        input=raw if raw is not None else json.dumps(request),
        check=False,
        capture_output=True,
        text=True,
        encoding="utf-8",
        env=environment,
        timeout=30,
    )


def plan(tool: str, **overrides: str | None) -> dict[str, Any]:
    request = {
        "brief": "/w/.legion/temp/brief.md",
        "report": "/w/.legion/temp/report.md",
        "worktree": "/w",
        "run": "/w/.legion/temp",
        "model": None,
        "resume": None,
    }
    request.update(overrides)
    result = run_plan(tool, request)
    assert result.returncode == 0, result.stderr
    assert result.stderr == ""
    return json.loads(result.stdout)


CLAUDE_TAIL = [
    "--permission-mode",
    "bypassPermissions",
    "--strict-mcp-config",
    "--output-format",
    "stream-json",
    "--verbose",
]


def test_claude_new_run():
    assert plan("claude") == {
        "args": ["-p", *CLAUDE_TAIL],
        "stdin": "brief",
        "fallback": "/w/.legion/temp/report.md.stdout.md",
    }


def test_claude_model_and_resume():
    result = plan("claude", model="sonnet", resume="s-1")
    assert result["args"] == ["-p", "--model", "sonnet", *CLAUDE_TAIL, "--resume", "s-1"]


def test_codex_new_run():
    assert plan("codex") == {
        "args": [
            "exec",
            "--dangerously-bypass-approvals-and-sandbox",
            "-C",
            "/w",
            "-o",
            "/w/.legion/temp/report.md.last.md",
            "-",
        ],
        "stdin": "brief",
        "fallback": "/w/.legion/temp/report.md.last.md",
    }


def test_codex_model_and_resume():
    result = plan("codex", model="gpt-x", resume="s-1")
    assert result["args"] == [
        "exec",
        "resume",
        "-m",
        "gpt-x",
        "--dangerously-bypass-approvals-and-sandbox",
        "-o",
        "/w/.legion/temp/report.md.last.md",
        "s-1",
        "-",
    ]
    assert plan("codex", model="gpt-x")["args"][:3] == ["exec", "-m", "gpt-x"]


@pytest.mark.parametrize("attached", [False, True])
def test_agy_literal_grants(tmp_path: Path, attached: bool) -> None:
    layout = run_layout(tmp_path / "review files ü", "a" * 32)
    brief, repo = str(layout.brief), str(layout.repo)
    paths = {"brief": brief, "worktree": repo, "report": str(layout.report), "run": str(layout.directory)}
    grants = [f"read_file({brief})", f"read_file({repo})"]
    if attached:
        paths["inbox"] = str(layout.inbox)
        grants.append(f"read_file({layout.inbox})")
    result = plan("agy", mode="review", model="gemini-4-carbon-low" if attached else None, **paths)
    args = result["args"]
    assert result == {"args": args, "stdin": "none", "fallback": str(layout.report)}
    assert args[:8] == [
        "-p",
        f"Read {brief} and review {repo} as instructed. Return only the Markdown report.",
        "--output-format",
        "json",
        "--disable-slash-commands",
        "--print-timeout",
        "30m",
        "--settings",
    ]
    assert args[9:] == (["--model", "gemini-4-carbon-low"] if attached else [])
    assert json.loads(args[8]) == {
        "agentMode": "",
        "toolPermission": "request-review",
        "modelProvider": "",
        "useG1Credits": False,
        "allowNonWorkspaceAccess": False,
        "permissions": {"allow": grants, "ask": [], "deny": ["write_file(*)", "command(*)", "mcp(*)", "read_url(*)", "execute_url(*)"]},
    }


@pytest.mark.parametrize("bad", ["*", "a?b", "[ab]", "{a,b}", "a)b", "a(b", "a\nb", "..", "relative"])
def test_agy_refuses_ambiguous_grants(tmp_path: Path, bad: str) -> None:
    root = Path(bad) if bad == "relative" else tmp_path / bad
    data = {"mode": "review", "run": str(root), "brief": str(root / "brief.md"), "worktree": str(root / "repo"), "report": str(root / "out/report.md"), "model": None, "resume": None}
    result = run_plan("agy", data)
    assert result.returncode
    assert not result.stdout
    assert "literal" in result.stderr


def test_copilot_new_run_and_resume():
    words = "Read and follow the task in /w/.legion/temp/brief.md." + refused_read("/w/.legion/temp/report.md")
    tail = ["-p", words, "-s", "--allow-all-tools", "--deny-tool=shell(git push)", "--add-dir=/w/.legion/temp"]
    fresh = plan("copilot")
    session = fresh["session"]
    assert UUID(session).version == 4
    assert plan("copilot")["session"] != session
    assert fresh == {
        "args": [f"--session-id={session}", *tail],
        "stdin": "none",
        "fallback": "/w/.legion/temp/report.md.stdout.md",
        "session": session,
    }
    reopened = plan("copilot", model="m", resume=session)
    assert reopened["args"] == [f"--resume={session}", "--model", "m", *tail]
    assert reopened["session"] == session


@pytest.mark.parametrize("tool", ["claude", "codex", "copilot"])
@pytest.mark.parametrize("model", [None, "m-1"])
@pytest.mark.parametrize("resume", [None, "s-1"])
def test_every_model_and_resume_combination_plans_once_with_both_values_used(tool, model, resume):
    args = plan(tool, model=model, resume=resume)["args"]
    assert (model in args) == (model is not None)
    assert (resume is not None and any(resume in argument for argument in args)) == (resume is not None)
    assert args.count("m-1") == (1 if model else 0)


@pytest.mark.parametrize("tool", ["claude", "codex", "copilot"])
def test_awkward_values_stay_one_argument(tool):
    folder = "/w x/a&b;c/ünï"
    model = "m\"o 'd;el"
    result = plan(
        tool,
        brief=f"{folder}/brief file.md",
        report=f"{folder}/report file.md",
        worktree=folder,
        run=folder,
        model=model,
        resume="s &1",
    )
    assert model in result["args"]
    assert result["fallback"].startswith(f"{folder}/report file.md.")
    assert SENTINEL not in json.dumps(result)
    if tool == "copilot":
        assert f"Read and follow the task in {folder}/brief file.md." + refused_read(f"{folder}/report file.md") in result["args"]
        assert f"--add-dir={folder}" in result["args"]
    if tool == "codex":
        assert "s &1" in result["args"]


@pytest.mark.parametrize("tool", ["claude", "codex", "copilot"])
@pytest.mark.parametrize(
    "raw",
    [
        "not json",
        "[]",
        "{}",
        json.dumps({"brief": "/b", "report": "/r", "worktree": "/w", "run": "/", "model": 5, "resume": None}),
        json.dumps({"brief": "/b", "report": "/r", "worktree": "/w", "run": "/", "model": "", "resume": None}),
        json.dumps({"brief": "/b", "report": "/r", "worktree": "/w", "run": "/"}),
        json.dumps({"brief": "/b", "report": "/r", "worktree": "/w", "run": "/", "model": None}),
        json.dumps({"brief": "/b", "report": "/r", "worktree": "/w", "run": "/", "resume": None}),
    ],
)
def test_bad_input_exits_with_one_stderr_line(tool, raw):
    result = run_plan(tool, None, raw=raw)
    assert result.returncode != 0
    assert result.stdout == ""
    assert len(result.stderr.strip().splitlines()) == 1


def test_codex_new_run_keeps_awkward_worktree_as_one_argument():
    folder = "/w x/a&b;c/ünï"
    assert folder in plan("codex", worktree=folder)["args"]


@pytest.mark.parametrize("base", [PureWindowsPath("D:/Worker Home/runs"), PurePosixPath("/work/runs")])
def test_plan_uses_destination_path_flavor_for_arguments_and_fallback(base: PurePath) -> None:
    token = "a" * 32
    root = base / token
    layout = run_layout(base, token)
    paths = {"brief": str(layout.brief), "report": str(layout.report), "worktree": str(layout.repo), "run": str(layout.directory)}
    codex = plan("codex", **paths)
    assert codex["args"][3] == str(root / "repo")
    assert codex["fallback"] == str(root / "out" / "report.md.last.md")
    copilot = plan("copilot", **paths)
    assert f"Read and follow the task in {root / 'brief.md'}." + refused_read(layout.report) in copilot["args"]
    assert f"--add-dir={root}" in copilot["args"]
    assert copilot["fallback"] == str(root / "out" / "report.md.stdout.md")


def test_copilot_needs_the_run_folder_and_other_plans_ignore_it() -> None:
    request = {"brief": "/b", "report": "/r", "worktree": "/w", "model": None, "resume": None}
    assert run_plan("copilot", request).returncode != 0
    assert run_plan("claude", request).returncode == 0
    assert run_plan("codex", request).returncode == 0
    assert all("/run" not in " ".join(plan(tool, run="/run")["args"]) for tool in ("claude", "codex"))
