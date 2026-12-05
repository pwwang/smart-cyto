"""deepagents' local filesystem tools must never reach the agent.

All analysis and artifacts go through the MCP tool catalog. deepagents installs
``ls``/``read_file``/``write_file``/``edit_file``/``delete``/``glob``/``grep``/
``execute`` on ``FilesystemMiddleware`` by default; the patch in
``src/patches/filesystem.py`` empties that middleware's ``tools`` list.

The patch is import-time and idempotent, so the honest test is a direct probe of
the middleware class: ``FilesystemMiddleware()`` must expose no tools here. The
negative half — the same construction exposing all eight tools — has to run in a
subprocess that never imports ``src.patches``, because the patch cannot be
un-applied in-process.
"""

from __future__ import annotations

import ast
import os
import subprocess
import sys
import textwrap
from pathlib import Path

import src.patches  # noqa: F401 — applies the filesystem patch at import time
from deepagents.middleware.filesystem import FilesystemMiddleware

FS_TOOLS = {
    "ls",
    "read_file",
    "write_file",
    "edit_file",
    "delete",
    "glob",
    "grep",
    "execute",
}


def test_filesystem_middleware_exposes_no_tools():
    assert {tool.name for tool in FilesystemMiddleware().tools} == set()


def test_without_patch_filesystem_middleware_exposes_all_tools():
    """Fresh interpreter, no ``src.patches`` import: all eight tools are back."""
    code = textwrap.dedent(
        """
        from deepagents.middleware.filesystem import FilesystemMiddleware
        print(sorted(tool.name for tool in FilesystemMiddleware().tools))
        """
    )
    env = {**os.environ, "SKIP_FS_PATCH": "1"}
    proc = subprocess.run(
        [sys.executable, "-c", code],
        capture_output=True,
        text=True,
        env=env,
        cwd=Path(__file__).resolve().parents[3],
        timeout=120,
    )
    assert proc.returncode == 0, proc.stderr
    assert ast.literal_eval(proc.stdout.strip()) == sorted(FS_TOOLS)
