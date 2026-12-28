"""Shared test helpers: a scripted, request-recording localhost HTTP stub.

The stub listens on ``127.0.0.1`` with an ephemeral port and never talks to
the network beyond loopback. Tests queue responses with :meth:`StubServer.script`
and inspect :attr:`StubServer.requests` afterwards.
"""

from __future__ import annotations

import json
import os
import sys
import threading
import time
import unittest
from collections import deque
from dataclasses import dataclass, field
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any

REPO_ROOT = Path(__file__).resolve().parent.parent
SRC_DIR = REPO_ROOT / "src"
if str(SRC_DIR) not in sys.path:
    sys.path.insert(0, str(SRC_DIR))

from sydia_server_mcp.config import Config  # noqa: E402
from sydia_server_mcp.server import McpServer  # noqa: E402
from sydia_server_mcp.tools import TOOLS_BY_NAME  # noqa: E402

#: A recognisable fake bearer token; tests assert it never leaks.
TOKEN = "s3cr3t-token-value-0123456789"

_UNSET = object()


@dataclass(frozen=True)
class RecordedRequest:
    method: str
    path: str
    headers: dict[str, str]
    body: bytes


@dataclass(frozen=True)
class ResponseSpec:
    status: int
    headers: dict[str, str] = field(default_factory=dict)
    body: bytes = b""
    delay: float = 0.0


class StubServer:
    """Threaded localhost HTTP server that replays scripted responses."""

    def __init__(self) -> None:
        self.requests: list[RecordedRequest] = []
        self._responses: deque[ResponseSpec] = deque()
        self._lock = threading.Lock()
        self._httpd = ThreadingHTTPServer(("127.0.0.1", 0), _StubHandler)
        self._httpd.daemon_threads = True
        self._httpd.stub = self  # type: ignore[attr-defined]
        self.port = self._httpd.server_address[1]
        self._thread = threading.Thread(
            target=self._httpd.serve_forever,
            kwargs={"poll_interval": 0.02},
            daemon=True,
            name="stub-server",
        )
        self._thread.start()

    @property
    def url(self) -> str:
        return f"http://127.0.0.1:{self.port}"

    def script(
        self,
        status: int = 200,
        *,
        json_body: Any = _UNSET,
        body: bytes | str | None = None,
        content_type: str | None = None,
        headers: dict[str, str] | None = None,
        delay: float = 0.0,
    ) -> None:
        """Queue one response.

        Pass ``json_body=...`` for a JSON response (sets
        ``Content-Type: application/json`` unless overridden), or ``body=...``
        plus ``content_type=...`` for raw payloads such as HTML.
        """
        merged: dict[str, str] = dict(headers or {})
        if json_body is not _UNSET:
            raw = json.dumps(json_body).encode("utf-8")
            if content_type is not None:
                merged.setdefault("Content-Type", content_type)
            else:
                merged.setdefault("Content-Type", "application/json")
        elif body is None:
            raw = b""
        elif isinstance(body, str):
            raw = body.encode("utf-8")
        else:
            raw = body
        if content_type is not None:
            merged["Content-Type"] = content_type
        with self._lock:
            self._responses.append(ResponseSpec(status, merged, raw, delay))

    def script_error(self, status: int, code: str, message: str) -> None:
        """Queue a sydia-server style JSON error response."""
        self.script(status, json_body={"error": {"code": code, "message": message}})

    def next_request(self) -> RecordedRequest:
        with self._lock:
            return self.requests[-1]

    def close(self) -> None:
        self._httpd.shutdown()
        self._httpd.server_close()
        self._thread.join(timeout=2)

    def pop_spec(self) -> ResponseSpec:
        with self._lock:
            if self._responses:
                return self._responses.popleft()
        return ResponseSpec(
            404,
            {"Content-Type": "application/json"},
            b'{"error":{"code":"not_found","message":"no scripted response"}}',
        )


class _StubHandler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"
    server: ThreadingHTTPServer

    def _handle(self) -> None:
        length_header = self.headers.get("Content-Length")
        try:
            length = int(length_header) if length_header else 0
        except ValueError:
            length = 0
        body = self.rfile.read(length) if length > 0 else b""
        stub: StubServer = self.server.stub  # type: ignore[attr-defined]
        recorded = RecordedRequest(
            method=self.command,
            path=self.path,
            headers={key.lower(): value for key, value in self.headers.items()},
            body=body,
        )
        with stub._lock:
            stub.requests.append(recorded)
        spec = stub.pop_spec()
        if spec.delay:
            time.sleep(spec.delay)
        try:
            self.send_response(spec.status)
            for key, value in spec.headers.items():
                self.send_header(key, value)
            self.send_header("Content-Length", str(len(spec.body)))
            self.send_header("Connection", "close")
            self.end_headers()
            if spec.body:
                self.wfile.write(spec.body)
        except (BrokenPipeError, ConnectionResetError):  # pragma: no cover
            pass

    do_GET = _handle
    do_POST = _handle
    do_PUT = _handle
    do_DELETE = _handle

    def log_message(self, format: str, *args: Any) -> None:  # noqa: A002
        return


class StubTestCase(unittest.TestCase):
    """Base class that starts a fresh stub server for each test."""

    stub: StubServer

    def setUp(self) -> None:
        self.stub = StubServer()
        self.addCleanup(self.stub.close)

    def make_config(self, **overrides: Any) -> Config:
        values: dict[str, Any] = {
            "base_url": self.stub.url,
            "admin_token": TOKEN,
            "allowed_paths": (os.path.realpath(os.getcwd()),),
        }
        values.update(overrides)
        return Config(**values)

    def make_server(self, **overrides: Any) -> McpServer:
        return McpServer(self.make_config(**overrides))

    # ------------------------------------------------------- RPC shortcuts
    def call_tool(
        self,
        server: McpServer,
        name: str,
        arguments: dict[str, Any] | None = None,
        request_id: Any = 1,
    ) -> dict[str, Any]:
        """Invoke ``tools/call`` and return the raw JSON-RPC response."""
        params: dict[str, Any] = {"name": name}
        if arguments is not None:
            params["arguments"] = arguments
        response = server.handle_parsed(
            {"jsonrpc": "2.0", "id": request_id, "method": "tools/call", "params": params}
        )
        assert response is not None
        return response

    def call_tool_result(self, server: McpServer, name: str, arguments: dict[str, Any] | None = None) -> dict[str, Any]:
        """Invoke ``tools/call`` and return the ``result`` object."""
        response = self.call_tool(server, name, arguments)
        self.assertIn("result", response, response)
        return response["result"]


def tool(name: str) -> Any:
    return TOOLS_BY_NAME[name]
