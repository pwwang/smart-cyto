"""Import-time patches for third-party libraries used by smart-cyto.

Imported once at the top of ``main.py`` before ``create_deep_agent`` is called.
Each sub-module applies its own patch and is idempotent (safe to import multiple times).
"""

from src.patches.deepagents_async import apply_patch as _apply_async_patch

_apply_async_patch()
