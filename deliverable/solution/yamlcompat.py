"""Zero-dependency YAML-subset reader used by the delivery kit configuration files.

The kit ships its configuration twice for every artifact:

* a machine-readable ``*.yaml`` file, which is the *contract* for the buyer, and
* a ``*.json`` mirror written with ``json.dump(indent=2, ensure_ascii=False)``.

This module lets the runtime prefer the ``.yaml`` file so that editing YAML alone
changes behaviour (acceptance requirement: "loadable/validatable without code
changes") while adding **no third-party dependency** to the host environment.

The parser intentionally accepts a *subset* of YAML 1.2 that is authoritative for
"mapping / sequence / scalar" configuration documents:

============== ==========================================================
Supported      mapping, sequence, nested flow ``[a, b]`` / ``{k: v}``,
               quoted strings (``'``/``"`` with escapes), plain scalars
               (``true``/``false``/``null``/``~``/int/float), comments,
               multi-line block scalars (``|`` and ``>``)
Not supported  anchors/aliases, multiple documents (``---`` inside a file is
               tolerated only as a leading separator), custom tags, merge keys
============== ==========================================================

When PyYAML is importable the public helper :func:`load` prefers it, so buyer-side
tooling that already validates with ``yaml.safe_load`` sees identical data.
"""

from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any, Final

__all__ = [
    "YamlSubsetError",
    "load",
    "loads",
    "load_or_json",
    "parse_yaml_subset",
]


class YamlSubsetError(ValueError):
    """Raised when a document uses syntax outside the supported YAML subset."""


_BOOL_TRUE: Final[frozenset[str]] = frozenset({"true", "yes", "on"})
_BOOL_FALSE: Final[frozenset[str]] = frozenset({"false", "no", "off"})
_NULLS: Final[frozenset[str]] = frozenset({"null", "~", ""})
_INT_RE: Final[re.Pattern[str]] = re.compile(r"^[+-]?(?:0|[1-9][0-9_]*)$")
_FLOAT_RE: Final[re.Pattern[str]] = re.compile(r"^[+-]?(?:[0-9][0-9_]*)?\.[0-9]+(?:[eE][+-]?[0-9]+)?$")


def _strip_comment(line: str) -> str:
    """Remove a trailing ``#`` comment that is not inside a quoted scalar."""
    quote: str | None = None
    escaped = False
    for index, char in enumerate(line):
        if escaped:
            escaped = False
            continue
        if char == "\\" and quote == '"':
            escaped = True
            continue
        if quote is not None:
            if char == quote:
                quote = None
            continue
        if char in ("'", '"'):
            quote = char
            continue
        if char == "#" and (index == 0 or line[index - 1] in " \t"):
            return line[:index]
    return line


def _split_flow(text: str) -> list[str]:
    """Split a flow collection body on top-level commas."""
    parts: list[str] = []
    depth = 0
    quote: str | None = None
    escaped = False
    current: list[str] = []
    for char in text:
        if escaped:
            current.append(char)
            escaped = False
            continue
        if char == "\\" and quote == '"':
            current.append(char)
            escaped = True
            continue
        if quote is not None:
            current.append(char)
            if char == quote:
                quote = None
            continue
        if char in ("'", '"'):
            quote = char
            current.append(char)
            continue
        if char in "[{":
            depth += 1
        elif char in "]}":
            depth -= 1
        if char == "," and depth == 0:
            parts.append("".join(current))
            current = []
            continue
        current.append(char)
    tail = "".join(current)
    if tail.strip():
        parts.append(tail)
    return [part.strip() for part in parts if part.strip()]


def _unquote(token: str) -> str:
    """Turn a quoted scalar token into its string value."""
    if len(token) >= 2 and token[0] == token[-1] == "'":
        return token[1:-1].replace("''", "'")
    if len(token) >= 2 and token[0] == token[-1] == '"':
        body = token[1:-1]
        result: list[str] = []
        index = 0
        escapes = {"n": "\n", "t": "\t", "r": "\r", '"': '"', "\\": "\\", "/": "/"}
        while index < len(body):
            char = body[index]
            if char == "\\" and index + 1 < len(body):
                nxt = body[index + 1]
                if nxt == "u" and index + 5 < len(body):
                    result.append(chr(int(body[index + 2 : index + 6], 16)))
                    index += 6
                    continue
                result.append(escapes.get(nxt, nxt))
                index += 2
                continue
            result.append(char)
            index += 1
        return "".join(result)
    return token


def _parse_scalar(token: str) -> Any:
    """Convert a single (already comment-stripped) scalar token to Python."""
    token = token.strip()
    if token == "":
        return None
    if token[0] in ("'", '"'):
        if len(token) < 2 or token[-1] != token[0]:
            raise YamlSubsetError(f"unterminated quoted scalar: {token!r}")
        return _unquote(token)
    if token.startswith("[") and token.endswith("]"):
        return [_parse_scalar(item) for item in _split_flow(token[1:-1])]
    if token.startswith("{") and token.endswith("}"):
        mapping: dict[Any, Any] = {}
        for item in _split_flow(token[1:-1]):
            key, sep, value = item.partition(":")
            if not sep:
                raise YamlSubsetError(f"flow mapping entry without ':': {item!r}")
            mapping[_parse_scalar(key)] = _parse_scalar(value)
        return mapping
    lowered = token.lower()
    if lowered in _NULLS:
        return None
    if lowered in _BOOL_TRUE:
        return True
    if lowered in _BOOL_FALSE:
        return False
    if _INT_RE.match(token):
        return int(token.replace("_", ""))
    if _FLOAT_RE.match(token):
        return float(token.replace("_", ""))
    return token


def _find_mapping_colon(text: str) -> int:
    """Return the index of the ``key: value`` separator, or ``-1``."""
    quote: str | None = None
    escaped = False
    depth = 0
    for index, char in enumerate(text):
        if escaped:
            escaped = False
            continue
        if char == "\\" and quote == '"':
            escaped = True
            continue
        if quote is not None:
            if char == quote:
                quote = None
            continue
        if char in ("'", '"'):
            quote = char
            continue
        if char in "[{":
            depth += 1
            continue
        if char in "]}":
            depth -= 1
            continue
        if char == ":" and depth == 0:
            if index + 1 == len(text) or text[index + 1] in " \t":
                return index
    return -1


class _Parser:
    """Recursive-descent parser over pre-tokenized ``(indent, text)`` lines."""

    def __init__(self, lines: list[tuple[int, str, int]]) -> None:
        """Bind the tokenized lines and the cursor position."""
        self._lines = lines
        self._pos = 0

    def parse(self) -> Any:
        """Parse the whole document and return its Python value."""
        if not self._lines:
            return None
        value = self._parse_block(self._lines[0][0])
        if self._pos != len(self._lines):
            indent, text, lineno = self._lines[self._pos]
            raise YamlSubsetError(f"unexpected content at line {lineno}: {text!r}")
        return value

    def _parse_block(self, indent: int) -> Any:
        if self._pos >= len(self._lines):
            return None
        current_indent, text, _ = self._lines[self._pos]
        if current_indent != indent:
            raise YamlSubsetError("inconsistent indentation")
        if text == "-" or text.startswith("- "):
            return self._parse_sequence(indent)
        return self._parse_mapping(indent)

    def _parse_sequence(self, indent: int) -> list[Any]:
        items: list[Any] = []
        while self._pos < len(self._lines):
            line_indent, text, lineno = self._lines[self._pos]
            if line_indent < indent:
                break
            if line_indent > indent:
                raise YamlSubsetError(f"bad indentation at line {lineno}")
            if not (text == "-" or text.startswith("- ")):
                break
            rest = text[1:].strip()
            self._pos += 1
            if rest == "":
                if self._pos < len(self._lines) and self._lines[self._pos][0] > indent:
                    items.append(self._parse_block(self._lines[self._pos][0]))
                else:
                    items.append(None)
                continue
            colon = _find_mapping_colon(rest)
            if colon >= 0 and rest[0] not in ("[", "{"):
                # "- key: value" starts an inline mapping whose continuation
                # lines are indented to the column of "key".
                child_indent = indent + (len(text) - len(rest))
                inline: dict[Any, Any] = {}
                self._parse_mapping_entry(inline, rest, child_indent)
                if self._pos < len(self._lines) and self._lines[self._pos][0] == child_indent:
                    nested = self._parse_mapping(child_indent)
                    inline.update(nested)
                items.append(inline)
                continue
            items.append(_parse_scalar(rest))
        return items

    def _parse_mapping_entry(self, mapping: dict[Any, Any], text: str, indent: int) -> None:
        colon = _find_mapping_colon(text)
        if colon < 0:
            raise YamlSubsetError(f"expected 'key: value', got {text!r}")
        key = _parse_scalar(text[:colon])
        value_token = text[colon + 1 :].strip()
        if value_token in ("|", ">", "|-", ">-", "|+", ">+"):
            mapping[key] = self._parse_block_scalar(value_token, indent)
            return
        if value_token == "":
            if self._pos < len(self._lines) and self._lines[self._pos][0] > indent:
                mapping[key] = self._parse_block(self._lines[self._pos][0])
            elif self._pos < len(self._lines) and self._lines[self._pos][0] == indent:
                # A sequence may be written at the same indent as its parent key.
                nxt = self._lines[self._pos][1]
                if nxt == "-" or nxt.startswith("- "):
                    mapping[key] = self._parse_sequence(indent)
                else:
                    mapping[key] = None
            else:
                mapping[key] = None
            return
        mapping[key] = _parse_scalar(value_token)

    def _parse_mapping(self, indent: int) -> dict[Any, Any]:
        mapping: dict[Any, Any] = {}
        while self._pos < len(self._lines):
            line_indent, text, lineno = self._lines[self._pos]
            if line_indent < indent:
                break
            if line_indent > indent:
                raise YamlSubsetError(f"bad indentation at line {lineno}")
            if text == "-" or text.startswith("- "):
                break
            self._pos += 1
            self._parse_mapping_entry(mapping, text, indent)
        return mapping

    def _parse_block_scalar(self, marker: str, parent_indent: int) -> str:
        body: list[str] = []
        block_indent: int | None = None
        while self._pos < len(self._lines):
            line_indent, text, _ = self._lines[self._pos]
            if line_indent <= parent_indent:
                break
            if block_indent is None:
                block_indent = line_indent
            body.append(" " * max(0, line_indent - block_indent) + text)
            self._pos += 1
        if marker.startswith(">"):
            return " ".join(part.strip() for part in body if part.strip())
        return "\n".join(body)


def parse_yaml_subset(text: str) -> Any:
    """Parse a YAML-subset document into Python data.

    Args:
        text: Raw document text (UTF-8 already decoded).

    Returns:
        Plain ``dict``/``list``/scalar structure.

    Raises:
        YamlSubsetError: If the document uses unsupported syntax.
    """
    if text.startswith("\ufeff"):
        text = text[1:]
    raw_lines = text.replace("\r\n", "\n").replace("\r", "\n").split("\n")
    tokens: list[tuple[int, str, int]] = []
    for lineno, raw in enumerate(raw_lines, start=1):
        if raw.strip() in ("---", "..."):
            continue
        stripped = _strip_comment(raw)
        if not stripped.strip():
            continue
        if "\t" in stripped[: len(stripped) - len(stripped.lstrip())]:
            raise YamlSubsetError(f"tab indentation at line {lineno}")
        expanded = stripped.replace("\t", "  ")
        tokens.append((len(expanded) - len(expanded.lstrip(" ")), expanded.strip(), lineno))
    return _Parser(tokens).parse()


def loads(text: str) -> Any:
    """Parse with PyYAML when available, otherwise fall back to the subset parser."""
    try:  # pragma: no cover - present only when PyYAML is installed
        import yaml as _yaml  # type: ignore[import-not-found]
    except ImportError:
        return parse_yaml_subset(text)
    return _yaml.safe_load(text)  # pragma: no cover


def load(path: str | Path) -> Any:
    """Load a ``.yaml`` file using :func:`loads`."""
    return loads(Path(path).read_text(encoding="utf-8"))


def load_or_json(yaml_path: str | Path) -> Any:
    """Load ``yaml_path``; when it is missing, load the sibling ``*.json`` mirror.

    The JSON mirror is generated from the same data (``mirror_json`` in
    ``tools/regen_mirrors.py``), so a deployment that strips YAML still works.

    Args:
        yaml_path: Path to the ``.yaml`` configuration file.

    Returns:
        Parsed configuration data.
    """
    yaml_path = Path(yaml_path)
    if yaml_path.exists():
        return load(yaml_path)
    mirror = yaml_path.with_suffix(".json")
    if mirror.exists():
        return json.loads(mirror.read_text(encoding="utf-8"))
    raise FileNotFoundError(f"neither {yaml_path} nor {mirror} exists")
