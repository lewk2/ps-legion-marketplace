# Path grammar and typed assignment for `legion mcp <tool> -p PATH VALUE`. Every problem is a ValueError.

import json
import re
from typing import Any

Segment = str | int
# Hand-built, reason: a JSON Schema and an argument object have no fixed shape.
JsonObject = dict[str, Any]
MEMBER_BRIDGE_REFUSAL = "The Legion bridge refuses member sessions"

_NAME = r"[A-Za-z_][A-Za-z0-9_-]*"
_BARE = re.compile(_NAME)
_DOTTED = re.compile(rf"\.({_NAME})")
_INDEX = re.compile(r"\[(\d+)\]")
_QUOTED = re.compile(r"\['([^']*)'\]")


def parse_path(text: str) -> list[Segment]:
    # Names, `[n]` and `['quoted']` keys, with an optional leading `$`.
    rooted = text.startswith("$")
    rest = text[1:] if rooted else text
    segments: list[Segment] = []
    while rest:
        if match := _INDEX.match(rest):
            segments.append(int(match.group(1)))
        elif (match := _QUOTED.match(rest)) or (match := _DOTTED.match(rest)):
            segments.append(match.group(1))
        elif (match := _BARE.match(rest)) and not rooted and not segments:
            segments.append(match.group(0))
        else:
            raise ValueError(f"unsupported path {text!r}: use names, [n] and ['quoted'] keys")
        rest = rest[match.end() :]
    if not segments:
        raise ValueError("a path cannot be empty")
    return segments


def assign(schema: JsonObject, path: list[Segment], text: str, arguments: JsonObject) -> None:
    # Set one value in `arguments`, creating objects and arrays on the way, typed by the tool's input schema.
    node: Any = arguments
    typed: JsonObject | None = schema
    for position, segment in enumerate(path[:-1]):
        typed = _step(typed, schema, segment)
        node = _child(node, segment, path[position + 1])
    last = path[-1]
    typed = _step(typed, schema, last)
    value = _typed_value(typed, schema, text)
    if type(node) is not _container(last):
        raise ValueError(f"{_show(path)}: does not fit the value already set")
    if isinstance(last, int):
        if last != len(node):
            raise ValueError(f"{_show(path)}: set an array from [{len(node)}] and in order, or send the whole array as JSON")
        node.append(value)
    else:
        if last in node:
            raise ValueError(f"{_show(path)}: set twice")
        node[last] = value


def _show(path: list[Segment]) -> str:
    return "".join(f"[{part}]" if isinstance(part, int) else f".{part}" for part in path).lstrip(".")


def _child(node: Any, segment: Segment, following: Segment) -> Any:
    empty = _container(following)()
    if type(node) is not _container(segment):
        raise ValueError(f"{segment!r} does not fit the value already set")
    if isinstance(segment, int):
        if segment > len(node):
            raise ValueError(f"set an array from [{len(node)}] and in order")
        if segment == len(node):
            node.append(empty)
        child = node[segment]
    else:
        child = node.setdefault(segment, empty)
    if type(child) is not type(empty):
        raise ValueError(f"{segment!r} already holds a value of another kind")
    return child


# An index lives in an array, a name in an object.
def _container(segment: Segment) -> type:
    return list if isinstance(segment, int) else dict


def _resolve(node: JsonObject | None, root: JsonObject) -> JsonObject | None:
    # Follow references and drop null from an optional field.
    while node is not None:
        if "$ref" in node:
            target: Any = root
            for part in node["$ref"].removeprefix("#/").split("/"):
                target = target[part]
            node = target
            continue
        options = [option for option in node.get("anyOf", []) if option.get("type") != "null"]
        if "anyOf" in node and len(options) == 1:
            node = options[0]
            continue
        return node
    return None


def _step(node: JsonObject | None, root: JsonObject, segment: Segment) -> JsonObject | None:
    node = _resolve(node, root)
    if node is None:
        return None
    if isinstance(segment, int):
        items = node.get("items")
        return items if isinstance(items, dict) else None
    properties = node.get("properties", {})
    if segment in properties:
        return properties[segment]
    extra = node.get("additionalProperties")
    return extra if isinstance(extra, dict) else None


def _typed_value(node: JsonObject | None, root: JsonObject, text: str) -> Any:
    node = _resolve(node, root)
    kind = node.get("type") if node is not None else None
    if kind == "integer":
        return _number(text, int, "an integer")
    if kind == "number":
        return _number(text, float, "a number") if "." in text or "e" in text.lower() else _number(text, int, "a number")
    if kind == "boolean":
        if text not in ("true", "false"):
            raise ValueError(f"{text!r} is not true or false")
        return text == "true"
    if kind in ("object", "array"):
        try:
            value = json.loads(text)
        except ValueError as error:
            raise ValueError(f"{text!r} is not JSON: {error}") from None
        if isinstance(value, dict if kind == "object" else list):
            return value
        raise ValueError(f"{text!r} is not a JSON {kind}")
    return text


def _number(text: str, convert: type[int] | type[float], name: str) -> Any:
    try:
        return convert(text)
    except ValueError:
        raise ValueError(f"{text!r} is not {name}") from None
