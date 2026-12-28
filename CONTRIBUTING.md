# Contributing to sydia-server-mcp

Thanks for helping make Sydia's tooling better. This project is intentionally small: a zero-dependency Python MCP stdio bridge for [sydia-server](https://github.com/stev3fvcks/sydia-server). Contributions that keep it small, auditable and dependency-free are the most welcome.

## Ground rules

1. **Standard library only.** No runtime dependencies, ever. Do not add third-party packages for the tests either: the suite must run with `PYTHONPATH=src python3 -m unittest discover -s tests -v` on a stock Python 3.11+.
2. **Python 3.11+.** Use `from __future__ import annotations`, modern typing syntax that 3.11 supports, dataclasses and `pathlib`/`os` as appropriate. Avoid features introduced after 3.11 (no PEP 695 `type` statements or generic syntax, no `itertools.batched`).
3. **stdout is sacred.** The MCP protocol travels over stdout as newline-delimited JSON-RPC. Never `print()` to stdout, never write logs there, never let a library write there. Diagnostics go to stderr via `logging`.
4. **No shell, no hidden network.** Do not use `subprocess`, `os.system`, or `shell=True`. Tests must stay on loopback (`127.0.0.1`); use the stub server in `tests/helpers.py`.
5. **Security is part of the feature.** Tokens must never be logged or included in any error text. New error paths that echo remote text must go through `errors.sanitize_text(..., secret=...)`. New URL construction must percent-encode user-controlled values.

## Getting started

```sh
git clone https://github.com/stev3fvcks/sydia-server-mcp
cd sydia-server-mcp

# Run the tests from the checkout (no install needed)
PYTHONPATH=src python3 -m unittest discover -s tests -v

# Byte-compile
python3 -m compileall -q src tests

# Run the server from source
PYTHONPATH=src python3 -m sydia_server_mcp
```

Running the file `src/sydia_server_mcp/__main__.py` directly does not work because the package uses relative imports; use `-m` with `PYTHONPATH=src` or install the console script.

## Project layout

| Path | Responsibility |
| --- | --- |
| `src/sydia_server_mcp/config.py` | Environment parsing, URL guards, path allowlist parsing (`load_config` strict, `load_config_lenient` for startup) |
| `src/sydia_server_mcp/errors.py` | Error types and text sanitising/redaction |
| `src/sydia_server_mcp/httpclient.py` | `http.client`-based REST client for sydia-server (`SydiaClient`) |
| `src/sydia_server_mcp/jsonutil.py` | Strict JSON load/dump |
| `src/sydia_server_mcp/protocol.py` | JSON-RPC envelopes, bounded `LineReader`, `encode_message` |
| `src/sydia_server_mcp/validation.py` | Hand-written schema validator and segment rules |
| `src/sydia_server_mcp/tools.py` | Tool catalogue, schemas, handlers, MCP result formatting |
| `src/sydia_server_mcp/server.py` | `McpServer` dispatch and `serve_stdio` loop |
| `src/sydia_server_mcp/__main__.py` | Argument parsing and process entry point |
| `tests/` | `unittest` suite and the recording HTTP stub (`tests/helpers.py`) |

## Adding or changing a tool

1. Add the `Tool` entry in `tools.py` with a clear description, a closed object schema (`additionalProperties: false`) and `segment_fields` for any argument that becomes a URL path segment.
2. Write the handler so it starts with the right configuration gates (`_require_url`, `_require_limits`, `_require_token`, `_require_paths`), then calls `SydiaClient`. Handlers return the server's JSON object unchanged.
3. If you add a new sydia-server endpoint, add a `SydiaClient` method that builds the path with `_encode_segment` and uses `self.request(...)`.
4. Add tests in `tests/test_tools.py` (wire format, headers, success and error mapping), `tests/test_validation.py` (schema rules) and `tests/test_server.py` if protocol behaviour changes.
5. Update `README.md`, `docs/TOOLS.md` and `CHANGELOG.md`.

## Coding style

* 4-space indentation, LF line endings, UTF-8, a final newline (see `.editorconfig`).
* Module, class and public function docstrings; comments explain *why*, not *what*.
* Keep lines reasonably short (around 110 characters is the de facto limit in this codebase).
* Full type annotations on public functions; frozen dataclasses for value objects; `from __future__ import annotations` at the top of every module.
* Prefer explicit error types (`ToolError`, `ApiError`, `ResponseError`, `TransportError`) over bare `Exception`. Tool-level operational failures are returned as `isError: true` results; protocol problems are JSON-RPC errors.
* Behaviour that clients depend on (unknown tool → `-32602`, invalid arguments → `-32602`, everything after validation → `isError` result) must stay documented and tested.

## Tests

* Framework: `unittest` only. Files are discovered by `python3 -m unittest discover -s tests -v`.
* `tests/helpers.py::StubServer` starts a `ThreadingHTTPServer` on an ephemeral `127.0.0.1` port, records every request (method, raw path, headers, body) and replays queued responses (`script`, `script_error`).
* When adding a request-recording assertion, check the raw request target (so URL-encoding is pinned), the auth header (present on `/api/v1`, absent on `/healthz`), and that the token never appears in any client-visible text.
* End-to-end tests spawn `sys.executable -m sydia_server_mcp` with `PYTHONPATH` pointing at `src/`, so the suite exercises the real stdio loop.
* Tests must not contact any host other than `127.0.0.1` and must finish in a few seconds.

## Commit and pull request checklist

- [ ] `PYTHONPATH=src python3 -m unittest discover -s tests -v` passes on Python 3.11+ (CI covers 3.11, 3.12 and 3.13).
- [ ] `python3 -m compileall -q src tests` is clean.
- [ ] No new runtime or test dependencies.
- [ ] No token, URL with credentials, or personal path in code, tests, docs or fixtures.
- [ ] `README.md`, `docs/TOOLS.md` and `CHANGELOG.md` updated for user-visible changes.
- [ ] Commits are focused and have clear messages (imperative summary, then body explaining the why).
- [ ] Pull requests describe the behaviour change, how it was tested, and any security implications.

## License

By contributing you agree that your contributions are licensed under the GNU General Public License v3.0 or later (GPL-3.0-or-later), the same license as the rest of the project. See [`LICENSE`](LICENSE).
