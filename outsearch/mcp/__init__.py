"""MCP server exposing outsearch to Claude Code and other MCP clients."""

from .server import build_server, main

__all__ = ["build_server", "main"]
