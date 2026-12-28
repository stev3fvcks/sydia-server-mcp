"""JSON-RPC 2.0 plumbing and newline-delimited stdio framing.

Wire format (MCP stdio transport): one JSON-RPC object per line, UTF-8
encoded, terminated by ``\\n``. There are no ``Content-Length`` headers.
Messages written by this module are pure ASCII (non-ASCII characters and
lone surrogates are ``\\u``-escaped) and never contain embedded newlines, so
each response is exactly one line.

This module contains only framing and envelope helpers; request dispatch
lives in :mod:`sydia_server_mcp.server`.
"""

from __future__ import annotations

import json
import math
from dataclasses import dataclass
from typing import Any, BinaryIO

__all__ = [
    "DEFAULT_PROTOCOL_VERSION",
    "INVALID_PARAMS",
    "INVALID_REQUEST",
    "INTERNAL_ERROR",
    "JSONRPC_VERSION",
    "LATEST_PROTOCOL_VERSION",
    "MAX_MESSAGE_BYTES",
    "METHOD_NOT_FOUND",
    "PARSE_ERROR",
    "SUPPORTED_PROTOCOL_VERSIONS",
    "Line",
    "LineReader",
    "encode_message",
    "error_response",
    "is_valid_request_id",
    "result_response",
]

JSONRPC_VERSION = "2.0"

# JSON-RPC 2.0 / MCP error codes.
PARSE_ERROR = -32700
INVALID_REQUEST = -32600
METHOD_NOT_FOUND = -32601
INVALID_PARAMS = -32602
INTERNAL_ERROR = -32603

#: Protocol revisions this server can speak, newest first.
SUPPORTED_PROTOCOL_VERSIONS = ("2025-06-18", "2025-03-26", "2024-11-05")
LATEST_PROTOCOL_VERSION = SUPPORTED_PROTOCOL_VERSIONS[0]
#: Version echoed when the client asks for something we do not know.
DEFAULT_PROTOCOL_VERSION = "2024-11-05"

#: Hard upper bound for a single inbound JSON-RPC line (8 MiB).
MAX_MESSAGE_BYTES = 8 * 1024 * 1024
DEFAULT_READ_CHUNK = 64 * 1024


def error_response(
    request_id: Any,
    code: int,
    message: str,
    data: Any = None,
) -> dict[str, Any]:
    """Build a JSON-RPC 2.0 error response object.

    ``request_id`` is ``None`` when the request id could not be determined
    (parse errors, invalid requests).
    """
    error: dict[str, Any] = {"code": int(code), "message": str(message)}
    if data is not None:
        error["data"] = data
    return {"jsonrpc": JSONRPC_VERSION, "id": request_id, "error": error}


def result_response(request_id: Any, result: Any) -> dict[str, Any]:
    """Build a JSON-RPC 2.0 success response object."""
    return {"jsonrpc": JSONRPC_VERSION, "id": request_id, "result": result}


def is_valid_request_id(value: Any) -> bool:
    """Return True if ``value`` is a legal JSON-RPC request id.

    Ids may be strings, finite numbers or ``null`` (when explicitly present).
    Booleans are rejected even though ``bool`` subclasses ``int`` in Python.
    """
    if value is None or isinstance(value, str):
        return True
    if isinstance(value, bool):
        return False
    if isinstance(value, int):
        return True
    if isinstance(value, float):
        return math.isfinite(value)
    return False


def encode_message(message: dict[str, Any]) -> bytes:
    """Serialise one JSON-RPC message as a single newline-terminated line.

    Raises :class:`ValueError` if ``message`` contains non-finite floats or is
    otherwise not JSON-serialisable.
    """
    text = json.dumps(
        message,
        ensure_ascii=True,
        allow_nan=False,
        separators=(",", ":"),
    )
    return (text + "\n").encode("ascii")


@dataclass(frozen=True)
class Line:
    """Result of :meth:`LineReader.read`.

    ``kind`` is ``"line"`` (``data`` holds the line without its terminator),
    ``"too_long"`` (a line exceeded the configured limit and was discarded) or
    ``"eof"`` (no more input).
    """

    kind: str
    data: bytes = b""


class LineReader:
    """Bounded, buffered reader for newline-delimited messages.

    Reads from a binary stream in chunks so that arbitrarily long lines never
    accumulate unbounded memory: once a line grows past ``max_bytes`` its
    remainder is discarded up to the next newline and :class:`Line` with kind
    ``"too_long"`` is returned. Reading then resumes cleanly with the next
    line. A trailing ``\\r`` (CRLF input) is stripped.
    """

    def __init__(
        self,
        stream: BinaryIO,
        *,
        max_bytes: int = MAX_MESSAGE_BYTES,
        chunk_size: int = DEFAULT_READ_CHUNK,
    ) -> None:
        if max_bytes <= 0:
            raise ValueError("max_bytes must be positive")
        if chunk_size <= 0:
            raise ValueError("chunk_size must be positive")
        self._stream = stream
        self._max_bytes = max_bytes
        self._chunk_size = chunk_size
        self._buffer = bytearray()
        self._eof = False
        self._discarding = False

    def _read_chunk(self) -> bytes:
        # ``read1`` performs at most one raw read and returns as soon as some
        # data is available, which keeps interactive stdio responsive. Plain
        # file-like objects (BytesIO, unbuffered wrappers) only need ``read``.
        read1 = getattr(self._stream, "read1", None)
        if read1 is not None:
            chunk = read1(self._chunk_size)
        else:
            chunk = self._stream.read(self._chunk_size)
        return chunk or b""

    @staticmethod
    def _strip_cr(line: bytes) -> bytes:
        return line[:-1] if line.endswith(b"\r") else line

    def read(self) -> Line:
        """Return the next :class:`Line`; never raises for oversized input."""
        while True:
            if self._discarding:
                # Drop everything up to and including the next newline.
                newline = self._buffer.find(b"\n")
                if newline != -1:
                    # The oversized line ends here; keep whatever follows the
                    # newline for the next read() call.
                    del self._buffer[: newline + 1]
                    self._discarding = False
                    return Line("too_long")
                self._buffer.clear()
                if self._eof:
                    self._discarding = False
                    return Line("too_long")
                chunk = self._read_chunk()
                if not chunk:
                    self._eof = True
                    self._discarding = False
                    return Line("too_long")
                self._buffer.extend(chunk)
                continue

            newline = self._buffer.find(b"\n")
            if newline != -1:
                line = self._strip_cr(bytes(self._buffer[:newline]))
                del self._buffer[: newline + 1]
                if len(line) > self._max_bytes:
                    return Line("too_long")
                return Line("line", line)

            if len(self._buffer) > self._max_bytes:
                self._buffer.clear()
                self._discarding = True
                continue

            if self._eof:
                if not self._buffer:
                    return Line("eof")
                line = self._strip_cr(bytes(self._buffer))
                self._buffer.clear()
                return Line("line", line)

            chunk = self._read_chunk()
            if not chunk:
                self._eof = True
                continue
            self._buffer.extend(chunk)
