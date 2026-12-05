"""Import-time patches for third-party libraries used by smart-cyto.

Imported once at the top of ``main.py`` before ``create_deep_agent`` is called.
Each sub-module applies its own patch and is idempotent (safe to import multiple times).
"""

from src.patches.agui_tool_args import apply_patch as _apply_agui_tool_args_patch
from src.patches.deepagents_async import apply_patch as _apply_async_patch
from src.patches.filesystem import apply_patch as _apply_filesystem_patch

_apply_async_patch()
_apply_agui_tool_args_patch()
_apply_filesystem_patch()

# Wire the DeepSeek reasoning_content round-trip patch. Imported here (not
# in config.py) so importing src.patches is the single side-effect entry
# point. No-op when langchain-deepseek is not installed.
import src.patch  # noqa: F401
