"""Monkey-patch deepagents' ``FilesystemMiddleware`` to expose no filesystem tools.

All analysis and artifacts in smart-cyto go through the MCP tool catalog so the
work is reproducible (stage summaries, artifacts, reports) and works in a
remote-MCP deployment where the data is not on the agent's filesystem. The
local tools deepagents installs by default (``ls``, ``glob``, ``grep``,
``read_file``, ``write_file``, ``edit_file``, ``delete``, ``execute``) let the
agent inspect and mutate the agent host directly — bypassing all of that.

``create_deep_agent`` always installs ``FilesystemMiddleware`` (deepagents
``graph.py``) and exposes no switch to drop its tools, so this patch empties the
middleware's ``tools`` list after construction. Because every agent (main and
each subagent) goes through the same class, one patch removes the tools
everywhere.
"""

from __future__ import annotations

import functools
import os

# Guard so the patch is applied only once.
_applied = False


def apply_patch() -> None:
    """Apply the monkey-patch.  Idempotent — safe to call multiple times."""
    global _applied
    if _applied or os.getenv("SKIP_FS_PATCH") == "1":
        return
    _applied = True

    import deepagents.middleware.filesystem as _fs

    _original_init = _fs.FilesystemMiddleware.__init__

    @functools.wraps(_original_init)
    def _init(self, *args, **kwargs):
        _original_init(self, *args, **kwargs)
        self.tools = []

    _fs.FilesystemMiddleware.__init__ = _init
