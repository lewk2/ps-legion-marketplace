import json
import logging
import os
import re
import shutil
from pathlib import Path
from types import SimpleNamespace

import pytest
from cli_runner import run
from filelock import FileLock
from test_pairing import (
    HISTORY,
    input_text,
    make_profile,
    prepared,
)
from test_teams import windows_vault
from teams_fakes import (
    FakeApp,
    activity,
    patch_probe,
    patch_sdk,
)

from legion.core import (
    _home,
    _settings_io,
    _stop_event,
    _validate,
)
from legion.core._launch_record import launch_path, publish_launch
from legion.core._settings_models import Agent, Channel, PersonalisationSettings
from legion.services.channels import (
    _listener,
    _queue,
    _teams,
    _teams_pairing,
)
from legion.services.repository import _repository

CLIENT = "11111111-1111-4111-8111-111111111111"
TENANT = "22222222-2222-4222-8222-222222222222"
VAULT_VALUE = "fixture-teams-secret"


class Pairing:
    def __init__(self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]) -> None:
        self.home = tmp_path / "home"
        self.repo = tmp_path / "repo"
        self.repo.mkdir()
        self.monkeypatch = monkeypatch
        self.capsys = capsys
        self.vault = windows_vault(self.home, monkeypatch)
        self.app = FakeApp()
        self.code = ""
        self.output = ""
        self.prompts: list[str] = []
        self.interrupt_vault_write = False
        self.app.serve = self.match

        patch_sdk(monkeypatch, self.app.configure)
        monkeypatch.setattr(_repository, "git", self.git)
        monkeypatch.setattr(self.vault, "set_password", self.store, raising=False)
        for guardian in ("keeper", "other"):
            make_profile(self.home, guardian)
        prepared(self.repo, "keeper")
        with _settings_io.writer(self.home, require_existing=False):
            _settings_io.save_locked(self.home, PersonalisationSettings.model_validate({"schemaVersion": 1, "agents": [], "channels": []}))

    def git(self, repo: Path, *arguments: str, failure: str) -> str:
        assert repo == self.repo
        if arguments == ("rev-parse", "--show-toplevel"):
            return str(self.repo) + "\n"
        if arguments == ("rev-parse", "--git-path", "info/exclude"):
            return ".git/info/exclude\n"
        assert arguments == ("ls-files", "--", ".legion/guardian"), failure
        return ""

    def store(self, service: str, user: str, secret: str) -> None:
        with FileLock(_home.guardians_lock(self.home), timeout=0):
            if self.interrupt_vault_write:
                self.vault.values.pop((service, user), None)
                raise OSError("fixture vault write interrupted after deleting the entry")
            self.vault.values[service, user] = secret

    def interrupt_settings_write(self, monkeypatch: pytest.MonkeyPatch) -> None:
        settings = _home.settings_path(self.home)
        replace = Path.replace

        def interrupted_write(path: Path, target: Path) -> Path:
            if target == settings:
                raise OSError("fixture settings write interrupted")
            return replace(path, target)

        monkeypatch.setattr(Path, "replace", interrupted_write)

    @property
    def row(self) -> Channel:
        [row] = _settings_io.load(self.home).channels
        return row

    def assign(self, guardian: str) -> None:
        (self.repo / ".legion/guardian").write_text(f"{guardian}\n", encoding="utf-8")

    def codex_account(self) -> None:
        with _settings_io.writer(self.home):
            settings = _settings_io.load(self.home)
            settings.agents.append(Agent.model_validate({"id": "codex-a", "tool": "codex", "configDir": "~/codex"}))
            _settings_io.save_locked(self.home, settings)

    def command(self, channel: str = "chat", *, guardian: str | None = None, inputs: tuple[str, ...] = (CLIENT, TENANT, VAULT_VALUE), confirm: str = "y\n") -> int:
        answers = iter(inputs)

        def hidden(prompt: str) -> str:
            self.prompts.append(prompt)
            return next(answers)

        self.prompts.clear()
        self.code = ""
        self.output = ""
        input_text(self.monkeypatch, confirm)
        self.monkeypatch.setattr("getpass.getpass", hidden)
        args = ["--home", str(self.home), "--repo", str(self.repo), "--pair", channel, "--kind", "teams"]
        if guardian:
            args.extend(["--guardian", guardian])
        result = run(args)
        printed = self.capsys.readouterr()
        self.output += printed.out + printed.err
        return result

    def ready(self, app: FakeApp) -> None:
        app.socket_mode.status = "ready"
        app.handlers["ready"](SimpleNamespace())

    def pairing_ready(self, app: FakeApp) -> None:
        self.ready(app)
        printed = self.capsys.readouterr()
        self.output += printed.out + printed.err
        displayed = re.search(r"^Teams pairing code: ([A-Za-z0-9_-]+)$", printed.out, re.MULTILINE)
        assert displayed
        self.code = displayed[1]

    async def message(self, app: FakeApp, *, sender: str | None = "fixture-sender", chat: str | None = "fixture-chat", tenant: str = TENANT, scope: str = "personal", text: str | None = None) -> None:
        await app.message(
            activity(
                text=self.code if text is None else text,
                conversation=SimpleNamespace(id=chat, tenant_id=tenant, conversation_type=scope),
                from_=SimpleNamespace(aad_object_id=sender),
            )
        )

    async def match(self, app: FakeApp) -> None:
        self.pairing_ready(app)
        await self.message(app)


@pytest.fixture
def pairing(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]) -> Pairing:
    return Pairing(tmp_path, monkeypatch, capsys)


def test_fast_start_adds_teams_alongside_telegram_without_a_client(pairing: Pairing) -> None:
    (pairing.repo / ".legion/guardian").unlink()
    with _settings_io.writer(pairing.home):
        settings = _settings_io.load(pairing.home)
        settings.channels.append(Channel(id="bot", guardian="keeper", kind="telegram", target="123"))
        _settings_io.save_locked(pairing.home, settings)
    answers = iter((CLIENT, TENANT, VAULT_VALUE))
    pairing.monkeypatch.setattr("getpass.getpass", lambda _prompt: next(answers))
    pairing.monkeypatch.setattr(_teams, "installed", lambda: True)
    input_text(pairing.monkeypatch, "1\n2\n1\n\ny\n")
    assert run(["--home", str(pairing.home), "--repo", str(pairing.repo)]) == 0
    assert "Pair a Teams channel" in pairing.output
    assert "Pair a Telegram channel" not in pairing.output
    rows = _settings_io.load(pairing.home).channels
    assert [(row.kind, row.id, row.guardian) for row in rows] == [("telegram", "bot", "keeper"), ("teams", "keeper-teams", "keeper")]


def test_teams_pairing_for_a_peer_preserves_the_assignment(pairing: Pairing) -> None:
    assert pairing.command(guardian="other") == 0, pairing.output
    assert pairing.row.guardian == "other"
    assert _repository.read_guardian(pairing.repo, pairing.home) == "keeper"


def test_pair_teams_without_a_coding_account_or_settings(pairing: Pairing) -> None:
    plugin = pairing.home.parent / "plugin"
    shutil.copytree(_validate.PLUGIN_ROOT / "skills", plugin / "skills")
    shutil.copy2(_validate.PLUGIN_ROOT / "tools.json", plugin / "tools.json")
    path = plugin / "skills/legion-teams/channel.json"
    descriptor = json.loads(path.read_bytes())
    descriptor["state"]["folder"] = "channels/custom"
    (path.parent / "references/tools/claude.md").unlink()
    path.write_text(json.dumps(descriptor), encoding="utf-8")
    pairing.monkeypatch.setattr(_validate, "PLUGIN_ROOT", plugin)
    _home.settings_path(pairing.home).unlink()
    assert pairing.command() == 0, pairing.output
    [row] = _settings_io.load(pairing.home).channels
    assert (row.id, row.kind, row.guardian) == ("chat", "teams", "keeper")
    binding = _teams.read_binding(pairing.home, row)
    assert (binding.client_id, binding.tenant_id, binding.sender_id, binding.conversation_id) == (CLIENT, TENANT, "fixture-sender", "fixture-chat")
    assert list(pairing.vault.values.values()) == [VAULT_VALUE]
    assert VAULT_VALUE not in pairing.output
    assert not (pairing.home / HISTORY).exists()
    assert not _home.inbox_root(pairing.home).exists()
    assert _teams.folder(pairing.home, row.id) == pairing.home / ".legion/channels/custom/chat"
    assert not (_teams.folder(pairing.home, row.id) / "listener.pid").exists()
    if os.name != "nt":
        assert (_teams.folder(pairing.home, row.id) / "binding.json").stat().st_mode & 0o777 == 0o600


def test_pairing_strips_surrounding_whitespace_from_the_secret(pairing: Pairing) -> None:
    assert pairing.command(inputs=(CLIENT, TENANT, f" \t{VAULT_VALUE} ")) == 0, pairing.output
    assert pairing.app.options["client_secret"] == VAULT_VALUE
    assert _teams.read_secret(pairing.home, pairing.row.id) == VAULT_VALUE


def test_pairing_displays_the_code_to_send_in_teams(pairing: Pairing, caplog: pytest.LogCaptureFixture) -> None:
    assert pairing.command() == 0
    assert "Teams pairing code:" in pairing.output
    alphabet = "ABCDEFGHJKLMNPQRSTUVWXYZ23456789"
    valid_code = bool(re.fullmatch(rf"[{alphabet}]{{5}}-[{alphabet}]{{5}}", pairing.code))
    assert valid_code, "Expected two groups of five characters from the Teams pairing alphabet"
    assert len(pairing.prompts) == 3
    assert pairing.code not in caplog.text
    assert pairing.code not in (_teams.folder(pairing.home, pairing.row.id) / "binding.json").read_text(encoding="utf-8")
    assert pairing.code not in _home.settings_path(pairing.home).read_text(encoding="utf-8")
    assert not _home.inbox_root(pairing.home).exists()


def test_public_teams_sdk_helpers_create_an_app_and_quiet_sdk_logs(pairing: Pairing) -> None:
    logger = logging.getLogger("microsoft_teams.apps")
    was_disabled = logger.disabled
    with _teams.quiet_sdk():
        assert logger.disabled
        assert _teams.new_app(CLIENT, TENANT, VAULT_VALUE) is pairing.app
    assert logger.disabled == was_disabled


@pytest.mark.parametrize(
    ("inputs", "error", "prompt_count"),
    [
        ((VAULT_VALUE,), "Teams bot client ID must be a GUID", 1),
        ((VAULT_VALUE, TENANT, CLIENT), "Teams bot client ID must be a GUID", 1),
        ((CLIENT, VAULT_VALUE), "Teams tenant ID must be a GUID", 2),
        ((CLIENT, TENANT, " "), "Teams client secret is required", 3),
    ],
)
def test_pairing_validates_each_hidden_field(pairing: Pairing, inputs: tuple[str, ...], error: str, prompt_count: int) -> None:
    assert pairing.command(inputs=inputs) == 1
    assert error in pairing.output
    assert VAULT_VALUE not in pairing.output
    assert len(pairing.prompts) == prompt_count
    assert not pairing.app.calls
    assert not pairing.vault.values
    assert not _settings_io.load(pairing.home).channels


def test_only_a_matching_personal_chat_can_bind_and_the_code_is_single_use(pairing: Pairing) -> None:
    first_code = "ABCD2-34567"
    characters = iter(first_code.replace("-", "") + "JKMN89PQRS")
    pairing.monkeypatch.setattr("secrets.choice", lambda _alphabet: next(characters))

    async def serve(app: FakeApp) -> None:
        await pairing.message(app, sender="before-ready", text=first_code)
        pairing.pairing_ready(app)
        await pairing.message(app, tenant=CLIENT)
        await pairing.message(app, scope="groupChat")
        await pairing.message(app, sender=None)
        await pairing.message(app, chat=None)
        await pairing.message(app, text="unmatched")
        await pairing.message(app, sender="extra-space", text=f" {pairing.code} ")
        await pairing.message(app, sender="ungrouped", text=pairing.code.replace("-", ""))
        await pairing.message(app, sender="verified", chat="personal")
        await pairing.message(app, sender="second", chat="other")

    pairing.app.serve = serve
    assert pairing.command() == 0, pairing.output
    assert "Confirm Teams chat personal from Entra sender verified" in pairing.output
    binding = _teams.read_binding(pairing.home, pairing.row)
    assert (binding.sender_id, binding.conversation_id) == ("verified", "personal")
    prior_code = pairing.code

    async def replay(app: FakeApp) -> None:
        pairing.pairing_ready(app)
        await pairing.message(app, text=prior_code, sender="replay", chat="other")
        await pairing.message(app, sender="verified", chat="personal")

    pairing.app.serve = replay
    assert pairing.command() == 0
    assert "skip: Teams channel chat (already done)" in pairing.output
    assert _teams.read_binding(pairing.home, pairing.row) == binding


@pytest.mark.parametrize("abort", ["decline", "expiry", "interrupt", "eof"])
def test_pairing_cancellation_and_expiry_leave_no_binding(pairing: Pairing, abort: str) -> None:
    async def serve(app: FakeApp) -> None:
        clock = [0.0]
        pairing.monkeypatch.setattr(_teams_pairing, "monotonic", lambda: clock[0])
        pairing.pairing_ready(app)
        clock[0] = 121
        await pairing.message(app)

    if abort == "expiry":
        pairing.app.serve = serve
        assert pairing.command() == 1
        assert "pairing code expired" in pairing.output
    elif abort == "eof":
        assert pairing.command(confirm="") == 0
        assert "Teams pairing cancelled." in pairing.output
    elif abort == "interrupt":

        def interrupt(_prompt: str) -> str:
            raise KeyboardInterrupt

        input_text(pairing.monkeypatch)
        pairing.monkeypatch.setattr("getpass.getpass", interrupt)
        assert run(["--home", str(pairing.home), "--repo", str(pairing.repo), "--pair", "chat", "--kind", "teams"]) == 0
        assert "Teams pairing cancelled." in pairing.capsys.readouterr().out
    else:
        assert pairing.command(confirm="n\n") == 0
        assert "Teams pairing cancelled." in pairing.output
    assert not pairing.vault.values
    assert not _settings_io.load(pairing.home).channels
    assert not list(_teams.folder(pairing.home, "chat").glob("*.pid"))


@pytest.mark.parametrize("problem", ["awake", "codex", "claude", "second-channel", "other-owner", "direct-add"])
def test_pairing_refuses_conflicting_admission(pairing: Pairing, problem: str) -> None:
    if problem == "awake":
        with _stop_event.registered(pairing.home, account=("codex", "codex-a"), launch_id="a" * 32, guardian="keeper", repo=_home.repo_key(pairing.repo)):
            assert pairing.command() == 1
        assert "keeper is already awake" in pairing.output
    elif problem in ("codex", "claude"):
        pid = _teams.folder(pairing.home, "chat") / ("bot.pid" if problem == "claude" else "listener.pid")
        pid.parent.mkdir(parents=True, exist_ok=True)
        pid.write_text(str(os.getpid()), encoding="ascii")
        assert pairing.command() == 1
        assert "Teams receiver for channel chat is still running" in pairing.output
        assert pid.exists()
    elif problem == "direct-add":
        assert run(["--home", str(pairing.home), "channel", "add", "--kind", "teams", "--id", "chat", "--guardian", "keeper", "--target", "fixture-key"]) == 1
        assert "Pair Teams with legion --pair chat --kind teams" in pairing.capsys.readouterr().err
    else:
        assert pairing.command() == 0
        pairing.app.calls.clear()
        if problem == "second-channel":
            assert pairing.command("extra") == 1
            assert "keeper already owns teams channel chat" in pairing.output
        else:
            pairing.assign("other")
            assert pairing.command() == 1
            assert "channel chat already exists" in pairing.output
    assert not pairing.prompts
    assert not pairing.app.calls


def test_repair_claim_refuses_launch_and_removal_until_pairing_finishes(pairing: Pairing) -> None:
    assert pairing.command() == 0
    pairing.codex_account()
    original = pairing.row
    patch_probe(pairing.monkeypatch, lambda *_args, **_kwargs: SimpleNamespace(returncode=0))

    async def competing(app: FakeApp) -> None:
        assert run(["--home", str(pairing.home), "--repo", str(pairing.repo)]) == 1
        assert "names live process" in pairing.capsys.readouterr().err
        assert run(["--home", str(pairing.home), "channel", "remove", "--id", "chat"]) == 1
        assert "Teams receiver for channel chat is still running" in pairing.capsys.readouterr().err
        await pairing.match(app)

    pairing.app.serve = competing
    assert pairing.command() == 0, pairing.output
    assert pairing.row == original
    assert not (pairing.home / HISTORY).exists()
    assert not (_teams.folder(pairing.home, original.id) / "pairing.lock").exists()


def test_new_pairing_refuses_removal_before_the_row_exists(pairing: Pairing) -> None:
    async def competing(app: FakeApp) -> None:
        assert not _settings_io.load(pairing.home).channels
        assert run(["--home", str(pairing.home), "channel", "remove", "--id", "chat"]) == 1
        assert "Teams receiver for channel chat is still running" in pairing.capsys.readouterr().err
        await pairing.match(app)

    pairing.app.serve = competing
    assert pairing.command() == 0, pairing.output
    assert pairing.row.id == "chat"


def test_repair_ignores_sdk_details_and_can_rotate_the_secret(pairing: Pairing, caplog: pytest.LogCaptureFixture) -> None:
    assert pairing.command() == 0
    original = pairing.row
    previous = _teams.read_binding(pairing.home, original)
    replacement = "fixture-replacement-secret"

    async def auth_error(_app: FakeApp) -> None:
        logging.getLogger("microsoft_teams.apps").error("unexpected credential %s", replacement)
        raise ValueError(replacement)

    pairing.app.serve = auth_error
    assert pairing.command(inputs=(CLIENT, TENANT, replacement)) == 1
    assert "socket authentication" in pairing.output
    assert "bot client ID, tenant ID and client secret" in pairing.output
    assert replacement not in pairing.output + caplog.text
    assert _teams.read_secret(pairing.home, original.id) == VAULT_VALUE
    assert _teams.read_binding(pairing.home, original) == previous

    async def wrong_dm(app: FakeApp) -> None:
        pairing.pairing_ready(app)
        await pairing.message(app, text="wrong code")

    pairing.app.serve = wrong_dm
    assert pairing.command(inputs=(CLIENT, TENANT, replacement)) == 1
    assert "before receiving the code" in pairing.output
    assert _teams.read_secret(pairing.home, original.id) == VAULT_VALUE

    pairing.app.serve = pairing.match
    assert pairing.command(inputs=(CLIENT, TENANT, replacement)) == 0
    assert pairing.row == original
    assert _teams.read_binding(pairing.home, original) == previous
    assert list(pairing.vault.values.values()) == [replacement]
    assert replacement not in pairing.output
    folder = _teams.folder(pairing.home, original.id)
    [binding_file] = folder.glob("binding*.json")
    assert replacement not in binding_file.read_text()


@pytest.mark.parametrize("change", ["sender", "chat", "client", "tenant", "missing"])
def test_repair_verifies_a_changed_identity_or_missing_chat(pairing: Pairing, change: str) -> None:
    assert pairing.command() == 0
    original = pairing.row
    client = "33333333-3333-4333-8333-333333333333" if change == "client" else CLIENT
    tenant = "44444444-4444-4444-8444-444444444444" if change == "tenant" else TENANT
    sender = "changed-sender" if change == "sender" else "fixture-sender"
    chat = "changed-chat" if change == "chat" else "fixture-chat"
    if change == "missing":
        (_teams.folder(pairing.home, original.id) / "binding.json").unlink()

    async def replacement(app: FakeApp) -> None:
        pairing.pairing_ready(app)
        await pairing.message(app, sender=sender, chat=chat, tenant=tenant)

    pairing.app.serve = replacement
    assert pairing.command(inputs=(client, tenant, "new-credential"), confirm="n\n") == 0
    assert pairing.row == original
    assert _teams.read_secret(pairing.home, original.id) == VAULT_VALUE
    assert pairing.command(inputs=(client, tenant, "new-credential")) == 0
    assert pairing.row == original
    binding = _teams.read_binding(pairing.home, pairing.row)
    assert (binding.client_id, binding.tenant_id, binding.sender_id, binding.conversation_id) == (client, tenant, sender, chat)
    assert _teams.read_secret(pairing.home, pairing.row.id) == "new-credential"
    assert list(pairing.vault.values.values()) == ["new-credential"]


def test_interrupted_first_vault_write_leaves_a_binding_that_channel_remove_can_clear(pairing: Pairing) -> None:
    with pairing.monkeypatch.context() as interrupt:
        interrupt.setattr(pairing, "interrupt_vault_write", True)
        assert pairing.command() == 1
        assert "vault write for client secret failed" in pairing.output

    assert not _settings_io.load(pairing.home).channels
    binding = _teams.binding_at(pairing.home, "chat")
    assert binding is not None
    assert binding.conversation_id == "fixture-chat"
    assert run(["--home", str(pairing.home), "channel", "remove", "--id", "chat"]) == 0
    assert _teams.binding_at(pairing.home, "chat") is None
    assert not pairing.vault.values
    assert pairing.command("new-chat") == 0, pairing.output


def test_interrupted_vault_write_can_be_repaired_by_pairing_again(pairing: Pairing) -> None:
    assert pairing.command() == 0
    original = pairing.row
    binding = _teams.read_binding(pairing.home, original)
    replacement = "fixture-replacement-secret"
    new_client = "55555555-5555-4555-8555-555555555555"

    with pairing.monkeypatch.context() as interrupt:
        interrupt.setattr(pairing, "interrupt_vault_write", True)
        assert pairing.command(inputs=(new_client, TENANT, replacement)) == 1
        assert "vault write for client secret failed" in pairing.output
        assert replacement not in pairing.output

    assert pairing.row == original
    assert _teams.read_binding(pairing.home, original) == binding
    assert not pairing.vault.values
    assert pairing.command(inputs=(new_client, TENANT, replacement)) == 0, pairing.output
    assert pairing.row == original
    assert _teams.read_binding(pairing.home, original) == binding.model_copy(update={"client_id": new_client})
    assert list(pairing.vault.values.values()) == [replacement]


@pytest.mark.parametrize("has_settings", [True, False], ids=["existing-settings", "first-pairing"])
def test_reserved_bot_refusal_explains_how_to_remove_interrupted_pairing(pairing: Pairing, has_settings: bool) -> None:
    settings = _home.settings_path(pairing.home)
    if not has_settings:
        settings.unlink()
    with pairing.monkeypatch.context() as interrupt:
        pairing.interrupt_settings_write(interrupt)
        assert pairing.command() == 1
        assert "fixture settings write interrupted" in pairing.output
    assert list(pairing.vault.values.values()) == [VAULT_VALUE]
    assert pairing.command("new-chat") == 1
    refusal = pairing.output
    remove = ["--home", str(pairing.home), "channel", "remove", "--id", "chat"]
    assert run(remove) == 0, pairing.capsys.readouterr().err
    assert not pairing.vault.values
    assert settings.is_file() == has_settings
    assert pairing.command("new-chat") == 0, pairing.output
    assert "use that channel ID or remove it with legion channel remove --id chat" in refusal


def test_removed_bot_can_pair_under_a_new_channel_id(pairing: Pairing) -> None:
    assert pairing.command() == 0
    assert run(["--home", str(pairing.home), "channel", "remove", "--id", "chat"]) == 0
    assert not pairing.vault.values
    assert pairing.command("new-chat") == 0, pairing.output
    assert pairing.row.id == "new-chat"


def test_receiver_only_accepts_the_sender_verified_by_pairing(pairing: Pairing) -> None:
    assert pairing.command() == 0
    pairing.codex_account()
    launch = "a" * 32
    row = pairing.row
    publish_launch(launch_path(pairing.home, launch), "codex", "codex-a", guardian=row.guardian, repo=pairing.repo, channel=row.id, channel_kind="teams")

    async def serve(app: FakeApp) -> None:
        pairing.ready(app)
        await pairing.message(app, sender="other-sender", text="other")
        await pairing.message(app, text="verified")

    pairing.app.serve = serve
    pairing.monkeypatch.setenv("LEGION_LAUNCH_ID", launch)
    with _stop_event.registered(pairing.home, account=("codex", "codex-a"), launch_id=launch, guardian=row.guardian, repo=_home.repo_key(pairing.repo)):
        assert _listener.run(row.id, pairing.repo, launch, home=pairing.home) == 0
        batch = _queue.read_batch(pairing.home, None, pytest.fail)
    assert [message.text for message in batch.messages] == ["verified"]
