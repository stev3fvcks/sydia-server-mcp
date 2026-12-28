"""Tests for tool schemas and argument validation."""

from __future__ import annotations

import copy
import re
import unittest
from typing import Any

from tests.helpers import TOOLS_BY_NAME, tool

from sydia_server_mcp.tools import TOOLS
from sydia_server_mcp.validation import (
    MAX_SEGMENT_LENGTH,
    SEGMENT_PATTERN,
    ValidationError,
    segment_problem,
    validate_arguments,
    validate_instance,
)


class SchemaShapeTests(unittest.TestCase):
    def test_exactly_eight_tools_with_expected_names(self) -> None:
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
            ],
        )
        self.assertEqual(len(TOOLS_BY_NAME), 8)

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
                    self.assertEqual(prop["type"], "string", prop_name)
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
