from legion.core import _exchange_archive as exchange
from legion.services.runs._named_run import Launch


def test_exchange_shape_is_pinned_to_protocol_five() -> None:
    assert exchange.EXCHANGE_PROTOCOL == 5
    assert set(Launch.model_fields) == {"args", "stdin", "mode", "author", "session"}
    assert exchange.VERBS == (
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
    assert (exchange.INPUT_BRIEF, exchange.INPUT_PACK, exchange.INPUT_LAUNCH, exchange.INBOX) == ("brief.md", "input.pack", "launch.json", "inbox")
    assert exchange.RESULT_MANIFEST == "result.json"
    assert {"report.md", "report.md.last.md", "stdout.tail", "stderr.tail", "result.bundle", "result.json"} == exchange.RESULT_LIMITS.keys()
    assert {"exit", "stopped", "session", "hit", "ended", "artifacts"} == exchange.RESULT_KEYS
    assert {"size", "sha256"} == exchange.ARTIFACT_KEYS
