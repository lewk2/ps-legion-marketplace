import os
import subprocess
import sys
from pathlib import Path
from shutil import which

import pytest
from legion.core import _exchange_archive
from legion.services.dispatch import DispatchError, _target_git, _exchange

if sys.platform == "win32":
    import _winapi

    import win32con
    import win32file


def git(repo: Path, *args: str) -> str:
    command = which("git")
    assert command is not None
    return subprocess.check_output([command, "-C", str(repo), "-c", "core.longpaths=true", *args], encoding="utf-8").strip()


@pytest.fixture
def worktree(tmp_path: Path) -> Path:
    repo = tmp_path / "source repo"
    repo.mkdir()
    git(repo, "init", "-q", "-b", "main")
    git(repo, "config", "user.name", "Fixture")
    git(repo, "config", "user.email", "fixture@example.invalid")
    (repo / "tracked.txt").write_text("base\n", encoding="utf-8")
    (repo / ".gitignore").write_text(".legion/temp/\nignored.txt\n", encoding="utf-8")
    git(repo, "add", ".")
    git(repo, "commit", "-qm", "base")
    worktree = tmp_path / "host worktree"
    git(repo, "worktree", "add", "-qb", "topic/build", str(worktree))
    git(repo, "commit", "--allow-empty", "-qm", "sibling history")
    git(repo, "tag", "host-only")
    return worktree


def make_exchange(root: Path) -> _target_git.Exchange:
    exchange = _target_git.Exchange(root)
    exchange.out.mkdir(parents=True)
    return exchange


def stage(worktree: Path) -> tuple[_target_git.Target, _target_git.Exchange, Path]:
    target = _target_git.capture(worktree)
    temp = worktree / ".legion" / "temp"
    temp.mkdir(parents=True)
    (temp / "host-only.txt").write_text("host", encoding="utf-8")
    # Stand in for the guest's private clone with a writable result branch at the admitted commit.
    exchange = make_exchange(temp / "dispatch-test")
    guest = exchange.root / "repo"
    git(exchange.root, "clone", "-q", "--no-local", "--no-checkout", str(worktree), str(guest))
    git(guest, "switch", "-qc", "legion-result", target.commit)
    git(guest, "config", "user.name", "Member")
    git(guest, "config", "user.email", "member@example.invalid")
    return target, exchange, guest


def commit_result(guest: Path, path: str = "tracked.txt") -> str:
    (guest / path).write_text("member result\n", encoding="utf-8")
    git(guest, "add", "-f", "--", path)
    git(guest, "commit", "-qm", "member result")
    return git(guest, "rev-parse", "HEAD")


def host_state(worktree: Path) -> tuple[str, str, str, bytes, bytes]:
    index = Path(git(worktree, "rev-parse", "--path-format=absolute", "--git-path", "index"))
    return (
        git(worktree, "rev-parse", "HEAD"),
        git(worktree, "for-each-ref"),
        git(worktree, "--no-optional-locks", "status", "--porcelain=v1", "--untracked-files=all"),
        index.read_bytes(),
        (worktree / "tracked.txt").read_bytes(),
    )


@pytest.mark.integration
@pytest.mark.parametrize("with_result", [False, True])
def test_other_branches_need_the_admitted_target(worktree: Path, with_result: bool) -> None:
    target, exchange, guest = stage(worktree)
    if with_result:
        commit_result(guest)
    git(guest, "switch", "-qc", "side")
    commit_result(guest, "side.txt")
    refs = ["refs/heads/legion-result", "refs/heads/side"] if with_result else ["refs/heads/side"]
    git(guest, *_exchange_archive.result_bundle_args(target.commit, str(exchange.out / "result.bundle"), refs))
    git(worktree, "commit", "--allow-empty", "-qm", "owner moved the target")
    before = host_state(worktree)
    with pytest.raises(DispatchError, match="target moved"):
        _target_git.import_result(target, exchange, keep_as="first")
    assert host_state(worktree) == before


@pytest.mark.integration
def test_a_kept_ref_that_cannot_be_written_leaves_the_target_untouched(worktree: Path) -> None:
    target, exchange, guest = stage(worktree)
    commit_result(guest)
    git(guest, "switch", "-qc", "side")
    commit_result(guest, "side.txt")
    git(guest, *_exchange_archive.result_bundle_args(target.commit, str(exchange.out / "result.bundle"), ["refs/heads/legion-result", "refs/heads/side"]))
    lock = Path(git(worktree, "rev-parse", "--path-format=absolute", "--git-common-dir")) / "refs/legion/kept/first/side.lock"
    lock.parent.mkdir(parents=True)
    lock.touch()
    before = host_state(worktree)
    with pytest.raises(DispatchError, match="could not keep the member's other branches"):
        _target_git.import_result(target, exchange, keep_as="first")
    assert host_state(worktree) == before


@pytest.mark.integration
def test_independent_clone_and_checked_out_fast_forward(worktree: Path) -> None:
    base = git(worktree, "rev-parse", "HEAD")
    main = git(worktree, "rev-parse", "main")
    target, exchange, guest = stage(worktree)
    assert (target.commit, target.ref) == (base, "refs/heads/topic/build")
    assert not list(exchange.out.iterdir())

    tip = commit_result(guest)
    git(guest, *_exchange_archive.result_bundle_args(base, str(exchange.out / "result.bundle")))
    assert git(worktree, "rev-parse", "HEAD") == base
    (guest / ".git/config").write_text("invalid guest config\n", encoding="utf-8")

    assert _target_git.import_result(target, exchange) == tip
    assert git(worktree, "rev-parse", "HEAD") == tip
    assert git(worktree, "rev-parse", "main") == main
    assert git(worktree, "status", "--porcelain") == ""
    assert (worktree / "tracked.txt").read_text(encoding="utf-8") == "member result\n"
    assert (worktree / ".legion/temp/host-only.txt").read_text(encoding="utf-8") == "host"


@pytest.mark.parametrize("name", ["ignored.txt", ".legion/configuration/example.txt", "local-cache/new.txt"])
@pytest.mark.integration
def test_import_refuses_new_ignored_or_legion_paths(worktree: Path, name: str, capsys: pytest.CaptureFixture[str]) -> None:
    if name.startswith("local-cache/"):
        git(worktree, "config", "core.excludesFile", str(worktree.parent / "excludes"))
        (worktree.parent / "excludes").write_text("/local-cache/\n", encoding="utf-8")
        (worktree / "local-cache").mkdir()
    target, exchange, guest = stage(worktree)
    blob = git(guest, "rev-parse", "HEAD:tracked.txt")
    git(guest, "update-index", "--add", "--cacheinfo", f"100644,{blob},{name}")
    git(guest, "commit", "-qm", "member result")
    git(guest, *_exchange_archive.result_bundle_args(target.commit, str(exchange.out / "result.bundle")))
    before = host_state(worktree)
    with pytest.raises(DispatchError, match=r"ignored|Legion|short name") as refusal:
        _target_git.import_result(target, exchange)
    assert name not in str(refusal.value)
    assert name in capsys.readouterr().err
    assert host_state(worktree) == before
    assert not (worktree / name).exists()


@pytest.mark.integration
def test_import_can_replace_a_tracked_file_with_a_directory(worktree: Path) -> None:
    target, exchange, guest = stage(worktree)
    git(guest, "rm", "tracked.txt")
    (guest / "tracked.txt").mkdir()
    tip = commit_result(guest, "tracked.txt/example.txt")
    git(guest, *_exchange_archive.result_bundle_args(target.commit, str(exchange.out / "result.bundle")))
    assert _target_git.import_result(target, exchange) == tip
    assert (worktree / "tracked.txt/example.txt").is_file()


@pytest.mark.integration
def test_import_rechecks_host_filters_for_changed_files(worktree: Path) -> None:
    target, exchange, guest = stage(worktree)
    commit_result(guest)
    git(guest, *_exchange_archive.result_bundle_args(target.commit, str(exchange.out / "result.bundle")))
    attributes = Path(git(worktree, "rev-parse", "--path-format=absolute", "--git-path", "info/attributes"))
    attributes.write_text("tracked.txt filter=example\n", encoding="utf-8")
    before = host_state(worktree)
    with pytest.raises(DispatchError, match="Git filters"):
        _target_git.import_result(target, exchange)
    assert host_state(worktree) == before


@pytest.mark.parametrize("change", ["detached", "untracked", "sparse", "hidden", "signing", "submodule", "lfs"])
@pytest.mark.integration
def test_admission_refuses_unreproducible_build(worktree: Path, change: str) -> None:
    if change == "detached":
        git(worktree, "switch", "--detach")
    elif change == "untracked":
        (worktree / "new.txt").touch()
    elif change == "sparse":
        git(worktree, "sparse-checkout", "set", "unused")
    elif change == "hidden":
        git(worktree, "update-index", "--assume-unchanged", "tracked.txt")
    elif change == "signing":
        git(worktree, "config", "commit.gpgsign", "true")
    elif change == "submodule":
        git(worktree, "update-index", "--add", "--cacheinfo", f"160000,{git(worktree, 'rev-parse', 'HEAD')},modules/example")
        git(worktree, "commit", "-qm", "gitlink")
    else:
        (worktree / ".gitattributes").write_text("tracked.txt filter=lfs\n", encoding="utf-8")
        git(worktree, "add", ".gitattributes")
        git(worktree, "commit", "-qm", "lfs")
    before = host_state(worktree)
    with pytest.raises(DispatchError):
        _target_git.capture(worktree)
    assert host_state(worktree) == before


@pytest.mark.integration
def test_review_packs_detached_head_and_cannot_import_results(worktree: Path) -> None:
    base = git(worktree, "rev-parse", "HEAD")
    with pytest.raises(DispatchError):
        _target_git.capture(worktree, review_commit=base)
    git(worktree, "switch", "--detach")
    target = _target_git.capture(worktree, review_commit=base)
    assert target.ref is None
    exchange = make_exchange(worktree / ".legion" / "temp" / "dispatch-test")
    _exchange.pack_objects(target, exchange.root / _exchange_archive.INPUT_PACK)
    _exchange_archive.build_repository(exchange.root, base)
    assert git(exchange.root / "repo", "rev-list", "HEAD") == base
    with pytest.raises(DispatchError, match="review"):
        _target_git.import_result(target, exchange)


@pytest.mark.parametrize("object_format", ["sha1", "sha256"])
@pytest.mark.integration
def test_last_commit_pack_and_checked_result(tmp_path: Path, object_format: str) -> None:
    worktree = tmp_path / "host"
    worktree.mkdir()
    git(worktree, "init", "-qb", "main", f"--object-format={object_format}")
    git(worktree, "config", "user.name", "Fixture")
    git(worktree, "config", "user.email", "fixture@example.invalid")
    (worktree / "old.txt").write_text("older content\n", encoding="utf-8")
    git(worktree, "add", ".")
    git(worktree, "commit", "-qm", "older")
    old = git(worktree, "rev-parse", "HEAD")
    git(worktree, "tag", "host-only")
    git(worktree, "rm", "old.txt")
    (worktree / "nested").mkdir()
    (worktree / "nested" / "current.txt").write_text("admitted content\n", encoding="utf-8")
    (worktree / ".gitignore").write_text(".legion/temp/\n", encoding="utf-8")
    git(worktree, "add", ".")
    git(worktree, "commit", "-qm", "admitted")
    target = _target_git.capture(worktree)
    exchange = make_exchange(worktree / ".legion" / "temp" / "exchange")

    _exchange.pack_objects(target, exchange.root / _exchange_archive.INPUT_PACK)
    _exchange_archive.build_repository(exchange.root, target.commit)
    repo = exchange.root / "repo"
    from_pack = git(repo, "cat-file", "--batch-all-objects", "--batch-check=%(objectname)").splitlines()
    from_tree = git(worktree, "ls-tree", "-rt", "--format=%(objectname)", "HEAD").splitlines()
    assert set(from_pack) == {target.commit, git(worktree, "rev-parse", "HEAD^{tree}"), *from_tree}
    assert old not in from_pack
    assert git(repo, "rev-list", "HEAD") == target.commit
    assert git(repo, "rev-parse", "--is-shallow-repository") == "true"
    assert git(repo, "tag") == ""
    assert git(repo, "branch", "--show-current") == "legion-result"

    git(repo, "config", "user.name", "Member")
    git(repo, "config", "user.email", "member@example.invalid")
    tip = commit_result(repo, "nested/current.txt")
    git(repo, *_exchange_archive.result_bundle_args(target.commit, str(exchange.out / "result.bundle")))
    assert _target_git.import_result(target, exchange) == tip
    assert git(worktree, "rev-list", "HEAD").splitlines() == [tip, target.commit, old]
    assert (worktree / "nested" / "current.txt").read_text(encoding="utf-8") == "member result\n"


@pytest.mark.integration
def test_import_refuses_a_linked_output_directory(worktree: Path, tmp_path: Path) -> None:
    target, exchange, guest = stage(worktree)
    commit_result(guest)
    git(guest, "bundle", "create", str(exchange.out / "result.bundle"), "refs/heads/legion-result")
    outside = tmp_path / "outside"
    exchange.out.rename(outside)
    if sys.platform == "win32":
        _winapi.CreateJunction(str(outside), str(exchange.out))
    else:
        exchange.out.symlink_to(outside, target_is_directory=True)
    before = host_state(worktree)
    try:
        with pytest.raises(DispatchError, match="contains a link"):
            _target_git.import_result(target, exchange)
        assert host_state(worktree) == before
    finally:
        if sys.platform == "win32":
            exchange.out.rmdir()
        else:
            exchange.out.unlink()


@pytest.mark.integration
def test_import_refuses_a_locked_host_ref_without_modifying_checkout(worktree: Path) -> None:
    target, exchange, guest = stage(worktree)
    commit_result(guest)
    git(guest, "bundle", "create", str(exchange.out / "result.bundle"), "refs/heads/legion-result")
    lock = Path(git(worktree, "rev-parse", "--path-format=absolute", "--git-path", "refs/heads/topic/build.lock"))
    lock.touch()
    before = host_state(worktree)
    with pytest.raises(DispatchError, match="Git ref is locked"):
        _target_git.import_result(target, exchange)
    assert host_state(worktree) == before


@pytest.mark.skipif(sys.platform != "win32", reason="Windows sharing modes can block the checkout while allowing reads")
@pytest.mark.parametrize("blocked", ["checkout file", "ref file"])
@pytest.mark.integration
def test_failed_checkout_or_ref_commit_restores_host(worktree: Path, blocked: str) -> None:
    assert sys.platform == "win32"
    tracked = worktree / "z-locked.txt"
    tracked.write_text("host data\n", encoding="utf-8")
    git(worktree, "add", ".")
    git(worktree, "commit", "-qm", "add locked fixture")
    target, exchange, guest = stage(worktree)
    commit_result(guest)
    commit_result(guest, tracked.name)
    (guest / "new-folder").mkdir()
    commit_result(guest, "new-folder/new.txt")
    (worktree / "keep-empty").mkdir()
    (guest / "keep-empty").mkdir()
    commit_result(guest, "keep-empty/new.txt")
    git(guest, "bundle", "create", str(exchange.out / "result.bundle"), "refs/heads/legion-result")
    before = host_state(worktree)
    locked = tracked if blocked == "checkout file" else Path(git(worktree, "rev-parse", "--path-format=absolute", "--git-path", "refs/heads/topic/build"))
    handle = win32file.CreateFile(str(locked), win32con.GENERIC_READ, win32con.FILE_SHARE_READ, None, win32con.OPEN_EXISTING, 0, None)
    try:
        with pytest.raises(DispatchError, match="could not advance"):
            _target_git.import_result(target, exchange)
        assert host_state(worktree) == before
        assert tracked.read_text(encoding="utf-8") == "host data\n"
        assert not (worktree / "new-folder").exists()
        assert (worktree / "keep-empty").is_dir()
    finally:
        handle.Close()


@pytest.mark.parametrize("kind", ["missing", "directory", "empty", "oversized", "hardlink"])
def test_import_requires_a_bounded_regular_bundle(tmp_path: Path, kind: str) -> None:
    target = _target_git.Target(tmp_path, "a" * 40, "refs/heads/topic/build")
    exchange = make_exchange(tmp_path / ".legion/temp/exchange")
    source = exchange.out / "result.bundle"
    if kind == "directory":
        source.mkdir()
    elif kind == "empty":
        source.touch()
    elif kind == "oversized":
        with source.open("wb") as file:
            file.truncate(256 * 1024 * 1024 + 1)
    elif kind == "hardlink":
        original = exchange.out / "original.bundle"
        original.write_bytes(b"fixture")
        os.link(original, source)

    with pytest.raises(DispatchError, match="bounded regular Git bundle"):
        _target_git.import_result(target, exchange)
    assert not (exchange.root / "result.bundle").exists()


@pytest.mark.parametrize(
    ("path", "mode", "refusal"),
    [
        (".legion/configuration/example.txt", "100644", "result changes a Legion path"),
        (".legion/containers/analysis/Dockerfile", "100644", "result changes a Legion path"),
        (".LEGION ./settings.json", "000000", "result changes a Legion path"),
        ("LEGION~1/configuration/example.txt", "100644", "result changes a path with a short name"),
        ("nested/SHORT~2.txt", "100644", "result changes a path with a short name"),
        ("new-link", "120000", "result adds or changes a symbolic link"),
        ("tracked.txt", "120000", "result adds or changes a symbolic link"),
        ("nested/.legion/file", "100644", None),
        ("tracked.txt", "000000", None),
    ],
)
def test_result_path_validation(path: str, mode: str, refusal: str | None) -> None:
    assert _target_git.result_path_refusal(path, mode) == refusal


@pytest.fixture
def git_replies(monkeypatch: pytest.MonkeyPatch) -> dict[tuple[str, ...], bytes | None]:
    replies: dict[tuple[str, ...], bytes | None] = {}

    def run(command: list[str], **_kwargs: object) -> subprocess.CompletedProcess[bytes]:
        assert Path(command[0]).stem.lower() == "git"
        args = tuple(command[command.index("core.longpaths=true") + 1 :])
        output = replies[args]
        return subprocess.CompletedProcess(command, int(output is None), output or b"", b"")

    monkeypatch.setattr(subprocess, "run", run)
    return replies


@pytest.mark.parametrize("status", [b"M  tracked.txt\0", b" M tracked.txt\0", b"?? new.txt\0"], ids=["staged", "unstaged", "untracked"])
def test_capture_refuses_dirty_git_status(tmp_path: Path, git_replies: dict[tuple[str, ...], bytes | None], status: bytes) -> None:
    git_replies.update(
        {
            ("rev-parse", "--show-toplevel"): os.fsencode(tmp_path) + b"\n",
            ("rev-parse", "--is-shallow-repository"): b"false\n",
            ("config", "--get-regexp", r"^(extensions\.partialclone|remote\..*\.promisor)$"): None,
            ("config", "--type=bool", "--get", "core.sparseCheckout"): None,
            ("symbolic-ref", "--quiet", "HEAD"): b"refs/heads/topic/build\n",
            ("rev-parse", "--verify", "HEAD^{commit}"): b"a" * 40 + b"\n",
            ("config", "--type=bool", "--get", "commit.gpgSign"): None,
            ("ls-files", "-v", "--stage", "-z"): b"H 100644 " + b"b" * 40 + b" 0\ttracked.txt\0",
            ("check-attr", "--cached", "-z", "--stdin", "filter"): b"tracked.txt\0filter\0unspecified\0",
            ("status", "--porcelain=v1", "-z", "--untracked-files=all", "--no-renames"): status,
        }
    )
    with pytest.raises(DispatchError, match="needs a clean Git worktree"):
        _target_git.capture(tmp_path)


@pytest.mark.integration
def test_import_refuses_link_modes_without_modifying_host(worktree: Path) -> None:
    target, exchange, guest = stage(worktree)
    # Stage a link by mode so this runs even where creating a working-tree symlink needs privileges.
    blob = git(guest, "hash-object", "-w", "tracked.txt")
    git(guest, "update-index", "--add", "--cacheinfo", f"120000,{blob},new-link")
    git(guest, "commit", "-qm", "add link mode")
    git(guest, "bundle", "create", str(exchange.out / "result.bundle"), "refs/heads/legion-result")
    before = host_state(worktree)
    with pytest.raises(DispatchError, match="symbolic link"):
        _target_git.import_result(target, exchange)
    assert host_state(worktree) == before


@pytest.mark.integration
def test_import_keeps_a_preexisting_unchanged_link(worktree: Path) -> None:
    git(worktree, "config", "core.symlinks", "false")
    blob = git(worktree, "hash-object", "-w", "tracked.txt")
    git(worktree, "update-index", "--add", "--cacheinfo", f"120000,{blob},old-link")
    git(worktree, "commit", "-qm", "admitted link")
    git(worktree, "checkout-index", "--", "old-link")
    target, exchange, guest = stage(worktree)
    tip = commit_result(guest)
    git(guest, *_exchange_archive.result_bundle_args(target.commit, str(exchange.out / "result.bundle")))
    assert _target_git.import_result(target, exchange) == tip
    assert git(worktree, "ls-files", "--stage", "old-link").startswith(f"120000 {blob}")


@pytest.mark.parametrize("change", ["dirty", "moved", "switched", "ignored collision"])
@pytest.mark.integration
def test_import_refuses_changed_host_without_modifying_it(worktree: Path, change: str) -> None:
    target, exchange, guest = stage(worktree)
    path = "ignored.txt" if change == "ignored collision" else "tracked.txt"
    commit_result(guest, path)
    git(guest, "bundle", "create", str(exchange.out / "result.bundle"), "refs/heads/legion-result")
    if change == "dirty":
        (worktree / path).write_text("host edits", encoding="utf-8")
    elif change == "moved":
        git(worktree, "commit", "--allow-empty", "-qm", "host moved")
    elif change == "switched":
        git(worktree, "switch", "-qc", "different")
    else:
        (worktree / path).write_text("ignored host data", encoding="utf-8")
    before = host_state(worktree)
    with pytest.raises(DispatchError):
        _target_git.import_result(target, exchange)
    assert host_state(worktree) == before
    if change == "ignored collision":
        assert (worktree / path).read_text(encoding="utf-8") == "ignored host data"


@pytest.mark.parametrize("kind", ["unrelated", "corrupt", "filtered"])
@pytest.mark.integration
def test_import_refuses_invalid_bundle_without_modifying_host(worktree: Path, kind: str) -> None:
    target, exchange, guest = stage(worktree)
    bundle = exchange.out / "result.bundle"
    if kind == "unrelated":
        git(guest, "switch", "--orphan", "unrelated")
    commit_result(guest)
    if kind == "unrelated":
        git(guest, "branch", "-M", "legion-result")
    elif kind == "filtered":
        (guest / ".gitattributes").write_text("tracked.txt filter=custom\n", encoding="utf-8")
        git(guest, "add", ".gitattributes")
        git(guest, "commit", "-qm", "add filter")
    git(guest, "bundle", "create", str(bundle), "--branches", "--tags")
    if kind == "corrupt":
        bundle.write_bytes(bundle.read_bytes()[:-1])
    before = host_state(worktree)
    with pytest.raises(DispatchError):
        _target_git.import_result(target, exchange)
    assert host_state(worktree) == before


def test_bundle_advertises_only_branches(tmp_path: Path, git_replies: dict[tuple[str, ...], bytes | None]) -> None:
    target = _target_git.Target(tmp_path, "a" * 40, "refs/heads/topic/build")
    exchange = make_exchange(tmp_path / ".legion/temp/exchange")
    (exchange.out / "result.bundle").write_bytes(b"fixture")
    heads = f"{'b' * 40} refs/heads/legion-result\n{'c' * 40} refs/tags/extra\n".encode()

    git_replies.update(
        {
            ("init", "--quiet", "--template=", "--object-format=sha1"): b"",
            ("fetch", "--no-tags", "--no-write-fetch-head", "--no-recurse-submodules", "--no-auto-maintenance", tmp_path.as_uri(), target.commit): b"",
            ("bundle", "list-heads", str(exchange.root / "result.bundle")): heads,
        }
    )
    with pytest.raises(DispatchError, match="must advertise only branches"):
        _target_git.import_result(target, exchange)
