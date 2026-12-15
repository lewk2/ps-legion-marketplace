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
from legion.core._plugin import PLUGIN_ROOT
from legion.core._run import GUEST_CONFIG_ROOT, isolate_identity_environment
from legion.core._runtime_grants import (
    RUNTIME_GRANT_LIMIT,
    START_GRANTS_REFUSED,
    SUPERVISOR_GRANTS,
    ContainerEnvironmentError,
    decode_runtime_grants,
)
from legion.core._settings_models import ToolDescriptor
from legion.core._skill_limits import PROBE_SECONDS, load_limits
from legion.services.runs._entry import RunContext, RunRefusalError, run_entry, run_layout, supervise
from legion.services.runs._named_run import Launch, MemberCommand, NamedRun, require_member_reopen

_TOOLS = {"claude": "/usr/local/bin/claude", "codex": "/usr/local/bin/codex", "copilot": "/usr/local/bin/copilot"}
_MEMBER_UID = 1000
_ACCOUNT = "/member/account"


def member(root: Path, tool: str, launch: Launch, *, grants: dict[str, str]) -> MemberCommand:
    descriptor_path = PLUGIN_ROOT / "skills" / f"legion-{tool}" / "tool.json"
    descriptor = ToolDescriptor.model_validate_json(descriptor_path.read_bytes())
    if descriptor.config_env is None:
        raise RunRefusalError("unsupported Contained tool")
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
        "DISABLE_AUTOUPDATER": "1",
        "DISABLE_TELEMETRY": "1",
    }
    if (root / INBOX).is_dir():
        env["LEGION_INBOX"] = str(root / INBOX)
    env |= grants
    if (policy := descriptor.identity_environment) is not None and policy.directory is not None:
        env = isolate_identity_environment(env, policy, GUEST_CONFIG_ROOT / policy.directory)
    env[descriptor.config_env] = _ACCOUNT
    return MemberCommand(tool, [_TOOLS[tool], *launch.args], env)


def probe(deadline: str, program: str) -> None:
    # Docker may lose its client before the exec exits. Bound the tool in the container too.
    seconds = min(PROBE_SECONDS, float(deadline) - time.time())
    if seconds < 0.001:
        raise SystemExit(124)
    tool = next((tool for tool, command in _TOOLS.items() if program == command), None)
    if tool is None:
        raise RunRefusalError("unsupported Contained tool")
    load_limits(tool).probe_guest(program, seconds)


def main(base: Path = Path("/work/runs")) -> None:
    if sys.argv[1:] == ["check"]:
        return
    action, token, *args = sys.argv[1:]
    inherited = os.environ.pop(SUPERVISOR_GRANTS, None)
    if os.getuid() != (0 if action == "stage-inputs" else _MEMBER_UID):
        raise RunRefusalError("wrong UID for Contained run command")
    # The image owns /work. Include /work/runs in the lexical link check.
    within = base.parent
    root = Path(run_layout(base, token).directory)
    if action in {"stage-inputs", "probe"} and not owner_path_safe(root, within):
        raise RunRefusalError("run path contains a link")

    if action in {"start", "supervise"}:
        (tool,) = args
        if tool not in _TOOLS:
            raise RunRefusalError("unsupported Contained tool")
    supervisor_env = os.environ.copy()
    grants = {}
    if action == "start":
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
        lambda directory, tool: nullcontext(partial(member, directory, tool, grants=grants)),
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
