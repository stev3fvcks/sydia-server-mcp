"""MCP server: JSON-RPC 2.0 dispatch and the stdio main loop.

Supported requests: ``initialize``, ``ping``, ``tools/list`` and
``tools/call``. Every message without an ``id`` member is treated as a
notification and never answered; ``notifications/initialized`` is accepted
(and ignored) explicitly so the handshake is documented, and any other
notification is ignored silently.

Behaviour of errors, documented so clients and tests agree:

* malformed JSON, invalid UTF-8 or an oversized line -> ``-32700`` (id null);
* a JSON value that is not a valid JSON-RPC request object -> ``-32600``;
* an unknown request method -> ``-32601``;
* invalid ``tools/call`` parameters: missing/unknown tool, non-object
  ``arguments``, or arguments that fail the tool's JSON Schema -> ``-32602``;
* every failure *after* validation (missing configuration, disallowed path,
  HTTP/API errors, timeouts, non-JSON responses) -> a normal ``tools/call``
  result with ``isError: true`` and one text content item.

State is intentionally stateless: ``notifications/initialized`` is not
required before other requests are served.
"""

from __future__ import annotations

import logging
import os
import sys
from typing import Any, BinaryIO

from . import SERVER_NAME, __version__
from .config import Config
from .errors import sanitize_text
from .jsonutil import strict_json_loads
from .protocol import (
    DEFAULT_PROTOCOL_VERSION,
    INTERNAL_ERROR,
    INVALID_PARAMS,
    INVALID_REQUEST,
    JSONRPC_VERSION,
    MAX_MESSAGE_BYTES,
    METHOD_NOT_FOUND,
    PARSE_ERROR,
    SUPPORTED_PROTOCOL_VERSIONS,
    LineReader,
    encode_message,
    error_response,
    is_valid_request_id,
    result_response,
)
from .tools import (
    TOOLS,
    TOOLS_BY_NAME,
    Tool,
    ToolContext,
    execute_tool,
    tool_error_result,
)
from .validation import ValidationError, validate_arguments

__all__ = [
    "McpServer",
    "serve_stdio",
]

logger = logging.getLogger("sydia_server_mcp")

_MISSING = object()
_TOOLS_LIST_RESULT = {"tools": [tool.to_mcp() for tool in TOOLS]}


class McpServer:
    """Stateless JSON-RPC dispatcher for the sydia-server MCP tools."""

    def __init__(self, config: Config, *, version: str = __version__) -> None:
        self._config = config
        self._version = version
        self._context = ToolContext(config=config)

    # ----------------------------------------------------------- envelopes
    def handle_raw_line(self, raw: bytes) -> dict[str, Any] | None:
        """Handle one raw input line (without its newline).

        Returns the JSON-RPC response object, or ``None`` when no response
        must be sent (blank input or a notification).
        """
        if not raw.strip():
            return None
        try:
            text = raw.decode("utf-8")
        except UnicodeDecodeError:
            return error_response(None, PARSE_ERROR, "Parse error: message is not valid UTF-8")
        if text.startswith("\ufeff"):
            # Tolerate a UTF-8 BOM at the start of a line.
            text = text[1:]
        try:
            message = strict_json_loads(text)
        except RecursionError:
            return error_response(None, PARSE_ERROR, "Parse error: JSON nesting is too deep")
        except ValueError as exc:
            detail = sanitize_text(str(exc), limit=160)
            return error_response(None, PARSE_ERROR, f"Parse error: invalid JSON ({detail})")
        return self.handle_parsed(message)

    def handle_parsed(self, message: Any) -> dict[str, Any] | None:
        """Dispatch an already-parsed JSON value."""
        if not isinstance(message, dict):
            return error_response(None, INVALID_REQUEST, "Invalid Request: expected a JSON object")

        has_id = "id" in message
        request_id = message.get("id")
        if has_id and not is_valid_request_id(request_id):
            return error_response(
                None,
                INVALID_REQUEST,
                "Invalid Request: 'id' must be a string, a finite number, or null",
            )

        method = message.get("method")
        valid_envelope = message.get("jsonrpc") == JSONRPC_VERSION and isinstance(method, str) and method != ""
        if not valid_envelope:
            if not has_id:
                # Not a notification (malformed) -> report with a null id.
                return error_response(
                    None,
                    INVALID_REQUEST,
                    "Invalid Request: 'jsonrpc' must be '2.0' and 'method' must be a non-empty string",
                )
            return error_response(
                request_id,
                INVALID_REQUEST,
                "Invalid Request: 'jsonrpc' must be '2.0' and 'method' must be a non-empty string",
            )

        if not has_id:
            # Valid notification: accept and never reply.
            if method == "notifications/initialized":
                logger.debug("received notifications/initialized")
            else:
                logger.debug("ignoring notification %s", sanitize_text(method, limit=80))
            return None

        assert isinstance(method, str)
        raw_params = message.get("params")
        if raw_params is not None and not isinstance(raw_params, (dict, list)):
            # JSON-RPC 2.0: "params" if present MUST be a structured value.
            return error_response(
                request_id,
                INVALID_REQUEST,
                "Invalid Request: 'params' must be an object or an array",
            )
        if method == "initialize":
            return self._initialize(request_id, message)
        if method == "ping":
            return result_response(request_id, {})
        if method == "tools/list":
            return result_response(request_id, _TOOLS_LIST_RESULT)
        if method == "tools/call":
            return self._tools_call(request_id, message)
        return error_response(
            request_id,
            METHOD_NOT_FOUND,
            f"Method not found: {sanitize_text(method, limit=80)}",
        )

    # ------------------------------------------------------------ methods
    def _initialize(self, request_id: Any, message: dict[str, Any]) -> dict[str, Any]:
        params = message.get("params")
        if params is None:
            params = {}
        if not isinstance(params, dict):
            return error_response(
                request_id,
                INVALID_PARAMS,
                "Invalid params: initialize params must be an object",
            )
        requested = params.get("protocolVersion")
        if isinstance(requested, str) and requested in SUPPORTED_PROTOCOL_VERSIONS:
            agreed = requested
        else:
            agreed = DEFAULT_PROTOCOL_VERSION
        return result_response(
            request_id,
            {
                "protocolVersion": agreed,
                "capabilities": {"tools": {"listChanged": False}},
                "serverInfo": {"name": SERVER_NAME, "version": self._version},
            },
        )

    def _tools_call(self, request_id: Any, message: dict[str, Any]) -> dict[str, Any]:
        params = message.get("params")
        if not isinstance(params, dict):
            return error_response(
                request_id,
                INVALID_PARAMS,
                "Invalid params: tools/call requires a params object with 'name' and optional 'arguments'",
            )
        name = params.get("name")
        if not isinstance(name, str) or name == "":
            return error_response(
                request_id,
                INVALID_PARAMS,
                "Invalid params: 'name' must be a non-empty string",
            )
        arguments = params.get("arguments", {})
        if arguments is None:
            arguments = {}
        if not isinstance(arguments, dict):
            return error_response(
                request_id,
                INVALID_PARAMS,
                "Invalid params: 'arguments' must be an object",
            )
        tool = TOOLS_BY_NAME.get(name)
        if tool is None:
            return error_response(
                request_id,
                INVALID_PARAMS,
                f"Invalid params: unknown tool {sanitize_text(name, limit=80)!r}",
            )
        try:
            validate_arguments(tool, arguments)
        except ValidationError as exc:
            return error_response(request_id, INVALID_PARAMS, f"Invalid params: {exc}")
        return result_response(request_id, self.call_tool(tool, arguments))

    def call_tool(self, tool: Tool, arguments: dict[str, Any]) -> dict[str, Any]:
        """Execute an already-validated tool call and return a tool result."""
        try:
            result = execute_tool(self._context, tool, arguments)
        except Exception as exc:  # defensive: a bug must not kill stdio
            logger.exception("unexpected error while executing tool %s", tool.name)
            detail = sanitize_text(
                f"{exc.__class__.__name__}: {exc}",
                secret=self._config.admin_token,
                limit=200,
            )
            return tool_error_result(f"internal error while running {tool.name}: {detail}")
        outcome = "error" if result.get("isError") else "ok"
        logger.info("tools/call %s -> %s", tool.name, outcome)
        return result


def _redirect_stdout_to_devnull() -> None:
    """Point fd 1 at the null device after the client closed the pipe.

    Without this, CPython's interpreter shutdown tries to flush ``sys.stdout``
    and prints "Exception ignored ... BrokenPipeError" and exits with status
    120. This is the standard recipe from the :mod:`signal` documentation.
    """
    try:
        devnull = os.open(os.devnull, os.O_WRONLY)
    except OSError:
        return
    try:
        os.dup2(devnull, sys.stdout.fileno())
    except (OSError, ValueError, AttributeError):
        pass
    finally:
        os.close(devnull)


def serve_stdio(
    server: McpServer,
    stdin: BinaryIO | None = None,
    stdout: BinaryIO | None = None,
    *,
    max_message_bytes: int = MAX_MESSAGE_BYTES,
) -> int:
    """Run the newline-delimited JSON-RPC loop until EOF.

    stdout is reserved for protocol messages; logs go to stderr. Returns 0
    on clean EOF or when the client closes the pipe, and never raises for
    malformed input.
    """
    using_standard_streams = stdin is None and stdout is None
    source = sys.stdin.buffer if stdin is None else stdin
    sink = sys.stdout.buffer if stdout is None else stdout
    reader = LineReader(source, max_bytes=max_message_bytes)

    while True:
        try:
            line = reader.read()
        except (OSError, ValueError) as exc:
            logger.error("failed reading stdin: %s", sanitize_text(str(exc), limit=200))
            break
        if line.kind == "eof":
            break
        if line.kind == "too_long":
            response: dict[str, Any] | None = error_response(
                None,
                PARSE_ERROR,
                f"Parse error: message exceeds the maximum size of {max_message_bytes} bytes",
            )
        else:
            try:
                response = server.handle_raw_line(line.data)
            except Exception:
                logger.exception("unexpected error while handling a message")
                response = error_response(
                    None,
                    INTERNAL_ERROR,
                    "Internal error while handling the request",
                )
        if response is None:
            continue
        try:
            sink.write(encode_message(response))
            sink.flush()
        except (BrokenPipeError, OSError, ValueError):
            # The client went away; silence the interpreter-shutdown flush of
            # fd 1 if we own the real stdout, then exit quietly.
            if using_standard_streams:
                _redirect_stdout_to_devnull()
            break
    return 0
