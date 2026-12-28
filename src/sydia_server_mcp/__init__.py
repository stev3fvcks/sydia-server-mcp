"""sydia-server-mcp: a zero-dependency MCP stdio server for sydia-server.

The package exposes an MCP (Model Context Protocol) server that speaks
newline-delimited JSON-RPC 2.0 over stdin/stdout and forwards tool calls to a
running ``sydia-server`` instance over its HTTP API.
"""

from __future__ import annotations

__all__ = ["SERVER_NAME", "__version__"]

#: Version reported in ``initialize`` responses and in the HTTP User-Agent.
__version__ = "0.2.0"

#: Name reported in ``initialize`` responses.
SERVER_NAME = "sydia-server-mcp"
