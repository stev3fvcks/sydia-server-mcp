"""Console entry point: ``sydia-server-mcp`` / ``python -m sydia_server_mcp``.

Reads newline-delimited JSON-RPC 2.0 from stdin and writes responses to
stdout. All diagnostics go to stderr. The server starts even when the
environment is incomplete; failing tool calls explain which environment
variable is missing or invalid.
"""

from __future__ import annotations

import argparse
import logging
import os
import sys
from collections.abc import Sequence

from . import __version__
from .config import load_config_lenient
from .server import McpServer, serve_stdio


def _configure_logging() -> None:
    """Send logs to stderr only; stdout is reserved for protocol messages."""
    level_name = os.environ.get("SYDIA_MCP_LOG_LEVEL", "WARNING").strip().upper()
    level = getattr(logging, level_name, None)
    if not isinstance(level, int) or isinstance(level, bool):
        level = logging.WARNING
    logging.basicConfig(
        stream=sys.stderr,
        level=level,
        format="sydia-server-mcp: %(levelname)s %(message)s",
    )


def main(argv: Sequence[str] | None = None) -> int:
    """Run the MCP stdio server. Returns the process exit code."""
    parser = argparse.ArgumentParser(
        prog="sydia-server-mcp",
        description=(
            "Model Context Protocol (MCP) stdio server for operating a "
            "sydia-server APT repository. Speaks newline-delimited JSON-RPC 2.0 "
            "on stdin/stdout; logs go to stderr."
        ),
    )
    parser.add_argument("--version", action="version", version=f"%(prog)s {__version__}")
    parser.parse_args(argv)

    _configure_logging()
    logger = logging.getLogger("sydia_server_mcp")

    config = load_config_lenient(os.environ, cwd=os.getcwd())
    for problem in config.problems():
        if problem.startswith("invalid "):
            logger.warning("configuration problem: %s", problem)
        else:
            logger.info("configuration: %s", problem)

    server = McpServer(config)
    try:
        return serve_stdio(server)
    except KeyboardInterrupt:
        return 0
    except BrokenPipeError:
        return 0


if __name__ == "__main__":
    raise SystemExit(main())
