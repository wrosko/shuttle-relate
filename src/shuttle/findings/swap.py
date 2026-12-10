"""`rerun`'s `replace`: swap a value the author wrote into a query for another value.

Only whole literals are swapped: a quoted string whose value equals the old text, or a number
written as the old text. Labels, relationship types, property names, variables, keywords,
comments, parameters and parts of a longer literal are never touched, and neither are the
numbers that are syntax rather than data (after LIMIT or SKIP, in a range such as `*1..3` or
`[0..5]`, in a quantifier such as `{1,3}`). Every swap is looked up against the literal as the
author wrote it, in one pass, so `{"a": "b", "b": "c"}` does not chain. A new string value is
written back in the literal's own quotes with backslash escapes, so a quote in it cannot end
the literal early. Pure; no store or provider imports.
"""

from __future__ import annotations

import re
from collections.abc import Mapping, Sequence
from typing import Any

from shuttle.errors import ShuttleError

_TOKENS = re.compile(
    r"""
     (?P<comment>//[^\n]*|/\*.*?\*/)
    |(?P<string>'(?:[^'\\]|\\.)*'|"(?:[^"\\]|\\.)*")
    |(?P<quoted>`[^`]*`)
    |(?P<param>\$\w+)
    |(?P<word>[^\W\d]\w*)
    |(?P<number>0[xX][0-9a-fA-F]+|\d+(?:\.\d+)?(?:[eE][+-]?\d+)?|\.\d+(?:[eE][+-]?\d+)?)
    |(?P<space>\s+)
    |(?P<other>.)
    """,
    re.DOTALL | re.VERBOSE,
)
# `{1,3}` after a pattern element: a quantifier, not a map (a map always has `key:`)
_QUANTIFIER = re.compile(r"\{\s*\d*\s*,?\s*\d*\s*\}")
_NUMBER = re.compile(r"-?(?:\d+(?:\.\d+)?(?:[eE][+-]?\d+)?|\.\d+(?:[eE][+-]?\d+)?)")
_ESCAPES = {"n": "\n", "t": "\t", "r": "\r", "b": "\b", "f": "\f"}
_SYNTAX_BEFORE = {"limit", "skip"}


def _unquote(token: str) -> str:
    def one(match: re.Match[str]) -> str:
        code = match.group(1)
        if code[0] in "uU" and len(code) == 5:
            return chr(int(code[1:], 16))
        return _ESCAPES.get(code, code)

    return re.sub(r"\\([uU][0-9a-fA-F]{4}|.)", one, token[1:-1], flags=re.DOTALL)


def _quote(value: str, quote: str) -> str:
    body = value.replace("\\", "\\\\").replace(quote, "\\" + quote)
    body = body.replace("\n", "\\n").replace("\r", "\\r").replace("\t", "\\t")
    return quote + body + quote


def literals(text: str) -> list[tuple[int, int, str, str]]:
    """The literals of a query that `replace` may swap: (start, end, kind, value), where kind
    is "string" (value decoded) or "number" (value as written). Pure."""
    tokens = [(m.lastgroup, m.start(), m.end(), m.group()) for m in _TOKENS.finditer(text)]
    quantifiers = [(m.start(), m.end()) for m in _QUANTIFIER.finditer(text)]
    out = []
    significant = [t for t in tokens if t[0] not in ("space", "comment")]
    for n, (kind, start, end, raw) in enumerate(significant):
        if kind == "string":
            out.append((start, end, "string", _unquote(raw)))
            continue
        if kind != "number":
            continue
        before = significant[n - 1] if n else None
        if before and before[0] == "word" and before[3].lower() in _SYNTAX_BEFORE:
            continue
        if text[:start].rstrip().endswith(("*", "..")) or text[end:].lstrip().startswith(".."):
            continue
        if any(a <= start and end <= b for a, b in quantifiers):
            continue
        out.append((start, end, "number", raw))
    return out


def _number(text: str) -> str:
    if not _NUMBER.fullmatch(text.strip()):
        raise ShuttleError(f"`replace` puts {text!r} where the query has a number: give a number")
    text = text.strip()
    return f"({text})" if text.startswith("-") else text


def swap_text(text: str, swaps: Mapping[str, str]) -> tuple[str, tuple[str, ...]]:
    """`text` with every whole literal equal to a key of `swaps` written as its value, and
    the keys that were used. One pass: a value swapped in is not looked at again. Pure."""
    if not swaps:
        return text, ()
    out, used, last = [], [], 0
    for start, end, kind, value in literals(text):
        if value not in swaps:
            continue
        new = swaps[value]
        raw = text[start:end]
        out.append(text[last:start])
        out.append(_quote(new, raw[0]) if kind == "string" else _number(new))
        last = end
        used.append(value)
    out.append(text[last:])
    return "".join(out), tuple(dict.fromkeys(used))


def _swap_value(value: Any, swaps: Mapping[str, str], used: list[str]) -> Any:
    if isinstance(value, list | tuple):
        return [_swap_value(v, swaps, used) for v in value]
    if isinstance(value, str) and value in swaps:
        used.append(value)
        return swaps[value]
    return value


def swap_values(
    values: Mapping[str, Any], swaps: Mapping[str, str]
) -> tuple[dict[str, Any], tuple[str, ...]]:
    """Parameter values with every string value (or string in a list) equal to a key of
    `swaps` replaced, and the keys that were used. A number passed as a parameter is left to
    `params`, which names it: it may be a LIMIT. Pure."""
    used: list[str] = []
    out = {k: _swap_value(v, swaps, used) for k, v in values.items()}
    return out, tuple(dict.fromkeys(used))


def near(texts: Sequence[str], old: str) -> list[str]:
    """For an old text that matched no literal: the literals that contain it, for the error
    message (at most three). Pure."""
    found = []
    for text in texts:
        for _start, _end, _kind, value in literals(text):
            if old in value and value != old and value not in found:
                found.append(value)
    return found[:3]
