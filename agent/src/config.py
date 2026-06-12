import os
import socket
from pathlib import Path
from langchain.chat_models import init_chat_model
from dotenv import load_dotenv

# Load environment variables
load_dotenv(".env", override=True)


def find_next_available_port(start_port, host="127.0.0.1"):
    port = start_port

    while True:
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
            try:
                s.bind((host, port))
                return port
            except OSError:
                port += 1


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


TESTING = bool(os.environ.get("SC_TESTING"))

WORKDIR = resolve_workdir(os.environ.get("SC_WORKING_DIRECTORY", "~/.smart-cyto"))
MCP_WORKDIR = resolve_workdir(os.environ.get("SC_MCP_WORKING_DIRECTORY", "./workdir"))
MCP_SERVER = os.environ.get("SC_MCP_SERVER", "").strip()
AGENT_URL = os.environ.get("SC_AGENT_URL", "http://localhost:8123")
# AGENT_PORT = find_next_available_port(11111)
# os.environ["SC_AGENT_PORT"] = str(AGENT_PORT)
UI_PORT = os.environ.get("SC_PORT", 7578)
UI_PORT = int(UI_PORT)

if TESTING:
    from .mock_model import model  # type: ignore
else:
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
