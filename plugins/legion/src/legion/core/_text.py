import codecs
import json
import re
from dataclasses import dataclass
from pathlib import Path


OVERRIDES_HEADING = "Overrides"
RULES_FILE_CHOICE = "- Rules file: "

_MARKS = (
    (codecs.BOM_UTF32_LE, "utf-32-le"),
    (codecs.BOM_UTF32_BE, "utf-32-be"),
    (codecs.BOM_UTF8, "utf-8"),
    (codecs.BOM_UTF16_LE, "utf-16-le"),
    (codecs.BOM_UTF16_BE, "utf-16-be"),
)


@dataclass(frozen=True)
class TextFormat:
    encoding: str
    bom: bytes
    newline: str


def decode_text(data: bytes) -> tuple[str, TextFormat]:
    # The UTF-32LE mark starts with the UTF-16LE mark.
    for mark in _MARKS:
        if data.startswith(mark[0]):
            bom, encoding = mark
            break
    else:
        bom, encoding = b"", "utf-8"
    text = data[len(bom) :].decode(encoding)
    return text, TextFormat(encoding, bom, "\r\n" if "\r\n" in text else "\n")


def encode_text(text: str, format: TextFormat, *, normalize_newlines: bool = False) -> bytes:
    if normalize_newlines:
        text = text.replace("\r\n", "\n").replace("\n", format.newline)
    return format.bom + text.encode(format.encoding)


def read_json(path: Path) -> dict[str, object]:
    try:
        data = json.loads(path.read_text(encoding="utf-8-sig"))
    except FileNotFoundError:
        return {}
    if not isinstance(data, dict):
        raise TypeError("not a JSON object")
    return data


def outside_fences(lines: list[str]) -> dict[int, str]:
    visible: dict[int, str] = {}
    fence = ""
    for index, line in enumerate(lines):
        if marker := re.match(r"^ {0,3}(`{3,}|~{3,})(.*)$", line):
            run, tail = marker.groups()
            if not fence:
                fence = run
            elif run.startswith(fence) and not tail.strip():
                fence = ""
        elif not fence:
            visible[index] = line
    return visible


def markdown_headings(visible: dict[int, str]) -> dict[int, tuple[int, str]]:
    headings: dict[int, tuple[int, str]] = {}
    for index, line in visible.items():
        if match := re.match(r"^ {0,3}(#{1,6})[ \t]+(.*)$", line):
            marks, title = match.groups()
            headings[index] = len(marks), re.sub(r"[ \t]+#+$", "", title.rstrip())
    return headings
