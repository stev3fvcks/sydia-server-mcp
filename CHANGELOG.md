# Changelog

All notable changes to this project are documented in this file.

The format is based on [Keep a Changelog](https://keepachangelog.com/en/1.1.0/) and this project adheres to [Semantic Versioning](https://semver.org/spec/v2.0.0.html).

## [Unreleased]

## [0.2.0] - 2026-12-29

### Added

- Five tools for the sydia-server 0.4 store and push admin API:
  - `list_store_products` (`GET /api/v1/repos/{repo}/store/products`)
  - `set_product_price` (`PUT /api/v1/repos/{repo}/store/products/{name}` with `{"price_cents": 1..100000000}`)
  - `remove_product_price` (`DELETE /api/v1/repos/{repo}/store/products/{name}`)
  - `list_store_orders` (`GET /api/v1/repos/{repo}/store/orders`)
  - `send_push_notification` (`POST /api/v1/repos/{repo}/push/notifications` with optional `topic` and `data`)
- `SydiaClient` methods for the five admin endpoints, sending compact JSON bodies with `Content-Type: application/json` and omitting absent optional push keys (`topic`/`data`).
- Argument validation for integer `minimum`/`maximum`, push topic grammar, push text length/control restrictions and serialized JSON object size limits (`data` ≤ 4096 bytes); invalid arguments remain protocol-level `-32602` errors and never trigger an HTTP request.
- Unit tests covering store product/order wire format, price bounds, push optional-key omission, topic/text/data validation, protocol errors, server error mapping and token redaction.

### Changed

- Version bumped to 0.2.0; `tools/list` now advertises thirteen tools.
- Documentation (`README.md`, `docs/TOOLS.md`) updated with the new tools, constraints and JSON request body details.

## [0.1.0] - 2026-12-29

First public release.

### Added

- MCP stdio server (`sydia-server-mcp`, `python3 -m sydia_server_mcp`) speaking newline-delimited JSON-RPC 2.0 over stdin/stdout, using only the Python 3.11+ standard library.
- Protocol support for `initialize` (protocol versions `2025-06-18`, `2025-03-26` and `2024-11-05`, with fallback to `2024-11-05`), `ping`, `tools/list`, `tools/call`, and silent handling of notifications including `notifications/initialized`.
- Bounded stdio line reader (8 MiB per line) with recovery after oversized lines, CRLF and BOM tolerance, invalid-UTF-8 handling and clean exit on EOF or broken pipe.
- Eight tools targeting the sydia-server REST API:
  - `get_server_health` (`GET /healthz`, no token sent)
  - `list_repositories` (`GET /api/v1/repos`)
  - `get_repository` (`GET /api/v1/repos/{repo}`)
  - `list_packages` (`GET /api/v1/repos/{repo}/packages?q=…`)
  - `get_package` (`GET /api/v1/repos/{repo}/packages/{name}/{version}/{architecture}`)
  - `publish_package` (`PUT /api/v1/repos/{repo}/packages` with raw `.deb`, local SHA-256 in `X-Sydia-SHA256`)
  - `delete_package` (`DELETE /api/v1/repos/{repo}/packages/{name}/{version}/{architecture}`)
  - `rebuild_repository` (`POST /api/v1/repos/{repo}/rebuild`)
- Hand-written JSON Schema validation for every tool: closed object schemas, required fields, string length limits, control-character rejection, segment rules (no `/`, `\`, `.`/`..`, blank or untrimmed values) and percent-encoding of all URL path segments.
- Strict `http.client`-based sydia-server client: no redirect following, no proxy discovery, 16 MiB response cap, `application/json` content-type enforcement, single-line sanitised error mapping (`sydia-server error (401 unauthorized): …`) and token redaction.
- Environment configuration with layered guards: `SYDIA_SERVER_URL` (https required for non-loopback hosts unless `SYDIA_ALLOW_INSECURE_HTTP=1`, no userinfo/query/fragment), `SYDIA_ADMIN_TOKEN`, `SYDIA_MCP_ALLOWED_PATHS`, `SYDIA_MCP_MAX_UPLOAD_BYTES` and `SYDIA_MCP_TIMEOUT`; the server starts and serves `tools/list` even when configuration is missing or invalid, reporting the problem per tool call as `isError: true`.
- Local file allowlist for `publish_package`: real-path containment under `SYDIA_MCP_ALLOWED_PATHS`, symlink-escape and traversal rejection, regular-files-only check and pre-read plus bounded-read size enforcement.
- Test suite (175 tests at release) using `unittest` and a scripted, request-recording localhost HTTP stub, covering configuration guards, validation, protocol envelopes, framing, every tool's wire behaviour, error mapping, upload checks and end-to-end subprocess sessions over stdio.
- Documentation: `README.md` (overview, architecture, install, configuration, opencode and Claude Desktop snippets, security notes), `docs/TOOLS.md`, `SECURITY.md`, `CONTRIBUTING.md`, this changelog, `.editorconfig` and a GitHub Actions CI workflow (Python 3.11, 3.12, 3.13).
- Licensed under GPL-3.0-or-later.

[Unreleased]: https://github.com/stev3fvcks/sydia-server-mcp/compare/v0.2.0...HEAD
[0.2.0]: https://github.com/stev3fvcks/sydia-server-mcp/releases/tag/v0.2.0
[0.1.0]: https://github.com/stev3fvcks/sydia-server-mcp/releases/tag/v0.1.0
