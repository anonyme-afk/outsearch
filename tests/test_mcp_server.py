"""MCP protocol-level tests against the real server object (no network needed)."""

import asyncio
import json

import pytest
from mcp.server.mcpserver.exceptions import ToolError

from outsearch.config import Config
from outsearch.mcp.server import build_server

EXPECTED_TOOLS = {
    "web_search", "deep_search", "semantic_search", "news_search", "research",
    "web_extract", "batch_extract", "web_scrape", "web_crawl", "web_map",
    "crawl_status", "answer_search", "verify_sources", "compare_sources",
    "search_similar", "private_search", "index_documents", "index_repository",
}


@pytest.mark.asyncio
async def test_tool_discovery_and_schemas() -> None:
    server = build_server(Config.load())
    tools = await server.list_tools()
    names = {tool.name for tool in tools}
    assert EXPECTED_TOOLS.issubset(names)
    assert "cancel_job" in names
    for tool in tools:
        assert tool.description and len(tool.description) > 40, tool.name
        schema = getattr(tool, "inputSchema", None) or getattr(tool, "input_schema", None)
        assert schema and schema.get("type") == "object", tool.name
        assert "properties" in schema, tool.name


@pytest.mark.asyncio
async def test_tool_validation_rejects_empty_query() -> None:
    server = build_server(Config.load())
    with pytest.raises(ToolError) as excinfo:
        await server.call_tool("web_search", {"query": ""})
    assert "validation_error" in str(excinfo.value)


@pytest.mark.asyncio
async def test_tool_validation_rejects_out_of_range_limit() -> None:
    server = build_server(Config.load())
    with pytest.raises(ToolError):
        await server.call_tool("web_search", {"query": "python", "limit": 500})


@pytest.mark.asyncio
async def test_private_tools_end_to_end(tmp_path) -> None:
    docs = tmp_path / "docs"
    docs.mkdir()
    (docs / "guide.md").write_text(
        "# Outsearch Guide\n\nOutsearch is a search engine for AI agents with MCP support.",
        encoding="utf-8",
    )
    cfg = Config.load()
    cfg.private.data_dir = str(tmp_path / "private_index")
    cfg.private.allowed_roots = (str(docs),)
    server = build_server(cfg)
    result = await server.call_tool("index_documents", {"path": str(docs)})
    payload = _result_json(result)
    assert payload["indexed_documents"] == 1
    search = await server.call_tool("private_search", {"query": "search engine for AI agents"})
    found = _result_json(search)
    assert found["count"] >= 1
    assert "guide.md" in found["results"][0]["source"]


def _result_json(result):
    structured = getattr(result, "structured_content", None)
    if structured is not None:
        return structured
    content = getattr(result, "content", None) or []
    for item in content:
        text = getattr(item, "text", None)
        if text:
            return json.loads(text)
    raise AssertionError("No JSON payload in tool result")
