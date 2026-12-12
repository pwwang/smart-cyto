"""Normalisation and token similarity for R snippets.

Deliberately lexical: no R parser, no dependency. The goal is to notice that
three snippets are the same piece of work, not to prove equivalence.
"""

from __future__ import annotations

import hashlib
import re

_CALL = re.compile(r"([A-Za-z_.][A-Za-z0-9._]*)\s*\(")
_TOKEN = re.compile(r"[A-Za-z_.][A-Za-z0-9._]*|\d+(?:\.\d+)?|\"[^\"]*\"|'[^']*'|[^\sA-Za-z0-9_]")
_KEYWORDS = {"if", "for", "while", "function", "switch", "repeat", "return"}


def strip_comments(code: str) -> str:
    """Drop ``#`` comments while respecting quoted strings."""
    out: list[str] = []
    quote = ""
    i = 0
    while i < len(code):
        ch = code[i]
        if quote:
            out.append(ch)
            if ch == "\\" and i + 1 < len(code):
                out.append(code[i + 1])
                i += 2
                continue
            if ch == quote:
                quote = ""
            i += 1
            continue
        if ch in "\"'":
            quote = ch
            out.append(ch)
            i += 1
            continue
        if ch == "#":
            while i < len(code) and code[i] != "\n":
                i += 1
            continue
        out.append(ch)
        i += 1
    return "".join(out)


def normalise(code: str) -> str:
    """Comments removed, whitespace collapsed, ends trimmed."""
    return re.sub(r"\s+", " ", strip_comments(code)).strip()


def tokens(norm: str) -> list[str]:
    return _TOKEN.findall(norm)


def signature(norm: str) -> tuple[str, ...]:
    """Sorted names of the functions a normalised snippet calls."""
    return tuple(sorted({n for n in _CALL.findall(norm) if n not in _KEYWORDS}))


def jaccard(a: str, b: str) -> float:
    """Token-set Jaccard of two *normalised* snippets."""
    left, right = set(tokens(a)), set(tokens(b))
    if not left or not right:
        return 0.0
    return len(left & right) / len(left | right)


def code_hash(norm: str) -> str:
    return hashlib.sha1(norm.encode("utf-8")).hexdigest()
