# Host-side Git exchange for a dispatch.

import os
import re
import shutil
import stat
import subprocess
import sys
import tempfile
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import NoReturn

from legion.core import _home
from legion.core._atomic_write import atomic_write_bytes
from legion.core._exchange_archive import MAX_BUNDLE_BYTES, RESULT_BUNDLE, RESULT_REF
from legion.core._run import hidden_creation_flags
from legion.services.dispatch._journal import DispatchError

_GIT_CONFIG_ENV = {"GIT_CONFIG_NOSYSTEM", "GIT_CONFIG_GLOBAL", "GIT_CONFIG_SYSTEM"}
_CLEAN_CHECKOUT = "dispatch needs a clean Git worktree at its root"


@dataclass(frozen=True)
class Target:
    worktree: Path
    commit: str
    ref: str | None


@dataclass(frozen=True)
class Exchange:
    root: Path

    @property
    def out(self) -> Path:
        return self.root / "out"


def git_command(folder: Path, *args: str, isolated: bool = False) -> tuple[list[str], dict[str, str]]:
    command = shutil.which("git")
    if command is None:
        raise DispatchError("Git is needed for a dispatch")
    env = {key: value for key, value in os.environ.items() if not key.upper().startswith("GIT_") or key in _GIT_CONFIG_ENV}
    env.update(GIT_ALLOW_PROTOCOL="file", GIT_NO_LAZY_FETCH="1", GIT_NO_REPLACE_OBJECTS="1", GIT_TERMINAL_PROMPT="0")
    if isolated:
        env.update(GIT_CONFIG_NOSYSTEM="1", GIT_CONFIG_GLOBAL=os.devnull, GIT_ATTR_NOSYSTEM="1")
    return [command, "-C", str(folder), "--no-optional-locks", "-c", "core.hooksPath=/dev/null", "-c", "core.fsmonitor=false", "-c", "core.longpaths=true", *args], env


def _git(folder: Path, *args: str, isolated: bool = False, input: str | None = None, index: Path | None = None) -> subprocess.CompletedProcess[str]:
    command, env = git_command(folder, *args, isolated=isolated)
    if index is not None:
        env["GIT_INDEX_FILE"] = str(index)
    try:
        result = subprocess.run(
            command,
            input=input.encode("utf-8", errors="surrogateescape") if input is not None else None,
            stdin=subprocess.DEVNULL if input is None else None,
            capture_output=True,
            env=env,
            timeout=900 if args[0] in ("fetch", "fsck") else 120,
            creationflags=hidden_creation_flags(),
            check=False,
        )
        return subprocess.CompletedProcess(result.args, result.returncode, result.stdout.decode("utf-8", errors="surrogateescape"), result.stderr.decode("utf-8", errors="surrogateescape"))
    except (OSError, subprocess.TimeoutExpired):
        raise DispatchError(f"Git {args[0]} did not finish during the exchange") from None


def _checked(folder: Path, *args: str, failure: str, isolated: bool = False, input: str | None = None, index: Path | None = None) -> str:
    result = _git(folder, *args, isolated=isolated, input=input, index=index)
    if result.returncode:
        raise DispatchError(failure)
    return result.stdout


def _check_files(worktree: Path, *, isolated: bool = False, index: Path | None = None) -> None:
    failure = "dispatch could not check the Git index"
    entries = _checked(worktree, "ls-files", "-v", "--stage", "-z", failure=failure, isolated=isolated, index=index).split("\0")
    paths = []
    for entry in filter(None, entries):
        flags, mode, *_ = entry.split(" ", 3)
        if flags != "H" or mode == "160000":
            raise DispatchError("dispatch needs a complete index without submodules, skipped or hidden files")
        paths.append(entry.split("\t", 1)[1])
    _check_filters(worktree, "\0".join([*paths, ""]), isolated=isolated, index=index)


def _check_filters(worktree: Path, paths: str, *, isolated: bool = False, index: Path | None = None) -> None:
    attrs = _checked(worktree, "check-attr", "--cached", "-z", "--stdin", "filter", failure="could not check Git filters", isolated=isolated, input=paths, index=index).split("\0")
    if any(value not in ("unspecified", "unset") for value in attrs[2::3]):
        raise DispatchError("dispatch needs a checkout without Git filters such as LFS")


def commit_paths(target: Target) -> set[Path]:
    entries = _checked(target.worktree, "ls-tree", "-rz", "--name-only", target.commit, failure="dispatch could not list the admitted commit")
    return {Path(name) for name in entries.split("\0") if name}


def check_review_index(repo: Path, commit: str, scratch: Path) -> None:
    # Check the pinned tree without touching the repository index or registering a worktree.
    with tempfile.TemporaryDirectory(dir=scratch, prefix="review-index-") as directory:
        index = Path(directory) / "index"
        _checked(repo, "read-tree", "--reset", commit, failure="Git could not read the review commit's index", index=index)
        _check_files(repo, index=index)


def populate_review_checkout(worktree: Path, commit: str) -> None:
    # Check the pinned index before materializing files so checkout cannot run an external filter.
    failure = "Git could not populate the detached review checkout"
    _checked(worktree, "read-tree", "--reset", commit, failure=failure)
    _check_files(worktree)
    _checked(worktree, "checkout-index", "--all", failure=failure)


def capture(worktree: Path, *, review_commit: str | None = None, check_inputs: Callable[[Target], None] | None = None) -> Target:
    # Admission calls this while holding its repository guard, after the linked-worktree check.
    worktree = _home.resolve_directory(worktree)
    failure = _CLEAN_CHECKOUT
    top = Path(_checked(worktree, "rev-parse", "--show-toplevel", failure=failure).rstrip("\r\n"))
    if not _home.same_path(_home.resolve_directory(top), worktree):
        raise DispatchError(failure)
    shallow = _checked(worktree, "rev-parse", "--is-shallow-repository", failure=failure).strip()
    if shallow == "true" or _git(worktree, "config", "--get-regexp", r"^(extensions\.partialclone|remote\..*\.promisor)$").returncode == 0:
        raise DispatchError("dispatch needs a complete Git repository")
    if _git(worktree, "config", "--type=bool", "--get", "core.sparseCheckout").stdout.strip() == "true":
        raise DispatchError("dispatch needs a full Git checkout")
    head = _git(worktree, "symbolic-ref", "--quiet", "HEAD")
    commit = _checked(worktree, "rev-parse", "--verify", "HEAD^{commit}", failure=failure).strip()
    ref = head.stdout.strip() if head.returncode == 0 else None
    if review_commit is None:
        if ref is None or not ref.startswith("refs/heads/"):
            raise DispatchError("builds need an attached Git branch")
        if _git(worktree, "config", "--type=bool", "--get", "commit.gpgSign").stdout.strip() == "true":
            raise DispatchError("builds do not have the host's Git signing setup")
    elif head.returncode != 1 or commit != review_commit:
        raise DispatchError("reviews need a detached Git worktree at the requested commit")
    _check_files(worktree)
    target = Target(worktree, commit, ref)
    if check_inputs is not None:
        check_inputs(target)
    if dirty := _dirty_paths(worktree):
        raise DispatchError(f"{failure}. Inspect and restore the dirty paths before retrying: {', '.join(map(repr, dirty))}")
    return target


def _dirty_paths(worktree: Path) -> list[str]:
    status = _checked(worktree, "status", "--porcelain=v1", "-z", "--untracked-files=all", "--no-renames", failure=_CLEAN_CHECKOUT)
    return [entry[3:] for entry in status.split("\0") if entry]


def _init(folder: Path, target: Target) -> None:
    object_format = "sha256" if len(target.commit) == 64 else "sha1"
    folder.mkdir()
    _checked(folder, "init", "--quiet", "--template=", f"--object-format={object_format}", failure="could not initialize the exchange", isolated=True)
    _checked(
        folder,
        "fetch",
        "--no-tags",
        "--no-write-fetch-head",
        "--no-recurse-submodules",
        "--no-auto-maintenance",
        target.worktree.as_uri(),
        target.commit,
        failure="could not seed the exchange at the admitted commit",
        isolated=True,
    )


def author(target: Target) -> tuple[str, str]:
    if target.ref is None:
        return "Legion Member", "member@example.invalid"
    identity = _checked(target.worktree, "var", "GIT_AUTHOR_IDENT", failure="builds need a Git author name and email")
    name, address = identity.rsplit(" <", 1)
    return name, address.split(">", 1)[0]


def _copy_bundle(exchange: Exchange, destination: Path) -> None:
    source = exchange.out / RESULT_BUNDLE
    refusal = "result needs a bounded regular Git bundle"
    if not _home.owner_path_safe(source, exchange.root):
        raise DispatchError(_home.link_refusal(source))
    try:
        info = source.lstat()
    except OSError:
        raise DispatchError(refusal) from None
    try:
        if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1 or not 0 < info.st_size <= MAX_BUNDLE_BYTES:
            raise DispatchError(refusal)
        with source.open("rb") as incoming, destination.open("xb") as bundle:
            opened = os.fstat(incoming.fileno())
            if not os.path.samestat(info, opened) or info.st_size != opened.st_size:
                raise DispatchError(refusal)
            remaining = info.st_size
            while remaining and (chunk := incoming.read(min(remaining, 1024 * 1024))):
                bundle.write(chunk)
                remaining -= len(chunk)
            if remaining or incoming.read(1):
                raise DispatchError(refusal)
    except OSError:
        raise DispatchError(refusal) from None


def _refuse_path(reason: str, name: str) -> NoReturn:
    print(f"{reason}: {name!r}", file=sys.stderr, flush=True)
    raise DispatchError(reason)


def result_path_refusal(name: str, mode: str) -> str | None:
    parts = name.split("/")
    if parts[0].rstrip(" .").casefold() == ".legion":
        return "result changes a Legion path"
    if any(re.search(r"~\d", part) for part in parts):
        return "result changes a path with a short name"
    if mode == "120000":
        return "result adds or changes a symbolic link"
    return None


def _check_result_paths(worktree: Path, staging: Path, base: str, tip: str) -> list[Path]:
    diff = _checked(staging, "diff", "--raw", "--no-renames", "-z", base, tip, failure="could not check result paths", isolated=True)
    fields = diff.split("\0")[:-1]
    added = []
    changed = []
    deleted = set()
    for header, name in zip(fields[::2], fields[1::2], strict=True):
        before, after, *_ = header[1:].split()
        if refusal := result_path_refusal(name, after):
            _refuse_path(refusal, name)
        if after == "000000":
            deleted.add(worktree / name)
        else:
            changed.append(name)
        if before == "000000":
            added.append(name)
    if changed:
        _check_filters(worktree, "\0".join([*changed, ""]))
    if added:
        ignored = _git(worktree, "check-ignore", "--no-index", "-z", "--stdin", input="\0".join([*added, ""]))
        if ignored.returncode == 0:
            _refuse_path("result adds a path ignored by the host worktree", ignored.stdout.split("\0", 1)[0])
        if ignored.returncode != 1:
            raise DispatchError("could not check result paths against host Git ignore rules")
    paths = []
    for name in added:
        path = worktree / name
        # Git can replace a deleted tracked file with a directory. Walk links up to that file.
        existing = next((parent for parent in path.parents if parent in deleted), path)
        if not _home.is_under(path, worktree) or not _home.owner_path_safe(existing, worktree) or (existing == path and path.exists()):
            _refuse_path("result would overwrite an existing checkout path", name)
        if any(parent.is_file() for parent in existing.parents if _home.is_under(parent, worktree)):
            _refuse_path("result needs a directory at an existing checkout file", name)
        paths.append(path)
    return paths


def _restore_checkout(target: Target, index: Path, original_index: bytes, added: list[Path], directories: dict[Path, bool]) -> None:
    failure = "checkout could not be restored after import failed"
    try:
        _checked(target.worktree, "read-tree", "--reset", "-u", target.commit, failure=failure)
        for path in added:
            if path.is_file():
                path.unlink()
        for folder in sorted(directories, key=lambda path: len(path.parts), reverse=True):
            if directories[folder]:
                folder.mkdir(parents=True, exist_ok=True)
            elif folder.is_dir():
                folder.rmdir()
        if index.read_bytes() != original_index:
            atomic_write_bytes(index, original_index)
    except OSError as error:
        raise DispatchError(f"{failure}: {error}") from None


def _advance(target: Target, ref: str, staging: Path, bundle: Path, tip: str, stop_requested: Callable[[], bool] | None) -> bool:
    worktree = target.worktree
    failure = "Git could not advance the clean target"
    _checked(
        worktree,
        "fetch",
        "--no-tags",
        "--no-write-fetch-head",
        "--no-recurse-submodules",
        "--no-auto-maintenance",
        str(bundle),
        RESULT_REF,
        failure=failure,
        isolated=True,
    )
    command, env = git_command(worktree, "-c", "core.filesRefLockTimeout=0", "-c", "core.packedRefsTimeout=0", "update-ref", "--stdin")
    try:
        with subprocess.Popen(command, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, env=env, creationflags=hidden_creation_flags()) as transaction:
            assert transaction.stdin is not None
            assert transaction.stdout is not None
            # Prepare locks the branch and checks the expected old tip. EOF aborts an uncommitted transaction.
            transaction.stdin.write(f"start\nupdate {ref} {tip} {target.commit}\nprepare\n".encode("utf-8", errors="surrogateescape"))
            transaction.stdin.flush()
            if transaction.stdout.readline().strip() != b"start: ok" or transaction.stdout.readline().strip() != b"prepare: ok":
                raise DispatchError("target moved or its Git ref is locked")
            if capture(worktree) != target:
                raise DispatchError("target moved since admission")
            added = _check_result_paths(worktree, staging, target.commit, tip)
            directories = {parent: parent.is_dir() for path in added for parent in path.parents if _home.is_under(parent, worktree)}
            index = Path(_checked(worktree, "rev-parse", "--path-format=absolute", "--git-path", "index", failure=failure).rstrip("\r\n"))
            original_index = index.read_bytes()
            if stop_requested is not None and stop_requested():
                return False
            try:
                _checked(worktree, "read-tree", "-m", "-u", target.commit, tip, failure=failure)
                transaction.stdin.write(b"commit\n")
                transaction.stdin.flush()
                if transaction.stdout.readline().strip() != b"commit: ok":
                    raise DispatchError(failure)
            except (DispatchError, OSError):
                current = _git(worktree, "rev-parse", "--verify", ref).stdout.strip()
                if current == tip:
                    return True
                if current != target.commit:
                    raise DispatchError("could not confirm the target tip after the checkout write") from None
                _restore_checkout(target, index, original_index, added, directories)
                raise
    except OSError:
        raise DispatchError(failure) from None
    return True


def _bundle_heads(folder: Path, bundle: Path) -> dict[str, str]:
    listing = _checked(folder, "bundle", "list-heads", str(bundle), failure="result bundle is invalid or incomplete", isolated=True)
    heads = {ref: commit for commit, _, ref in (line.partition(" ") for line in listing.split("\n") if line)}
    if not heads or not all(ref.startswith("refs/heads/") for ref in heads):
        raise DispatchError("result bundle must advertise only branches")
    return heads


def _keep(worktree: Path, bundle: Path, heads: dict[str, str], id: str) -> None:
    # Every branch other than the result branch is stored by full name under refs/legion/kept/<id>/, never checked out.
    kept = {f"refs/legion/kept/{id}/{ref.removeprefix('refs/heads/')}": (ref, commit) for ref, commit in heads.items() if ref != RESULT_REF}
    if kept:
        specs = [f"+{ref}:{destination}" for destination, (ref, _) in kept.items()]
        failure = "could not keep the member's other branches"
        _checked(worktree, "fetch", "--no-tags", "--no-write-fetch-head", "--no-recurse-submodules", "--no-auto-maintenance", str(bundle), *specs, failure=failure, isolated=True)
    # One line per kept branch once its ref is stored: the runner log, or the terminal for a manual collect.
    for destination, (_, commit) in kept.items():
        print(f"kept: {destination} {commit}", file=sys.stderr, flush=True)


def import_result(target: Target, exchange: Exchange, *, stop_requested: Callable[[], bool] | None = None, keep_as: str | None = None) -> str | None:
    # The runner calls this after guest writers have stopped, under the repository guard.
    ref = target.ref
    if ref is None:
        raise DispatchError("reviews do not accept Git results")
    target = Target(_home.resolve_directory(target.worktree), target.commit, ref)
    bundle = exchange.root / RESULT_BUNDLE
    staging = exchange.root / "import"
    _copy_bundle(exchange, bundle)
    try:
        _init(staging, target)
    except OSError as error:
        raise DispatchError("could not create private import staging") from error
    failure = "result bundle is invalid or incomplete"
    heads = _bundle_heads(staging, bundle)
    _checked(staging, "bundle", "verify", str(bundle), failure=failure, isolated=True)
    if RESULT_REF not in heads:
        # Only other branches came back: the target must still be the clean admitted one.
        if capture(target.worktree) != target:
            raise DispatchError("target moved since admission")
        if keep_as is not None:
            _keep(target.worktree, bundle, heads, keep_as)
        return target.commit
    _checked(staging, "fetch", "--no-tags", "--no-write-fetch-head", "--no-auto-maintenance", str(bundle), f"{RESULT_REF}:{RESULT_REF}", failure=failure, isolated=True)
    tip = _checked(staging, "rev-parse", "--verify", f"{RESULT_REF}^{{commit}}", failure=failure, isolated=True).strip()
    if tip != heads[RESULT_REF] or _git(staging, "merge-base", "--is-ancestor", target.commit, tip, isolated=True).returncode:
        raise DispatchError("result must descend from the admitted commit")
    _checked(staging, "fsck", "--strict", "--no-dangling", tip, failure=failure, isolated=True)
    _checked(staging, "read-tree", tip, failure=failure, isolated=True)
    _check_files(staging, isolated=True)
    current = capture(target.worktree)
    if current.ref != ref or current.commit not in (target.commit, tip):
        raise DispatchError("target moved since admission")
    # Keep the other branches first, so a failure there leaves the target branch untouched.
    if keep_as is not None:
        _keep(target.worktree, bundle, heads, keep_as)
    if current.commit != tip and not _advance(target, ref, staging, bundle, tip, stop_requested):
        return None
    return tip
