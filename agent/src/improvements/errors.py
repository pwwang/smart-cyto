"""Turn an R or guard error message into a small, stable class."""

from __future__ import annotations

import re

_RULES: tuple[tuple[str, str], ...] = (
    ("unknown_argument", r"unused argument|unknown argument|not a valid argument"),
    ("invalid_value", r"must be one of|should be one of|invalid value|match\.arg"),
    ("missing_argument", r"argument .* is missing|missing, with no default"),
    ("type_mismatch", r"cannot coerce|cannot convert|non-numeric argument"),
    ("unknown_name", r"not found|does not exist"),
    ("index_out_of_bounds", r"subscript out of bounds"),
    ("timeout", r"timed out|timeout"),
)


def classify(text: str) -> str:
    lowered = (text or "").lower()
    for name, pattern in _RULES:
        if re.search(pattern, lowered):
            return name
    words = re.findall(r"[a-z0-9]+", lowered)[:6]
    return "other:" + "-".join(words) if words else "other:unknown"
