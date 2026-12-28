"""Tests for JSON-RPC dispatch in :class:`McpServer` (no network needed)."""

from __future__ import annotations

import unittest
from typing import Any

from tests.helpers import TOKEN, TOOLS_BY_NAME, StubTestCase

from sydia_server_mcp import __version__
from sydia_server_mcp.config import Config
from sydia_server_mcp.protocol import (
    DEFAULT_PROTOCOL_VERSION,
    INVALID_PARAMS,
    INVALID_REQUEST,
    METHOD_NOT_FOUND,
    PARSE_ERROR,
    SUPPORTED_PROTOCOL_VERSIONS,
)
from sydia_server_mcp.server import McpServer

EXPECTED_TOOLS = [
    "get_server_health",
    "list_repositories",
    "get_repository",
    "list_packages",
    "get_package",
    "publish_package",
    "delete_package",
    "rebuild_repository",
    "list_store_products",
    "set_product_price",
    "remove_product_price",
    "list_store_orders",
    "send_push_notification",
]


class HandshakeTests(StubTestCase):
    def request(self, server: McpServer, method: str, params: Any = None, request_id: Any = 1) -> dict[str, Any]:
        message: dict[str, Any] = {"jsonrpc": "2.0", "id": request_id, "method": method}
        if params is not None:
            message["params"] = params
        response = server.handle_parsed(message)
        assert response is not None
        return response

    def test_initialize_echoes_each_supported_protocol_version(self) -> None:
        server = self.make_server()
        for version in SUPPORTED_PROTOCOL_VERSIONS:
            with self.subTest(version=version):
                response = self.request(
                    server,
                    "initialize",
                    {
                        "protocolVersion": version,
                        "capabilities": {},
                        "clientInfo": {"name": "test-client", "version": "0.0.1"},
                    },
                    request_id=f"init-{version}",
                )
                self.assertEqual(response["jsonrpc"], "2.0")
                self.assertEqual(response["id"], f"init-{version}")
                self.assertEqual(
                    response["result"],
                    {
                        "protocolVersion": version,
                        "capabilities": {"tools": {"listChanged": False}},
                        "serverInfo": {"name": "sydia-server-mcp", "version": __version__},
                    },
                )

    def test_initialize_unknown_or_missing_protocol_version_falls_back(self) -> None:
        server = self.make_server()
        for params in (
            {"protocolVersion": "1999-01-01", "capabilities": {}, "clientInfo": {"name": "x", "version": "1"}},
            {"protocolVersion": 20250618, "capabilities": {}},
            {"capabilities": {}},
            {},
            None,
        ):
            with self.subTest(params=params):
                response = self.request(server, "initialize", params)
                self.assertEqual(response["result"]["protocolVersion"], DEFAULT_PROTOCOL_VERSION)
                self.assertEqual(response["result"]["serverInfo"]["name"], "sydia-server-mcp")

    def test_initialize_with_non_object_params_is_invalid_params(self) -> None:
        server = self.make_server()
        response = self.request(server, "initialize", ["2025-06-18"])
        self.assertEqual(response["error"]["code"], INVALID_PARAMS)
        self.assertNotIn("result", response)

    def test_notifications_initialized_produces_no_response(self) -> None:
        server = self.make_server()
        self.assertIsNone(server.handle_parsed({"jsonrpc": "2.0", "method": "notifications/initialized"}))
        self.assertIsNone(
            server.handle_parsed({"jsonrpc": "2.0", "method": "notifications/initialized", "params": {}})
        )
        # Other notifications are ignored silently as well.
        self.assertIsNone(server.handle_parsed({"jsonrpc": "2.0", "method": "notifications/cancelled"}))
        self.assertIsNone(server.handle_parsed({"jsonrpc": "2.0", "method": "made/up/notification"}))
        # A notification with a bogus 'params' scalar is still a notification.
        self.assertIsNone(server.handle_parsed({"jsonrpc": "2.0", "method": "notifications/whatever", "params": 1}))

    def test_ping(self) -> None:
        server = self.make_server()
        response = self.request(server, "ping", request_id=42)
        self.assertEqual(response, {"jsonrpc": "2.0", "id": 42, "result": {}})

    def test_tools_list_lists_all_thirteen_tools(self) -> None:
        server = self.make_server()
        response = self.request(server, "tools/list")
        tools = response["result"]["tools"]
        self.assertEqual([t["name"] for t in tools], EXPECTED_TOOLS)
        for entry in tools:
            with self.subTest(tool=entry["name"]):
                self.assertEqual(set(entry), {"name", "description", "inputSchema"})
                schema = entry["inputSchema"]
                self.assertEqual(schema["type"], "object")
                self.assertIs(schema["additionalProperties"], False)
                self.assertIn("properties", schema)
                self.assertIn("required", schema)
            self.assertIn(entry["name"], TOOLS_BY_NAME)

    def test_requests_work_without_initialized_notification(self) -> None:
        server = self.make_server()
        # No initialize / notifications/initialized beforehand.
        self.assertEqual(self.request(server, "ping")["result"], {})
        self.assertEqual(len(self.request(server, "tools/list")["result"]["tools"]), 13)

    def test_unknown_method_returns_method_not_found(self) -> None:
        server = self.make_server()
        response = self.request(server, "resources/list", request_id="r1")
        self.assertEqual(response["id"], "r1")
        self.assertEqual(response["error"]["code"], METHOD_NOT_FOUND)
        self.assertIn("resources/list", response["error"]["message"])
        self.assertNotIn("result", response)

    def test_unknown_method_with_control_characters_is_sanitised(self) -> None:
        server = self.make_server()
        response = server.handle_parsed({"jsonrpc": "2.0", "id": 1, "method": "bad\nmethod\x00"})
        assert response is not None
        self.assertEqual(response["error"]["code"], METHOD_NOT_FOUND)
        self.assertNotIn("\n", response["error"]["message"])
        self.assertNotIn("\x00", response["error"]["message"])


class ErrorEnvelopeTests(StubTestCase):
    def test_parse_error_on_garbage(self) -> None:
        server = self.make_server()
        response = server.handle_raw_line(b"{not json")
        assert response is not None
        self.assertEqual(response["error"]["code"], PARSE_ERROR)
        self.assertIsNone(response["id"])
        self.assertNotIn("result", response)

    def test_parse_error_on_invalid_utf8(self) -> None:
        server = self.make_server()
        response = server.handle_raw_line(b'{"jsonrpc": "2.0", "id": 1, "method": "\xff\xfe"}')
        assert response is not None
        self.assertEqual(response["error"]["code"], PARSE_ERROR)
        self.assertIsNone(response["id"])

    def test_parse_error_on_non_standard_json_constants(self) -> None:
        server = self.make_server()
        for raw in (b'{"jsonrpc":"2.0","id":1,"method":"ping","params":{"x":NaN}}', b"NaN", b'{"x": 1e400}'):
            with self.subTest(raw=raw):
                response = server.handle_raw_line(raw)
                assert response is not None
                self.assertEqual(response["error"]["code"], PARSE_ERROR)
                self.assertIsNone(response["id"])

    def test_deeply_nested_json_never_crashes(self) -> None:
        server = self.make_server()
        response = server.handle_raw_line(b"[" * 5000 + b"]" * 5000)
        assert response is not None
        # Depending on the interpreter's JSON parser this either overflows the
        # recursion limit (parse error) or parses into a nested array, which
        # is not a JSON-RPC request object (invalid request). Both are errors
        # with a null id; neither may crash the server.
        self.assertIn(response["error"]["code"], (PARSE_ERROR, INVALID_REQUEST))
        self.assertIsNone(response["id"])
        self.assertEqual(server.handle_parsed({"jsonrpc": "2.0", "id": 1, "method": "ping"})["result"], {})

    def test_blank_lines_are_ignored(self) -> None:
        server = self.make_server()
        for raw in (b"", b"   ", b"\t", b"\r"):
            self.assertIsNone(server.handle_raw_line(raw))

    def test_bom_is_tolerated(self) -> None:
        server = self.make_server()
        response = server.handle_raw_line(b'\xef\xbb\xbf{"jsonrpc":"2.0","id":9,"method":"ping"}')
        assert response is not None
        self.assertEqual(response["id"], 9)
        self.assertEqual(response["result"], {})

    def test_non_object_messages_are_invalid_requests(self) -> None:
        server = self.make_server()
        for parsed in ([], [{"jsonrpc": "2.0", "id": 1, "method": "ping"}], "ping", 1, None, True):
            with self.subTest(parsed=parsed):
                response = server.handle_parsed(parsed)
                assert response is not None
                self.assertEqual(response["error"]["code"], INVALID_REQUEST)
                self.assertIsNone(response["id"])

    def test_invalid_request_envelopes(self) -> None:
        server = self.make_server()
        cases: list[tuple[dict[str, Any], Any]] = [
            ({}, None),
            ({"id": 1}, 1),
            ({"jsonrpc": "1.0", "id": 1, "method": "ping"}, 1),
            ({"jsonrpc": "2.0", "id": 1}, 1),
            ({"jsonrpc": "2.0", "id": 1, "method": 7}, 1),
            ({"jsonrpc": "2.0", "id": 1, "method": ""}, 1),
            ({"jsonrpc": "2.0", "id": True, "method": "ping"}, None),
            ({"jsonrpc": "2.0", "id": {"a": 1}, "method": "ping"}, None),
            ({"jsonrpc": "2.0", "id": [1], "method": "ping"}, None),
            ({"jsonrpc": "2.0", "method": 5}, None),
            ({"jsonrpc": "2.0", "id": 1, "method": "ping", "params": "not-structured"}, 1),
            ({"jsonrpc": "2.0", "id": 1, "method": "tools/list", "params": 5}, 1),
            ({"jsonrpc": "2.0", "id": 1, "method": "tools/call", "params": True}, 1),
        ]
        for message, expected_id in cases:
            with self.subTest(message=message):
                response = server.handle_parsed(message)
                assert response is not None
                self.assertEqual(response["error"]["code"], INVALID_REQUEST)
                self.assertEqual(response["id"], expected_id)
                self.assertNotIn("result", response)

    def test_null_id_is_accepted_as_a_request_id(self) -> None:
        server = self.make_server()
        response = server.handle_parsed({"jsonrpc": "2.0", "id": None, "method": "ping"})
        self.assertEqual(response, {"jsonrpc": "2.0", "id": None, "result": {}})

    def test_request_ids_round_trip(self) -> None:
        server = self.make_server()
        for request_id in (0, 1, -7, "abc", "0", 2.5):
            with self.subTest(request_id=request_id):
                response = server.handle_parsed({"jsonrpc": "2.0", "id": request_id, "method": "ping"})
                assert response is not None
                self.assertEqual(response["id"], request_id)
                self.assertEqual(response["result"], {})


class ToolsCallProtocolTests(StubTestCase):
    def test_missing_or_bad_name_is_invalid_params(self) -> None:
        server = self.make_server()
        # (Scalar params such as "x" are rejected earlier as invalid requests.)
        for params in ({}, {"arguments": {}}, {"name": ""}, {"name": 5}, {"name": None}, None, []):
            with self.subTest(params=params):
                message: dict[str, Any] = {"jsonrpc": "2.0", "id": 1, "method": "tools/call"}
                if params is not None:
                    message["params"] = params
                response = server.handle_parsed(message)
                assert response is not None
                self.assertEqual(response["error"]["code"], INVALID_PARAMS)
                self.assertNotIn("result", response)

    def test_unknown_tool_is_documented_as_invalid_params(self) -> None:
        # Documented behaviour: unknown tool -> JSON-RPC -32602 (not a tool result).
        server = self.make_server()
        response = server.handle_parsed(
            {"jsonrpc": "2.0", "id": 1, "method": "tools/call", "params": {"name": "no_such_tool", "arguments": {}}}
        )
        assert response is not None
        self.assertEqual(response["error"]["code"], INVALID_PARAMS)
        self.assertIn("unknown tool", response["error"]["message"])
        self.assertNotIn("result", response)

    def test_unknown_tool_name_with_control_chars_is_sanitised(self) -> None:
        server = self.make_server()
        response = server.handle_parsed(
            {"jsonrpc": "2.0", "id": 1, "method": "tools/call", "params": {"name": "bad\nname\x00", "arguments": {}}}
        )
        assert response is not None
        self.assertEqual(response["error"]["code"], INVALID_PARAMS)
        self.assertNotIn("\n", response["error"]["message"])
        self.assertNotIn("\x00", response["error"]["message"])

    def test_arguments_must_be_an_object(self) -> None:
        server = self.make_server()
        for arguments in ([], "x", 5, True):
            with self.subTest(arguments=arguments):
                response = self.call_tool(server, "get_server_health", arguments)  # type: ignore[arg-type]
                self.assertEqual(response["error"]["code"], INVALID_PARAMS)
                self.assertIn("arguments", response["error"]["message"])

    def test_omitted_or_null_arguments_default_to_empty_object(self) -> None:
        server = self.make_server()  # no URL configured -> tool-level error, not protocol error
        for params in ({"name": "get_server_health"}, {"name": "get_server_health", "arguments": None}):
            with self.subTest(params=params):
                response = server.handle_parsed(
                    {"jsonrpc": "2.0", "id": 1, "method": "tools/call", "params": params}
                )
                assert response is not None
                self.assertIn("result", response)
                self.assertTrue(response["result"]["isError"])

    def test_schema_violations_are_invalid_params_not_tool_results(self) -> None:
        server = self.make_server()
        cases = [
            ("get_repository", {}),
            ("get_repository", {"repo": 5}),
            ("get_repository", {"repo": "stable", "extra": 1}),
            ("get_repository", {"repo": "a/b"}),
            ("get_repository", {"repo": ".."}),
            ("get_repository", {"repo": "a\x00b"}),
            ("get_repository", {"repo": "x" * 257}),
            ("get_package", {"repo": "stable", "name": "n", "version": "v"}),
            ("list_packages", {"repo": "stable", "query": 5}),
            ("publish_package", {"repo": "stable", "path": "bad\x00path"}),
            ("delete_package", {"repo": "stable", "name": "a\\b", "version": "1", "architecture": "all"}),
            ("rebuild_repository", {"repo": ""}),
            ("list_store_products", {"repo": "a/b"}),
            ("set_product_price", {"repo": "stable", "name": "n", "price_cents": 0}),
            ("set_product_price", {"repo": "stable", "name": "n", "price_cents": True}),
            ("remove_product_price", {"repo": "stable", "name": ".."}),
            ("list_store_orders", {"repo": "stable", "extra": 1}),
            ("send_push_notification", {"repo": "stable", "title": "", "body": "b"}),
            ("send_push_notification", {"repo": "stable", "title": "t", "body": "b" * 1001}),
            ("send_push_notification", {"repo": "stable", "title": "t", "body": "b", "topic": "bad topic"}),
            ("send_push_notification", {"repo": "stable", "title": "t", "body": "b", "data": []}),
            ("send_push_notification", {"repo": "stable", "title": "t", "body": "b", "data": {"k": "a" * 4096}}),
            ("get_server_health", {"unexpected": True}),
        ]
        for tool_name, arguments in cases:
            with self.subTest(tool=tool_name, arguments=arguments):
                response = self.call_tool(server, tool_name, arguments)
                self.assertEqual(response["error"]["code"], INVALID_PARAMS, response)
                self.assertTrue(response["error"]["message"].startswith("Invalid params:"))
                self.assertNotIn("result", response)

    def test_path_injection_is_blocked_before_any_request(self) -> None:
        server = self.make_server()
        for repo in ("../admin", "a/b", "a\\b", "sta ble/..", "a\nb", "a\x00b", "..", ".", ""):
            with self.subTest(repo=repo):
                response = self.call_tool(server, "rebuild_repository", {"repo": repo})
                self.assertEqual(response["error"]["code"], INVALID_PARAMS, response)
        self.assertEqual(self.stub.requests, [], "no HTTP request may be sent for rejected arguments")

    def test_percent_like_characters_are_accepted_as_literals_for_the_client_to_encode(self) -> None:
        # '%' and '?' are not rejected by validation; the HTTP client quotes
        # every segment (so '%2e%2e' becomes '%252e%252e') and urlencodes query
        # values, which keeps them literal. See test_tools.py for wire checks.
        server = self.make_server()
        self.stub.script(200, json_body={"repo": "stable", "packages": [], "indexes": []})
        self.stub.script(200, json_body={"repo": "stable", "packages": [], "indexes": []})
        for repo in ("%2e%2e", "stable?x=1", "stable#frag"):
            with self.subTest(repo=repo):
                response = self.call_tool(server, "rebuild_repository", {"repo": repo})
                self.assertNotIn("error", response)
                self.assertIn("result", response)
        self.assertEqual(len(self.stub.requests), 3)
        self.assertEqual(self.stub.requests[0].path, "/api/v1/repos/%252e%252e/rebuild")
        self.assertEqual(self.stub.requests[1].path, "/api/v1/repos/stable%3Fx%3D1/rebuild")
        self.assertEqual(self.stub.requests[2].path, "/api/v1/repos/stable%23frag/rebuild")

    def test_missing_configuration_yields_is_error_and_server_stays_alive(self) -> None:
        server = McpServer(Config())
        for tool_name, arguments in (
            ("get_server_health", {}),
            ("list_repositories", {}),
            ("get_repository", {"repo": "stable"}),
            ("list_packages", {"repo": "stable"}),
            ("get_package", {"repo": "stable", "name": "n", "version": "1", "architecture": "all"}),
            ("publish_package", {"repo": "stable", "path": "/tmp/x.deb"}),
            ("delete_package", {"repo": "stable", "name": "n", "version": "1", "architecture": "all"}),
            ("rebuild_repository", {"repo": "stable"}),
            ("list_store_products", {"repo": "stable"}),
            ("set_product_price", {"repo": "stable", "name": "com.example.tweak", "price_cents": 100}),
            ("remove_product_price", {"repo": "stable", "name": "com.example.tweak"}),
            ("list_store_orders", {"repo": "stable"}),
            ("send_push_notification", {"repo": "stable", "title": "Hello", "body": "World"}),
        ):
            with self.subTest(tool=tool_name):
                result = self.call_tool_result(server, tool_name, arguments)
                self.assertIs(result.get("isError"), True)
                self.assertNotIn("structuredContent", result)
                self.assertEqual(len(result["content"]), 1)
                self.assertEqual(result["content"][0]["type"], "text")
                self.assertIn("SYDIA_SERVER_URL", result["content"][0]["text"])
        # Still responsive after a stream of tool errors.
        ping = server.handle_parsed({"jsonrpc": "2.0", "id": 99, "method": "ping"})
        self.assertEqual(ping, {"jsonrpc": "2.0", "id": 99, "result": {}})

    def test_invalid_configuration_is_reported_by_tool_calls(self) -> None:
        server = McpServer(
            Config(
                base_url=None,
                admin_token="tok",
                url_error="invalid SYDIA_SERVER_URL: plain http is only allowed for loopback hosts",
            )
        )
        result = self.call_tool_result(server, "list_repositories", {})
        self.assertTrue(result["isError"])
        self.assertIn("invalid SYDIA_SERVER_URL", result["content"][0]["text"])

    def test_tools_call_notification_without_id_is_ignored(self) -> None:
        server = self.make_server()
        self.assertIsNone(
            server.handle_parsed({"jsonrpc": "2.0", "method": "tools/call", "params": {"name": "get_server_health"}})
        )
        self.assertEqual(self.stub.requests, [])

    def test_unexpected_handler_exception_becomes_internal_error_result(self) -> None:
        from sydia_server_mcp.tools import Tool

        def boom(ctx: Any, arguments: dict[str, Any]) -> dict[str, Any]:
            raise RuntimeError(f"kaboom {TOKEN}")

        original = TOOLS_BY_NAME["get_server_health"]
        server = self.make_server()
        broken = Tool(
            name="get_server_health",
            description=original.description,
            input_schema=original.input_schema,
            handler=boom,
        )
        with self.assertLogs("sydia_server_mcp", level="ERROR"):
            # Exercise the same defensive path as _tools_call via call_tool.
            result = server.call_tool(broken, {})
        self.assertTrue(result["isError"])
        text = result["content"][0]["text"]
        self.assertIn("internal error", text)
        self.assertNotIn("Traceback", text)
        self.assertNotIn(TOKEN, text)
        self.assertIn("[REDACTED]", text)
        # And the server is still alive.
        self.assertIsNotNone(server.handle_parsed({"jsonrpc": "2.0", "id": 1, "method": "ping"}))


if __name__ == "__main__":
    unittest.main()
