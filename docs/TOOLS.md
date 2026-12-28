# Tool reference

`sydia-server-mcp` exposes thirteen tools. Every tool takes exactly one `arguments` object (except the two that take none); `additionalProperties` is `false`, so unexpected keys are rejected. `tools/list` returns these schemas verbatim in `inputSchema`.

## Summary table

| Tool | Auth | Arguments (`*` = required) | Constraints | sydia-server call | Success `structuredContent` |
| --- | --- | --- | --- | --- | --- |
| `get_server_health` | none | — | — | `GET /healthz` | `{status, name, version}` |
| `list_repositories` | bearer | — | — | `GET /api/v1/repos` | `{repos: [RepoInfo]}` |
| `get_repository` | bearer | `repo*` | segment | `GET /api/v1/repos/{repo}` | `{repo: RepoInfo}` |
| `list_packages` | bearer | `repo*`, `query` | segment; `query` ≤ 512 chars, no control chars | `GET /api/v1/repos/{repo}/packages?q={query}` | `{repo, packages: [PackageSummary]}` |
| `get_package` | bearer | `repo*`, `name*`, `version*`, `architecture*` | segments | `GET /api/v1/repos/{repo}/packages/{name}/{version}/{architecture}` | `{package: PackageSummary}` |
| `publish_package` | bearer | `repo*`, `path*` | segment; `path` ≤ 4096 chars, no control chars | `PUT /api/v1/repos/{repo}/packages` | `{package: PackageSummary}` |
| `delete_package` | bearer | `repo*`, `name*`, `version*`, `architecture*` | segments | `DELETE /api/v1/repos/{repo}/packages/{name}/{version}/{architecture}` | `{deleted: {name, version, architecture}}` |
| `rebuild_repository` | bearer | `repo*` | segment | `POST /api/v1/repos/{repo}/rebuild` | `{repo, packages, indexes: [string]}` |
| `list_store_products` | bearer | `repo*` | segment | `GET /api/v1/repos/{repo}/store/products` | `{repo, products: [Product]}` |
| `set_product_price` | bearer | `repo*`, `name*`, `price_cents*` | segments; `price_cents` integer 1–100000000 | `PUT /api/v1/repos/{repo}/store/products/{name}` | `{product: Product, indexes: [string]}` |
| `remove_product_price` | bearer | `repo*`, `name*` | segments | `DELETE /api/v1/repos/{repo}/store/products/{name}` | `{deleted: true, indexes: [string]}` |
| `list_store_orders` | bearer | `repo*` | segment | `GET /api/v1/repos/{repo}/store/orders` | `{repo, orders: [Order]}` |
| `send_push_notification` | bearer | `repo*`, `title*`, `body*`, `topic`, `data` | segment; `title` 1–120 chars, `body` 1–1000 chars, no controls except newline/tab; `topic` grammar ≤ 128 chars; `data` object ≤ 4096 JSON bytes | `POST /api/v1/repos/{repo}/push/notifications` | `{message: {seq, ...}}` |

## Argument rules

**Segment arguments** (`repo`, `name`, `version`, `architecture`):

* string, 1–256 characters;
* no `/`, `\`, NUL (`U+0000`) or any other C0 control character (`U+0001`–`U+001F`) or DEL (`U+007F`);
* not `.` or `..`, not blank, and no leading or trailing whitespace;
* must be valid UTF-8 (no unpaired surrogates).

Every segment is additionally percent-encoded with `urllib.parse.quote(segment, safe="")`, so even characters that are allowed (for example `+`, `?`, `#`, `%`, spaces or non-ASCII) stay inside their path segment on the wire: `com.example+tweak` becomes `com.example%2Btweak`.

**`query`** (`list_packages`): optional string of at most 512 characters without control characters. An omitted or empty `query` sends no `q` parameter. Values are encoded with `urllib.parse.urlencode`.

**`path`** (`publish_package`): string of 1–4096 characters without control characters. Absolute paths are used as given; relative paths are resolved against the first directory in `SYDIA_MCP_ALLOWED_PATHS`. The path is resolved with `os.path.realpath` and must lie inside one of the allowed roots, exist, and be a regular file. Size is limited by `SYDIA_MCP_MAX_UPLOAD_BYTES` (default 128 MiB).

**`price_cents`** (`set_product_price`): integer from 1 to 100000000 inclusive (minor currency units). Booleans, floats, strings and out-of-range values are rejected before any request is sent.

**`title` / `body`** (`send_push_notification`): required strings of 1–120 and 1–1000 characters respectively. Control characters other than newline (`U+000A`) and tab (`U+0009`) are rejected.

**`topic`** (`send_push_notification`): optional string of at most 128 characters matching `*` or `[A-Za-z0-9][A-Za-z0-9._-]*`. Omit it (or pass `*`) for a broadcast. Prefix wildcards such as `dev.*` are not accepted for admin notifications.

**`data`** (`send_push_notification`): optional JSON object of at most 4096 bytes when serialized as compact UTF-8 JSON. Omitted when not provided; an empty object `{}` is sent explicitly.

## `publish_package` request headers

| Header | Value |
| --- | --- |
| `Authorization` | `Bearer <SYDIA_ADMIN_TOKEN>` |
| `Accept` | `application/json` |
| `User-Agent` | `sydia-server-mcp/0.2.0` |
| `Content-Type` | `application/vnd.debian.binary-package` |
| `X-Sydia-SHA256` | lower-case hex SHA-256 of the exact uploaded bytes, computed locally |
| `Content-Length` | byte length of the file |

The upload timeout is `max(300, SYDIA_MCP_TIMEOUT)` seconds, so large packages survive slow links even when ordinary API calls use the shorter default.

All other API requests also send `Authorization`, `Accept: application/json` and `User-Agent: sydia-server-mcp/<version>`. `GET /healthz` deliberately sends no `Authorization` header.

### JSON request bodies

`set_product_price` sends `{"price_cents": <integer>}` and `send_push_notification` sends `{"topic"?: ..., "title": ..., "body": ..., "data"?: ...}`, both as compact JSON with `Content-Type: application/json` and an exact `Content-Length`. In `send_push_notification` the optional `topic` and `data` keys are omitted entirely when the caller did not provide them (an explicit `{}` for `data` is preserved).

## Results

Successful `tools/call`:

```json
{
  "content": [{ "type": "text", "text": "<pretty-printed JSON of structuredContent>" }],
  "structuredContent": { "...": "the sydia-server JSON object, unchanged" }
}
```

If sydia-server answers 2xx with a JSON value that is not an object (array, string, number, null), the call is reported as a tool error because `structuredContent` must be an object.

Tool-level failure (normal JSON-RPC result, not a protocol error):

```json
{ "content": [{ "type": "text", "text": "<clear reason>" }], "isError": true }
```

## Error mapping

| Condition | Text returned to the client |
| --- | --- |
| sydia-server JSON error `{"error":{"code":"unauthorized","message":"Missing or invalid credentials"}}`, HTTP 401 | `sydia-server error (401 unauthorized): Missing or invalid credentials` |
| Non-2xx without a usable JSON error body (for example an HTML 502 page) | `sydia-server error (502 bad_gateway): server returned HTTP 502 without a JSON error body` — the body is never included |
| 3xx redirect | `sydia-server error (302 found): redirects are not followed for security reasons` |
| 2xx with a non-JSON `Content-Type` (for example `text/html`) | `unexpected content type from sydia-server: expected application/json, got 'text/html' (HTTP 200); refusing to parse the body` |
| 2xx with `application/json` but invalid JSON / invalid UTF-8 | `sydia-server returned invalid JSON (HTTP 200): …` |
| Response body over 16 MiB | `response from sydia-server exceeded the 16777216 byte limit` |
| Timeout | `request to sydia-server timed out after 60s` |
| Connection refused, DNS failure, TLS failure | `could not reach sydia-server at https://…: …` |
| Missing environment variable | `SYDIA_SERVER_URL is not configured; set it to the base URL of sydia-server …` (or `SYDIA_ADMIN_TOKEN`, `SYDIA_MCP_ALLOWED_PATHS`) |
| Invalid environment variable value | `invalid SYDIA_SERVER_URL: …` (the tool layer reports the reason recorded at startup) |
| `publish_package` path outside allowlist / symlink escape | `path is outside the allowed roots configured by SYDIA_MCP_ALLOWED_PATHS: '…'` |
| `publish_package` path is a directory / special file | `path is a directory, not a .deb file: …` / `path is not a regular file: …` |
| `publish_package` file missing inside an allowed root | `package file not found: …` |
| `publish_package` file too large | `package file is too large: 134217729 bytes exceeds the limit of 134217728 bytes (SYDIA_MCP_MAX_UPLOAD_BYTES)` |
| Local read failure | `cannot read package file '…': Permission denied` |

Error messages are collapsed to one line, truncated (about 500 characters), stripped of control characters and redacted: if a server message (or an unexpected internal error) contains the configured token, the token is replaced with `[REDACTED]`.

### sydia-server error codes

`publish_package` passes through the server's codes verbatim, including:

| Status | Code | Meaning |
| --- | --- | --- |
| 400 | `invalid_package` | body is not a valid `.deb` or control file is malformed |
| 409 | `already_exists` | same name/version/architecture is already published |
| 413 | `payload_too_large` | package exceeds the server's own limit |
| 415 | `unsupported_media_type` | request body was not a Debian binary package |
| 422 | `checksum_mismatch` | `X-Sydia-SHA256` does not match the body |
| 422 | `unsupported_architecture` | architecture is not in the repository's allowed list |
| 404 | `not_found` | unknown repository, package or product (`get_package`, `delete_package`, `rebuild_repository`, store and push tools) |
| 404 | `commerce_disabled` | commerce is not enabled on the server (`list_store_products`, `set_product_price`, `remove_product_price`, `list_store_orders`, `send_push_notification`) |
| 400 | `invalid_request` | malformed JSON body or a rejected store/push value such as an out-of-range price, invalid notification text/topic or oversized `data` |
| 401 | `unauthorized` | missing or invalid bearer token |

## Protocol-level errors for tool calls

Invalid arguments never reach the handler and never trigger an HTTP request. They return JSON-RPC error `-32602`:

| Problem | Example message |
| --- | --- |
| Missing required argument | `Invalid params: arguments.repo: is required` |
| Wrong type | `Invalid params: arguments.query: expected a string` |
| Extra property | `Invalid params: arguments: unexpected property 'extra'` |
| Too long | `Invalid params: arguments.repo: must be at most 256 characters` |
| Slash / backslash / control character in a segment | `Invalid params: arguments.repo: must not contain '/', '\', NUL or control characters` |
| `.` or `..` segment | `Invalid params: arguments.repo: must not be '.' or '..'` |
| Out-of-range integer | `Invalid params: arguments.price_cents: must be at least 1` |
| Non-integer price (including booleans) | `Invalid params: arguments.price_cents: expected an integer` |
| Invalid push topic | `Invalid params: arguments.topic: must be '*' or start with an ASCII letter or digit followed only by ASCII letters, digits, '.', '_' or '-'` |
| Oversized push `data` | `Invalid params: arguments.data: must be at most 4096 bytes when serialized as JSON` |
| Unknown tool | `Invalid params: unknown tool 'no_such_tool'` |
| `arguments` not an object | `Invalid params: 'arguments' must be an object` |

## Agent workflow tips

1. `get_server_health` or `list_repositories` first to confirm connectivity and discover repository names.
2. `list_packages` with a `query` narrows large repositories; `get_package` gives the exact summary for a name/version/architecture triple.
3. Publishing is two steps: `publish_package` then `rebuild_repository`. Deleting is two steps: `delete_package` then `rebuild_repository`. Indexes are not regenerated implicitly.
4. `409 already_exists` means the exact release already exists; delete it first or bump the version. There is no overwrite flag.
5. Paid packages: `set_product_price` marks a package as paid with `{"price_cents": N}` and removes it from the public APT index; `remove_product_price` restores it. `list_store_products` shows configured products and `list_store_orders` shows customer orders. Both pricing calls rebuild the APT indexes server-side and return the resulting `indexes` list.
6. Push notifications: `send_push_notification` queues a message and returns its `seq`. Omit `topic` (or pass `"*"`) to broadcast; otherwise use a topic such as `dev.sydia.welcome`, optionally attaching a JSON object in `data`.
7. A missing `SYDIA_ADMIN_TOKEN` is reported per tool call as `isError: true`; the server stays alive so the client can still list tools and call `get_server_health`.
