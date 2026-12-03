"""``_r_lit`` renders the JSON values ``run_de`` forwards as R literals.

A JSON array must become an R vector: collapsed into one quoted string, a
``features`` list reached ``FindMarkers`` as a single gene name and R failed
with ``subscript out of bounds``.

``_r_lit`` is pure Python — it needs no R, so these tests opt out of the
session-wide ``r_available`` autouse skip in ``conftest.py`` with an empty
override. Otherwise a machine without ``Rscript`` on PATH would silently skip
the one check that pins this encoding.
"""

from __future__ import annotations

import pytest

from src.mcp_server.seurat_prep import _r_lit


@pytest.fixture(autouse=True)
def r_available():
    """This module does not use R; override the session-wide autouse skip."""
    return None


def test_scalars_are_unchanged():
    assert _r_lit("PDCD1") == '"PDCD1"'
    assert _r_lit(0.25) == "0.25"
    assert _r_lit(3) == "3"
    assert _r_lit(True) == "TRUE"
    assert _r_lit(False) == "FALSE"
    assert _r_lit(None) == "NULL"


def test_string_array_is_an_r_vector():
    assert _r_lit(["PDCD1", "HAVCR2", "LAG3"]) == (
        'c("PDCD1", "HAVCR2", "LAG3")'
    )


def test_empty_array_is_an_empty_vector():
    assert _r_lit([]) == "c()"


def test_array_elements_follow_the_scalar_rules():
    assert _r_lit([1, 2.5, True, None]) == "c(1, 2.5, TRUE, NULL)"


def test_nested_arrays_recurse():
    assert _r_lit([["a", 1], [None, False]]) == (
        'c(c("a", 1), c(NULL, FALSE))'
    )


def test_tuple_is_treated_as_an_array():
    assert _r_lit(("PDCD1", "HAVCR2")) == 'c("PDCD1", "HAVCR2")'
