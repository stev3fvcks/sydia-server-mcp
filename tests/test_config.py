"""Tests for environment configuration and URL safety guards."""

from __future__ import annotations

import os
import tempfile
import unittest

from tests.helpers import TOKEN

from sydia_server_mcp.config import (
    DEFAULT_MAX_UPLOAD_BYTES,
    DEFAULT_TIMEOUT_SECONDS,
    ConfigError,
    load_config,
    load_config_lenient,
    normalize_base_url,
    parse_allowed_paths,
)


class NormalizeBaseUrlTests(unittest.TestCase):
    def test_https_accepted(self) -> None:
        self.assertEqual(normalize_base_url("https://repo.example.com"), "https://repo.example.com")
        self.assertEqual(normalize_base_url("https://repo.example.com/"), "https://repo.example.com")
        self.assertEqual(
            normalize_base_url("https://repo.example.com:8443/apt/"),
            "https://repo.example.com:8443/apt",
        )
        self.assertEqual(normalize_base_url("HTTPS://Repo.Example.COM/"), "https://repo.example.com")

    def test_path_prefix_kept_without_trailing_slash(self) -> None:
        self.assertEqual(
            normalize_base_url("https://example.com/sydia/server/"),
            "https://example.com/sydia/server",
        )

    def test_loopback_http_allowed(self) -> None:
        self.assertEqual(normalize_base_url("http://127.0.0.1:8787/"), "http://127.0.0.1:8787")
        self.assertEqual(normalize_base_url("http://localhost:8787"), "http://localhost:8787")
        self.assertEqual(normalize_base_url("http://localhost"), "http://localhost")
        self.assertEqual(normalize_base_url("http://[::1]:8787/"), "http://[::1]:8787")
        self.assertEqual(normalize_base_url("http://127.0.0.1/api"), "http://127.0.0.1/api")

    def test_non_loopback_http_rejected_by_default(self) -> None:
        for url in (
            "http://repo.example.com",
            "http://192.168.1.10:8787",
            "http://10.0.0.5",
            "http://localhost.evil.example",
            "http://127.0.0.1.evil.example",
            "http://127.0.0.2:8787",
            "http://0.0.0.0:8787",
            "http://[::ffff:127.0.0.1]:8787",
        ):
            with self.subTest(url=url):
                with self.assertRaises(ConfigError) as ctx:
                    normalize_base_url(url)
                self.assertIn("SYDIA_ALLOW_INSECURE_HTTP", str(ctx.exception))
                self.assertIn("http", str(ctx.exception).lower())

    def test_non_loopback_http_allowed_with_explicit_opt_in(self) -> None:
        self.assertEqual(
            normalize_base_url("http://repo.example.com:8787/", allow_insecure_http=True),
            "http://repo.example.com:8787",
        )
        self.assertEqual(
            normalize_base_url("http://127.0.0.2:8787", allow_insecure_http=True),
            "http://127.0.0.2:8787",
        )

    def test_userinfo_rejected(self) -> None:
        for url in (
            "https://user:pass@repo.example.com",
            "https://user@repo.example.com",
            "http://user:pass@localhost:8787",
            "https://@repo.example.com",
        ):
            with self.subTest(url=url):
                with self.assertRaises(ConfigError) as ctx:
                    normalize_base_url(url, allow_insecure_http=True)
                self.assertIn("userinfo", str(ctx.exception))

    def test_scheme_checks(self) -> None:
        for url in (
            "ftp://example.com",
            "file:///etc/passwd",
            "ws://localhost:8787",
            "repo.example.com",
            "//example.com",
            "",
            "   ",
        ):
            with self.subTest(url=url):
                with self.assertRaises(ConfigError):
                    normalize_base_url(url)

    def test_query_fragment_and_whitespace_rejected(self) -> None:
        for url in (
            "https://example.com/?x=1",
            "https://example.com/?",
            "https://example.com/#frag",
            "https://example.com/#",
            "https://example.com/a?b",
            "https://exa mple.com",
            "https://example.com/a b",
            "https://example.com/\n",
            "https://example.com/\x00",
        ):
            with self.subTest(url=url):
                with self.assertRaises(ConfigError):
                    normalize_base_url(url)

    def test_bad_hosts_ports_and_paths_rejected(self) -> None:
        for url in (
            "https://",
            "https://:443",
            "https://example.com:99999",
            "https://example.com:0",
            "https://example.com:abc",
            "https://example.com/../admin",
            "https://example.com/a/../b",
            "https://example.com/a/./b",
            "https://example.com//a",
            "https://example.com\\evil.example",
            "https://exa%6dple.com@evil.example",
        ):
            with self.subTest(url=url):
                with self.assertRaises(ConfigError):
                    normalize_base_url(url)

    def test_raw_non_ascii_path_rejected(self) -> None:
        with self.assertRaises(ConfigError):
            normalize_base_url("https://example.com/répo")
        self.assertEqual(
            normalize_base_url("https://example.com/r%C3%A9po"),
            "https://example.com/r%C3%A9po",
        )


class AllowedPathsTests(unittest.TestCase):
    def test_default_is_cwd(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            self.assertEqual(parse_allowed_paths(None, tmp), (os.path.realpath(tmp),))
            self.assertEqual(parse_allowed_paths("", tmp), (os.path.realpath(tmp),))
            self.assertEqual(parse_allowed_paths("   ", tmp), (os.path.realpath(tmp),))

    def test_colon_separated_absolute_dirs_are_realpath_resolved(self) -> None:
        with tempfile.TemporaryDirectory() as a, tempfile.TemporaryDirectory() as b:
            link_parent = tempfile.mkdtemp()
            self.addCleanup(os.rmdir, link_parent)
            link = os.path.join(link_parent, "link-to-a")
            os.symlink(a, link)
            self.addCleanup(os.unlink, link)
            parsed = parse_allowed_paths(f"{link}:{b}:{link}", a)
            self.assertEqual(parsed, (os.path.realpath(a), os.path.realpath(b)))

    def test_relative_empty_and_nul_entries_rejected(self) -> None:
        for raw in ("relative/dir", f"{os.getcwd()}:relative", "/tmp:", ":/tmp", "/tmp::/var", "/tmp\x00/x"):
            with self.subTest(raw=raw):
                with self.assertRaises(ConfigError):
                    parse_allowed_paths(raw, os.getcwd())


class LoadConfigTests(unittest.TestCase):
    def test_defaults(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            config = load_config({}, cwd=tmp)
        self.assertIsNone(config.base_url)
        self.assertIsNone(config.admin_token)
        self.assertEqual(config.allowed_paths, (os.path.realpath(tmp),))
        self.assertEqual(config.max_upload_bytes, DEFAULT_MAX_UPLOAD_BYTES)
        self.assertEqual(config.max_upload_bytes, 128 * 1024 * 1024)
        self.assertEqual(config.timeout, DEFAULT_TIMEOUT_SECONDS)
        self.assertEqual(config.timeout, 60.0)
        self.assertEqual(config.upload_timeout, 300.0)
        self.assertIn("SYDIA_SERVER_URL", config.url_error or "")
        self.assertIn("SYDIA_ADMIN_TOKEN", config.token_error or "")
        self.assertIsNone(config.paths_error)
        self.assertIsNone(config.limits_error)
        self.assertEqual(len(config.problems()), 2)

    def test_full_valid_configuration(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            config = load_config(
                {
                    "SYDIA_SERVER_URL": "https://repo.example.com/apt/",
                    "SYDIA_ADMIN_TOKEN": f"  {TOKEN}  ",
                    "SYDIA_MCP_ALLOWED_PATHS": tmp,
                    "SYDIA_MCP_MAX_UPLOAD_BYTES": "1024",
                    "SYDIA_MCP_TIMEOUT": "12.5",
                },
                cwd="/",
            )
        self.assertEqual(config.base_url, "https://repo.example.com/apt")
        self.assertEqual(config.admin_token, TOKEN)
        self.assertEqual(config.allowed_paths, (os.path.realpath(tmp),))
        self.assertEqual(config.max_upload_bytes, 1024)
        self.assertEqual(config.timeout, 12.5)
        self.assertEqual(config.upload_timeout, 300.0)
        self.assertEqual(config.problems(), ())

    def test_upload_timeout_scales_with_large_timeout(self) -> None:
        config = load_config({"SYDIA_MCP_TIMEOUT": "450"}, cwd=os.getcwd())
        self.assertEqual(config.upload_timeout, 450.0)
        self.assertEqual(load_config({"SYDIA_MCP_TIMEOUT": "60"}, cwd=os.getcwd()).upload_timeout, 300.0)

    def test_loopback_http_config_accepted(self) -> None:
        config = load_config(
            {"SYDIA_SERVER_URL": "http://127.0.0.1:8787", "SYDIA_ADMIN_TOKEN": TOKEN},
            cwd=os.getcwd(),
        )
        self.assertEqual(config.base_url, "http://127.0.0.1:8787")

    def test_insecure_http_requires_flag(self) -> None:
        env = {"SYDIA_SERVER_URL": "http://repo.example.com", "SYDIA_ADMIN_TOKEN": TOKEN}
        with self.assertRaises(ConfigError) as ctx:
            load_config(env, cwd=os.getcwd())
        self.assertIn("SYDIA_ALLOW_INSECURE_HTTP", str(ctx.exception))

        accepted = load_config({**env, "SYDIA_ALLOW_INSECURE_HTTP": "1"}, cwd=os.getcwd())
        self.assertEqual(accepted.base_url, "http://repo.example.com")
        self.assertTrue(accepted.allow_insecure_http)

    def test_userinfo_url_rejected_in_strict_and_lenient(self) -> None:
        env = {"SYDIA_SERVER_URL": "https://user:pw@repo.example.com", "SYDIA_ADMIN_TOKEN": TOKEN}
        with self.assertRaises(ConfigError):
            load_config(env, cwd=os.getcwd())
        lenient = load_config_lenient(env, cwd=os.getcwd())
        self.assertIsNone(lenient.base_url)
        self.assertIn("userinfo", lenient.url_error or "")
        self.assertEqual(lenient.admin_token, TOKEN)

    def test_invalid_token_rejected(self) -> None:
        for bad in ("abc\ndef", "abc def", "abc\x00def", "tökén", "a\tb"):
            with self.subTest(bad=bad):
                env = {"SYDIA_SERVER_URL": "https://repo.example.com", "SYDIA_ADMIN_TOKEN": bad}
                with self.assertRaises(ConfigError) as ctx:
                    load_config(env, cwd=os.getcwd())
                self.assertIn("SYDIA_ADMIN_TOKEN", str(ctx.exception))
                self.assertNotIn(bad, str(ctx.exception))
                lenient = load_config_lenient(env, cwd=os.getcwd())
                self.assertIsNone(lenient.admin_token)
                self.assertIsNotNone(lenient.token_error)

    def test_invalid_limits_rejected(self) -> None:
        base = {"SYDIA_SERVER_URL": "https://repo.example.com", "SYDIA_ADMIN_TOKEN": TOKEN}
        for name, value in (
            ("SYDIA_MCP_MAX_UPLOAD_BYTES", "abc"),
            ("SYDIA_MCP_MAX_UPLOAD_BYTES", "0"),
            ("SYDIA_MCP_MAX_UPLOAD_BYTES", "-5"),
            ("SYDIA_MCP_MAX_UPLOAD_BYTES", "1.5"),
            ("SYDIA_MCP_TIMEOUT", "abc"),
            ("SYDIA_MCP_TIMEOUT", "0"),
            ("SYDIA_MCP_TIMEOUT", "-1"),
            ("SYDIA_MCP_TIMEOUT", "nan"),
            ("SYDIA_MCP_TIMEOUT", "inf"),
        ):
            with self.subTest(name=name, value=value):
                with self.assertRaises(ConfigError) as ctx:
                    load_config({**base, name: value}, cwd=os.getcwd())
                self.assertIn(name, str(ctx.exception))
                lenient = load_config_lenient({**base, name: value}, cwd=os.getcwd())
                self.assertIsNotNone(lenient.limits_error)
                self.assertIn(name, lenient.limits_error or "")
                # Defaults remain in place so the object is always usable.
                self.assertEqual(lenient.max_upload_bytes, DEFAULT_MAX_UPLOAD_BYTES)
                self.assertEqual(lenient.timeout, DEFAULT_TIMEOUT_SECONDS)

    def test_invalid_allowed_paths_rejected(self) -> None:
        env = {"SYDIA_MCP_ALLOWED_PATHS": "relative/path"}
        with self.assertRaises(ConfigError) as ctx:
            load_config(env, cwd=os.getcwd())
        self.assertIn("SYDIA_MCP_ALLOWED_PATHS", str(ctx.exception))
        lenient = load_config_lenient(env, cwd=os.getcwd())
        self.assertEqual(lenient.allowed_paths, ())
        self.assertIn("SYDIA_MCP_ALLOWED_PATHS", lenient.paths_error or "")

    def test_lenient_never_raises_on_garbage(self) -> None:
        config = load_config_lenient(
            {
                "SYDIA_SERVER_URL": "ftp://nope",
                "SYDIA_ADMIN_TOKEN": "bad token",
                "SYDIA_MCP_ALLOWED_PATHS": "rel",
                "SYDIA_MCP_MAX_UPLOAD_BYTES": "-1",
                "SYDIA_MCP_TIMEOUT": "soon",
            },
            cwd=os.getcwd(),
        )
        self.assertIsNone(config.base_url)
        self.assertIsNone(config.admin_token)
        self.assertEqual(len(config.problems()), 4)


if __name__ == "__main__":
    unittest.main()
