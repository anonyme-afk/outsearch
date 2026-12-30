"""MCP client smoke test: connect over stdio, list tools, call web_search."""

from __future__ import annotations

import asyncio
import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from mcp.client.session import ClientSession
from mcp.client.stdio import StdioServerParameters, stdio_client


async def main() -> int:
    params = StdioServerParameters(
        command=sys.executable,
        args=["-m", "outsearch.mcp.server", "--transport", "stdio"],
        cwd=str(ROOT),
        env={**os.environ, "PYTHONUNBUFFERED": "1"},
    )
    async with stdio_client(params) as (read, write):
        async with ClientSession(read, write) as session:
            init = await session.initialize()
            print("Connected:", init.server_info.name, init.protocol_version)
            tools = await session.list_tools()
            print("Tools:", len(tools.tools), [t.name for t in tools.tools])
            result = await session.call_tool(
                "web_search", {"query": "Model Context Protocol", "limit": 3, "format": "json", "max_tokens": 1500}
            )
            structured = getattr(result, "structuredContent", None) or getattr(result, "structured_content", None)
            print("isError:", getattr(result, "isError", None) or getattr(result, "is_error", None))
            if structured:
                print("Results:", len(structured.get("results", [])))
                for item in structured.get("results", []):
                    print(" -", item["title"][:60], "|", item["url"])
    return 0


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main()))
