"""Per-user filesystem layout for improvement artifacts."""

from __future__ import annotations

from pathlib import Path

from src.mcp_server import identity

IMPROVEMENTS = "improvements"
R_LIB = "r_lib"


def _uid(user_id: str | None) -> str:
    if user_id is None:
        return identity.current_user()
    return identity.validate_user_id(user_id)


def improvements_dir(user_id: str | None = None) -> Path:
    """``<user root>/.smart-cyto/improvements`` — created on demand."""
    d = identity.user_root(_uid(user_id)) / ".smart-cyto" / IMPROVEMENTS
    d.mkdir(parents=True, exist_ok=True)
    return d


def artifacts_dir(kind: str, key: str, user_id: str | None = None) -> Path:
    """``…/improvements/<kind>/<key>`` — created on demand."""
    d = improvements_dir(user_id) / kind / key
    d.mkdir(parents=True, exist_ok=True)
    return d


def r_lib_dir(user_id: str | None = None) -> Path:
    """Approved user R functions, sourced by ``run_r_code``."""
    d = identity.user_root(_uid(user_id)) / ".smart-cyto" / R_LIB
    d.mkdir(parents=True, exist_ok=True)
    return d


def catalog_dir(user_id: str | None = None) -> Path:
    """Approved catalog entries, served by ``list_user_r_functions``."""
    d = improvements_dir(user_id) / "catalog"
    d.mkdir(parents=True, exist_ok=True)
    return d


def r_lib_setup(user_id: str) -> str:
    """R lines that source every approved user function; empty when none."""
    return "".join(f"source('{p}')\n" for p in sorted(r_lib_dir(user_id).glob("*.R")))
