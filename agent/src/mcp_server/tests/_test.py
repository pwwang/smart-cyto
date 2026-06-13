import asyncio
import sys
sys.path.insert(0, ".")
from src.mcp_server.utils import call_rfunction, workdir


async def main():

    await call_rfunction(
        "BarPlot",
        args={"data": "r:data", "x": "x", "y": "y"},
        tag="test",
        session_id="crfun",
        setup="library(plotthis); data <- data.frame(x=letters[1:3], y=1:3)",
    )


if __name__ == "__main__":
    asyncio.run(main())
