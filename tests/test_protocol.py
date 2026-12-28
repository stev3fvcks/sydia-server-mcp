"""Unit tests for JSON-RPC envelope helpers and stdio line framing."""

from __future__ import annotations

import io
import json
import unittest

from sydia_server_mcp.jsonutil import strict_json_dumps, strict_json_loads
from sydia_server_mcp.protocol import (
    DEFAULT_PROTOCOL_VERSION,
    INTERNAL_ERROR,
    INVALID_PARAMS,
    INVALID_REQUEST,
    JSONRPC_VERSION,
    METHOD_NOT_FOUND,
    PARSE_ERROR,
    SUPPORTED_PROTOCOL_VERSIONS,
    Line,
    LineReader,
    encode_message,
    error_response,
    is_valid_request_id,
    result_response,
)


class ErrorObjectTests(unittest.TestCase):
    def test_error_response_shape(self) -> None:
        response = error_response(7, INVALID_PARAMS, "bad things")
        self.assertEqual(response, {"jsonrpc": "2.0", "id": 7, "error": {"code": -32602, "message": "bad things"}})
        self.assertEqual(list(response), ["jsonrpc", "id", "error"])

    def test_error_response_with_data_and_null_id(self) -> None:
        response = error_response(None, PARSE_ERROR, "nope", data={"line": 3})
        self.assertIsNone(response["id"])
        self.assertEqual(response["error"]["data"], {"line": 3})

    def test_result_response_shape(self) -> None:
        response = result_response("abc", {"ok": True})
        self.assertEqual(response, {"jsonrpc": "2.0", "id": "abc", "result": {"ok": True}})
        self.assertEqual(list(response), ["jsonrpc", "id", "result"])

    def test_error_code_constants(self) -> None:
        self.assertEqual(
            (PARSE_ERROR, INVALID_REQUEST, METHOD_NOT_FOUND, INVALID_PARAMS, INTERNAL_ERROR),
            (-32700, -32600, -32601, -32602, -32603),
        )

    def test_protocol_version_constants(self) -> None:
        self.assertEqual(SUPPORTED_PROTOCOL_VERSIONS, ("2025-06-18", "2025-03-26", "2024-11-05"))
        self.assertEqual(DEFAULT_PROTOCOL_VERSION, "2024-11-05")
        self.assertEqual(JSONRPC_VERSION, "2.0")

    def test_is_valid_request_id(self) -> None:
        for good in ("1", "abc", 0, 1, -5, 1.5, None):
            with self.subTest(good=good):
                self.assertTrue(is_valid_request_id(good))
        for bad in (True, False, [], {}, float("nan"), float("inf")):
            with self.subTest(bad=bad):
                self.assertFalse(is_valid_request_id(bad))


class EncodingTests(unittest.TestCase):
    def test_encode_message_is_one_ascii_line(self) -> None:
        raw = encode_message(result_response(1, {"text": "line1\nline2 é \u2028 \ud800"}))
        self.assertTrue(raw.endswith(b"\n"))
        self.assertEqual(raw.count(b"\n"), 1)
        raw.decode("ascii")  # pure ASCII, safe for any stdout encoding
        decoded = json.loads(raw.decode("ascii"))
        self.assertEqual(decoded["result"]["text"], "line1\nline2 é \u2028 \ud800")

    def test_encode_message_rejects_non_json_values(self) -> None:
        with self.assertRaises(ValueError):
            encode_message({"x": float("nan")})
        with self.assertRaises(TypeError):
            encode_message({"x": object()})

    def test_strict_json_rejects_non_standard_values(self) -> None:
        for bad in ("NaN", "Infinity", "-Infinity", '{"a": NaN}', "[1e400]", "[-1e999]"):
            with self.subTest(bad=bad):
                with self.assertRaises(ValueError):
                    strict_json_loads(bad)
        self.assertEqual(strict_json_loads('{"a": 1, "b": 2.5}'), {"a": 1, "b": 2.5})

    def test_strict_json_dumps_is_ascii_and_rejects_nan(self) -> None:
        text = strict_json_dumps({"k": "é\ud800", "n": 1}, indent=2)
        text.encode("ascii")
        self.assertEqual(json.loads(text), {"k": "é\ud800", "n": 1})
        with self.assertRaises(ValueError):
            strict_json_dumps({"x": float("inf")})


class LineReaderTests(unittest.TestCase):
    def read_all(self, data: bytes, **kwargs: int) -> list[Line]:
        reader = LineReader(io.BytesIO(data), **kwargs)
        lines: list[Line] = []
        while True:
            item = reader.read()
            lines.append(item)
            if item.kind == "eof":
                return lines

    def test_splits_lines_and_handles_crlf_and_missing_final_newline(self) -> None:
        self.assertEqual(
            self.read_all(b'{"a":1}\r\n\n{"b":2}\n{"c":3}'),
            [
                Line("line", b'{"a":1}'),
                Line("line", b""),
                Line("line", b'{"b":2}'),
                Line("line", b'{"c":3}'),
                Line("eof"),
            ],
        )

    def test_empty_input(self) -> None:
        self.assertEqual(self.read_all(b""), [Line("eof")])

    def test_only_newlines(self) -> None:
        self.assertEqual(self.read_all(b"\n\n"), [Line("line", b""), Line("line", b""), Line("eof")])

    def test_line_of_exact_maximum_length_is_accepted(self) -> None:
        payload = b"x" * 16
        self.assertEqual(
            self.read_all(payload + b"\n", max_bytes=16, chunk_size=3),
            [Line("line", payload), Line("eof")],
        )

    def test_oversized_line_is_discarded_and_reader_recovers(self) -> None:
        data = b"a" * 100 + b"\n" + b"ok\n" + b"b" * 500 + b"\r\n" + b"tail"
        lines = self.read_all(data, max_bytes=16, chunk_size=7)
        self.assertEqual(
            lines,
            [Line("too_long"), Line("line", b"ok"), Line("too_long"), Line("line", b"tail"), Line("eof")],
        )

    def test_oversized_line_at_eof_reports_once_then_eof(self) -> None:
        self.assertEqual(
            self.read_all(b"z" * 40, max_bytes=8, chunk_size=5),
            [Line("too_long"), Line("eof")],
        )

    def test_oversized_line_split_across_chunk_boundary(self) -> None:
        data = b"x" * 17 + b"\n" + b"yes\n"
        self.assertEqual(
            self.read_all(data, max_bytes=16, chunk_size=16),
            [Line("too_long"), Line("line", b"yes"), Line("eof")],
        )

    def test_newline_that_completes_max_length_line_in_next_chunk(self) -> None:
        data = b"y" * 16 + b"\nrest\n"
        self.assertEqual(
            self.read_all(data, max_bytes=16, chunk_size=4),
            [Line("line", b"y" * 16), Line("line", b"rest"), Line("eof")],
        )

    def test_stream_without_read1_falls_back_to_read(self) -> None:
        class PlainStream:
            def __init__(self, data: bytes) -> None:
                self._inner = io.BytesIO(data)

            def read(self, size: int) -> bytes:
                return self._inner.read(size)

        reader = LineReader(PlainStream(b"one\ntwo\n"), chunk_size=2)  # type: ignore[arg-type]
        self.assertEqual(reader.read(), Line("line", b"one"))
        self.assertEqual(reader.read(), Line("line", b"two"))
        self.assertEqual(reader.read(), Line("eof"))

    def test_invalid_construction_arguments(self) -> None:
        with self.assertRaises(ValueError):
            LineReader(io.BytesIO(), max_bytes=0)
        with self.assertRaises(ValueError):
            LineReader(io.BytesIO(), chunk_size=0)

    def test_long_stream_bounded_memory(self) -> None:
        reader = LineReader(io.BytesIO(b"q" * 100_000 + b"\nend\n"), max_bytes=64, chunk_size=256)
        self.assertEqual(reader.read(), Line("too_long"))
        self.assertEqual(reader.read(), Line("line", b"end"))
        self.assertEqual(reader.read(), Line("eof"))


if __name__ == "__main__":
    unittest.main()
