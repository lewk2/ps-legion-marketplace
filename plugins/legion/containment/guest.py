# Run the shared supervisor in the image under the member UID.

import os
import subprocess
import sys
import time
from contextlib import nullcontext
from functools import partial
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent / "plugin" / "src"))
from legion.core._attachment_inbox import INBOX
from legion.core._exchange_archive import INPUT_BRIEF
from legion.core._home import owner_path_safe
from legion.core._run import GUEST_BIN, GUEST_UID, tool_environment
from legion.core._runtime_grants import (
    RUNTIME_GRANT_LIMIT,
    START_GRANTS_REFUSED,
    SUPERVISOR_GRANTS,
    ContainerEnvironmentError,
    decode_runtime_grants,
)
from legion.core._settings_models import ToolDescriptor
from legion.core._skill_limits import PROBE_SECONDS, load_limits
from legion.core._validate import load_descriptors, load_tool_descriptor, placement_refusal
from legion.services.runs._entry import RunContext, RunRefusalError, run_entry, run_layout, supervise
from legion.services.runs._named_run import Launch, MemberCommand, NamedRun, require_member_reopen

_ACCOUNT = "/member/account"


def guest_tool(tool: str, *, executable: bool = False) -> ToolDescriptor:
    descriptor = load_tool_descriptor(tool)
    if descriptor is None or placement_refusal(descriptor, "container"):
        raise RunRefusalError("unsupported Contained tool")
    if executable and not os.access(f"{GUEST_BIN}/{descriptor.command}", os.X_OK):
        raise RunRefusalError("missing Contained executable")
    return descriptor


def member(root: Path, descriptor: ToolDescriptor, launch: Launch, *, grants: dict[str, str]) -> MemberCommand:
    require_member_reopen(Path(_ACCOUNT), "container-profile", descriptor, launch)
    home = root / "home"
    temporary = root / "tmp"
    home.mkdir(mode=0o700)
    temporary.mkdir(mode=0o700)
    env = {
        "PATH": "/usr/local/bin:/usr/bin:/bin",
        "HOME": str(home),
        "TMPDIR": str(temporary),
        "TMP": str(temporary),
        "TEMP": str(temporary),
        "LEGION_ROLE": "member",
        "LEGION_PRIVATE_CHECKOUT": "1",
        "LEGION_TASK": str(root / INPUT_BRIEF),
        "LEGION_HOME": str(home),
        "UV_PROJECT_ENVIRONMENT": str(home / ".legion-venv"),
        "TZ": "UTC",
    }
    if (root / INBOX).is_dir():
        env["LEGION_INBOX"] = str(root / INBOX)
    env = tool_environment(env | grants, descriptor, guest=True)
    env[descriptor.config_env] = _ACCOUNT
    return MemberCommand(descriptor.id, [f"{GUEST_BIN}/{descriptor.command}", *launch.args], env)


def probe(deadline: str, program: str) -> None:
    # Docker may lose its client before the exec exits. Bound the tool in the container too.
    seconds = min(PROBE_SECONDS, float(deadline) - time.time())
    if seconds < 0.001:
        raise SystemExit(124)
    for tool in load_descriptors(ToolDescriptor, "tool.json"):
        if program == f"{GUEST_BIN}/{tool.command}" and not placement_refusal(tool, "container"):
            load_limits(tool.id, "probe_guest").probe_guest(program, seconds)
            return
    raise RunRefusalError("unsupported Contained tool")


def main(base: Path = Path("/work/runs")) -> None:
    action, *operands = sys.argv[1:]
    if os.getuid() != (0 if action == "stage-inputs" else GUEST_UID):
        raise RunRefusalError("wrong UID for Contained run command")
    if action == "check":
        if operands:
            (tool,) = operands
            guest_tool(tool, executable=True)
        return
    token, *args = operands
    inherited = os.environ.pop(SUPERVISOR_GRANTS, None)
    # The image owns /work. Include /work/runs in the lexical link check.
    within = base.parent
    root = Path(run_layout(base, token).directory)
    if action in {"stage-inputs", "probe"} and not owner_path_safe(root, within):
        raise RunRefusalError("run path contains a link")

    supervisor_env = os.environ.copy()
    grants = {}
    if action == "start":
        (tool,) = args
        guest_tool(tool)
        payload = sys.stdin.buffer.read(RUNTIME_GRANT_LIMIT + 1)
        if payload:
            try:
                decode_runtime_grants(payload)
            except ContainerEnvironmentError:
                sys.stdout.buffer.write(START_GRANTS_REFUSED)
                return
            supervisor_env[SUPERVISOR_GRANTS] = payload.decode("utf-8")
    elif action == "supervise" and inherited is not None:
        grants = decode_runtime_grants(inherited.encode("utf-8"))
    context = RunContext(
        base,
        within,
        lambda token, tool: ([sys.executable, "-I", "-B", __file__, "supervise", token, tool], supervisor_env),
        lambda directory, tool: nullcontext(partial(member, directory, guest_tool(tool), grants=grants)),
    )
    match (action, args):
        case ("stage-inputs", []):
            NamedRun(root, within=within).stage_inputs(sys.stdin.buffer)
            # Let the member create entries while the root-owned inputs stay protected.
            root.chmod(0o1777)
        case ("checkout", [commit]):
            NamedRun(root, within=within).checkout(commit)
        case ("supervise", [tool]):
            supervise(context, token, tool)
        case ("probe", [deadline, program]):
            probe(deadline, program)
        case ("start" | "state" | "stop" | "progress", _):
            run_entry(context, action, token, tuple(args), sys.stdin.buffer, sys.stdout.buffer)
        case _:
            raise RunRefusalError("invalid Contained run command or operands")


if __name__ == "__main__":
    try:
        main()
    except (OSError, RunRefusalError, ValueError, subprocess.CalledProcessError) as error:
        raise SystemExit(str(error)) from None
