"""End-to-end tests that spawn ``python3 -m sydia_server_mcp`` as a subprocess."""

from __future__ import annotations

import json
import os
import subprocess
import sys
import unittest
from typing import Any

from tests.helpers import REPO_ROOT, SRC_DIR, TOKEN, StubTestCase

from sydia_server_mcp import __version__
from sydia_server_mcp.protocol import MAX_MESSAGE_BYTES

HEALTH = {"status": "ok", "name": "sydia-server", "version": "0.4.0"}
REPO_INFO = {
    "name": "stable",
    "origin": "Sydia",
    "label": "Sydia Stable",
    "description": "Stable packages",
    "components": ["main"],
    "suites": ["stable"],
    "architectures": ["iphoneos-arm64"],
    "packages": 1,
}


def _line(obj: Any) -> bytes:
    return json.dumps(obj, separators=(",", ":")).encode("utf-8") + b"\n"


class StdioEndToEndTests(StubTestCase):
    def build_env(self, overrides: dict[str, str]) -> dict[str, str]:
        env = {key: value for key, value in os.environ.items() if not key.startswith("SYDIA_")}
        pythonpath = env.get("PYTHONPATH")
        env["PYTHONPATH"] = str(SRC_DIR) + (os.pathsep + pythonpath if pythonpath else "")
        env["PYTHONDONTWRITEBYTECODE"] = "1"
        env.update(overrides)
        return env

    def spawn(self, env_overrides: dict[str, str]) -> subprocess.Popen[bytes]:
        return subprocess.Popen(
            [sys.executable, "-m", "sydia_server_mcp"],
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            cwd=str(REPO_ROOT),
            env=self.build_env(env_overrides),
        )

    def run_stdio(self, payload: bytes, env_overrides: dict[str, str]) -> tuple[int, bytes, bytes]:
        process = self.spawn(env_overrides)
        stdout, stderr = process.communicate(input=payload, timeout=60)
        return process.returncode, stdout, stderr

    def parse_stdout(self, stdout: bytes) -> list[dict[str, Any]]:
        """Assert stdout is exclusively newline-terminated JSON-RPC lines."""
        text = stdout.decode("ascii")  # pure ASCII protocol output
        if text == "":
            return []
        self.assertTrue(text.endswith("\n"), "every response line must be newline-terminated")
        lines = text.split("\n")[:-1]
        messages: list[dict[str, Any]] = []
        for line in lines:
            self.assertNotIn("\r", line)
            self.assertNotEqual(line.strip(), "", "blank lines must never be written to stdout")
            message = json.loads(line)
            self.assertIsInstance(message, dict)
            self.assertEqual(message.get("jsonrpc"), "2.0")
            self.assertTrue(("result" in message) ^ ("error" in message), message)
            self.assertIn("id", message)
            messages.append(message)
        return messages

    # ------------------------------------------------------------------
    def test_full_session_over_stdio(self) -> None:
        self.stub.script(200, json_body={"repos": [REPO_INFO]})
        self.stub.script(200, json_body=HEALTH)
        self.stub.script_error(401, "unauthorized", "Missing or invalid credentials")

        payload = b"".join(
            [
                _line(
                    {
                        "jsonrpc": "2.0",
                        "id": 1,
                        "method": "initialize",
                        "params": {
                            "protocolVersion": "2025-06-18",
                            "capabilities": {},
                            "clientInfo": {"name": "stdio-test", "version": "1.0"},
                        },
                    }
                ),
                _line({"jsonrpc": "2.0", "method": "notifications/initialized"}),
                _line({"jsonrpc": "2.0", "id": 2, "method": "ping"}),
                _line({"jsonrpc": "2.0", "id": 3, "method": "tools/list"}),
                _line(
                    {
                        "jsonrpc": "2.0",
                        "id": 4,
                        "method": "tools/call",
                        "params": {"name": "list_repositories", "arguments": {}},
                    }
                ),
                b"\n",
                b"{this is not json\n",
                _line({"jsonrpc": "2.0", "id": 5, "method": "tools/call", "params": {"name": "get_server_health"}}),
                _line({"jsonrpc": "2.0", "id": 6, "method": "made/up"}),
                _line(
                    {
                        "jsonrpc": "2.0",
                        "id": 7,
                        "method": "tools/call",
                        "params": {"name": "get_repository", "arguments": {"repo": "../etc"}},
                    }
                ),
                _line(
                    {
                        "jsonrpc": "2.0",
                        "id": 8,
                        "method": "tools/call",
                        "params": {"name": "list_repositories", "arguments": {}},
                    }
                ),
            ]
        )
        code, stdout, stderr = self.run_stdio(
            payload,
            {
                "SYDIA_SERVER_URL": self.stub.url,
                "SYDIA_ADMIN_TOKEN": TOKEN,
                "SYDIA_MCP_LOG_LEVEL": "INFO",
            },
        )
        self.assertEqual(code, 0, stderr.decode("utf-8", "replace"))
        messages = self.parse_stdout(stdout)
        self.assertEqual([m["id"] for m in messages], [1, 2, 3, 4, None, 5, 6, 7, 8])

        # 1: initialize
        init = messages[0]["result"]
        self.assertEqual(init["protocolVersion"], "2025-06-18")
        self.assertEqual(init["capabilities"], {"tools": {"listChanged": False}})
        self.assertEqual(init["serverInfo"], {"name": "sydia-server-mcp", "version": __version__})
        # 2: ping
        self.assertEqual(messages[1]["result"], {})
        # 3: tools/list
        self.assertEqual(len(messages[2]["result"]["tools"]), 13)
        # 4: list_repositories
        ok = messages[3]["result"]
        self.assertNotIn("isError", ok)
        self.assertEqual(ok["structuredContent"], {"repos": [REPO_INFO]})
        self.assertEqual(json.loads(ok["content"][0]["text"]), {"repos": [REPO_INFO]})
        # 5: parse error for the malformed line (notification produced no output)
        self.assertEqual(messages[4]["error"]["code"], -32700)
        # 6: health
        health = messages[5]["result"]
        self.assertEqual(health["structuredContent"], HEALTH)
        # 7: unknown method
        self.assertEqual(messages[6]["error"]["code"], -32601)
        # 8: invalid tool argument
        self.assertEqual(messages[7]["error"]["code"], -32602)
        # 9: API error mapped to a tool result
        api_error = messages[8]["result"]
        self.assertIs(api_error.get("isError"), True)
        self.assertEqual(
            api_error["content"][0]["text"],
            "sydia-server error (401 unauthorized): Missing or invalid credentials",
        )

        # Token safety on the wire and in logs.
        self.assertNotIn(TOKEN.encode("utf-8"), stdout)
        self.assertNotIn(TOKEN, stderr.decode("utf-8", "replace"))

        # Stub saw exactly three HTTP calls, with the right auth policy.
        self.assertEqual([r.path for r in self.stub.requests], ["/api/v1/repos", "/healthz", "/api/v1/repos"])
        self.assertEqual(self.stub.requests[0].headers.get("authorization"), f"Bearer {TOKEN}")
        self.assertNotIn("authorization", self.stub.requests[1].headers)
        self.assertEqual(self.stub.requests[2].headers.get("authorization"), f"Bearer {TOKEN}")

    def test_missing_configuration_still_serves_tools_list(self) -> None:
        payload = b"".join(
            [
                _line({"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {"protocolVersion": "2024-11-05"}}),
                _line({"jsonrpc": "2.0", "id": 2, "method": "tools/list"}),
                _line(
                    {
                        "jsonrpc": "2.0",
                        "id": 3,
                        "method": "tools/call",
                        "params": {"name": "list_repositories", "arguments": {}},
                    }
                ),
                _line({"jsonrpc": "2.0", "id": 4, "method": "ping"}),
            ]
        )
        code, stdout, stderr = self.run_stdio(payload, {})
        self.assertEqual(code, 0, stderr.decode("utf-8", "replace"))
        messages = self.parse_stdout(stdout)
        self.assertEqual([m["id"] for m in messages], [1, 2, 3, 4])
        self.assertEqual(messages[0]["result"]["protocolVersion"], "2024-11-05")
        self.assertEqual(len(messages[1]["result"]["tools"]), 13)
        failed = messages[2]["result"]
        self.assertIs(failed.get("isError"), True)
        self.assertIn("SYDIA_SERVER_URL", failed["content"][0]["text"])
        self.assertEqual(messages[3]["result"], {})

    def test_invalid_configuration_is_explained_and_logged_to_stderr_only(self) -> None:
        payload = b"".join(
            [
                _line({"jsonrpc": "2.0", "id": 1, "method": "ping"}),
                _line(
                    {
                        "jsonrpc": "2.0",
                        "id": 2,
                        "method": "tools/call",
                        "params": {"name": "get_server_health", "arguments": {}},
                    }
                ),
            ]
        )
        code, stdout, stderr = self.run_stdio(
            payload,
            {
                "SYDIA_SERVER_URL": "http://repo.example.com",
                "SYDIA_ADMIN_TOKEN": TOKEN,
                "SYDIA_MCP_MAX_UPLOAD_BYTES": "abc",
            },
        )
        self.assertEqual(code, 0)
        messages = self.parse_stdout(stdout)
        self.assertEqual(messages[0]["result"], {})
        failed = messages[1]["result"]
        self.assertIs(failed.get("isError"), True)
        # URL problem is reported before the limits problem.
        self.assertIn("SYDIA_SERVER_URL", failed["content"][0]["text"])
        self.assertIn("SYDIA_ALLOW_INSECURE_HTTP", failed["content"][0]["text"])
        stderr_text = stderr.decode("utf-8", "replace")
        self.assertIn("invalid SYDIA_SERVER_URL", stderr_text)
        self.assertIn("invalid SYDIA_MCP_MAX_UPLOAD_BYTES", stderr_text)
        self.assertNotIn(TOKEN, stderr_text)
        self.assertNotIn(TOKEN.encode("utf-8"), stdout)

    def test_parser_limits_and_crlf_over_stdio(self) -> None:
        oversized = b"x" * (MAX_MESSAGE_BYTES + 100) + b"\n"
        payload = b"".join(
            [
                b"\xff\xfe\n",  # invalid UTF-8 -> parse error
                b'{"jsonrpc":"2.0","id":1,"method":"ping"}\r\n',  # CRLF is tolerated
                oversized,  # larger than MAX_MESSAGE_BYTES -> parse error, line discarded
                b'{"jsonrpc":"2.0","id":2,"method":"ping"}\n',  # reader recovered
            ]
        )
        code, stdout, stderr = self.run_stdio(payload, {})
        self.assertEqual(code, 0, stderr.decode("utf-8", "replace"))
        messages = self.parse_stdout(stdout)
        self.assertEqual([m["id"] for m in messages], [None, 1, None, 2])
        self.assertEqual(messages[0]["error"]["code"], -32700)
        self.assertIn("UTF-8", messages[0]["error"]["message"])
        self.assertEqual(messages[1]["result"], {})
        self.assertEqual(messages[2]["error"]["code"], -32700)
        self.assertIn("exceeds the maximum size", messages[2]["error"]["message"])
        self.assertEqual(messages[3]["result"], {})

    def test_blank_lines_only_exit_cleanly(self) -> None:
        code, stdout, stderr = self.run_stdio(b"\n\n   \n\t\n", {})
        self.assertEqual(code, 0)
        self.assertEqual(stdout, b"")
        self.assertEqual(stderr, b"")

    def test_immediate_eof_exits_zero(self) -> None:
        code, stdout, stderr = self.run_stdio(b"", {})
        self.assertEqual(code, 0)
        self.assertEqual(stdout, b"")
        self.assertEqual(stderr, b"")

    def test_broken_pipe_exits_cleanly(self) -> None:
        process = self.spawn({})
        assert process.stdin is not None and process.stdout is not None and process.stderr is not None
        # Close our end of the server's stdout before it writes anything.
        process.stdout.close()
        try:
            for index in range(50):
                process.stdin.write(_line({"jsonrpc": "2.0", "id": index, "method": "ping"}))
                process.stdin.flush()
        except (BrokenPipeError, OSError):
            pass
        finally:
            try:
                process.stdin.close()
            except (BrokenPipeError, OSError):
                pass
        try:
            returncode = process.wait(timeout=15)
        finally:
            if process.poll() is None:  # pragma: no cover - defensive cleanup
                process.kill()
                process.wait(timeout=5)
        stderr = process.stderr.read()
        process.stderr.close()
        self.assertEqual(returncode, 0, stderr.decode("utf-8", "replace"))

    def test_version_flag(self) -> None:
        completed = subprocess.run(
            [sys.executable, "-m", "sydia_server_mcp", "--version"],
            capture_output=True,
            cwd=str(REPO_ROOT),
            env=self.build_env({}),
            timeout=30,
            check=False,
        )
        self.assertEqual(completed.returncode, 0)
        self.assertEqual(completed.stdout.decode("utf-8").strip(), f"sydia-server-mcp {__version__}")

    def test_entry_point_module_main_is_importable(self) -> None:
        from sydia_server_mcp.__main__ import main

        self.assertTrue(callable(main))


if __name__ == "__main__":
    unittest.main()
