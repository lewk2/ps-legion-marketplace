import ctypes
import errno
import io
import json
import os
import subprocess
import sys
import time
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock

import pytest
from process_ready import timeout_after_ready

from legion.core import _run
from legion.core._process import process_started_at
from legion.core._run import run_command
from waiting import eventually

PYTHON = sys.executable

# The grandchild publishes its pid; a reader that sees the file sees all of it.
PUBLISH_PID = "import os, sys; from pathlib import Path; part = Path(sys.argv[1] + '.part'); part.write_text(str(os.getpid())); part.replace(sys.argv[1])"
GRANDCHILD = PUBLISH_PID + "; import time; time.sleep(60)"

# The child starts a grandchild that records its pid, then both sleep far past the timeout.
TREE = f"""
import subprocess, sys, time
from pathlib import Path
subprocess.Popen([sys.executable, "-c", {GRANDCHILD!r}, sys.argv[1]])
while not Path(sys.argv[1]).is_file():
    time.sleep(0.05)
print("tree started", flush=True)
Path(sys.argv[1] + ".ready").touch()
time.sleep(60)
"""


# The child starts a grandchild that holds both pipes, then exits at once.
QUICK_PARENT = f"""
import subprocess, sys
subprocess.Popen([sys.executable, "-c", {GRANDCHILD!r}, sys.argv[1]])
"""


def wait_until_gone(pid: int) -> None:
    eventually(lambda: process_started_at(pid) is None, f"process {pid} to exit", timeout=10)


def read_pid(marker: Path) -> int:
    eventually(marker.is_file, f"PID marker {marker.name}")
    return int(marker.read_text(encoding="utf-8"))


def test_bootstrap_path_stays_with_the_installer(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("LEGION_BOOTSTRAP_PATH", "original")
    assert "LEGION_BOOTSTRAP_PATH" not in _run.launch_environment()
    assert "LEGION_BOOTSTRAP_PATH" not in _run.tool_environment(os.environ, None)
    assert os.environ["LEGION_BOOTSTRAP_PATH"] == "original"


@pytest.mark.integration
def test_success_captures_both_streams_with_closed_stdin_and_literal_arguments(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("LEGION_BOOTSTRAP_PATH", "original")
    monkeypatch.setenv("PYTHONIOENCODING", "utf-8")
    code = "import os, sys; print(repr(sys.stdin.read())); print(sys.argv[1:]); print('LEGION_BOOTSTRAP_PATH' in os.environ); print('err', file=sys.stderr)"
    arguments = ["two words", 'say "hi"', "", "out ✓"]
    result = run_command(PYTHON, ["-c", code, *arguments], timeout=30)
    assert (result.exit_code, result.timed_out) == (0, False)
    assert result.output.splitlines() == ["''", str(arguments), "False"]
    assert result.error.strip() == "err"


@pytest.mark.integration
def test_foreground_output_is_relayed_and_the_exit_code_is_returned(capfd: pytest.CaptureFixture[str]) -> None:
    code = "import sys; sys.stdout.buffer.write('out … ✔ →'.encode('utf-8')); print('err', file=sys.stderr); raise SystemExit(7)"
    assert _run.run_foreground(PYTHON, ["-c", code]) == 7
    output = capfd.readouterr()
    assert output.out.strip() == "out … ✔ →"
    assert output.err.strip() == "err"


def test_non_zero_exit_code_is_returned(monkeypatch: pytest.MonkeyPatch) -> None:
    process, _ = fake_process(monkeypatch)
    process.returncode = 7
    process.communicate.return_value = (b"", b"")
    result = run_command("fake", [], timeout=30)
    assert (result.exit_code, result.timed_out) == (7, False)


@pytest.mark.integration
def test_timeout_kills_the_whole_tree(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    marker = tmp_path / "grandchild.pid"
    ready = timeout_after_ready(monkeypatch, Path(f"{marker}.ready"))
    result = run_command(PYTHON, ["-c", TREE, str(marker)], timeout=0.2)
    assert time.monotonic() - ready[0] < 30
    assert (result.exit_code, result.timed_out) == (-1, True)
    assert "tree started" in result.output
    wait_until_gone(int(marker.read_text(encoding="utf-8")))


# Hand-built: macOS answers EPERM for a group of only zombies when the exit races the timeout.
@pytest.mark.parametrize("leader_exited", [True, False])
def test_group_permission_error_keeps_timeout_only_for_an_exited_group(monkeypatch: pytest.MonkeyPatch, leader_exited: bool) -> None:
    process = Mock(spec=subprocess.Popen, pid=101, returncode=-9)
    process.communicate.side_effect = [subprocess.TimeoutExpired("fake", 0), (b"started\n", b"")]
    if not leader_exited:
        process.wait.side_effect = subprocess.TimeoutExpired("fake", 5)
    denied = PermissionError(errno.EPERM, "Operation not permitted")
    monkeypatch.setattr(_run, "sys", SimpleNamespace(platform="darwin"))
    monkeypatch.setattr(_run, "signal", SimpleNamespace(SIGKILL=9))
    monkeypatch.setattr(subprocess, "Popen", Mock(return_value=process))
    monkeypatch.setattr(os, "killpg", Mock(side_effect=[denied, ProcessLookupError()] if leader_exited else denied), raising=False)
    if leader_exited:
        result = run_command("fake", [], timeout=0)
        assert (result.exit_code, result.timed_out, result.output) == (-1, True, "started\n")
    else:
        with pytest.raises(PermissionError):
            run_command("fake", [], timeout=0)


@pytest.mark.parametrize("group", ["exiting", "live-leader", "live-descendant"])
def test_bounded_command_checks_whether_a_denied_group_has_exited(monkeypatch: pytest.MonkeyPatch, group: str) -> None:
    with io.BytesIO(b"x" * 513) as output:
        process = Mock(spec=subprocess.Popen, pid=101, stdout=output)
        process.poll.return_value = None
        if group == "live-leader":
            process.wait.side_effect = subprocess.TimeoutExpired("fake", 5)
        else:
            process.wait.return_value = 0
        denied = PermissionError(errno.EPERM, "Operation not permitted")

        def signal_group(_pid: int, sig: int) -> None:
            if sig == 0 and group == "exiting":
                raise ProcessLookupError(errno.ESRCH, "No such process")
            raise denied

        monkeypatch.setattr(_run, "sys", SimpleNamespace(platform="darwin"))
        monkeypatch.setattr(_run, "signal", SimpleNamespace(SIGKILL=9))
        monkeypatch.setattr(subprocess, "Popen", Mock(return_value=process))
        monkeypatch.setattr(os, "killpg", signal_group, raising=False)

        if group == "exiting":
            result = run_command("fake", [], timeout=5, stdout_limit=512)
            assert (result.exit_code, result.output, result.error, result.timed_out) == (-1, "", "", False)
        else:
            with pytest.raises(PermissionError) as error:
                run_command("fake", [], timeout=5, stdout_limit=512)
            assert error.value is denied
        assert process.wait.call_args_list[0].kwargs["timeout"] > 0


@pytest.mark.integration
def test_child_that_starts_a_process_and_exits_at_once_is_still_stopped(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    marker = tmp_path / "grandchild.pid"
    ready = timeout_after_ready(monkeypatch, marker)
    result = run_command(PYTHON, ["-c", QUICK_PARENT, str(marker)], timeout=0.2)
    assert time.monotonic() - ready[0] < 30
    assert (result.exit_code, result.timed_out) == (-1, True)
    wait_until_gone(read_pid(marker))


def fake_process(monkeypatch: pytest.MonkeyPatch) -> tuple[Mock, Mock]:
    process = Mock(spec=subprocess.Popen, pid=101, returncode=-9)
    monkeypatch.setattr(subprocess, "Popen", Mock(return_value=process))
    api = Mock()
    if sys.platform == "win32":
        api.CreateJobObjectW.return_value = api.OpenProcess.return_value = 1
        api.NtResumeProcess.return_value = 0
        monkeypatch.setattr(ctypes, "WinDLL", Mock(return_value=api))
    else:
        monkeypatch.setattr(os, "killpg", api.TerminateJobObject)
    return process, api


@pytest.mark.parametrize("pipes_close", [True, False], ids=["retry-drains", "drain-stays-bounded"])
def test_tree_stop_retries_once_if_a_descendant_keeps_pipes_open(monkeypatch: pytest.MonkeyPatch, pipes_close: bool) -> None:
    process, api = fake_process(monkeypatch)
    timeout = subprocess.TimeoutExpired("fake", 0.2)
    process.communicate.side_effect = [timeout, timeout, (b"started", b"error") if pipes_close else timeout]

    result = run_command("fake", [], timeout=0.2)

    assert (result.exit_code, result.timed_out) == (-1, True)
    assert (result.output, result.error) == (("started", "error") if pipes_close else ("", ""))
    assert api.TerminateJobObject.call_count == 2
    assert [call.kwargs["timeout"] for call in process.communicate.call_args_list] == [0.2, _run.DRAIN_SECONDS, _run.DRAIN_SECONDS]
    assert process.kill.called is (not pipes_close)
    assert process.wait.called is (not pipes_close)


@pytest.mark.skipif(sys.platform != "win32", reason="Windows jobs")
def test_failed_job_assignment_never_resumes_the_child(monkeypatch: pytest.MonkeyPatch) -> None:
    process, api = fake_process(monkeypatch)
    api.AssignProcessToJobObject.return_value = 0

    with pytest.raises(OSError, match="job"):
        run_command("fake", [], timeout=30)

    api.NtResumeProcess.assert_not_called()
    process.kill.assert_called_once_with()


@pytest.mark.skipif(sys.platform != "win32", reason="cmd wrappers exist only on Windows")
@pytest.mark.integration
def test_cmd_wrapper_keeps_every_character_literal(tmp_path: Path) -> None:
    script = tmp_path / "show.py"
    script.write_text("import json, sys\nprint(json.dumps(sys.argv[1:]))\nraise SystemExit(3)\n", encoding="utf-8")
    wrapper = tmp_path / "my tool.cmd"
    wrapper.write_text(f'@"{PYTHON}" "{script}" %*\r\n', encoding="utf-8")
    arguments = ["%PATH%", "%cd%", 'say "hi"', 'back\\"slash', "& | < > ^ ! ( )", "%%", "x%", "end\\", ""]
    result = run_command(str(wrapper), arguments, timeout=30)
    assert result.exit_code == 3, result.error
    assert result.output.strip() == json.dumps(arguments)


@pytest.mark.skipif(sys.platform != "win32", reason="cmd wrappers exist only on Windows")
def test_cmd_wrapper_refuses_a_line_break() -> None:
    with pytest.raises(ValueError, match="line break"):
        run_command("tool.cmd", ["two\nlines"], timeout=30)
