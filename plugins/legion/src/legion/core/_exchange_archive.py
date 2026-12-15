# The archive and checkout format shared by the Contained helper and SSH worker.

import os
import re
import shutil
import stat
import subprocess
import sys
import tarfile
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import IO

from legion.core._attachment_inbox import DELIVERY_FAILED, INBOX, portable_name

INPUT_PACK = "input.pack"
INPUT_BRIEF = "brief.md"
INPUT_LAUNCH = "launch.json"
# Pinned verbs still under development may change without raising the number before the first release.
EXCHANGE_PROTOCOL = 5
EXCHANGE_TOOLS = ("claude", "codex", "copilot")
VERBS = (
    ("hello", ("protocol",)),
    ("versions", ("protocol", "identity")),
    ("accounts", ("protocol", "identity", "tool")),
    ("account", ("protocol", "identity", "account")),
    ("account-add", ("protocol", "identity", "account", "tool")),
    ("account-remove", ("protocol", "identity", "account")),
    ("signin", ("protocol", "identity", "account")),
    ("probe", ("protocol", "identity", "account")),
    ("stage", ("protocol", "identity", "token", "commit")),
    ("start", ("protocol", "identity", "token", "account")),
    ("state", ("protocol", "identity", "token")),
    ("result", ("protocol", "identity", "token")),
    ("stop", ("protocol", "identity", "token")),
    ("discard", ("protocol", "identity", "token")),
    ("progress", ("protocol", "identity", "token")),
)
RESULT_MANIFEST = "result.json"
RESULT_BUNDLE = "result.bundle"
RESULT_REPORTS = ("report.md", "report.md.last.md")
RESULT_STDOUT = "stdout.tail"
RESULT_STDERR = "stderr.tail"
PROGRESS_BYTES = 64 * 1024
MAX_REPORT_BYTES = 8 * 1024 * 1024
MAX_BUNDLE_BYTES = 256 * 1024 * 1024
RESULT_LIMITS = {
    **dict.fromkeys(RESULT_REPORTS, MAX_REPORT_BYTES),
    RESULT_STDOUT: MAX_REPORT_BYTES,
    RESULT_STDERR: MAX_REPORT_BYTES,
    RESULT_BUNDLE: MAX_BUNDLE_BYTES,
    RESULT_MANIFEST: MAX_REPORT_BYTES,
}
# Exit is an integer or null. Stopped is boolean. Session and hit are strings or null.
# Ended is an ISO-8601 UTC string. Artifacts map member names to a byte count and SHA-256 hex.
RESULT_KEYS = frozenset({"exit", "stopped", "session", "hit", "ended", "artifacts"})
ARTIFACT_KEYS = frozenset({"size", "sha256"})
RESULT_BRANCH = "legion-result"
RESULT_REF = f"refs/heads/{RESULT_BRANCH}"


def result_bundle_args(base: str, destination: str, refs: Sequence[str] = (RESULT_REF,)) -> list[str]:
    return ["bundle", "create", destination, *refs, f"^{base}"]


def git(repo: Path, *args: str, stdin: IO[bytes] | int = subprocess.DEVNULL, stdout: int = subprocess.DEVNULL, stderr: int | None = None) -> subprocess.CompletedProcess[bytes]:
    env = {key: value for key, value in os.environ.items() if not key.upper().startswith("GIT_")}
    env.update(GIT_CONFIG_NOSYSTEM="1", GIT_CONFIG_GLOBAL=os.devnull, GIT_ATTR_NOSYSTEM="1", GIT_ALLOW_PROTOCOL="file", GIT_NO_REPLACE_OBJECTS="1", GIT_NO_LAZY_FETCH="1", GIT_TERMINAL_PROMPT="0")
    command = ["git", "-C", str(repo), "--no-optional-locks", "-c", "core.hooksPath=/dev/null", "-c", "core.fsmonitor=false", "-c", "core.longpaths=true", *args]
    flags = subprocess.CREATE_NO_WINDOW if sys.platform == "win32" else 0
    return subprocess.run(command, env=env, stdin=stdin, stdout=stdout, stderr=stderr, creationflags=flags, check=True)


def build_repository(root: Path, commit: str, *, stderr: int | None = None) -> None:
    if not re.fullmatch(r"(?:[0-9a-f]{40}|[0-9a-f]{64})", commit):
        raise ValueError("invalid admitted commit")
    repo = root / "repo"
    repo.mkdir()
    object_format = "sha1" if len(commit) == 40 else "sha256"
    git(repo, "init", "--quiet", "--template=", f"--object-format={object_format}", stderr=stderr)
    with (root / INPUT_PACK).open("rb") as pack:
        git(repo, "index-pack", "--stdin", stdin=pack, stderr=stderr)
    (repo / ".git" / "shallow").write_text(f"{commit}\n", encoding="ascii", newline="\n")
    git(repo, "switch", "--quiet", "--create", RESULT_BRANCH, commit, stderr=stderr)


def unpack_input(root: Path, source: IO[bytes], *, launch: bool = False) -> None:
    # Both receivers create the run directory exclusively before unpacking.
    inbox = root / INBOX
    required = {INPUT_BRIEF, INPUT_PACK}
    if launch:
        required.add(INPUT_LAUNCH)
    try:
        with tarfile.open(fileobj=source, mode="r|") as incoming:
            seen = set()
            for entry in incoming:
                key = entry.name.lower()
                if entry.type not in (tarfile.REGTYPE, tarfile.AREGTYPE) or entry.sparse is not None or entry.size < 0 or key in seen:
                    raise ValueError(DELIVERY_FAILED)
                seen.add(key)
                if entry.name in required:
                    path = root / entry.name
                else:
                    prefix, _, name = entry.name.partition("/")
                    if prefix != INBOX or not portable_name(name):
                        raise ValueError(DELIVERY_FAILED)
                    inbox.mkdir(0o700, exist_ok=True)
                    path = inbox / name
                member = incoming.extractfile(entry)
                assert member is not None
                with member, path.open("xb") as target:
                    shutil.copyfileobj(member, target)
                path.chmod(0o444)
        if not required <= seen:
            raise ValueError(DELIVERY_FAILED)
        if inbox.is_dir():
            inbox.chmod(0o555)
    except (OSError, ValueError, tarfile.TarError, OverflowError):
        raise ValueError(DELIVERY_FAILED) from None


def _reparse(info: os.stat_result) -> bool:
    return os.name == "nt" and bool(info.st_file_attributes & stat.FILE_ATTRIBUTE_REPARSE_POINT)


def write_output_archive(root: Path, target: IO[bytes], limits: Mapping[str, int]) -> None:
    directory = root.lstat()
    if not stat.S_ISDIR(directory.st_mode) or _reparse(directory):
        raise OSError("the exchange output directory is not a directory")
    refusal = "the exchange output is not a bounded regular file"
    flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_NONBLOCK", 0) | getattr(os, "O_BINARY", 0)
    with tarfile.open(fileobj=target, mode="w|") as archive:
        for name, limit in limits.items():
            if not portable_name(name):
                raise OSError(refusal)
            path = root / name
            try:
                info = path.lstat()
            except FileNotFoundError:
                continue
            if not stat.S_ISREG(info.st_mode) or _reparse(info) or info.st_nlink != 1 or info.st_size > limit:
                raise OSError(refusal)
            with os.fdopen(os.open(path, flags), "rb") as source:
                opened = os.fstat(source.fileno())
                if not os.path.samestat(info, opened) or opened.st_nlink != 1 or opened.st_size != info.st_size:
                    raise OSError(refusal)
                entry = tarfile.TarInfo(name)
                entry.size = info.st_size
                archive.addfile(entry, source)
