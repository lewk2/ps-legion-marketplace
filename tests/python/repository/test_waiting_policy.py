import ast
import io
import tokenize
from pathlib import Path

TESTS = Path(__file__).resolve().parents[1]


def calls(node: ast.AST, *names: str) -> bool:
    if isinstance(node, ast.Call):
        return ast.unparse(node.func).split(".")[-1] in names
    return False


def checks_exit(node: ast.AST) -> bool:
    match node:
        case ast.UnaryOp(op=ast.Not(), operand=call):
            return calls(call, "pid_exists", "is_running")
        case ast.Compare(left=call, ops=[ast.Is()], comparators=[ast.Constant(value=None)]):
            return calls(call, "process_started_at")
        case ast.Compare(left=call, ops=[ast.IsNot()], comparators=[ast.Constant(value=None)]):
            return calls(call, "poll")
    return False


def violations(source: str, *, helper: bool = False) -> list[tuple[int, str]]:
    tree = ast.parse(source)
    sleeps = {"time.sleep"}
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            sleeps.update(f"{alias.asname}.sleep" for alias in node.names if alias.name == "time" and alias.asname)
        if isinstance(node, ast.ImportFrom) and node.module == "time":
            sleeps.update(alias.asname or alias.name for alias in node.names if alias.name == "sleep")
    exceptions = {
        token.start[0]
        for token in tokenize.generate_tokens(io.StringIO(source).readline)
        if token.type == tokenize.COMMENT and token.string.startswith("# wait-ok:") and token.string.removeprefix("# wait-ok:").strip()
    }
    findings = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Call) and not helper and ast.unparse(node.func) in sleeps:
            message = "use eventually() for waits, or give a fixed-delay reason"
        elif isinstance(node, ast.Assert) and any(checks_exit(part) for part in ast.walk(node.test)):
            message = "wait for process exit, or explain why the process cannot still be running"
        else:
            continue
        if node.lineno not in exceptions:
            findings.append((node.lineno, message))
    return sorted(findings)


def test_python_tests_wait_for_conditions() -> None:
    findings = [
        f"{path.relative_to(TESTS).as_posix()}:{line}: {message}"
        for path in sorted(TESTS.rglob("*.py"))
        for line, message in violations(path.read_text(encoding="utf-8"), helper=path == TESTS / "legion/waiting.py")
    ]
    assert not findings, "\n" + "\n".join(findings)


def test_waiting_rule_distinguishes_observations_from_test_stimuli() -> None:
    source = """\
time.sleep(1)
time.sleep(1)  # wait-ok:
time.sleep(1)  # wait-ok: simulate a slow response
script = 'time.sleep(60)'
assert process_started_at(pid) is None
assert not psutil.pid_exists(pid)
assert not child.is_running() or child.status() == zombie
assert all(child.poll() is not None for child in children)
assert child.poll() is None
assert not pid_exists(pid)  # wait-ok: checked after child.wait()
eventually(lambda: process_started_at(pid) is None, 'child exit')
from time import sleep as pause
pause(1)
import time as clock
clock.sleep(1)
assert not pid_exists(pid), '# wait-ok: this is an assertion message'
"""
    assert [line for line, _ in violations(source)] == [1, 2, 5, 6, 7, 8, 13, 15, 16]
    assert not violations("time.sleep(0.05)", helper=True)
