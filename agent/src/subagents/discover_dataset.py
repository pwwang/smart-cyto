from pathlib import Path
from langchain.agents import create_agent
from deepagents import CompiledSubAgent
from src.mcp_server import get_tools as get_mcp_tools
from src.config import model

graph = create_agent(
    model=model,
    tools=[*get_mcp_tools("smart-cyto-discover_dataset")],
    system_prompt=(
        Path(__file__)
        .parent.parent.joinpath("prompts", "discover_dataset_sys.md")
        .read_text()
    ),
)

agent = CompiledSubAgent(
    name="discover_dataset_agent",
    description=(
        "Discover the dataset in working directory and create the sample table. "
    ),
    runnable=graph,
)
