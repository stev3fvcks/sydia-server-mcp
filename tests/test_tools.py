"""End-to-end tool tests against the localhost stub sydia-server."""

from __future__ import annotations

import hashlib
import json
import os
import tempfile
import unittest

from tests.helpers import TOKEN, StubServer, StubTestCase

from sydia_server_mcp import __version__
from sydia_server_mcp.config import Config
from sydia_server_mcp.errors import ResponseError
from sydia_server_mcp.httpclient import USER_AGENT, SydiaClient
from sydia_server_mcp.protocol import INVALID_PARAMS
from sydia_server_mcp.tools import MAX_PUSH_DATA_BYTES

REPO_INFO = {
    "name": "stable",
    "origin": "Sydia",
    "label": "Sydia Stable",
    "description": "Stable packages for jailbroken iOS devices",
    "components": ["main"],
    "suites": ["stable"],
    "architectures": ["iphoneos-arm64", "iphoneos-arm"],
    "packages": 2,
}

PACKAGE = {
    "name": "com.example.tweak",
    "version": "1.0+deb1",
    "architecture": "iphoneos-arm64",
    "section": "Tweaks",
    "description": "An example tweak",
    "maintainer": "Example <example@example.com>",
    "sha256": "ab" * 32,
    "size": 1234,
    "installed_size": 4096,
    "filename": "pool/main/c/com.example.tweak/com.example.tweak_1.0+deb1_iphoneos-arm64.deb",
    "depends": ["firmware (>= 15.0)"],
}

HEALTH = {"status": "ok", "name": "sydia-server", "version": "0.4.0"}

PRODUCT = {
    "repo": "stable",
    "name": "com.example.tweak",
    "price_cents": 299,
    "currency": "USD",
    "created_at": "2026-12-29T00:00:00Z",
}

ORDER = {
    "id": "ord_0123456789abcdef",
    "account_id": "acc_0123456789abcdef",
    "repo": "stable",
    "product": "com.example.tweak",
    "amount_cents": 299,
    "currency": "USD",
    "status": "paid",
    "created_at": "2026-12-29T00:00:00Z",
    "paid_at": "2026-12-29T00:01:00Z",
    "provider_txn_id": "txn_123",
    "simulated": False,
}

PUSH_MESSAGE = {
    "seq": 1,
    "repo": "stable",
    "topic": None,
    "title": "Hello",
    "body": "World",
    "data": None,
    "created_at": "2026-12-29T00:00:00Z",
}


def sample_deb(tag: bytes = b"one") -> bytes:
    """A fake .deb payload; the stub server does not parse it."""
    return b"!<arch>\ndebian-binary   " + tag + b"\x00" * 32


class BaseToolTestCase(StubTestCase):
    def assertToolSuccess(self, result: dict, expected: dict) -> None:
        self.assertNotIn("isError", result, result)
        self.assertEqual(result["structuredContent"], expected)
        self.assertEqual(len(result["content"]), 1)
        item = result["content"][0]
        self.assertEqual(item["type"], "text")
        self.assertEqual(json.loads(item["text"]), expected)

    def assertToolError(self, result: dict, *fragments: str) -> str:
        self.assertIs(result.get("isError"), True, result)
        self.assertNotIn("structuredContent", result)
        self.assertEqual(len(result["content"]), 1)
        item = result["content"][0]
        self.assertEqual(item["type"], "text")
        text = item["text"]
        for fragment in fragments:
            self.assertIn(fragment, text)
        return text

    def assertCommonHeaders(self, request) -> None:
        self.assertEqual(request.headers.get("authorization"), f"Bearer {TOKEN}")
        self.assertEqual(request.headers.get("accept"), "application/json")
        self.assertEqual(request.headers.get("user-agent"), USER_AGENT)
        self.assertEqual(request.headers.get("user-agent"), f"sydia-server-mcp/{__version__}")


class HealthTests(BaseToolTestCase):
    def test_get_server_health_sends_no_token(self) -> None:
        self.stub.script(200, json_body=HEALTH)
        server = self.make_server()
        result = self.call_tool_result(server, "get_server_health", {})
        self.assertToolSuccess(result, HEALTH)
        self.assertEqual(len(self.stub.requests), 1)
        request = self.stub.next_request()
        self.assertEqual(request.method, "GET")
        self.assertEqual(request.path, "/healthz")
        self.assertNotIn("authorization", request.headers)
        self.assertEqual(request.headers.get("accept"), "application/json")
        self.assertEqual(request.headers.get("user-agent"), f"sydia-server-mcp/{__version__}")
        self.assertEqual(request.body, b"")

    def test_get_server_health_works_without_admin_token(self) -> None:
        self.stub.script(200, json_body=HEALTH)
        server = self.make_server(admin_token=None)
        result = self.call_tool_result(server, "get_server_health", {})
        self.assertToolSuccess(result, HEALTH)
        self.assertNotIn("authorization", self.stub.next_request().headers)

    def test_get_server_health_missing_url(self) -> None:
        self.stub.script(200, json_body=HEALTH)
        server = self.make_server(base_url=None)
        result = self.call_tool_result(server, "get_server_health", {})
        self.assertToolError(result, "SYDIA_SERVER_URL")
        self.assertEqual(self.stub.requests, [])


class ReadToolTests(BaseToolTestCase):
    def test_list_repositories(self) -> None:
        payload = {"repos": [REPO_INFO]}
        self.stub.script(200, json_body=payload)
        server = self.make_server()
        result = self.call_tool_result(server, "list_repositories", {})
        self.assertToolSuccess(result, payload)
        request = self.stub.next_request()
        self.assertEqual(request.method, "GET")
        self.assertEqual(request.path, "/api/v1/repos")
        self.assertCommonHeaders(request)

    def test_get_repository(self) -> None:
        payload = {"repo": REPO_INFO}
        self.stub.script(200, json_body=payload)
        server = self.make_server()
        result = self.call_tool_result(server, "get_repository", {"repo": "stable"})
        self.assertToolSuccess(result, payload)
        request = self.stub.next_request()
        self.assertEqual(request.method, "GET")
        self.assertEqual(request.path, "/api/v1/repos/stable")
        self.assertCommonHeaders(request)

    def test_get_repository_percent_encodes_segment(self) -> None:
        self.stub.script(200, json_body={"repo": REPO_INFO})
        self.stub.script(200, json_body={"repo": REPO_INFO})
        server = self.make_server()
        self.call_tool_result(server, "get_repository", {"repo": "beta+plus.v1"})
        self.call_tool_result(server, "get_repository", {"repo": "my repo café"})
        self.assertEqual(self.stub.requests[0].path, "/api/v1/repos/beta%2Bplus.v1")
        # Dot is kept literal; space and non-ASCII are percent-encoded (UTF-8).
        self.assertEqual(self.stub.requests[1].path, "/api/v1/repos/my%20repo%20caf%C3%A9")
        for request in self.stub.requests:
            self.assertCommonHeaders(request)

    def test_list_packages_without_query(self) -> None:
        payload = {"repo": "stable", "packages": [PACKAGE]}
        self.stub.script(200, json_body=payload)
        server = self.make_server()
        result = self.call_tool_result(server, "list_packages", {"repo": "stable"})
        self.assertToolSuccess(result, payload)
        self.assertEqual(self.stub.next_request().path, "/api/v1/repos/stable/packages")

    def test_list_packages_with_empty_query_omits_parameter(self) -> None:
        payload = {"repo": "stable", "packages": []}
        self.stub.script(200, json_body=payload)
        server = self.make_server()
        self.assertToolSuccess(
            self.call_tool_result(server, "list_packages", {"repo": "stable", "query": ""}), payload
        )
        self.assertEqual(self.stub.next_request().path, "/api/v1/repos/stable/packages")

    def test_list_packages_query_is_urlencoded(self) -> None:
        payload = {"repo": "stable", "packages": [PACKAGE]}
        self.stub.script(200, json_body=payload)
        self.stub.script(200, json_body=payload)
        server = self.make_server()
        self.assertToolSuccess(
            self.call_tool_result(server, "list_packages", {"repo": "stable", "query": "tweak search & more=1+2"}),
            payload,
        )
        self.assertEqual(
            self.stub.requests[0].path,
            "/api/v1/repos/stable/packages?q=tweak+search+%26+more%3D1%2B2",
        )
        self.assertToolSuccess(
            self.call_tool_result(server, "list_packages", {"repo": "stable", "query": "café/../x?"}),
            payload,
        )
        self.assertEqual(
            self.stub.requests[1].path,
            "/api/v1/repos/stable/packages?q=caf%C3%A9%2F..%2Fx%3F",
        )
        self.assertCommonHeaders(self.stub.requests[0])

    def test_get_package_encodes_every_segment(self) -> None:
        payload = {"package": PACKAGE}
        self.stub.script(200, json_body=payload)
        server = self.make_server()
        result = self.call_tool_result(
            server,
            "get_package",
            {
                "repo": "repo+plus.v1",
                "name": "com.example+tweak",
                "version": "1.0+deb1~beta",
                "architecture": "iphoneos-arm64",
            },
        )
        self.assertToolSuccess(result, payload)
        request = self.stub.next_request()
        self.assertEqual(request.method, "GET")
        self.assertEqual(
            request.path,
            "/api/v1/repos/repo%2Bplus.v1/packages/com.example%2Btweak/1.0%2Bdeb1~beta/iphoneos-arm64",
        )
        self.assertCommonHeaders(request)

    def test_base_url_path_prefix_is_preserved(self) -> None:
        payload = {"repos": []}
        self.stub.script(200, json_body=payload)
        server = self.make_server(base_url=f"{self.stub.url}/sydia")
        result = self.call_tool_result(server, "list_repositories", {})
        self.assertToolSuccess(result, payload)
        self.assertEqual(self.stub.next_request().path, "/sydia/api/v1/repos")

    def test_non_ascii_payload_round_trips_through_text_content(self) -> None:
        payload = {"repo": "stable", "packages": [{"description": "Tweak für iOS — 日本語"}]}
        self.stub.script(200, json_body=payload)
        server = self.make_server()
        result = self.call_tool_result(server, "list_packages", {"repo": "stable"})
        self.assertToolSuccess(result, payload)


class MutatingToolTests(BaseToolTestCase):
    def test_delete_package(self) -> None:
        payload = {"deleted": {"name": "com.example+tweak", "version": "1.0+deb1", "architecture": "iphoneos-arm64"}}
        self.stub.script(200, json_body=payload)
        server = self.make_server()
        result = self.call_tool_result(
            server,
            "delete_package",
            {
                "repo": "stable",
                "name": "com.example+tweak",
                "version": "1.0+deb1",
                "architecture": "iphoneos-arm64",
            },
        )
        self.assertToolSuccess(result, payload)
        request = self.stub.next_request()
        self.assertEqual(request.method, "DELETE")
        self.assertEqual(
            request.path,
            "/api/v1/repos/stable/packages/com.example%2Btweak/1.0%2Bdeb1/iphoneos-arm64",
        )
        self.assertEqual(request.body, b"")
        self.assertCommonHeaders(request)

    def test_rebuild_repository(self) -> None:
        payload = {"repo": "stable", "packages": 2, "indexes": ["Packages", "Packages.gz", "Release"]}
        self.stub.script(200, json_body=payload)
        server = self.make_server()
        result = self.call_tool_result(server, "rebuild_repository", {"repo": "stable"})
        self.assertToolSuccess(result, payload)
        request = self.stub.next_request()
        self.assertEqual(request.method, "POST")
        self.assertEqual(request.path, "/api/v1/repos/stable/rebuild")
        self.assertEqual(request.headers.get("content-length"), "0")
        self.assertCommonHeaders(request)


class StoreToolTests(BaseToolTestCase):
    def test_list_store_products(self) -> None:
        payload = {"repo": "stable", "products": [PRODUCT]}
        self.stub.script(200, json_body=payload)
        server = self.make_server()
        result = self.call_tool_result(server, "list_store_products", {"repo": "stable"})
        self.assertToolSuccess(result, payload)
        request = self.stub.next_request()
        self.assertEqual(request.method, "GET")
        self.assertEqual(request.path, "/api/v1/repos/stable/store/products")
        self.assertEqual(request.body, b"")
        self.assertCommonHeaders(request)

    def test_list_store_products_encodes_repo(self) -> None:
        payload = {"repo": "beta+plus.v1", "products": []}
        self.stub.script(200, json_body=payload)
        server = self.make_server()
        result = self.call_tool_result(server, "list_store_products", {"repo": "beta+plus.v1"})
        self.assertToolSuccess(result, payload)
        request = self.stub.next_request()
        self.assertEqual(request.method, "GET")
        self.assertEqual(request.path, "/api/v1/repos/beta%2Bplus.v1/store/products")
        self.assertCommonHeaders(request)

    def test_set_product_price(self) -> None:
        payload = {"product": PRODUCT, "indexes": ["Packages", "Packages.gz", "Release"]}
        self.stub.script(200, json_body=payload)
        server = self.make_server()
        result = self.call_tool_result(
            server,
            "set_product_price",
            {"repo": "stable", "name": "com.example+tweak", "price_cents": 299},
        )
        self.assertToolSuccess(result, payload)
        request = self.stub.next_request()
        self.assertEqual(request.method, "PUT")
        self.assertEqual(
            request.path,
            "/api/v1/repos/stable/store/products/com.example%2Btweak",
        )
        self.assertEqual(request.body, b'{"price_cents":299}')
        self.assertEqual(request.headers.get("content-type"), "application/json")
        self.assertEqual(request.headers.get("content-length"), str(len(request.body)))
        self.assertCommonHeaders(request)

    def test_set_product_price_accepts_range_endpoints(self) -> None:
        for price in (1, 100_000_000):
            with self.subTest(price=price):
                payload = {"product": {**PRODUCT, "price_cents": price}, "indexes": []}
                self.stub.script(200, json_body=payload)
                server = self.make_server()
                result = self.call_tool_result(
                    server,
                    "set_product_price",
                    {"repo": "stable", "name": "com.example.tweak", "price_cents": price},
                )
                self.assertToolSuccess(result, payload)
                request = self.stub.next_request()
                self.assertEqual(request.method, "PUT")
                self.assertEqual(request.body, json.dumps({"price_cents": price}, separators=(",", ":")).encode())
                self.assertCommonHeaders(request)

    def test_remove_product_price(self) -> None:
        payload = {"deleted": True, "indexes": ["Packages", "Packages.gz", "Release"]}
        self.stub.script(200, json_body=payload)
        server = self.make_server()
        result = self.call_tool_result(
            server,
            "remove_product_price",
            {"repo": "stable", "name": "com.example+tweak"},
        )
        self.assertToolSuccess(result, payload)
        request = self.stub.next_request()
        self.assertEqual(request.method, "DELETE")
        self.assertEqual(
            request.path,
            "/api/v1/repos/stable/store/products/com.example%2Btweak",
        )
        self.assertEqual(request.body, b"")
        self.assertCommonHeaders(request)

    def test_list_store_orders(self) -> None:
        payload = {"repo": "stable", "orders": [ORDER]}
        self.stub.script(200, json_body=payload)
        server = self.make_server()
        result = self.call_tool_result(server, "list_store_orders", {"repo": "stable"})
        self.assertToolSuccess(result, payload)
        request = self.stub.next_request()
        self.assertEqual(request.method, "GET")
        self.assertEqual(request.path, "/api/v1/repos/stable/store/orders")
        self.assertEqual(request.body, b"")
        self.assertCommonHeaders(request)

    def test_store_validation_errors_are_protocol_errors_without_requests(self) -> None:
        server = self.make_server()
        cases = [
            ("set_product_price", {"repo": "stable", "name": "com.example.tweak", "price_cents": 0}),
            (
                "set_product_price",
                {"repo": "stable", "name": "com.example.tweak", "price_cents": 100_000_001},
            ),
            ("set_product_price", {"repo": "stable", "name": "com.example.tweak", "price_cents": True}),
            ("set_product_price", {"repo": "stable", "name": "com.example.tweak", "price_cents": 1.5}),
            ("set_product_price", {"repo": "stable", "name": "com.example.tweak", "price_cents": "100"}),
            ("set_product_price", {"repo": "stable", "name": "bad/name", "price_cents": 100}),
            ("remove_product_price", {"repo": "stable", "name": ".."}),
            ("list_store_products", {"repo": "a/b"}),
            ("list_store_orders", {"repo": ".."}),
        ]
        for name, arguments in cases:
            with self.subTest(tool=name, arguments=arguments):
                response = self.call_tool(server, name, arguments)
                self.assertEqual(response.get("error", {}).get("code"), INVALID_PARAMS, response)
                self.assertTrue(response["error"]["message"].startswith("Invalid params:"))
        self.assertEqual(self.stub.requests, [])

    def test_store_api_errors_are_mapped(self) -> None:
        cases = [
            (
                "list_store_products",
                {"repo": "stable"},
                404,
                "not_found",
                "repository 'stable' not found",
            ),
            (
                "set_product_price",
                {"repo": "stable", "name": "com.example.tweak", "price_cents": 100},
                400,
                "invalid_request",
                "price_cents out of range",
            ),
            (
                "remove_product_price",
                {"repo": "stable", "name": "com.example.tweak"},
                404,
                "not_found",
                "product not found",
            ),
            ("list_store_orders", {"repo": "stable"}, 400, "commerce_disabled", "commerce is disabled"),
        ]
        for name, arguments, status, code, message in cases:
            with self.subTest(tool=name, status=status):
                self.stub.script_error(status, code, message)
                server = self.make_server()
                result = self.call_tool_result(server, name, arguments)
                text = self.assertToolError(result, f"sydia-server error ({status} {code}): {message}")
                self.assertNotIn(TOKEN, text)


class PushNotificationTests(BaseToolTestCase):
    def test_send_push_notification_minimal_omits_optional_keys(self) -> None:
        payload = {"message": PUSH_MESSAGE}
        self.stub.script(201, json_body=payload)
        server = self.make_server()
        result = self.call_tool_result(
            server,
            "send_push_notification",
            {"repo": "stable", "title": "Hello", "body": "World"},
        )
        self.assertToolSuccess(result, payload)
        request = self.stub.next_request()
        self.assertEqual(request.method, "POST")
        self.assertEqual(request.path, "/api/v1/repos/stable/push/notifications")
        self.assertEqual(request.body, b'{"title":"Hello","body":"World"}')
        self.assertNotIn("topic", json.loads(request.body))
        self.assertNotIn("data", json.loads(request.body))
        self.assertEqual(request.headers.get("content-type"), "application/json")
        self.assertEqual(request.headers.get("content-length"), str(len(request.body)))
        self.assertCommonHeaders(request)

    def test_send_push_notification_with_topic_and_data(self) -> None:
        message = {
            **PUSH_MESSAGE,
            "seq": 2,
            "topic": "dev.sydia.welcome",
            "title": "Update",
            "body": "Version 1.0.1 is out",
            "data": {"version": "1.0.1", "build": 42},
        }
        payload = {"message": message}
        self.stub.script(201, json_body=payload)
        server = self.make_server()
        result = self.call_tool_result(
            server,
            "send_push_notification",
            {
                "repo": "stable",
                "title": "Update",
                "body": "Version 1.0.1 is out",
                "topic": "dev.sydia.welcome",
                "data": {"version": "1.0.1", "build": 42},
            },
        )
        self.assertToolSuccess(result, payload)
        request = self.stub.next_request()
        self.assertEqual(request.method, "POST")
        self.assertEqual(request.path, "/api/v1/repos/stable/push/notifications")
        self.assertEqual(
            json.loads(request.body),
            {
                "topic": "dev.sydia.welcome",
                "title": "Update",
                "body": "Version 1.0.1 is out",
                "data": {"version": "1.0.1", "build": 42},
            },
        )
        self.assertEqual(
            list(json.loads(request.body)),
            ["topic", "title", "body", "data"],
        )
        self.assertEqual(request.headers.get("content-type"), "application/json")
        self.assertCommonHeaders(request)

    def test_send_push_notification_includes_empty_data_and_star_topic(self) -> None:
        payload = {"message": {**PUSH_MESSAGE, "topic": None, "data": {}}}
        self.stub.script(201, json_body=payload)
        server = self.make_server()
        result = self.call_tool_result(
            server,
            "send_push_notification",
            {"repo": "stable", "title": "Hello", "body": "World", "topic": "*", "data": {}},
        )
        self.assertToolSuccess(result, payload)
        request = self.stub.next_request()
        self.assertEqual(
            json.loads(request.body),
            {"topic": "*", "title": "Hello", "body": "World", "data": {}},
        )

    def test_send_push_notification_encodes_repo_segment(self) -> None:
        payload = {"message": PUSH_MESSAGE}
        server = self.make_server()
        response = self.call_tool(
            server,
            "send_push_notification",
            {"repo": "my repo/café", "title": "Hello", "body": "World"},
        )
        # A slash in the repo is rejected before any request; test encoding with a safe segment.
        self.assertEqual(response.get("error", {}).get("code"), INVALID_PARAMS, response)
        self.assertEqual(self.stub.requests, [])
        self.stub.script(201, json_body=payload)
        result = self.call_tool_result(
            server,
            "send_push_notification",
            {"repo": "my repo café", "title": "Hello", "body": "World"},
        )
        self.assertToolSuccess(result, payload)
        request = self.stub.next_request()
        self.assertEqual(
            request.path,
            "/api/v1/repos/my%20repo%20caf%C3%A9/push/notifications",
        )
        self.assertCommonHeaders(request)

    def test_send_push_notification_accepts_max_text_and_data(self) -> None:
        for title, body, data in (
            ("t" * 120, "b" * 1000, None),
            ("t", "b", {"k": "a" * (MAX_PUSH_DATA_BYTES - len('{"k":""}'))}),
        ):
            with self.subTest(title_len=len(title), body_len=len(body)):
                payload = {"message": PUSH_MESSAGE}
                self.stub.script(201, json_body=payload)
                server = self.make_server()
                arguments = {"repo": "stable", "title": title, "body": body}
                if data is not None:
                    arguments["data"] = data
                result = self.call_tool_result(server, "send_push_notification", arguments)
                self.assertToolSuccess(result, payload)
                request = self.stub.next_request()
                sent = json.loads(request.body)
                self.assertEqual(sent["title"], title)
                self.assertEqual(sent["body"], body)
                if data is None:
                    self.assertNotIn("data", sent)
                else:
                    self.assertEqual(sent["data"], data)
                self.assertCommonHeaders(request)

    def test_send_push_notification_validation_errors_send_no_request(self) -> None:
        server = self.make_server()
        oversized_data = {"k": "a" * (MAX_PUSH_DATA_BYTES - len('{"k":""}') + 1)}
        cases = [
            {"repo": "stable", "title": "", "body": "b"},
            {"repo": "stable", "title": "t", "body": ""},
            {"repo": "stable", "title": "t" * 121, "body": "b"},
            {"repo": "stable", "title": "t", "body": "b" * 1001},
            {"repo": "stable", "title": "t\x00", "body": "b"},
            {"repo": "stable", "title": "t", "body": "b\x07"},
            {"repo": "stable", "title": "t", "body": "b", "topic": ""},
            {"repo": "stable", "title": "t", "body": "b", "topic": "bad topic"},
            {"repo": "stable", "title": "t", "body": "b", "topic": "dev.*"},
            {"repo": "stable", "title": "t", "body": "b", "topic": "a" * 129},
            {"repo": "stable", "title": "t", "body": "b", "topic": "topic\n"},
            {"repo": "stable", "title": "t", "body": "b", "data": []},
            {"repo": "stable", "title": "t", "body": "b", "data": "x"},
            {"repo": "stable", "title": "t", "body": "b", "data": None},
            {"repo": "stable", "title": "t", "body": "b", "data": oversized_data},
            {"repo": "stable", "title": 5, "body": "b"},
            {"repo": "stable", "title": "t", "body": "b", "extra": True},
            {"repo": "bad/repo", "title": "t", "body": "b"},
        ]
        for arguments in cases:
            with self.subTest(arguments=arguments):
                response = self.call_tool(server, "send_push_notification", arguments)
                self.assertEqual(response.get("error", {}).get("code"), INVALID_PARAMS, response)
                self.assertTrue(response["error"]["message"].startswith("Invalid params:"))
        self.assertEqual(self.stub.requests, [])

    def test_send_push_notification_api_errors_are_mapped(self) -> None:
        cases = [
            (400, "invalid_request", "invalid notification title"),
            (401, "unauthorized", "Missing or invalid credentials"),
            (404, "commerce_disabled", "Commerce is not enabled on this server"),
            (404, "not_found", "repository 'stable' not found"),
        ]
        for status, code, message in cases:
            with self.subTest(status=status, code=code):
                self.stub.script_error(status, code, message)
                server = self.make_server()
                result = self.call_tool_result(
                    server,
                    "send_push_notification",
                    {"repo": "stable", "title": "Hello", "body": "World"},
                )
                text = self.assertToolError(
                    result,
                    f"sydia-server error ({status} {code}): {message}",
                )
                self.assertNotIn(TOKEN, text)

    def test_send_push_notification_redacts_echoed_token(self) -> None:
        self.stub.script_error(400, "invalid_request", f"token {TOKEN} rejected")
        server = self.make_server()
        result = self.call_tool_result(
            server,
            "send_push_notification",
            {"repo": "stable", "title": "Hello", "body": "World"},
        )
        text = self.assertToolError(result, "sydia-server error (400 invalid_request)", "[REDACTED]")
        self.assertNotIn(TOKEN, text)


class PublishPackageTests(BaseToolTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.workdir = tempfile.TemporaryDirectory()
        self.addCleanup(self.workdir.cleanup)
        self.root = os.path.join(self.workdir.name, "root")
        self.other = os.path.join(self.workdir.name, "other")
        os.mkdir(self.root)
        os.mkdir(self.other)
        self.root_real = os.path.realpath(self.root)
        self.other_real = os.path.realpath(self.other)
        self.data = sample_deb(b"payload")
        self.deb_path = os.path.join(self.root, "example.deb")
        with open(self.deb_path, "wb") as handle:
            handle.write(self.data)

    def publish_config(self, **overrides):
        values = {
            "allowed_paths": (self.root_real,),
            "max_upload_bytes": 1024 * 1024,
        }
        values.update(overrides)
        return self.make_config(**values)

    def publish(self, path: str, **config_overrides):
        from sydia_server_mcp.server import McpServer

        config = self.publish_config(**config_overrides)
        return self.call_tool_result(McpServer(config), "publish_package", {"repo": "stable", "path": path})

    def test_publish_absolute_path(self) -> None:
        payload = {"package": PACKAGE}
        self.stub.script(201, json_body=payload)
        result = self.publish(self.deb_path)
        self.assertToolSuccess(result, payload)
        self.assertEqual(len(self.stub.requests), 1)
        request = self.stub.next_request()
        self.assertEqual(request.method, "PUT")
        self.assertEqual(request.path, "/api/v1/repos/stable/packages")
        self.assertEqual(request.body, self.data)
        self.assertEqual(request.headers.get("content-type"), "application/vnd.debian.binary-package")
        self.assertEqual(request.headers.get("x-sydia-sha256"), hashlib.sha256(self.data).hexdigest())
        self.assertEqual(request.headers.get("content-length"), str(len(self.data)))
        self.assertCommonHeaders(request)

    def test_publish_relative_path_resolves_against_first_root(self) -> None:
        payload = {"package": PACKAGE}
        self.stub.script(201, json_body=payload)
        nested_dir = os.path.join(self.root, "sub")
        os.mkdir(nested_dir)
        nested = os.path.join(nested_dir, "nested.deb")
        with open(nested, "wb") as handle:
            handle.write(b"nested-payload")
        result = self.publish(
            os.path.join("sub", "nested.deb"),
            allowed_paths=(self.root_real, self.other_real),
        )
        self.assertToolSuccess(result, payload)
        self.assertEqual(self.stub.next_request().body, b"nested-payload")

    def test_relative_path_never_resolves_against_later_roots(self) -> None:
        other_file = os.path.join(self.other, "only-in-other.deb")
        with open(other_file, "wb") as handle:
            handle.write(b"x")
        result = self.publish("only-in-other.deb", allowed_paths=(self.root_real, self.other_real))
        self.assertToolError(result, "not found")
        self.assertEqual(self.stub.requests, [])

    def test_publish_accepts_absolute_path_in_any_allowed_root(self) -> None:
        other_file = os.path.join(self.other, "second.deb")
        with open(other_file, "wb") as handle:
            handle.write(b"second-root")
        self.stub.script(201, json_body={"package": PACKAGE})
        result = self.publish(other_file, allowed_paths=(self.root_real, self.other_real))
        self.assertToolSuccess(result, {"package": PACKAGE})
        self.assertEqual(self.stub.next_request().body, b"second-root")

    def test_publish_rejects_path_outside_allowed_roots(self) -> None:
        outside = os.path.join(self.other, "outside.deb")
        with open(outside, "wb") as handle:
            handle.write(self.data)
        result = self.publish(outside)
        self.assertToolError(result, "outside the allowed roots", "SYDIA_MCP_ALLOWED_PATHS")
        self.assertEqual(self.stub.requests, [])

    def test_publish_rejects_missing_file_outside_roots_without_leaking_existence(self) -> None:
        missing = os.path.join(self.other, "does-not-exist.deb")
        result = self.publish(missing)
        self.assertToolError(result, "outside the allowed roots")
        self.assertNotIn("not found", result["content"][0]["text"])
        self.assertEqual(self.stub.requests, [])

    def test_publish_rejects_dotdot_traversal(self) -> None:
        outside = os.path.join(self.workdir.name, "outside.deb")
        with open(outside, "wb") as handle:
            handle.write(self.data)
        result = self.publish(os.path.join("..", "outside.deb"))
        self.assertToolError(result, "outside the allowed roots")
        self.assertEqual(self.stub.requests, [])

    def test_publish_rejects_symlink_escape(self) -> None:
        outside = os.path.join(self.other, "secret.deb")
        with open(outside, "wb") as handle:
            handle.write(self.data)
        link = os.path.join(self.root, "escape.deb")
        os.symlink(outside, link)
        result = self.publish(link)
        self.assertToolError(result, "outside the allowed roots")
        self.assertEqual(self.stub.requests, [])

    def test_publish_rejects_symlinked_directory_escape(self) -> None:
        link_dir = os.path.join(self.root, "linked-dir")
        os.symlink(self.other, link_dir)
        outside = os.path.join(self.other, "secret.deb")
        with open(outside, "wb") as handle:
            handle.write(self.data)
        result = self.publish(os.path.join(link_dir, "secret.deb"))
        self.assertToolError(result, "outside the allowed roots")
        self.assertEqual(self.stub.requests, [])

    def test_publish_allows_symlink_that_stays_inside_root(self) -> None:
        link = os.path.join(self.root, "alias.deb")
        os.symlink(self.deb_path, link)
        self.stub.script(201, json_body={"package": PACKAGE})
        result = self.publish(link)
        self.assertToolSuccess(result, {"package": PACKAGE})
        self.assertEqual(self.stub.next_request().body, self.data)

    def test_publish_rejects_prefix_confusion_sibling_directory(self) -> None:
        # A sibling named "root-evil" must not match root "/.../root".
        sibling = os.path.join(self.workdir.name, "root-evil")
        os.mkdir(sibling)
        target = os.path.join(sibling, "x.deb")
        with open(target, "wb") as handle:
            handle.write(self.data)
        result = self.publish(target)
        self.assertToolError(result, "outside the allowed roots")
        self.assertEqual(self.stub.requests, [])

    def test_publish_rejects_directory(self) -> None:
        result = self.publish(self.root)
        self.assertToolError(result, "is a directory")
        self.assertEqual(self.stub.requests, [])

    def test_publish_rejects_subdirectory_named_like_a_deb(self) -> None:
        directory = os.path.join(self.root, "actually-a-dir.deb")
        os.mkdir(directory)
        result = self.publish(directory)
        self.assertToolError(result, "is a directory")
        self.assertEqual(self.stub.requests, [])

    def test_publish_rejects_missing_file(self) -> None:
        result = self.publish(os.path.join(self.root, "missing.deb"))
        self.assertToolError(result, "not found")
        self.assertEqual(self.stub.requests, [])

    def test_publish_rejects_special_file(self) -> None:
        fifo = os.path.join(self.root, "pipe.deb")
        os.mkfifo(fifo)
        result = self.publish(fifo)
        self.assertToolError(result, "not a regular file")
        self.assertEqual(self.stub.requests, [])

    def test_publish_rejects_oversized_file(self) -> None:
        big = os.path.join(self.root, "big.deb")
        with open(big, "wb") as handle:
            handle.write(b"x" * 11)
        result = self.publish(big, max_upload_bytes=10)
        self.assertToolError(result, "too large", "11 bytes", "10 bytes", "SYDIA_MCP_MAX_UPLOAD_BYTES")
        self.assertEqual(self.stub.requests, [])

    def test_publish_accepts_file_at_exact_limit(self) -> None:
        exact = os.path.join(self.root, "exact.deb")
        payload_bytes = b"y" * 10
        with open(exact, "wb") as handle:
            handle.write(payload_bytes)
        self.stub.script(201, json_body={"package": PACKAGE})
        result = self.publish(exact, max_upload_bytes=10)
        self.assertToolSuccess(result, {"package": PACKAGE})
        self.assertEqual(self.stub.next_request().body, payload_bytes)

    def test_publish_rejects_without_token_and_server_stays_alive(self) -> None:
        from sydia_server_mcp.server import McpServer

        config = self.publish_config(admin_token=None)
        server = McpServer(config)
        result = self.call_tool_result(server, "publish_package", {"repo": "stable", "path": self.deb_path})
        self.assertToolError(result, "SYDIA_ADMIN_TOKEN")
        self.assertEqual(self.stub.requests, [])
        self.assertIsNotNone(server.handle_parsed({"jsonrpc": "2.0", "id": 5, "method": "ping"}))

    def test_publish_rejects_missing_url(self) -> None:
        result = self.publish(self.deb_path, base_url=None)
        self.assertToolError(result, "SYDIA_SERVER_URL")
        self.assertEqual(self.stub.requests, [])

    def test_publish_requires_configured_allowed_paths(self) -> None:
        result = self.publish(self.deb_path, allowed_paths=())
        self.assertToolError(result, "SYDIA_MCP_ALLOWED_PATHS")
        self.assertEqual(self.stub.requests, [])

    def test_publish_reports_invalid_allowed_paths(self) -> None:
        result = self.publish(
            self.deb_path,
            allowed_paths=(),
            paths_error="invalid SYDIA_MCP_ALLOWED_PATHS: entry 'rel' is not an absolute path",
        )
        self.assertToolError(result, "invalid SYDIA_MCP_ALLOWED_PATHS")
        self.assertEqual(self.stub.requests, [])

    def test_invalid_limits_block_every_tool_that_uses_the_server(self) -> None:
        from sydia_server_mcp.server import McpServer

        config = self.publish_config(limits_error="invalid SYDIA_MCP_TIMEOUT: must be a positive number of seconds")
        server = McpServer(config)
        for name, arguments in (
            ("get_server_health", {}),
            ("list_repositories", {}),
            ("rebuild_repository", {"repo": "stable"}),
            ("publish_package", {"repo": "stable", "path": self.deb_path}),
            ("list_store_products", {"repo": "stable"}),
            ("set_product_price", {"repo": "stable", "name": "com.example.tweak", "price_cents": 100}),
            ("remove_product_price", {"repo": "stable", "name": "com.example.tweak"}),
            ("list_store_orders", {"repo": "stable"}),
            ("send_push_notification", {"repo": "stable", "title": "Hello", "body": "World"}),
        ):
            with self.subTest(tool=name):
                result = self.call_tool_result(server, name, arguments)
                self.assertToolError(result, "invalid SYDIA_MCP_TIMEOUT")
        self.assertEqual(self.stub.requests, [])

    def test_token_is_required_for_every_authenticated_tool(self) -> None:
        from sydia_server_mcp.server import McpServer

        server = McpServer(self.make_config(admin_token=None))
        cases = [
            ("list_repositories", {}),
            ("get_repository", {"repo": "stable"}),
            ("list_packages", {"repo": "stable"}),
            ("get_package", {"repo": "stable", "name": "n", "version": "1", "architecture": "all"}),
            ("publish_package", {"repo": "stable", "path": self.deb_path}),
            ("delete_package", {"repo": "stable", "name": "n", "version": "1", "architecture": "all"}),
            ("rebuild_repository", {"repo": "stable"}),
            ("list_store_products", {"repo": "stable"}),
            ("set_product_price", {"repo": "stable", "name": "com.example.tweak", "price_cents": 100}),
            ("remove_product_price", {"repo": "stable", "name": "com.example.tweak"}),
            ("list_store_orders", {"repo": "stable"}),
            ("send_push_notification", {"repo": "stable", "title": "Hello", "body": "World"}),
        ]
        for name, arguments in cases:
            with self.subTest(tool=name):
                result = self.call_tool_result(server, name, arguments)
                self.assertToolError(result, "SYDIA_ADMIN_TOKEN")
        self.assertEqual(self.stub.requests, [])
        # Health still works without a token.
        self.stub.script(200, json_body=HEALTH)
        self.assertToolSuccess(self.call_tool_result(server, "get_server_health", {}), HEALTH)

    def test_publish_api_errors_are_mapped(self) -> None:
        for status, code, message in (
            (409, "already_exists", "package com.example.tweak 1.0 already exists"),
            (400, "invalid_package", "missing control file"),
            (415, "unsupported_media_type", "expected a Debian package"),
            (422, "checksum_mismatch", "X-Sydia-SHA256 does not match the uploaded body"),
            (422, "unsupported_architecture", "architecture 'mips' is not allowed"),
            (413, "payload_too_large", "package exceeds server limit"),
        ):
            with self.subTest(status=status, code=code):
                self.stub.script_error(status, code, message)
                result = self.publish(self.deb_path)
                text = self.assertToolError(result, f"sydia-server error ({status} {code}): {message}")
                self.assertNotIn(TOKEN, text)


class ApiErrorMappingTests(BaseToolTestCase):
    def test_401_json_error_maps_to_tool_error_without_token(self) -> None:
        self.stub.script_error(401, "unauthorized", "Missing or invalid credentials")
        server = self.make_server()
        result = self.call_tool_result(server, "list_repositories", {})
        text = self.assertToolError(result, "sydia-server error (401 unauthorized): Missing or invalid credentials")
        self.assertEqual(text, "sydia-server error (401 unauthorized): Missing or invalid credentials")
        self.assertNotIn(TOKEN, text)
        self.assertNotIn("Authorization", text)
        self.assertNotIn("Bearer", text)

    def test_404_json_error_maps_to_tool_error(self) -> None:
        self.stub.script_error(404, "not_found", "package not found")
        server = self.make_server()
        result = self.call_tool_result(
            server,
            "get_package",
            {"repo": "stable", "name": "nope", "version": "1.0", "architecture": "iphoneos-arm64"},
        )
        text = self.assertToolError(result, "sydia-server error (404 not_found): package not found")
        self.assertNotIn(TOKEN, text)

    def test_error_without_code_uses_status_phrase(self) -> None:
        self.stub.script(404, json_body={"error": {"message": "no such repository"}})
        server = self.make_server()
        result = self.call_tool_result(server, "get_repository", {"repo": "missing"})
        self.assertToolError(result, "sydia-server error (404 not_found): no such repository")

    def test_error_without_usable_message_uses_fallback(self) -> None:
        for body in ({"error": {"code": "invalid_package"}}, {"error": "nope"}, {"error": {"code": 5, "message": []}}, []):
            with self.subTest(body=body):
                self.stub.script(400, json_body=body)
                server = self.make_server()
                result = self.call_tool_result(server, "rebuild_repository", {"repo": "stable"})
                self.assertToolError(result, "sydia-server error (400", "without a JSON error body")

    def test_error_code_is_sanitised(self) -> None:
        self.stub.script(422, json_body={"error": {"code": "checksum mismatch\n", "message": "bad"}})
        server = self.make_server()
        result = self.call_tool_result(server, "rebuild_repository", {"repo": "stable"})
        text = self.assertToolError(result, "sydia-server error (422 checksum_mismatch): bad")
        self.assertEqual(text.count("\n"), 0)

    def test_non_json_500_error_page_is_not_dumped(self) -> None:
        self.stub.script(500, body="<html><body>Internal Server Error: secret stack trace</body></html>", content_type="text/html")
        server = self.make_server()
        result = self.call_tool_result(server, "list_repositories", {})
        text = self.assertToolError(result, "sydia-server error (500 internal_server_error)", "without a JSON error body")
        self.assertNotIn("<html", text)
        self.assertNotIn("secret stack trace", text)
        self.assertNotIn(TOKEN, text)

    def test_invalid_json_error_body_is_not_dumped(self) -> None:
        self.stub.script(502, body='{"error": not json', content_type="application/json")
        server = self.make_server()
        result = self.call_tool_result(server, "list_repositories", {})
        text = self.assertToolError(result, "sydia-server error (502 bad_gateway)", "without a JSON error body")
        self.assertNotIn("not json", text)

    def test_server_message_echoing_the_token_is_redacted(self) -> None:
        self.stub.script_error(401, "unauthorized", f"token {TOKEN} rejected")
        server = self.make_server()
        result = self.call_tool_result(server, "list_repositories", {})
        text = self.assertToolError(result, "sydia-server error (401 unauthorized)", "[REDACTED]")
        self.assertNotIn(TOKEN, text)

    def test_error_code_echoing_the_token_is_redacted(self) -> None:
        self.stub.script(401, json_body={"error": {"code": f"bad-{TOKEN}", "message": "nope"}})
        server = self.make_server()
        result = self.call_tool_result(server, "list_repositories", {})
        text = self.assertToolError(result, "sydia-server error (401")
        self.assertNotIn(TOKEN, text)
        self.assertIn("[REDACTED]", text)

    def test_multiline_message_is_collapsed_to_one_line(self) -> None:
        self.stub.script_error(400, "invalid_package", "line one\nline two\x00\x07  line three")
        server = self.make_server()
        result = self.call_tool_result(server, "rebuild_repository", {"repo": "stable"})
        text = self.assertToolError(result)
        self.assertEqual(text, "sydia-server error (400 invalid_package): line one line two line three")

    def test_oversized_server_message_is_truncated(self) -> None:
        self.stub.script_error(400, "invalid_package", "A" * 5000)
        server = self.make_server()
        result = self.call_tool_result(server, "rebuild_repository", {"repo": "stable"})
        text = self.assertToolError(result, "sydia-server error (400 invalid_package):")
        self.assertLess(len(text), 600)
        self.assertTrue(text.endswith("…"))

    def test_json_error_with_text_plain_content_type_is_not_parsed(self) -> None:
        self.stub.script(500, body='{"error":{"code":"internal","message":"boom"}}', content_type="text/plain")
        server = self.make_server()
        result = self.call_tool_result(server, "list_repositories", {})
        text = self.assertToolError(result, "sydia-server error (500 internal_server_error)", "without a JSON error body")
        self.assertNotIn("boom", text)

    def test_200_html_is_rejected_as_unexpected_content_type(self) -> None:
        self.stub.script(200, body="<html><body><h1>Login</h1></body></html>", content_type="text/html; charset=utf-8")
        server = self.make_server()
        result = self.call_tool_result(server, "list_repositories", {})
        text = self.assertToolError(result, "unexpected content type", "text/html", "HTTP 200")
        self.assertNotIn("Login", text)
        self.assertEqual(len(result["content"]), 1)

    def test_200_html_with_json_looking_body_is_still_rejected(self) -> None:
        self.stub.script(200, body='{"repos": []}', content_type="text/html")
        server = self.make_server()
        result = self.call_tool_result(server, "list_repositories", {})
        self.assertToolError(result, "unexpected content type", "text/html")

    def test_200_without_content_type_is_rejected(self) -> None:
        self.stub.script(200, body='{"repos": []}')
        server = self.make_server()
        result = self.call_tool_result(server, "list_repositories", {})
        self.assertToolError(result, "unexpected content type", "no content type")

    def test_200_json_with_charset_parameter_is_accepted(self) -> None:
        payload = {"status": "ok", "name": "sydia-server", "version": "0.4.0"}
        self.stub.script(200, json_body=payload, content_type="application/json; charset=utf-8")
        server = self.make_server()
        self.assertToolSuccess(self.call_tool_result(server, "get_server_health", {}), payload)

    def test_200_application_problem_json_is_rejected(self) -> None:
        self.stub.script(200, body='{"repos": []}', content_type="application/problem+json")
        server = self.make_server()
        result = self.call_tool_result(server, "list_repositories", {})
        self.assertToolError(result, "unexpected content type", "application/problem+json")

    def test_200_invalid_json_is_reported(self) -> None:
        self.stub.script(200, body="{not json", content_type="application/json")
        server = self.make_server()
        result = self.call_tool_result(server, "list_repositories", {})
        self.assertToolError(result, "returned invalid JSON", "HTTP 200")

    def test_200_non_utf8_json_is_reported(self) -> None:
        self.stub.script(200, body=b'{"repos": ["\xff"]}', content_type="application/json")
        server = self.make_server()
        result = self.call_tool_result(server, "list_repositories", {})
        self.assertToolError(result, "returned invalid JSON", "HTTP 200")

    def test_200_json_with_nan_is_reported(self) -> None:
        self.stub.script(200, body='{"repos": NaN}', content_type="application/json")
        server = self.make_server()
        result = self.call_tool_result(server, "list_repositories", {})
        self.assertToolError(result, "returned invalid JSON")

    def test_200_json_non_object_payload_is_a_tool_error(self) -> None:
        for payload in ([], "text", 5, None):
            with self.subTest(payload=payload):
                self.stub.script(200, json_body=payload)
                server = self.make_server()
                result = self.call_tool_result(server, "list_repositories", {})
                self.assertToolError(result, "unexpected JSON value", "object")

    def test_redirect_is_never_followed(self) -> None:
        other = StubServer()
        self.addCleanup(other.close)
        self.stub.script(302, headers={"Location": f"{other.url}/steal"}, body="")
        server = self.make_server()
        result = self.call_tool_result(server, "list_repositories", {})
        self.assertToolError(result, "sydia-server error (302 found)", "redirects are not followed")
        self.assertEqual(len(self.stub.requests), 1)
        self.assertEqual(other.requests, [], "token must never be sent to a redirect target")
        self.assertNotIn(TOKEN, result["content"][0]["text"])

    def test_other_3xx_statuses_are_not_followed(self) -> None:
        for status in (301, 303, 307, 308):
            with self.subTest(status=status):
                self.stub.script(status, headers={"Location": "https://example.invalid/"}, body="")
                server = self.make_server()
                result = self.call_tool_result(server, "list_repositories", {})
                self.assertToolError(result, "redirects are not followed")

    def test_network_error_is_a_tool_error(self) -> None:
        dead = StubServer()
        dead_url = dead.url
        dead.close()
        server = self.make_server(base_url=dead_url)
        result = self.call_tool_result(server, "list_repositories", {})
        text = self.assertToolError(result, "could not reach sydia-server at http://127.0.0.1")
        self.assertNotIn(TOKEN, text)

    def test_timeout_is_a_tool_error(self) -> None:
        self.stub.script(200, json_body={"repos": []}, delay=1.0)
        server = self.make_server(timeout=0.25)
        result = self.call_tool_result(server, "list_repositories", {})
        text = self.assertToolError(result, "timed out after 0.25s")
        self.assertNotIn(TOKEN, text)

    def test_error_in_tool_does_not_stop_later_calls(self) -> None:
        self.stub.script_error(500, "internal", "transient")
        self.stub.script(200, json_body={"repos": []})
        server = self.make_server()
        first = self.call_tool_result(server, "list_repositories", {})
        self.assertTrue(first["isError"])
        second = self.call_tool_result(server, "list_repositories", {})
        self.assertToolSuccess(second, {"repos": []})

    def test_invalid_arguments_still_protocol_errors_for_operational_server(self) -> None:
        server = self.make_server()
        response = self.call_tool(server, "list_packages", {"repo": "stable", "query": 7})
        self.assertEqual(response["error"]["code"], INVALID_PARAMS)
        self.assertEqual(self.stub.requests, [])


class ClientGuardTests(StubTestCase):
    def test_response_body_cap_rejects_oversized_success(self) -> None:
        self.stub.script(200, json_body={"repos": ["x" * 500]})
        config = self.make_config()
        client = SydiaClient(config, max_response_bytes=64)
        with self.assertRaises(ResponseError) as ctx:
            client.list_repositories()
        self.assertIn("exceeded the 64 byte limit", str(ctx.exception))

    def test_response_body_cap_allows_body_at_the_limit(self) -> None:
        body = json.dumps({"repos": []}).encode("utf-8")
        self.stub.script(200, body=body, content_type="application/json")
        client = SydiaClient(self.make_config(), max_response_bytes=len(body))
        self.assertEqual(client.list_repositories(), {"repos": []})

    def test_response_body_cap_applies_to_error_bodies(self) -> None:
        self.stub.script(500, body="E" * 500, content_type="text/plain")
        client = SydiaClient(self.make_config(), max_response_bytes=32)
        with self.assertRaises(ResponseError) as ctx:
            client.list_repositories()
        self.assertIn("exceeded the 32 byte limit", str(ctx.exception))

    def test_client_requires_base_url(self) -> None:
        with self.assertRaises(Exception):
            SydiaClient(Config())

    def test_authenticated_request_without_token_raises(self) -> None:
        client = SydiaClient(self.make_config(admin_token=None))
        with self.assertRaises(Exception) as ctx:
            client.list_repositories()
        self.assertIn("SYDIA_ADMIN_TOKEN", str(ctx.exception))
        self.assertEqual(self.stub.requests, [])

    def test_upload_timeout_floor_is_used_for_publish(self) -> None:
        # max(300, timeout): with timeout=0.25 the upload still gets 300s and
        # therefore succeeds against a stub that takes 0.4s.
        self.stub.script(201, json_body={"package": PACKAGE}, delay=0.4)
        client = SydiaClient(self.make_config(timeout=0.25))
        self.assertEqual(client._config.upload_timeout, 300.0)  # noqa: SLF001
        result = client.publish_package("stable", b"deb", "00")
        self.assertEqual(result, {"package": PACKAGE})

    def test_request_target_builds_query_and_prefix(self) -> None:
        client = SydiaClient(self.make_config(base_url=f"{self.stub.url}/prefix"))
        self.assertEqual(client._target("/api/v1/repos", None), "/prefix/api/v1/repos")  # noqa: SLF001
        self.assertEqual(
            client._target("/api/v1/repos/stable/packages", {"q": "a b&c"}),  # noqa: SLF001
            "/prefix/api/v1/repos/stable/packages?q=a+b%26c",
        )
        with self.assertRaises(ValueError):
            client._target("relative", None)  # noqa: SLF001


if __name__ == "__main__":
    unittest.main()
