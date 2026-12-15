from __future__ import annotations

import logging
import os
from pathlib import Path
from dotenv import load_dotenv

REPO_ROOT = Path(__file__).resolve().parents[2]
_log = logging.getLogger(__name__)
_warned_ignored_compute_mode = False


def is_mcp_server_process() -> bool:
    """True when running inside an MCP server process rather than the agent."""
    return os.environ.get("__MCP_SERVER") == "1" or bool(
        os.environ.get("SC_MCP_ENV_FILE", "").strip()
    )


def load_role_env(repo_root: Path | None = None) -> Path | None:
    """Load strictly one role-appropriate env file without overriding live env."""
    root = repo_root or REPO_ROOT
    if is_mcp_server_process():
        explicit = os.environ.get("SC_MCP_ENV_FILE", "").strip()
        path = Path(explicit).expanduser() if explicit else root / ".mcp.env"
    else:
        explicit = os.environ.get("SC_ENV_FILE", "").strip()
        if explicit:
            path = Path(explicit).expanduser()
        else:
            candidate = root / ".env"
            path = candidate if candidate.is_file() or repo_root is not None else Path(".env")
    if path.is_file():
        load_dotenv(path, override=False)
        return path
    return None


def _optional_int(env_var: str) -> int | None:
    raw = os.environ.get(env_var, "").strip()
    if not raw:
        return None
    try:
        return int(raw)
    except ValueError as exc:
        raise ValueError(f"{env_var} must be an integer, got {raw!r}") from exc


def mcp_compute_mode() -> str:
    mode = os.environ.get("SC_MCP_COMPUTE_MODE", "").strip().lower() or "local"
    if mode not in ("local", "cluster"):
        raise ValueError(
            f"Invalid SC_MCP_COMPUTE_MODE: {mode!r} (expected 'local' or 'cluster')"
        )
    return mode


def mcp_bind_host() -> str:
    return os.environ.get("SC_MCP_BIND_HOST", "").strip()


def mcp_bind_port() -> int | None:
    return _optional_int("SC_MCP_BIND_PORT")


def mcp_token() -> str:
    return os.environ.get("SC_MCP_TOKEN", "").strip()


def rscript_bin() -> str:
    return os.environ.get("SC_RSCRIPT", "").strip() or "Rscript"


def daemon_db_dir() -> str:
    return os.environ.get("SC_DAEMON_DB_DIR", "").strip()


def daemon_stop_after() -> int | None:
    return _optional_int("SC_DAEMON_STOP_AFTER")


def max_daemons() -> int | None:
    return _optional_int("SC_MAX_DAEMONS")


def max_daemons_per_user() -> int | None:
    return _optional_int("SC_MAX_DAEMONS_PER_USER")


def hub_idle_minutes() -> int:
    val = _optional_int("SC_HUB_IDLE_MINUTES")
    return 30 if val is None else val


def warn_ignored_compute_mode(*, reset: bool = False) -> bool:
    """Warn once on the agent side if SC_MCP_COMPUTE_MODE=cluster with empty SC_MCP_SERVER."""
    global _warned_ignored_compute_mode
    if reset:
        _warned_ignored_compute_mode = False
    if (
        not _warned_ignored_compute_mode
        and not is_mcp_server_process()
        and not os.environ.get("SC_MCP_SERVER", "").strip()
        and os.environ.get("SC_MCP_COMPUTE_MODE", "").strip().lower() == "cluster"
    ):
        _warned_ignored_compute_mode = True
        _log.warning(
            "SC_MCP_COMPUTE_MODE=cluster is ignored because SC_MCP_SERVER is empty: "
            "an empty SC_MCP_SERVER always spawns local stdio MCP subprocesses."
        )
        return True
    return False


def resolve_workdir(workdir: str) -> str:
    """Resolve the workdir path.

    When running the agent, the script make us get into the "agent/" source directory,
    but the command is executed in the parent. We need to correct this.
    """
    path = Path(workdir).expanduser()
    if path.is_absolute():
        return str(path)

    cwd = Path(os.getcwd()).resolve()
    agent_dir = Path(__file__).parent.parent.resolve()
    if cwd == agent_dir:
        path = cwd.parent.joinpath(path).resolve()
    return str(path)


# Load strictly the env file matching this process's role.
load_role_env()

TESTING = bool(os.environ.get("SC_TESTING"))

WORKDIR = resolve_workdir(os.environ.get("SC_WORKING_DIRECTORY", "~/.smart-cyto"))
MCP_WORKDIR = resolve_workdir(os.environ.get("SC_MCP_WORKING_DIRECTORY", "./workdir"))
MCP_SERVER = os.environ.get("SC_MCP_SERVER", "").strip()
AGENT_URL = os.environ.get("SC_AGENT_URL", "http://localhost:8123")

MCP_COMPUTE_MODE = mcp_compute_mode()
MCP_BIND_HOST = mcp_bind_host()
MCP_BIND_PORT = mcp_bind_port()
MCP_TOKEN = mcp_token()
RSCRIPT = rscript_bin()
DAEMON_DB_DIR = daemon_db_dir()
DAEMON_STOP_AFTER = daemon_stop_after()
MAX_DAEMONS = max_daemons()
MAX_DAEMONS_PER_USER = max_daemons_per_user()
HUB_IDLE_MINUTES = hub_idle_minutes()

warn_ignored_compute_mode()

if is_mcp_server_process():
    model = None
elif TESTING:
    from .mock_model import model  # type: ignore
else:
    from langchain.chat_models import init_chat_model

    # Initate model
    MODEL_KWARGS = {}
    MODEL_KWARGS["model"] = os.environ.get("SC_LLM_MODEL")
    if not MODEL_KWARGS["model"]:
        raise ValueError("A model must be provided by ENV 'SC_LLM_MODEL'")
    if os.environ.get("SC_LLM_PROVIDER"):
        MODEL_KWARGS["model_provider"] = os.environ.get("SC_LLM_PROVIDER")
    if os.environ.get("SC_LLM_BASE_URL"):
        MODEL_KWARGS["base_url"] = os.environ.get("SC_LLM_BASE_URL")
    if os.environ.get("SC_LLM_TEMPERATURE"):
        MODEL_KWARGS["temperature"] = os.environ.get("SC_LLM_TEMPERATURE")
    if os.environ.get("SC_LLM_API_KEY"):
        MODEL_KWARGS["api_key"] = os.environ.get("SC_LLM_API_KEY")

    model = init_chat_model(**MODEL_KWARGS)
