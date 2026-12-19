import io
import json
import os
import shutil
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import pytest
from cli_runner import run
from launcher_fakes import recording_cli
from teams_fakes import patch_probe, write_teams_binding

from legion.core._home import REQUIRED_FILES
from waiting import eventually

from legion.core import _settings_io, _validate
from legion.services.channels import _teams

PROFILE = ".legion/guardians/first/profile.md"
SETTINGS = ".legion/configuration/personalisation.json"
HISTORY = ".legion/state/overseer-launches.json"
FOLDER = ".legion/channels/telegram/bot"


def make_repo(repo: Path) -> Path:
    repo.mkdir()
    git = shutil.which("git")
    assert git
    subprocess.run([git, "init", "--quiet", str(repo)], check=True)
    subprocess.run([git, "-C", str(repo), "config", "user.name", "Fixture"], check=True)
    subprocess.run([git, "-C", str(repo), "config", "user.email", "fixture@example.invalid"], check=True)
    return repo


def make_profile(home: Path, guardian: str) -> None:
    path = home / ".legion/guardians" / guardian / "profile.md"
    path.parent.mkdir(parents=True)
    path.write_text(f"# {guardian}\n", encoding="utf-8")


def input_text(monkeypatch: pytest.MonkeyPatch, text: str = "", *, terminal: bool = True) -> None:
    stream = io.StringIO(text)
    monkeypatch.setattr(stream, "isatty", lambda: terminal)
    monkeypatch.setattr(sys, "stdin", stream)


@pytest.fixture
def session(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> tuple[Path, Path, Path]:
    repo = make_repo(tmp_path / "repo")
    home = tmp_path / "home"
    record = tmp_path / "record.json"
    program = recording_cli(tmp_path / "bin", record)
    settings = home / SETTINGS
    settings.parent.mkdir(parents=True)
    settings.write_text(
        json.dumps(
            {
                "schemaVersion": 1,
                "channels": [],
                "agents": [
                    {"id": "claude-a", "tool": "claude", "configDir": "~/claude", "command": str(program)},
                    {"id": "codex-a", "tool": "codex", "configDir": "~/codex", "command": str(program)},
                ],
            }
        ),
        encoding="utf-8",
    )
    make_profile(home, "first")
    monkeypatch.chdir(repo)
    monkeypatch.setenv("LEGION_HOME", str(home))
    for variable in ("CLAUDE_CONFIG_DIR", "CODEX_HOME", "COPILOT_HOME", "TELEGRAM_STATE_DIR", "TELEGRAM_BOT_TOKEN"):
        monkeypatch.setenv(variable, str(home / "decoy"))
    which = shutil.which
    monkeypatch.setattr(shutil, "which", lambda name, *args, **kwargs: None if name in {"wt", "claude", "codex", "copilot", "az"} else which(name, *args, **kwargs))
    input_text(monkeypatch)
    return home, repo, record


def words(home: Path, repo: Path, guardian: str = "first") -> list[str]:
    return ["--home", str(home), "--repo", str(repo), "--guardian", guardian, "--pair", "bot"]


def added(home: Path, guardian: str = "first", target: str = "123") -> list[str]:
    return ["--home", str(home), "channel", "add", "--id", "bot", "--kind", "telegram", "--target", target, "--guardian", guardian]


def configure(home: Path) -> Path:
    folder = home / FOLDER
    folder.mkdir(parents=True, exist_ok=True)
    (folder / ".env").write_text("TELEGRAM_BOT_TOKEN=fixture-secret\n", encoding="utf-8")
    return folder


def prepared(repo: Path, guardian: str) -> None:
    for name in REQUIRED_FILES:
        path = repo / ".legion" / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text('{"schemaVersion":1}' if name.endswith(".json") else "fixture", encoding="utf-8")
    (repo / ".legion/guardian").write_text(f"{guardian}\n", encoding="utf-8")


def assert_unprepared(home: Path, repo: Path, record: Path) -> None:
    assert not (repo / ".legion").exists()
    assert not (home / HISTORY).exists()
    assert not (home / FOLDER).exists()
    assert not record.exists()
    assert list((home / ".legion/guardians").iterdir()) == [(home / PROFILE).parent]


def test_launcher_help_describes_both_pairing_flows(capsys: pytest.CaptureFixture[str]) -> None:
    assert run(["--pair", "chat", "--help"]) == 0
    help_text = " ".join(capsys.readouterr().out.split())
    assert "telegram (default, opens Claude)" in help_text
    assert "teams (pairs or repairs in the console)" in help_text


@pytest.mark.integration
@pytest.mark.parametrize(
    ("case", "error"),
    [
        ("bad-id", "must match"),
        ("channel", "--pair cannot be combined with --channel or --no-channel"),
        ("no-channel", "--pair cannot be combined with --channel or --no-channel"),
        ("existing", "channel bot already exists"),
        ("owns-kind", "first already owns telegram channel other"),
        ("linked-parent", "contains a link"),
        ("unattended", "pairing requires an interactive terminal"),
        ("codex-tool", "pairing requires a Claude account"),
        ("codex-account", "pairing requires a Claude account"),
        ("foundry", "pairing requires a Claude subscription account"),
        ("no-claude", "pairing requires a Claude subscription account"),
        ("container", "pairing requires a Claude subscription account"),
        ("explicit-container", "runs in a local container"),
    ],
)
def test_pair_refuses_before_any_mutation(
    session: tuple[Path, Path, Path],
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    case: str,
    error: str,
) -> None:
    home, repo, record = session
    args = words(home, repo)
    if case == "bad-id":
        args[-1] = "../escape"
    elif case == "channel":
        args += ["--channel", "other"]
    elif case == "no-channel":
        args += ["--no-channel"]
    elif case in ("existing", "owns-kind", "foundry", "no-claude", "container", "explicit-container"):
        data = json.loads((home / SETTINGS).read_text(encoding="utf-8"))
        if case == "foundry":
            del data["agents"][0]["command"]
            data["agents"][0]["provider"] = {"kind": "foundry", "endpoint": "https://fixture.cognitiveservices.azure.com", "default": "fixture", "deployments": [{"name": "fixture"}]}
            args += ["--account", "claude-a"]
        elif case == "no-claude":
            data["agents"].pop(0)
        elif case in ("container", "explicit-container"):
            del data["agents"][0]["command"]
            data["agents"][0]["worker"] = "container"
            if case == "explicit-container":
                args += ["--account", "claude-a"]
        else:
            data["channels"] = [{"id": "bot" if case == "existing" else "other", "kind": "telegram", "target": "123", "guardian": "first"}]
        (home / SETTINGS).write_text(json.dumps(data), encoding="utf-8")
    elif case == "linked-parent":
        link = (home / FOLDER).parent
        link.parent.mkdir()
        target = home / "elsewhere"
        target.mkdir()
        if sys.platform == "win32":
            cmd = shutil.which("cmd.exe")
            assert cmd
            subprocess.run([cmd, "/d", "/c", "mklink", "/J", str(link), str(target)], check=True, capture_output=True)
        else:
            link.symlink_to(target, target_is_directory=True)
    elif case == "unattended":
        input_text(monkeypatch, terminal=False)
    elif case == "codex-tool":
        args += ["--tool", "codex"]
    else:
        args += ["--account", "codex-a"]
    before = (home / SETTINGS).read_bytes()
    assert run(args) == 1
    [line] = capsys.readouterr().err.splitlines()
    assert error in line
    assert (home / SETTINGS).read_bytes() == before
    assert_unprepared(home, repo, record)


@pytest.mark.integration
def test_kind_without_pairing_refuses_in_one_line_and_leaves_nothing(
    session: tuple[Path, Path, Path],
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    home, repo, record = session
    plugin = tmp_path / "plugin"
    shutil.copytree(_validate.PLUGIN_ROOT / "skills", plugin / "skills")
    shutil.copyfile(_validate.PLUGIN_ROOT / "tools.json", plugin / "tools.json")
    fixture = plugin / "skills/legion-fixture/channel.json"
    fixture.parent.mkdir()
    fixture.write_text('{"schemaVersion":1,"id":"fixture"}', encoding="utf-8")
    monkeypatch.setattr(_validate, "PLUGIN_ROOT", plugin)
    input_text(monkeypatch, terminal=False)
    assert run([*words(home, repo), "--kind", "fixture"]) == 1
    assert capsys.readouterr().err.splitlines() == ["fixture does not support pairing"]
    assert_unprepared(home, repo, record)
    assert not (home / ".legion/channels").exists()


@pytest.mark.integration
def test_first_run_creates_the_folder_exclusively_and_persists_a_new_guardian(
    session: tuple[Path, Path, Path],
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    home, repo, record = session
    input_text(monkeypatch, "2\nSecond\nPlain.\n9\n2\n9\n1\nBad id\n\nmaybe\ny\n")
    assert run(["--home", str(home)]) == 0
    folder = (home / FOLDER).with_name("second-telegram")
    output = capsys.readouterr().out
    assert "2) Pair a Telegram channel" in output.splitlines()
    assert output.count("How do you want to connect?") == 2
    assert output.count("Which channel?") == 2
    assert "1) Create a new channel\n" in output
    assert output.count("Channel id [second-telegram]") == 2
    assert "id 'Bad id' must match" in output
    assert "Answer yes or no." in output
    assert "BotFather" in output
    assert "/newbot" in output
    assert str(folder / ".env") in output
    assert "legion --pair second-telegram --kind telegram" in output
    assert list(folder.iterdir()) == []
    assert (repo / ".legion/configuration/project.json").is_file()
    assert (repo / ".legion/guardian").read_text(encoding="utf-8") == "second\n"
    assert (home / ".legion/guardians/second/profile.md").read_text(encoding="utf-8") == "# Second\n\n## Persona and tone\nPlain.\n"
    assert not (home / HISTORY).exists()
    assert not record.exists()
    assert run(["--home", str(home), "--pair", "second-telegram"]) == 0
    assert str(folder / ".env") in capsys.readouterr().out


@pytest.mark.integration
def test_fast_start_lists_channel_owners_and_pairs_the_free_folder(
    session: tuple[Path, Path, Path],
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    home, repo, record = session
    assert run(added(home)) == 0
    (home / PROFILE).write_text("# First Guardian\n", encoding="utf-8")
    free = (home / FOLDER).with_name("free")
    free.mkdir(parents=True)
    (free / ".env").write_text("TELEGRAM_BOT_TOKEN=fixture-secret\n", encoding="utf-8")
    free.with_name(".none").mkdir()
    input_text(monkeypatch, "2\nSecond\n\n2\n1\n3\nbot\nfree\nfree-new\ny\n")

    # The create entry rejects both a binding and a prepared folder with the same ID.
    assert run(["--home", str(home)]) == 0
    output = capsys.readouterr().out
    assert "1) bot (occupied by First Guardian)\n" in output
    assert "2) free" in output.splitlines()
    assert "3) Create a new channel" in output.splitlines()
    assert ".none" not in output
    assert "bot is occupied by First Guardian.\nWhich channel?" in output
    assert "channel bot already exists" in output
    assert "channel free already exists" in output
    assert free.with_name("free-new").is_dir()
    assert not record.exists()

    # A different repository can reuse the unbound folder in an actual pairing session.
    repo = make_repo(repo.with_name("other"))
    (home / PROFILE).write_text("## Persona and tone\n\nUse short replies.\n", encoding="utf-8")
    input_text(monkeypatch, "3\nThird\n\n2\n1\n2\ny\n")
    assert run(["--home", str(home), "--repo", str(repo), "--account", "claude-a"]) == 0
    output = capsys.readouterr().out
    assert "1) bot (occupied by first)\n" in output
    assert "bot is occupied by first.\nWhich channel?" in output
    assert "fixture-secret" not in output
    child = json.loads(record.read_bytes())
    assert child["environment"]["TELEGRAM_STATE_DIR"] == str(free)
    assert child["environment"]["LEGION_PAIRING"] == "free"
    assert child["environment"]["LEGION_PAIRING_KIND"] == "telegram"
    assert child["receipt"]["guardian"] == "third"
    assert json.loads((home / SETTINGS).read_bytes())["channels"][0]["guardian"] == "first"


@pytest.mark.integration
def test_fast_start_uses_pairing_kind_and_steps_from_a_second_descriptor(
    session: tuple[Path, Path, Path],
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    home, _repo, record = session
    plugin = tmp_path / "plugin"
    shutil.copytree(_validate.PLUGIN_ROOT / "skills", plugin / "skills")
    shutil.copyfile(_validate.PLUGIN_ROOT / "tools.json", plugin / "tools.json")
    fixtures = Path(__file__).resolve().parents[2] / "fixtures/channels"
    for kind in ("fixture-channel", "fixture-chat"):
        shutil.copytree(fixtures / f"legion-{kind}", plugin / "skills" / f"legion-{kind}")
    monkeypatch.setattr(_validate, "PLUGIN_ROOT", plugin)
    input_text(monkeypatch, "2\nSecond\n\n2\n1\n\ny\n")

    assert run(["--home", str(home)]) == 0
    output = capsys.readouterr().out
    assert "1) Console only" in output
    assert "2) Pair a Fixture Chat channel" in output.splitlines()
    assert "3) Pair a Telegram channel" in output.splitlines()
    assert "1) Create a new channel\n" in output
    assert "Fixture Chat setup starts here." in output
    assert "Channel id [second-fixture-chat]" in output
    folder = home / ".legion/channels/fixture-chat/second-fixture-chat"
    assert f"Save the fixture credential privately in {folder / 'secret.txt'}." in output
    assert "legion --pair second-fixture-chat --kind fixture-chat" in output
    assert folder.is_dir()
    assert not record.exists()

    (folder / "secret.txt").touch()
    assert run(["--home", str(home), "--pair", "second-fixture-chat", "--kind", "fixture-chat"]) == 0
    child = json.loads(record.read_bytes())
    assert child["environment"]["FIXTURE_CLAUDE_DIR"] == str(folder)
    assert child["environment"]["LEGION_PAIRING_KIND"] == "fixture-chat"


@pytest.mark.integration
@pytest.mark.parametrize("interrupt", [False, True])
def test_fast_start_can_abort_at_the_channel_id(
    session: tuple[Path, Path, Path],
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    interrupt: bool,
) -> None:
    home, repo, record = session

    class Answers(io.StringIO):
        def readline(self, size: int = -1, /) -> str:
            line = super().readline(size)
            if not line and interrupt:
                raise KeyboardInterrupt
            return line

        def isatty(self) -> bool:
            return True

    monkeypatch.setattr(sys, "stdin", Answers("2\nSecond\n\n2\n1\n"))
    assert run(["--home", str(home)]) == 1
    output = capsys.readouterr()
    assert "Channel id [second-telegram]" in output.out
    assert output.err.strip() == "Aborted!"
    assert_unprepared(home, repo, record)
    assert not (home / ".legion/channels").exists()


@pytest.mark.integration
def test_two_pairing_creators_leave_one_folder(session: tuple[Path, Path, Path], tmp_path: Path) -> None:
    home, repo, record = session
    other = make_repo(tmp_path / "other")
    make_profile(home, "second")
    prepared(repo, "first")
    prepared(other, "second")
    with ThreadPoolExecutor(max_workers=2) as pool:
        first = pool.submit(run, words(home, repo))
        second = pool.submit(run, words(home, other, "second"))
        assert [first.result(timeout=20), second.result(timeout=20)] == [0, 0]
    assert list((home / FOLDER).parent.iterdir()) == [home / FOLDER]
    assert list((home / FOLDER).iterdir()) == []
    assert not record.exists()


@pytest.mark.integration
def test_rerun_without_the_token_file_repeats_the_instruction(
    session: tuple[Path, Path, Path],
    capsys: pytest.CaptureFixture[str],
) -> None:
    home, repo, record = session
    prepared(repo, "first")
    for _ in range(2):
        assert run(words(home, repo)) == 0
        output = capsys.readouterr()
        assert f"Save the token privately in {home / FOLDER / '.env'}" in output.out
        assert "run this again to open Claude for pairing." in output.out
        assert output.err == ""
    assert not record.exists()


@pytest.mark.integration
def test_second_run_starts_claude_in_the_pairing_folder(
    session: tuple[Path, Path, Path],
    capsys: pytest.CaptureFixture[str],
) -> None:
    home, repo, record = session
    prepared(repo, "first")
    folder = configure(home)
    path = home / HISTORY
    path.parent.mkdir(parents=True)
    path.write_text(json.dumps({str(repo.resolve()): {"account": "codex-a", "guardian": "first", "channels": ["previous"]}}), encoding="utf-8")
    original = path.read_bytes()
    assert run(words(home, repo)) == 0
    child = json.loads(record.read_text(encoding="utf-8"))
    index = child["argv"].index("--channels")
    assert child["argv"][index : index + 2] == ["--channels", "plugin:telegram@claude-plugins-official"]
    assert child["environment"]["TELEGRAM_STATE_DIR"] == str(folder)
    assert child["environment"]["LEGION_PAIRING"] == "bot"
    assert child["environment"]["LEGION_PAIRING_KIND"] == "telegram"
    assert child["environment"]["TELEGRAM_BOT_TOKEN"] is False
    assert child["receipt"]["channel"] == ""
    assert child["receipt"]["guardian"] == "first"
    assert path.read_bytes() == original
    output = capsys.readouterr()
    assert "fixture-secret" not in output.out + output.err


@pytest.mark.integration
def test_pairing_checks_both_receiver_pid_files(
    session: tuple[Path, Path, Path],
    capsys: pytest.CaptureFixture[str],
) -> None:
    home, repo, record = session
    prepared(repo, "first")
    folder = configure(home)
    for filename in ("bot.pid", "listener.pid"):
        path = folder / filename
        path.write_text(str(os.getpid()), encoding="utf-8")
        assert run(words(home, repo)) == 1
        assert capsys.readouterr().err.splitlines() == [f"{path} names live process {os.getpid()}. Close that receiver, or delete the file if none runs."]
        path.unlink()
    assert not record.exists()


def wait_for_record(record: Path) -> None:
    eventually(record.is_file, "fake Claude to record its startup")


def hold_receiver(record: Path) -> Path:
    script = record.parent / "bin/record.py"
    release = record.with_suffix(".release")
    # Keep the fake child alive without publishing a receiver PID.
    with script.open("a", encoding="utf-8") as stream:
        stream.write(f"import time\nfor _ in range(300):\n    if Path({str(release)!r}).exists():\n        break\n    time.sleep(0.05)\n")
    return release


@pytest.mark.integration
def test_two_second_runs_cannot_share_the_folder(
    session: tuple[Path, Path, Path],
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    home, repo, record = session
    other = make_repo(tmp_path / "other")
    make_profile(home, "second")
    prepared(repo, "first")
    prepared(other, "second")
    configure(home)
    release = hold_receiver(record)

    def competing() -> None:
        try:
            wait_for_record(record)
            assert run(words(home, other, "second")) == 1
            assert capsys.readouterr().err.splitlines() == ["channel bot is being paired in another session"]
        finally:
            release.touch()

    # The pairing runs in the main thread, where the launcher may install signal handlers.
    with ThreadPoolExecutor(max_workers=1) as pool:
        checks = pool.submit(competing)
        assert run(words(home, repo)) == 0
        checks.result(timeout=20)
    assert run(words(home, other, "second")) == 0


@pytest.mark.integration
def test_channel_add_from_the_pairing_session_completes(
    session: tuple[Path, Path, Path],
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    home, repo, record = session
    other = make_repo(tmp_path / "other")
    make_profile(home, "second")
    prepared(repo, "first")
    prepared(other, "second")
    configure(home)
    release = hold_receiver(record)

    def competing() -> None:
        try:
            wait_for_record(record)
            assert run(added(home)) == 0
            assert run(words(home, other, "second")) == 1
            assert "channel bot already exists" in capsys.readouterr().err.splitlines()
        finally:
            release.touch()

    # The pairing runs in the main thread, where the launcher may install signal handlers.
    with ThreadPoolExecutor(max_workers=1) as pool:
        checks = pool.submit(competing)
        assert run(words(home, repo)) == 0
        checks.result(timeout=20)
    assert run(["--home", str(home), "--repo", str(repo), "--account", "claude-a"]) == 0
    child = json.loads(record.read_text(encoding="utf-8"))
    assert child["receipt"]["channel"] == "bot"
    assert "LEGION_PAIRING" not in child["environment"]
    assert "LEGION_PAIRING_KIND" not in child["environment"]


@pytest.mark.integration
def test_pairing_rechecks_bindings_before_repository_setup(
    session: tuple[Path, Path, Path],
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    home, repo, record = session
    make_profile(home, "second")

    class SetupAnswer(io.StringIO):
        def readline(self, size: int = -1, /) -> str:
            # Another session saves the ID while this launch waits for setup consent.
            assert run(added(home, "second")) == 0
            return super().readline(size)

        def isatty(self) -> bool:
            return True

    monkeypatch.setattr(sys, "stdin", SetupAnswer("y\n"))
    assert run(words(home, repo)) == 1
    assert capsys.readouterr().err.splitlines() == ["channel bot already exists"]
    assert not (repo / ".legion").exists()
    assert not (home / FOLDER).exists()
    assert not record.exists()


@pytest.mark.integration
def test_channel_add_with_an_explicit_home_writes_only_that_home(
    session: tuple[Path, Path, Path],
    tmp_path: Path,
) -> None:
    home, repo, record = session
    other = tmp_path / "other-home"
    settings = other / SETTINGS
    settings.parent.mkdir(parents=True)
    settings.write_bytes((home / SETTINGS).read_bytes())
    make_profile(other, "first")
    assert run(added(home, target="456")) == 0
    original = (home / SETTINGS).read_bytes()
    prepared(repo, "first")
    configure(other)
    assert run(words(other, repo)) == 0
    child = json.loads(record.read_text(encoding="utf-8"))
    assert child["environment"]["LEGION_HOME"] == str(other)
    assert run(added(other)) == 0
    assert (home / SETTINGS).read_bytes() == original
    assert json.loads(original)["channels"][0]["target"] == "456"
    assert json.loads(settings.read_bytes())["channels"][0]["target"] == "123"


@pytest.mark.integration
def test_interrupted_pair_resumes_with_the_same_id(
    session: tuple[Path, Path, Path],
    capsys: pytest.CaptureFixture[str],
) -> None:
    home, repo, record = session
    prepared(repo, "first")
    assert run(words(home, repo)) == 0
    folder = configure(home)
    script = record.parent / "bin/record.py"
    original = script.read_text(encoding="utf-8")
    script.write_text(original + "\nraise SystemExit(9)\n", encoding="utf-8")
    assert run(words(home, repo)) == 9
    assert "the launch failed with exit code 9" in capsys.readouterr().err
    script.write_text(original, encoding="utf-8")
    assert run(words(home, repo)) == 0
    assert json.loads(record.read_bytes())["environment"]["TELEGRAM_STATE_DIR"] == str(folder)
    assert not (home / HISTORY).exists()


@pytest.mark.integration
def test_fast_start_offers_console_only_or_the_same_pairing_entry(
    session: tuple[Path, Path, Path],
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    home, _repo, record = session
    monkeypatch.setenv("LEGION_PAIRING", "inherited")
    monkeypatch.setenv("LEGION_PAIRING_KIND", "inherited")
    input_text(monkeypatch, "1\n1\n1\ny\n")
    assert run(["--home", str(home)]) == 0
    output = capsys.readouterr().out
    assert "1) Console only" in output
    assert "2) Pair a Telegram channel" in output.splitlines()
    assert not (home / FOLDER).exists()
    child = json.loads(record.read_bytes())
    assert child["receipt"]["channel"] == ""
    assert "LEGION_PAIRING" not in child["environment"]
    assert "LEGION_PAIRING_KIND" not in child["environment"]


@pytest.mark.integration
def test_fast_start_console_choice_keeps_the_owned_channel(
    session: tuple[Path, Path, Path],
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    home, _repo, record = session
    plugin = tmp_path / "plugin"
    shutil.copytree(_validate.PLUGIN_ROOT / "skills", plugin / "skills")
    shutil.copyfile(_validate.PLUGIN_ROOT / "tools.json", plugin / "tools.json")
    fixture = Path(__file__).resolve().parents[2] / "fixtures/channels/legion-fixture-chat"
    shutil.copytree(fixture, plugin / "skills" / fixture.name)
    monkeypatch.setattr(_validate, "PLUGIN_ROOT", plugin)
    assert run(added(home)) == 0
    folder = configure(home)
    input_text(monkeypatch, "1\n1\n1\ny\n")

    assert run(["--home", str(home)]) == 0
    output = capsys.readouterr().out
    assert "1) Console only" in output
    assert "2) Pair a Fixture Chat channel" in output.splitlines()
    assert "starting overseer: claude-a, channel bot" in output
    child = json.loads(record.read_bytes())
    assert child["receipt"]["channel"] == "bot"
    assert child["environment"]["TELEGRAM_STATE_DIR"] == str(folder)


@pytest.mark.integration
def test_fast_start_offers_telegram_and_preserves_the_owned_teams_channel(session: tuple[Path, Path, Path], monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]) -> None:
    home, _repo, record = session
    path = home / SETTINGS
    data = json.loads(path.read_bytes())
    data["channels"] = [{"id": "chat", "kind": "teams", "target": "fixture-key", "guardian": "first"}]
    path.write_text(json.dumps(data), encoding="utf-8")
    [row] = _settings_io.load(home).channels
    write_teams_binding(home, row)
    patch_probe(monkeypatch, lambda command, **_options: subprocess.CompletedProcess(command, _teams.CheckCode.READY))
    input_text(monkeypatch, "1\n1\n1\ny\n")
    assert run(["--home", str(home)]) == 0
    output = capsys.readouterr()
    assert "Pair a Telegram channel" in output.out
    assert "Pair a Teams channel" not in output.out
    assert output.err.splitlines() == ["Teams on Claude: look for 'Channel notifications registered' in Claude's MCP log for the Legion Teams server before sending a DM"]
    child = json.loads(record.read_bytes())
    assert child["receipt"]["channel"] == "chat"
    assert (home / HISTORY).exists()
    input_text(monkeypatch)
    assert run(["--home", str(home), "--pair", "bot", "--kind", "telegram"]) == 0
    assert (home / FOLDER).is_dir()
