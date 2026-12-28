# Tool reference

`sydia-server-mcp` exposes eight tools. Every tool takes exactly one `arguments` object (except the two that take none); `additionalProperties` is `false`, so unexpected keys are rejected. `tools/list` returns these schemas verbatim in `inputSchema`.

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

## Argument rules

**Segment arguments** (`repo`, `name`, `version`, `architecture`):

* string, 1–256 characters;
* no `/`, `\`, NUL (`U+0000`) or any other C0 control character (`U+0001`–`U+001F`) or DEL (`U+007F`);
* not `.` or `..`, not blank, and no leading or trailing whitespace;
* must be valid UTF-8 (no unpaired surrogates).

Every segment is additionally percent-encoded with `urllib.parse.quote(segment, safe="")`, so even characters that are allowed (for example `+`, `?`, `#`, `%`, spaces or non-ASCII) stay inside their path segment on the wire: `com.example+tweak` becomes `com.example%2Btweak`.

**`query`** (`list_packages`): optional string of at most 512 characters without control characters. An omitted or empty `query` sends no `q` parameter. Values are encoded with `urllib.parse.urlencode`.

**`path`** (`publish_package`): string of 1–4096 characters without control characters. Absolute paths are used as given; relative paths are resolved against the first directory in `SYDIA_MCP_ALLOWED_PATHS`. The path is resolved with `os.path.realpath` and must lie inside one of the allowed roots, exist, and be a regular file. Size is limited by `SYDIA_MCP_MAX_UPLOAD_BYTES` (default 128 MiB).

## `publish_package` request headers

| Header | Value |
| --- | --- |
| `Authorization` | `Bearer <SYDIA_ADMIN_TOKEN>` |
| `Accept` | `application/json` |
| `User-Agent` | `sydia-server-mcp/0.1.0` |
| `Content-Type` | `application/vnd.debian.binary-package` |
| `X-Sydia-SHA256` | lower-case hex SHA-256 of the exact uploaded bytes, computed locally |
| `Content-Length` | byte length of the file |

The upload timeout is `max(300, SYDIA_MCP_TIMEOUT)` seconds, so large packages survive slow links even when ordinary API calls use the shorter default.

All other API requests also send `Authorization`, `Accept: application/json` and `User-Agent: sydia-server-mcp/<version>`. `GET /healthz` deliberately sends no `Authorization` header.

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
| 404 | `not_found` | unknown repository or package (`get_package`, `delete_package`, `rebuild_repository`) |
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
| Unknown tool | `Invalid params: unknown tool 'no_such_tool'` |
| `arguments` not an object | `Invalid params: 'arguments' must be an object` |

## Agent workflow tips

1. `get_server_health` or `list_repositories` first to confirm connectivity and discover repository names.
2. `list_packages` with a `query` narrows large repositories; `get_package` gives the exact summary for a name/version/architecture triple.
3. Publishing is two steps: `publish_package` then `rebuild_repository`. Deleting is two steps: `delete_package` then `rebuild_repository`. Indexes are not regenerated implicitly.
4. `409 already_exists` means the exact release already exists; delete it first or bump the version. There is no overwrite flag.
5. A missing `SYDIA_ADMIN_TOKEN` is reported per tool call as `isError: true`; the server stays alive so the client can still list tools and call `get_server_health`.
