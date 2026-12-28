"""Tests for tool schemas and argument validation."""

from __future__ import annotations

import copy
import json
import re
import unittest
from typing import Any

from tests.helpers import TOOLS_BY_NAME, tool

from sydia_server_mcp.tools import (
    MAX_PRICE_CENTS,
    MAX_PUSH_DATA_BYTES,
    MIN_PRICE_CENTS,
    TOOLS,
)
from sydia_server_mcp.validation import (
    MAX_SEGMENT_LENGTH,
    SEGMENT_PATTERN,
    ValidationError,
    segment_problem,
    validate_arguments,
    validate_instance,
)


class SchemaShapeTests(unittest.TestCase):
    def test_exactly_thirteen_tools_with_expected_names(self) -> None:
        self.assertEqual(
            [t.name for t in TOOLS],
            [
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
            ],
        )
        self.assertEqual(len(TOOLS_BY_NAME), 13)

    def test_every_schema_is_a_closed_object_schema(self) -> None:
        for t in TOOLS:
            with self.subTest(tool=t.name):
                schema = t.input_schema
                self.assertEqual(schema["type"], "object")
                self.assertIs(schema["additionalProperties"], False)
                self.assertIsInstance(schema["properties"], dict)
                self.assertIsInstance(schema["required"], list)
                self.assertTrue(t.description and len(t.description) > 20)
                for required in schema["required"]:
                    self.assertIn(required, schema["properties"])
                for prop_name, prop in schema["properties"].items():
                    self.assertIn(prop["type"], ("string", "integer", "object"), prop_name)
                    self.assertIn("description", prop)
                    pattern = prop.get("pattern")
                    if pattern is not None:
                        self.assertIsNotNone(re.compile(pattern), f"{t.name}.{prop_name}")

    def test_required_lists(self) -> None:
        expected = {
            "get_server_health": [],
            "list_repositories": [],
            "get_repository": ["repo"],
            "list_packages": ["repo"],
            "get_package": ["repo", "name", "version", "architecture"],
            "publish_package": ["repo", "path"],
            "delete_package": ["repo", "name", "version", "architecture"],
            "rebuild_repository": ["repo"],
            "list_store_products": ["repo"],
            "set_product_price": ["repo", "name", "price_cents"],
            "remove_product_price": ["repo", "name"],
            "list_store_orders": ["repo"],
            "send_push_notification": ["repo", "title", "body"],
        }
        for name, required in expected.items():
            with self.subTest(tool=name):
                self.assertEqual(tool(name).input_schema["required"], required)

    def test_to_mcp_uses_camel_case_input_schema(self) -> None:
        entry = tool("get_repository").to_mcp()
        self.assertEqual(set(entry), {"name", "description", "inputSchema"})
        self.assertIs(entry["inputSchema"], tool("get_repository").input_schema)


class InstanceValidatorTests(unittest.TestCase):
    def test_segment_pattern(self) -> None:
        regex = re.compile(SEGMENT_PATTERN)
        for good in ("stable", "com.example+tweak", "1.0~beta1", "iphoneos-arm64", "a b", "café"):
            with self.subTest(good=good):
                self.assertIsNotNone(regex.search(good))
        for bad in ("", "a/b", "a\\b", "a\x00b", "a\nb", "a\tb", "a\x7fb"):
            with self.subTest(bad=bad):
                self.assertIsNone(regex.search(bad))

    def test_string_rules(self) -> None:
        schema = {"type": "string", "minLength": 2, "maxLength": 4, "pattern": "^[a-z]+$"}
        validate_instance(schema, "abc", "x")
        for bad in ("a", "abcde", "AB", 5, None, ["a"]):
            with self.subTest(bad=bad):
                with self.assertRaises(ValidationError):
                    validate_instance(schema, bad, "x")

    def test_unpaired_surrogates_rejected(self) -> None:
        schema = {"type": "string"}
        validate_instance(schema, "ok", "x")
        validate_instance(schema, "emoji 😀", "x")
        with self.assertRaises(ValidationError) as ctx:
            validate_instance(schema, "bad \ud800", "x")
        self.assertIn("Unicode", str(ctx.exception))

    def test_integer_and_boolean_rules(self) -> None:
        validate_instance({"type": "integer"}, 3, "x")
        with self.assertRaises(ValidationError):
            validate_instance({"type": "integer"}, True, "x")
        with self.assertRaises(ValidationError):
            validate_instance({"type": "integer"}, 3.0, "x")
        validate_instance({"type": "boolean"}, False, "x")
        with self.assertRaises(ValidationError):
            validate_instance({"type": "boolean"}, 0, "x")

    def test_object_rules(self) -> None:
        schema = {
            "type": "object",
            "properties": {"a": {"type": "string"}, "b": {"type": "string"}},
            "required": ["a"],
            "additionalProperties": False,
        }
        validate_instance(schema, {"a": "x"}, "arguments")
        validate_instance(schema, {"a": "x", "b": "y"}, "arguments")
        with self.assertRaises(ValidationError) as ctx:
            validate_instance(schema, {}, "arguments")
        self.assertEqual(str(ctx.exception), "arguments.a: is required")
        with self.assertRaises(ValidationError) as ctx:
            validate_instance(schema, {"a": "x", "c": "z"}, "arguments")
        self.assertIn("unexpected property 'c'", str(ctx.exception))
        with self.assertRaises(ValidationError):
            validate_instance(schema, {"a": 1}, "arguments")
        with self.assertRaises(ValidationError):
            validate_instance(schema, ["a"], "arguments")
        # Without additionalProperties: false unknown keys are allowed.
        open_schema = copy.deepcopy(schema)
        open_schema.pop("additionalProperties")
        validate_instance(open_schema, {"a": "x", "c": "z"}, "arguments")


class ToolArgumentTests(unittest.TestCase):
    def assertInvalid(self, tool_name: str, arguments: Any, fragment: str) -> None:
        with self.assertRaises(ValidationError) as ctx:
            validate_arguments(tool(tool_name), arguments)
        self.assertIn(fragment, str(ctx.exception))

    def test_health_and_list_repositories_take_no_arguments(self) -> None:
        validate_arguments(tool("get_server_health"), {})
        validate_arguments(tool("list_repositories"), {})
        self.assertInvalid("get_server_health", {"x": 1}, "unexpected property")
        self.assertInvalid("list_repositories", {"repo": "stable"}, "unexpected property")

    def test_valid_arguments_accepted(self) -> None:
        validate_arguments(tool("get_repository"), {"repo": "stable"})
        validate_arguments(tool("list_packages"), {"repo": "stable"})
        validate_arguments(tool("list_packages"), {"repo": "stable", "query": "tweak search & more"})
        validate_arguments(tool("list_packages"), {"repo": "stable", "query": ""})
        validate_arguments(
            tool("get_package"),
            {"repo": "stable", "name": "com.example+tweak", "version": "1.0+deb1", "architecture": "iphoneos-arm64"},
        )
        validate_arguments(tool("publish_package"), {"repo": "stable", "path": "/tmp/My Package.deb"})
        validate_arguments(tool("publish_package"), {"repo": "stable", "path": "relative/pkg.deb"})
        validate_arguments(tool("delete_package"), {"repo": "r", "name": "n", "version": "v", "architecture": "a"})
        validate_arguments(tool("rebuild_repository"), {"repo": "stable"})
        validate_arguments(tool("list_store_products"), {"repo": "stable"})
        validate_arguments(
            tool("set_product_price"), {"repo": "stable", "name": "com.example.tweak", "price_cents": 299}
        )
        validate_arguments(tool("remove_product_price"), {"repo": "stable", "name": "com.example.tweak"})
        validate_arguments(tool("list_store_orders"), {"repo": "stable"})
        validate_arguments(
            tool("send_push_notification"),
            {"repo": "stable", "title": "Hello", "body": "World"},
        )
        validate_arguments(
            tool("send_push_notification"),
            {
                "repo": "stable",
                "title": "Update",
                "body": "Version 1.0.1 is out",
                "topic": "dev.sydia.welcome",
                "data": {"version": "1.0.1", "nested": [1, True, None]},
            },
        )
        validate_arguments(
            tool("send_push_notification"),
            {"repo": "stable", "title": "Broadcast", "body": "Body", "topic": "*"},
        )

    def test_max_length_segment_accepted_and_one_over_rejected(self) -> None:
        longest = "a" * MAX_SEGMENT_LENGTH
        validate_arguments(tool("get_repository"), {"repo": longest})
        self.assertInvalid("get_repository", {"repo": longest + "a"}, "at most 256 characters")

    def test_missing_and_wrong_type_arguments(self) -> None:
        self.assertInvalid("get_repository", {}, "arguments.repo: is required")
        self.assertInvalid("get_repository", {"repo": 5}, "expected a string")
        self.assertInvalid("get_repository", {"repo": None}, "expected a string")
        self.assertInvalid("get_package", {"repo": "stable", "name": "n", "version": "v"}, "architecture: is required")
        self.assertInvalid("list_packages", {"repo": "stable", "query": 7}, "arguments.query: expected a string")
        self.assertInvalid("list_packages", {"repo": "stable", "extra": True}, "unexpected property 'extra'")
        self.assertInvalid("publish_package", {"repo": "stable"}, "arguments.path: is required")

    def test_empty_and_control_character_segments_rejected(self) -> None:
        for bad, fragment in (
            ("", "must not be empty"),
            ("a" * 257, "at most 256"),
            ("a/b", "must not contain"),
            ("a\\b", "must not contain"),
            ("a\x00b", "must not contain"),
            ("a\nb", "must not contain"),
            ("a\tb", "must not contain"),
            ("a\x7fb", "must not contain"),
            ("a\x1fb", "must not contain"),
        ):
            with self.subTest(bad=bad):
                self.assertInvalid("get_repository", {"repo": bad}, fragment)

    def test_dot_segments_blank_and_untrimmed_rejected(self) -> None:
        for bad, expected in (
            (".", "'.' or '..'"),
            ("..", "'.' or '..'"),
            ("   ", "must not be blank"),
            (" stable", "must not start or end with whitespace"),
            ("stable ", "must not start or end with whitespace"),
            ("\u00a0", "must not be blank"),
        ):
            with self.subTest(bad=bad):
                self.assertInvalid("get_repository", {"repo": bad}, expected)
                self.assertInvalid(
                    "delete_package",
                    {"repo": "stable", "name": "ok", "version": bad, "architecture": "ok"},
                    expected,
                )

    def test_query_limits(self) -> None:
        validate_arguments(tool("list_packages"), {"repo": "stable", "query": "q" * 512})
        self.assertInvalid("list_packages", {"repo": "stable", "query": "q" * 513}, "at most 512")
        self.assertInvalid("list_packages", {"repo": "stable", "query": "bad\x00query"}, "must not contain")
        self.assertInvalid("list_packages", {"repo": "stable", "query": "line\nbreak"}, "must not contain")
        self.assertInvalid("list_packages", {"repo": "stable", "query": "bad\ud800"}, "invalid Unicode")

    def test_path_limits_and_controls(self) -> None:
        validate_arguments(tool("publish_package"), {"repo": "stable", "path": "p" * 4096})
        self.assertInvalid("publish_package", {"repo": "stable", "path": ""}, "must not be empty")
        self.assertInvalid("publish_package", {"repo": "stable", "path": "p" * 4097}, "at most 4096")
        for bad in ("/tmp/a\x00.deb", "/tmp/a\nb.deb", "/tmp/a\tb.deb", "/tmp/a\x7fb.deb"):
            with self.subTest(bad=bad):
                self.assertInvalid("publish_package", {"repo": "stable", "path": bad}, "must not contain")

    def test_product_price_validation(self) -> None:
        for good in (MIN_PRICE_CENTS, 299, MAX_PRICE_CENTS):
            with self.subTest(good=good):
                validate_arguments(
                    tool("set_product_price"),
                    {"repo": "stable", "name": "com.example.tweak", "price_cents": good},
                )
        for bad in (0, -1, MAX_PRICE_CENTS + 1):
            with self.subTest(bad=bad):
                self.assertInvalid(
                    "set_product_price",
                    {"repo": "stable", "name": "com.example.tweak", "price_cents": bad},
                    "price_cents",
                )
        for bad in (True, False, 1.0, "100", None):
            with self.subTest(bad=bad):
                self.assertInvalid(
                    "set_product_price",
                    {"repo": "stable", "name": "com.example.tweak", "price_cents": bad},
                    "expected an integer",
                )
        self.assertInvalid(
            "set_product_price",
            {"repo": "stable", "name": "bad/name", "price_cents": 1},
            "must not contain",
        )
        self.assertInvalid(
            "set_product_price",
            {"repo": "stable", "name": "..", "price_cents": 1},
            "'.' or '..'",
        )

    def test_push_text_limits_and_controls(self) -> None:
        validate_arguments(
            tool("send_push_notification"),
            {"repo": "stable", "title": "t" * 120, "body": "b" * 1000},
        )
        self.assertInvalid(
            "send_push_notification",
            {"repo": "stable", "title": "t" * 121, "body": "b"},
            "must be at most 120",
        )
        self.assertInvalid(
            "send_push_notification",
            {"repo": "stable", "title": "t", "body": "b" * 1001},
            "must be at most 1000",
        )
        for bad in ("",):
            with self.subTest(bad=bad):
                self.assertInvalid(
                    "send_push_notification",
                    {"repo": "stable", "title": bad, "body": "b"},
                    "must not be empty",
                )
                self.assertInvalid(
                    "send_push_notification",
                    {"repo": "stable", "title": "t", "body": bad},
                    "must not be empty",
                )
        for bad in ("\x00", "\x07", "\r", "\x7f", "\x9f"):
            with self.subTest(bad=bad):
                self.assertInvalid(
                    "send_push_notification",
                    {"repo": "stable", "title": f"bad{bad}title", "body": "b"},
                    "control characters",
                )
                self.assertInvalid(
                    "send_push_notification",
                    {"repo": "stable", "title": "t", "body": f"bad{bad}body"},
                    "control characters",
                )
        # Newlines and tabs are allowed in titles and bodies by sydia-server.
        validate_arguments(
            tool("send_push_notification"),
            {"repo": "stable", "title": "line1\nline2", "body": "col1\tcol2\nnext"},
        )

    def test_push_topic_grammar(self) -> None:
        for good in ("*", "dev.sydia.welcome", "A", "0abc", "a.b_c-d", "x" * 128):
            with self.subTest(good=good):
                validate_arguments(
                    tool("send_push_notification"),
                    {"repo": "stable", "title": "t", "body": "b", "topic": good},
                )
        for bad in ("", "-bad", ".bad", "bad topic", "bad/topic", "dev.*", "*x", "bad!", "a" * 129, "topic\n"):
            with self.subTest(bad=bad):
                with self.assertRaises(ValidationError) as ctx:
                    validate_arguments(
                        tool("send_push_notification"),
                        {"repo": "stable", "title": "t", "body": "b", "topic": bad},
                    )
                message = str(ctx.exception)
                self.assertIn("arguments.topic", message)
                self.assertTrue(
                    "must not be empty" in message
                    or "must be at most 128" in message
                    or "must be '*'" in message,
                    message,
                )

    def test_push_data_must_be_object_and_size_limited(self) -> None:
        validate_arguments(
            tool("send_push_notification"),
            {"repo": "stable", "title": "t", "body": "b", "data": {}},
        )
        for bad in ([], "text", 5, None, True):
            with self.subTest(bad=bad):
                self.assertInvalid(
                    "send_push_notification",
                    {"repo": "stable", "title": "t", "body": "b", "data": bad},
                    "expected an object",
                )
        exact = {"k": "a" * (MAX_PUSH_DATA_BYTES - len('{"k":""}'))}
        self.assertEqual(
            len(json.dumps(exact, separators=(",", ":")).encode("utf-8")),
            MAX_PUSH_DATA_BYTES,
        )
        validate_arguments(
            tool("send_push_notification"),
            {"repo": "stable", "title": "t", "body": "b", "data": exact},
        )
        too_big = {"k": "a" * (MAX_PUSH_DATA_BYTES - len('{"k":""}') + 1)}
        self.assertInvalid(
            "send_push_notification",
            {"repo": "stable", "title": "t", "body": "b", "data": too_big},
            "at most 4096 bytes",
        )
        # Limit is measured in UTF-8 bytes of compact JSON, matching sydia-server.
        unicode_exact = {"k": "é" * ((MAX_PUSH_DATA_BYTES - len('{"k":""}')) // 2)}
        self.assertEqual(
            len(json.dumps(unicode_exact, ensure_ascii=False, separators=(",", ":")).encode("utf-8")),
            MAX_PUSH_DATA_BYTES,
        )
        validate_arguments(
            tool("send_push_notification"),
            {"repo": "stable", "title": "t", "body": "b", "data": unicode_exact},
        )
        unicode_too_big = {"k": unicode_exact["k"] + "é"}
        self.assertInvalid(
            "send_push_notification",
            {"repo": "stable", "title": "t", "body": "b", "data": unicode_too_big},
            "at most 4096 bytes",
        )
        self.assertInvalid(
            "send_push_notification",
            {"repo": "stable", "title": "t", "body": "b", "data": {"bad": "\ud800"}},
            "JSON object",
        )

    def test_arguments_must_be_an_object(self) -> None:
        for bad in ([], "repo", 1, None):
            with self.subTest(bad=bad):
                self.assertInvalid("get_server_health", bad, "expected an object")

    def test_segment_problem_helper(self) -> None:
        self.assertIsNone(segment_problem("stable"))
        self.assertIsNone(segment_problem("com.example+tweak"))
        self.assertIn("'.'", segment_problem("..") or "")
        self.assertIn("blank", segment_problem("\t ") or "")
        self.assertIn("whitespace", segment_problem(" x") or "")


if __name__ == "__main__":
    unittest.main()
