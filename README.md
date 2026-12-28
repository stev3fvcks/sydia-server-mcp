# sydia-server-mcp

*Making the jailbreak community ready for AI and modern open-source software development.*

`sydia-server-mcp` is the [Model Context Protocol](https://modelcontextprotocol.io) (MCP) stdio server for the **Sydia** umbrella project. Sydia aims to make APT repository hosting for Cydia-style iOS packages simple, scriptable and agent-friendly: [sydia-server](https://github.com/stev3fvcks/sydia-server) is the Rust repository server, and this package is the bridge that lets AI agents talk to it from any MCP client. See the umbrella repository at [stev3fvcks/Sydia](https://github.com/stev3fvcks/Sydia).

It exposes thirteen tools for inspecting and operating a `sydia-server` instance — health check, repository and package browsing, publishing local `.deb` files, deleting packages, rebuilding APT indexes, managing paid store products and orders, and sending push notifications — with **zero third-party runtime dependencies**: Python 3.11+ standard library only.

---

> **Official server:** <https://repo.sydia.dev> (site: <https://sydia.dev>) runs
> `sydia-server` 0.4.x. Point `SYDIA_SERVER_URL` at `https://repo.sydia.dev` and
> provide your admin token to manage the official repository; the examples
> below use it as the default URL.


## How it works

```
┌──────────────────┐   newline-delimited JSON-RPC 2.0    ┌────────────────────────┐
│  MCP client      │   (stdin  ──►  requests)            │  sydia-server-mcp      │
│  opencode,       │ ──────────────────────────────────► │  src/sydia_server_mcp  │
│  Claude Desktop, │ ◄────────────────────────────────── │                        │
│  any MCP host    │   (stdout ◄──  responses)           │  config ─► httpclient  │
└──────────────────┘                                     │  protocol ─► tools     │
          ▲               logs only on stderr            └───────────┬────────────┘
          │                                                         │ HTTPS (Bearer token)
          │                                                         │ never redirects,
          │                                                         │ 16 MiB response cap
          │                                                         ▼
          │                                          ┌──────────────────────────────┐
          └──── tool results (JSON text +            │  sydia-server (Rust / Axum)  │
                structuredContent, or isError)       │  GET  /healthz               │
                                                     │  GET  /api/v1/repos ...      │
                                                     │  PUT  .../packages  (raw .deb)│
                                                     │  DELETE .../packages/...     │
                                                     │  POST .../rebuild            │
                                                     │  .../store/products|orders   │
                                                     │  POST .../push/notifications │
                                                     └──────────────────────────────┘
```

* **Transport:** one JSON object per line on stdin/stdout (MCP *stdio* transport, **not** LSP `Content-Length` framing). stdout carries protocol messages only; all diagnostics go to stderr.
* **Stateless:** `initialize`, `ping`, `tools/list` and `tools/call` are served at any time. `notifications/initialized` is accepted and never answered; other notifications are ignored silently.
* **Lenient startup, strict calls:** the server starts and answers `tools/list` even when its environment is incomplete. Each failing tool call then returns an MCP tool error (`isError: true`) explaining which environment variable is missing or invalid.

## Requirements

* Python **3.11 or newer** (CI runs 3.11, 3.12 and 3.13).
* A reachable [sydia-server](https://github.com/stev3fvcks/sydia-server) instance and its admin bearer token (not needed for `get_server_health`).
* No third-party Python packages, at runtime or for the tests.

## Installation

The package is a standard PEP 621 project with a `sydia-server-mcp` console script.

```sh
# 1. Install from a checkout (recommended: isolated via pipx)
pipx install .

# ...or into the current Python environment
python3 -m pip install .

# 2. Verify
sydia-server-mcp --version
```

`pip` needs the `setuptools` build backend (declared in `pyproject.toml`); it is the only build-time requirement.

### Run from source without installing

```sh
PYTHONPATH=src python3 -m sydia_server_mcp
```

Putting `src/` on `PYTHONPATH` and using `-m` lets Python resolve the package's relative imports; the working directory can be anything (with the relative `PYTHONPATH=src` shown above, run it from the repository root). **Running the file directly (`python3 src/sydia_server_mcp/__main__.py`) is not supported** — it would break relative imports. Use the `PYTHONPATH=src ... -m` form or an installed console script.

## Configuration

All configuration comes from environment variables.

| Variable | Required | Default | Meaning |
| --- | --- | --- | --- |
| `SYDIA_SERVER_URL` | yes (not for startup / `tools/list`) | — | Base URL of `sydia-server`, e.g. `https://repo.sydia.dev` or `http://127.0.0.1:8787`. A path prefix is allowed (`https://example.com/sydia`); a trailing `/` is stripped. Must be `http`/`https` with **no** userinfo, query string or fragment. Plain `http` is accepted **only** for loopback hosts (`localhost`, `127.0.0.1`, `::1`). |
| `SYDIA_ADMIN_TOKEN` | yes for every tool except `get_server_health` | — | Bearer token sent as `Authorization: Bearer <token>` to `SYDIA_SERVER_URL` only. Never logged, never echoed in errors, never sent to `/healthz` or to redirect targets. |
| `SYDIA_MCP_ALLOWED_PATHS` | no | current working directory at startup | Colon-separated list of **absolute** directories under which `publish_package` may read `.deb` files. Each entry is resolved with `os.path.realpath`. Empty entries and relative paths are rejected. |
| `SYDIA_MCP_MAX_UPLOAD_BYTES` | no | `134217728` (128 MiB) | Maximum size of a `.deb` accepted by `publish_package`. Must be a positive integer. |
| `SYDIA_MCP_TIMEOUT` | no | `60` | Timeout in seconds for ordinary API requests. Uploads get `max(300, this)` seconds. Must be a positive finite number. |
| `SYDIA_ALLOW_INSECURE_HTTP` | no | unset | Set to `1` (also accepts `true`, `yes`, `on`) to explicitly allow plain `http` to **non-loopback** hosts. Without it such URLs are refused with an error — the server never silently downgrades. |
| `SYDIA_MCP_LOG_LEVEL` | no | `WARNING` | Optional verbosity for stderr logs (`DEBUG`, `INFO`, `WARNING`, `ERROR`). |

Notes:

* A token that contains whitespace, control characters or non-ASCII characters is rejected rather than sent (header-injection defence). Surrounding spaces/tabs are trimmed.
* `SYDIA_SERVER_URL` may contain stray spaces or tabs around it, but never newlines or other control characters.
* The MCP server never reads tokens from a file or from command-line arguments; keep the token in the client's `environment`/`env` block (see below).

## MCP client configuration

### opencode

Add to `opencode.json` (global or project):

```json
{
  "$schema": "https://opencode.ai/config.json",
  "mcp": {
    "sydia-server": {
      "type": "local",
      "command": ["sydia-server-mcp"],
      "environment": {
        "SYDIA_SERVER_URL": "https://repo.sydia.dev",
        "SYDIA_ADMIN_TOKEN": "{env:SYDIA_ADMIN_TOKEN}",
        "SYDIA_MCP_ALLOWED_PATHS": "/Users/you/debs:/tmp/sydia-builds"
      }
    }
  }
}
```

opencode expands `{env:SYDIA_ADMIN_TOKEN}` from its own environment, so the secret never has to live in the config file. To run from a checkout instead of an installed console script:

```json
{
  "mcp": {
    "sydia-server": {
      "type": "local",
      "command": ["python3", "-m", "sydia_server_mcp"],
      "environment": {
        "PYTHONPATH": "/absolute/path/to/sydia-server-mcp/src",
        "SYDIA_SERVER_URL": "http://127.0.0.1:8787",
        "SYDIA_ADMIN_TOKEN": "{env:SYDIA_ADMIN_TOKEN}"
      }
    }
  }
}
```

### Claude Desktop (and other `mcpServers`-style clients)

```json
{
  "mcpServers": {
    "sydia-server": {
      "command": "sydia-server-mcp",
      "args": [],
      "env": {
        "SYDIA_SERVER_URL": "https://repo.sydia.dev",
        "SYDIA_ADMIN_TOKEN": "replace-with-your-admin-token",
        "SYDIA_MCP_ALLOWED_PATHS": "/Users/you/debs",
        "SYDIA_MCP_MAX_UPLOAD_BYTES": "134217728"
      }
    }
  }
}
```

On macOS the file is `~/Library/Application Support/Claude/claude_desktop_config.json`. If `sydia-server-mcp` is not on the client's `PATH`, use an absolute command such as `/Users/you/.local/bin/sydia-server-mcp` or `["python3", "-m", "sydia_server_mcp"]` with `PYTHONPATH` set as above.

Run the server with `SYDIA_MCP_LOG_LEVEL=INFO` while troubleshooting; logs appear on stderr and in the client's MCP log view.

## Tools

Full reference with constraints and error codes: [`docs/TOOLS.md`](docs/TOOLS.md).

| Tool | Arguments | sydia-server call | Returns |
| --- | --- | --- | --- |
| `get_server_health` | none | `GET /healthz` (no auth) | `{status, name, version}` |
| `list_repositories` | none | `GET /api/v1/repos` | `{repos: [RepoInfo, ...]}` |
| `get_repository` | `repo` | `GET /api/v1/repos/{repo}` | `{repo: RepoInfo}` |
| `list_packages` | `repo`, `query?` | `GET /api/v1/repos/{repo}/packages?q=…` | `{repo, packages: [PackageSummary, ...]}` |
| `get_package` | `repo`, `name`, `version`, `architecture` | `GET /api/v1/repos/{repo}/packages/{name}/{version}/{architecture}` | `{package: PackageSummary}` |
| `publish_package` | `repo`, `path` | `PUT /api/v1/repos/{repo}/packages` (raw `.deb`) | `{package: PackageSummary}` |
| `delete_package` | `repo`, `name`, `version`, `architecture` | `DELETE /api/v1/repos/{repo}/packages/{name}/{version}/{architecture}` | `{deleted: {name, version, architecture}}` |
| `rebuild_repository` | `repo` | `POST /api/v1/repos/{repo}/rebuild` | `{repo, packages, indexes: [...]}` |
| `list_store_products` | `repo` | `GET /api/v1/repos/{repo}/store/products` | `{repo, products: [Product, ...]}` |
| `set_product_price` | `repo`, `name`, `price_cents` | `PUT /api/v1/repos/{repo}/store/products/{name}` (`{"price_cents": N}`) | `{product: Product, indexes: [...]}` |
| `remove_product_price` | `repo`, `name` | `DELETE /api/v1/repos/{repo}/store/products/{name}` | `{deleted: true, indexes: [...]}` |
| `list_store_orders` | `repo` | `GET /api/v1/repos/{repo}/store/orders` | `{repo, orders: [Order, ...]}` |
| `send_push_notification` | `repo`, `title`, `body`, `topic?`, `data?` | `POST /api/v1/repos/{repo}/push/notifications` | `{message: {seq, ...}}` |

Every tool takes a single object argument; `additionalProperties` is `false` and the `inputSchema` is returned by `tools/list`. All path segments are percent-encoded (including `/`, `+`, spaces and non-ASCII) and query values are form-encoded. `set_product_price` requires an integer `price_cents` between 1 and 100000000; `send_push_notification` requires `title` (≤ 120 characters), `body` (≤ 1000 characters), an optional topic matching `*` or `[A-Za-z0-9][A-Za-z0-9._-]*` (≤ 128 characters), and an optional `data` JSON object of at most 4096 serialized bytes.

`publish_package` details:

* `path` is absolute, or relative to the **first** directory in `SYDIA_MCP_ALLOWED_PATHS`.
* The path is resolved with `os.path.realpath` **before** the allowlist check; symlinks that leave an allowed root are rejected. Containment is checked before existence, so the tool does not reveal whether files outside the allowlist exist.
* Only regular files are accepted — directories, FIFOs and devices are rejected.
* Size is checked against `SYDIA_MCP_MAX_UPLOAD_BYTES` before reading and again while reading, so a file that grows mid-read cannot exceed the limit.
* The SHA-256 of the bytes is computed locally and sent as `X-Sydia-SHA256`; the body is sent as `Content-Type: application/vnd.debian.binary-package`.
* `publish_package` and `delete_package` do **not** rebuild the APT indexes; call `rebuild_repository` afterwards.

### Example calls

Initialize (client → server):

```json
{"jsonrpc":"2.0","id":1,"method":"initialize","params":{"protocolVersion":"2025-06-18","capabilities":{},"clientInfo":{"name":"my-agent","version":"1.0"}}}
```

```json
{"jsonrpc":"2.0","id":1,"result":{"protocolVersion":"2025-06-18","capabilities":{"tools":{"listChanged":false}},"serverInfo":{"name":"sydia-server-mcp","version":"0.2.0"}}}
```

List packages in the `stable` repo (client → server):

```json
{"jsonrpc":"2.0","id":2,"method":"tools/call","params":{"name":"list_packages","arguments":{"repo":"stable","query":"tweak"}}}
```

Successful tool result (server → client) — the text item is pretty-printed JSON, `structuredContent` carries the same object:

```json
{"jsonrpc":"2.0","id":2,"result":{"content":[{"type":"text","text":"{\n  \"repo\": \"stable\",\n  \"packages\": [ ... ]\n}"}],"structuredContent":{"repo":"stable","packages":[ ... ]}}}
```

Publish a local package, then rebuild:

```json
{"jsonrpc":"2.0","id":3,"method":"tools/call","params":{"name":"publish_package","arguments":{"repo":"stable","path":"com.example.tweak_1.0_iphoneos-arm64.deb"}}}
{"jsonrpc":"2.0","id":4,"method":"tools/call","params":{"name":"rebuild_repository","arguments":{"repo":"stable"}}}
```

Tool-level failure (the JSON-RPC call itself succeeded):

```json
{"jsonrpc":"2.0","id":5,"result":{"content":[{"type":"text","text":"sydia-server error (409 already_exists): package com.example.tweak 1.0 already exists"}],"isError":true}}
```

Protocol-level failure (for example an invalid `repo` value containing `/`):

```json
{"jsonrpc":"2.0","id":6,"error":{"code":-32602,"message":"Invalid params: arguments.repo: must not contain '/', '\\', NUL or control characters"}}
```

## Protocol behaviour

| Situation | Response |
| --- | --- |
| `initialize` | `protocolVersion` echoes the client's version if it is `2025-06-18`, `2025-03-26` or `2024-11-05`; anything else (or a missing value) yields `2024-11-05`. `capabilities: {"tools": {"listChanged": false}}`, `serverInfo: {"name": "sydia-server-mcp", "version": "0.2.0"}`. |
| `ping` | `{}` |
| `tools/list` | all thirteen tools with `name`, `description`, `inputSchema` |
| `tools/call` | `{"content":[{"type":"text","text":"<JSON>"}],"structuredContent":{...}}` on success; `{"content":[{"type":"text","text":"<reason>"}],"isError":true}` on tool failure |
| Notification (no `id`), including `notifications/initialized` | never answered |
| Malformed JSON, invalid UTF-8, JSON with `NaN`/`Infinity`, or a line over 8 MiB | `-32700` with `id: null` |
| JSON value that is not a request object, wrong `jsonrpc`, missing/empty `method`, bad `id` type, non-structured `params` | `-32600` |
| Unknown request method | `-32601` |
| Bad `tools/call` params: missing/non-object params, missing/empty `name`, non-object `arguments`, unknown tool, or arguments failing the tool schema | `-32602` |
| Missing configuration, disallowed path, HTTP 4xx/5xx, redirect, timeout, network failure, non-JSON response | normal `tools/call` result with `isError: true` |

Unknown tools deliberately return `-32602`. Argument validation errors (types, required fields, extra properties, string length, control characters, `.`/`..`, slashes/backslashes in path segments, blank or untrimmed segments) are protocol errors (`-32602`); everything that happens after validation is a tool result with `isError: true`.

Input lines are bounded at 8 MiB. An oversized line is discarded up to its newline, answered with `-32700`, and the loop continues with the next line. Blank lines are ignored, CRLF line endings and a leading UTF-8 BOM are tolerated, EOF exits with status 0, and a closed stdout pipe exits quietly with status 0.

## Security notes

* **Token handling.** `SYDIA_ADMIN_TOKEN` is sent only in the `Authorization` header to the configured origin. It is not sent to `/healthz`. It is redacted from remote error messages and from unexpected internal error details, and the server never logs it. `sydia-server` error text is sanitised to a single bounded line before it reaches the client, so no headers or HTML bodies are dumped.
* **Loopback-only plain HTTP.** `http://` works out of the box only for `localhost`, `127.0.0.1` and `::1`. Any other host must use `https://`, or the operator must opt in explicitly with `SYDIA_ALLOW_INSECURE_HTTP=1`. Userinfo (`user:pass@`) in the URL is always rejected.
* **No redirects, no proxies.** The HTTP client uses `http.client` directly: 3xx responses are reported as errors and never followed, so a redirect cannot bounce the bearer token to another origin. Proxy environment variables are not consulted either.
* **Local file allowlist.** `publish_package` can only read regular files whose real path is inside `SYDIA_MCP_ALLOWED_PATHS` (default: the server's startup working directory). Symlink escapes, `..` traversal and sibling-prefix confusion are rejected; directories and special files are refused; the containment check runs before existence.
* **Size caps.** Uploads are capped by `SYDIA_MCP_MAX_UPLOAD_BYTES` (default 128 MiB), response bodies by 16 MiB, inbound JSON-RPC lines by 8 MiB, push notification `data` by 4096 serialized bytes, and strings in tool arguments by fixed maximum lengths.
* **Response validation.** Successful API responses must be `application/json`; HTML error pages, captive portals and other content types are reported as errors and never parsed.
* **No shell.** Nothing is passed to a shell or subprocess; URLs are built from validated, percent-encoded segments.

More detail, including how to report a vulnerability, is in [`SECURITY.md`](SECURITY.md).

## Development

```sh
# Run the test suite (stdlib unittest, no installs, localhost only)
PYTHONPATH=src python3 -m unittest discover -s tests -v

# Byte-compile everything
python3 -m compileall -q src tests

# Run the server directly from source
PYTHONPATH=src python3 -m sydia_server_mcp
```

The tests start a scripted `http.server.ThreadingHTTPServer` stub on `127.0.0.1` that records every request (method, path, headers, body); nothing leaves the loopback interface. See [`CONTRIBUTING.md`](CONTRIBUTING.md) for the contribution workflow and [`docs/TOOLS.md`](docs/TOOLS.md) for the full tool reference.

### Repository layout

```
sydia-server-mcp/
├── pyproject.toml            # PEP 621 metadata, console script, no dependencies
├── src/sydia_server_mcp/
│   ├── __init__.py           # name and version
│   ├── __main__.py           # CLI entry point / stdio loop startup
│   ├── config.py             # env parsing, URL guards, path allowlist parsing
│   ├── errors.py             # error types, status phrases, redaction/sanitising
│   ├── httpclient.py         # http.client-based sydia-server REST client
│   ├── jsonutil.py           # strict JSON load/dump helpers
│   ├── protocol.py           # JSON-RPC envelopes, bounded line reader, encoding
│   ├── server.py             # McpServer dispatch and serve_stdio loop
│   ├── tools.py              # tool catalogue, schemas, handlers, + MCP results
│   └── validation.py         # hand-written schema and argument validation
├── tests/                    # unittest suite with a recording HTTP stub
├── docs/TOOLS.md             # compact tool reference
├── .github/workflows/ci.yml  # compileall + unittest on Python 3.11/3.12/3.13
├── CHANGELOG.md
├── CONTRIBUTING.md
├── SECURITY.md
└── LICENSE                   # GPL-3.0-or-later
```

## Related projects

* [stev3fvcks/sydia-server](https://github.com/stev3fvcks/sydia-server) — the Rust APT repository server this MCP server operates.
* [stev3fvcks/Sydia](https://github.com/stev3fvcks/Sydia) — the umbrella project for Cydia-style package hosting.
* [Model Context Protocol](https://modelcontextprotocol.io) — specification and client list.

## License

GPL-3.0-or-later. See [`LICENSE`](LICENSE).
