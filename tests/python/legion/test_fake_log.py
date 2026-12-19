import json
from pathlib import Path

from fake_log import append_json_line


def test_append_leaves_only_the_log_in_its_folder(tmp_path: Path) -> None:
    log = tmp_path / "calls.jsonl"

    append_json_line(log, ["docker", "info"])
    append_json_line(log, {"argv": ["docker", "ps"]})

    assert [path.name for path in tmp_path.iterdir()] == ["calls.jsonl"]
    assert [json.loads(line) for line in log.read_text(encoding="utf-8").splitlines()] == [["docker", "info"], {"argv": ["docker", "ps"]}]
