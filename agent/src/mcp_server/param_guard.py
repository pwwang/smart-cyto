"""Guard tool-call parameters against a catalog function's documented arguments.

A wrong parameter name is the quiet kind of failure: R's ``...`` swallows it
and the call returns ``success`` with a result that silently ignored a choice.
``scplotter::CellDimPlot(group.by = "celltype")`` plotted cluster identity
under a "cell types" title, and an invalid column name produced no error at
all — the argument list is the tool's own ``.md`` doc, so checking against it
is what turns that into a rejection (or a warning).

The argument list comes from the sibling ``<Function>.md``, which is written
in one of three shapes — a R man page (``name: description``, indentation
inconsistent), a markdown table, or a bullet list. ``documented_args``
detects which one a doc uses rather than assuming.
"""
from __future__ import annotations

import difflib
import re
from functools import lru_cache
from pathlib import Path

_ROOT = Path(__file__).parent

# A doc's Arguments section ends at the next section heading (man-page or
# markdown) — the args stop there.
_SECTION_END = re.compile(
    r"^(?:#+\s*)?(?:Value|Returns?|Note|See Also|Examples|Details)\b", re.M
)

# The three documented shapes. The man-page pattern's indent limit (7) is
# what separates an argument from a wrapped prose continuation — real args
# sit at 0-4 spaces, continuations at 8+.
_SHAPES = (
    ("bullet", re.compile(r"^\s*[-*]\s+\*\*([A-Za-z][A-Za-z0-9._]*)\*\*")),
    ("table", re.compile(r"^\|\s*`([A-Za-z][A-Za-z0-9._]*)`\s*\|")),
    ("manpage", re.compile(r"^ {0,7}(\.\.\.|[A-Za-z][A-Za-z0-9._]*)\s*:\s+\S")),
)

# The `...` entry's prose sometimes enumerates the forwarded arguments it
# accepts; that enumeration is what separates a real passthrough name from a
# misspelling of a core one.
_DOTDOT = re.compile(r"^ {0,7}\.\.\.\s*:", re.M)
_NEXT_ARG = re.compile(r"^ {0,7}[A-Za-z][A-Za-z0-9._]*\s*:\s+\S", re.M)
_COMMON_ARGS = re.compile(r"Common arguments:", re.I)
# Names are quoted in the docs: 'name', `name`, or R's curly ‘name’.
_QUOTED_NAME = re.compile(
    r"[‘'`]([A-Za-z][A-Za-z0-9._]*)(?:\(\))?[’'`]"
)

# How many documented names to echo back before truncating — enough to
# self-correct from, short enough to read in a tool result.
_MAX_LISTED = 30

# Arguments the *tool* accepts for every function in a catalog even though the
# R function does not document them. `devpars` (device size/resolution) is
# consumed and stripped by daemon.R for every scplotter plot, so treating it
# as an unknown R argument would warn on every scplotter call.
_TOOL_ARGS = {"scplotter": {"devpars"}, "seurat": set()}

# An undocumented argument is occasionally the right call (the docs are not
# exhaustive); say so, so a rejection is not a dead end.
ESCAPE_HATCH = (
    " Pass the documented name instead. If an undocumented argument is "
    "genuinely required, use `run_r_code` with the equivalent R code."
)


def normalize(name: str) -> str:
    """``group.by`` ≡ ``group_by`` ≡ ``group-by`` — R's separators are noise."""
    return name.strip().lower().replace(".", "_").replace("-", "_")


def _arguments_body(text: str) -> str | None:
    """The ``Arguments`` section's text, or None when the doc has none."""
    match = re.search(r"^(?:#+\s*)?Arguments:?\s*$", text, re.M)
    if not match:
        return None
    body = text[match.end():]
    end = _SECTION_END.search(body)
    return body[: end.start()] if end else body


@lru_cache(maxsize=None)
def documented_args(catalog: str, function_name: str) -> set[str]:
    """The argument names ``catalog``'s doc documents for ``function_name``.

    Returns an empty set for an unknown catalog/function or a doc whose
    argument list cannot be read — this is a hint, never a hard requirement,
    so a missing doc must not raise.
    """
    name = function_name.rsplit("::", 1)[-1].strip()
    doc = _ROOT / catalog / f"{name}.md"
    try:
        body = _arguments_body(doc.read_text(encoding="utf-8"))
    except OSError:
        return set()
    if body is None:
        return set()

    # Whichever shape the doc uses wins outright: a doc's prose can contain
    # man-page-shaped lines (a bullet's "Example: {...}" continuation) that
    # the other patterns would read as arguments.
    for _, pattern in _SHAPES:
        found = {m.group(1) for line in body.splitlines() if (m := pattern.match(line))}
        if found:
            return found
    return set()


def _dotdot_passthroughs(body: str) -> set[str]:
    """Quoted names the ``...`` entry's prose enumerates as forwarded args.

    Only the ``Common arguments:`` enumerations count: bullet-list prose
    ("Key parameters include: ...") stays a warning, since it never states
    which names are actually accepted.
    """
    entry = _DOTDOT.search(body)
    if not entry:
        return set()
    rest = body[entry.end():]
    following = _NEXT_ARG.search(rest)
    prose = rest[: following.start()] if following else rest

    names = set()
    for marker in _COMMON_ARGS.finditer(prose):
        text = prose[marker.end():]
        inside = False
        end = len(text)
        for i, char in enumerate(text):
            if char in "‘’'`":
                inside = not inside
            elif char == "." and not inside:
                end = i
                break
        names.update(m.group(1) for m in _QUOTED_NAME.finditer(text[:end]))
    return names


@lru_cache(maxsize=None)
def passthrough_args(catalog: str, function_name: str) -> set[str]:
    """Arguments ``catalog``'s doc documents only through its ``...`` prose.

    Kept separate from :func:`documented_args` (core arguments) so a caller
    can tell a genuine forwarded argument from a typo. Empty for an unknown
    catalog/function or a doc with no readable ``...`` entry.
    """
    name = function_name.rsplit("::", 1)[-1].strip()
    doc = _ROOT / catalog / f"{name}.md"
    try:
        body = _arguments_body(doc.read_text(encoding="utf-8"))
    except OSError:
        return set()
    return _dotdot_passthroughs(body) if body else set()


def _documented_list(documented: set[str]) -> str:
    names = sorted(documented)
    shown = ", ".join(names[:_MAX_LISTED])
    if len(names) > _MAX_LISTED:
        shown += ", …"
    return shown


def _wrong_spelling(key: str, documented: set[str]) -> str | None:
    """The documented spelling ``key`` differs from only by separators, if any."""
    norm = normalize(key)
    return next((d for d in sorted(documented) if d != key and normalize(d) == norm), None)


def check_params(catalog: str, function_name: str, params) -> dict:
    """Check ``params``' keys against the function's documented arguments.

    Returns ``{"errors": [...], "warnings": [...]}``. An error means the call
    would silently mean something else (or nothing) — the caller should stop
    and fix the name. A warning means the key is simply unknown, which may be
    a legitimate ``...`` passthrough, so the call still runs.
    """
    documented = documented_args(catalog, function_name)
    if not documented or not isinstance(params, dict):
        return {"errors": [], "warnings": []}
    passthrough = passthrough_args(catalog, function_name)
    tool_args = _TOOL_ARGS.get(catalog, set())

    errors, warnings = [], []
    for key in params:
        if (
            not isinstance(key, str)
            or key in documented
            or key in passthrough
            or key in tool_args
        ):
            continue

        suggestion = _wrong_spelling(key, documented)
        if suggestion:
            errors.append(
                f"Unknown argument '{key}' — did you mean '{suggestion}'?"
            )
            continue

        close = difflib.get_close_matches(
            normalize(key), [normalize(d) for d in documented], n=1, cutoff=0.75
        )
        if close:
            match = next(d for d in documented if normalize(d) == close[0])
            errors.append(
                f"Unknown argument '{key}' — did you mean '{match}'?"
            )
            continue

        warnings.append(
            f"Argument '{key}' is not documented for {function_name} and was "
            f"forwarded to R as-is; R may silently ignore it."
        )

    if errors or warnings:
        tail = f"Documented arguments: {_documented_list(documented)}."
        if errors:
            tail += ESCAPE_HATCH
        errors = [f"{e} {tail}" for e in errors]
        warnings = [f"{w} {tail}" for w in warnings]

    return {"errors": errors, "warnings": warnings}


def check_or_reject(catalog: str, function_name: str, params) -> tuple[dict | None, list[str]]:
    """``check_params`` in the shape a tool wants: (rejection, warnings).

    ``rejection`` is a ready tool-error response (the ``run_r_code`` guard
    shape) or None when the call may proceed.
    """
    result = check_params(catalog, function_name, params)
    if not result["errors"]:
        return None, result["warnings"]
    return {
        "status": "error",
        "guard": "unknown_argument",
        "content": "\n".join(result["errors"]),
    }, []
