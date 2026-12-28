# Security Policy

## Supported versions

| Version | Supported |
| --- | --- |
| 0.1.x | Yes (current release line) |

## Reporting a vulnerability

Please **do not** open a public issue for security problems. Report them privately through GitHub's security advisories for this repository:

<https://github.com/stev3fvcks/sydia-server-mcp/security/advisories/new>

Include:

* the version (`sydia-server-mcp --version`) and Python version;
* the MCP client and how the server was launched;
* a minimal reproduction (environment values redacted — never send a real `SYDIA_ADMIN_TOKEN`);
* the impact you believe it has.

You can expect an acknowledgement within a few days. Please give the maintainer a reasonable window to release a fix before public disclosure. Issues in `sydia-server` itself belong in the [sydia-server advisories](https://github.com/stev3fvcks/sydia-server/security/advisories/new).

## Security model

`sydia-server-mcp` is a local stdio process launched and supervised by an MCP client (an agent host). It acts with the privileges of its operator: whatever `SYDIA_ADMIN_TOKEN` can do on the configured `sydia-server`, the tools can do. The agent using the tools is **trusted to the extent of that token**; the controls below limit accidental and adversarial damage from malformed arguments, a hostile or compromised server, or a confused agent.

### Token handling

* `SYDIA_ADMIN_TOKEN` is read once from the environment at startup. It is never read from a file, a command-line argument, or the network.
* It is sent only as `Authorization: Bearer <token>` on requests to the configured `SYDIA_SERVER_URL` origin.
* `GET /healthz` is sent **without** an `Authorization` header.
* Tokens containing whitespace, control characters or non-ASCII characters are rejected at startup (header-injection defence).
* The token is never logged, never included in error text and never returned to the client. Remote error messages and unexpected internal error details are passed through a redactor that replaces the configured token with `[REDACTED]` before they become tool results.
* Redirect responses (3xx) are **not followed**, so the token cannot be forwarded to another origin. The HTTP client is built on `http.client` directly and ignores proxy environment variables (`HTTP_PROXY`, `HTTPS_PROXY`, …), so there is no proxy hop that could see the token.
* Error responses from `sydia-server` contribute only their JSON `code` and `message` fields (sanitised, single-line, bounded) to the client-visible error. Headers, response bodies of non-JSON errors, and HTML pages are never echoed.

### Transport and URL guards

* `SYDIA_SERVER_URL` must be `http` or `https`; userinfo (`user:pass@`), query strings, fragments, dot segments and empty path segments are rejected.
* Plain `http` is accepted only for loopback hosts (`localhost`, `127.0.0.1`, `::1`). Any other host requires `https`, unless the operator explicitly sets `SYDIA_ALLOW_INSECURE_HTTP=1` (which permits the bearer token to travel in cleartext — use only on trusted networks or via a tunnel).
* Hostnames such as `localhost.evil.example` or `127.0.0.1.evil.example` are not loopback and are rejected for plain `http`.
* TLS certificate verification uses Python's default context (`ssl.create_default_context()`): system trust store, hostname checking enabled.

### Local file access (`publish_package`)

* Reads are confined to `SYDIA_MCP_ALLOWED_PATHS`, a colon-separated list of absolute directories (default: the current working directory when the server starts). Relative or empty entries are rejected at startup.
* The candidate path is resolved with `os.path.realpath` **before** the allowlist check, so a symlink inside an allowed root that points outside is rejected. Directories, FIFOs, sockets and device nodes are rejected; only regular files are read.
* Containment uses `os.path.commonpath`, so sibling directories that merely share a name prefix (e.g. `/srv/debs-evil` vs `/srv/debs`) do not match.
* The allowlist is checked **before** existence, so the tool does not act as a file-existence oracle outside the allowed roots.
* Upload size is capped by `SYDIA_MCP_MAX_UPLOAD_BYTES` (default 128 MiB). The size is checked with `stat` and again by reading at most `limit + 1` bytes, so a file that grows during the read is still rejected.
* Set `SYDIA_MCP_ALLOWED_PATHS` to the narrowest directory tree that holds your build output. Do not point it at `$HOME` or `/`.

### Resource bounds

| Bound | Limit | Where |
| --- | --- | --- |
| Inbound JSON-RPC line | 8 MiB (`MAX_MESSAGE_BYTES`) | `protocol.LineReader` — longer lines are discarded up to the newline and answered with `-32700`; the reader never buffers more than the limit plus one chunk |
| HTTP response body | 16 MiB | `httpclient.SydiaClient` — read with a hard cap; oversize bodies are an error |
| Uploaded `.deb` | `SYDIA_MCP_MAX_UPLOAD_BYTES`, default 128 MiB | `tools._read_package_bytes` |
| Request timeout | `SYDIA_MCP_TIMEOUT`, default 60 s; uploads `max(300, timeout)` | `httpclient.SydiaClient` |
| Argument string lengths | segments 256, query 512, path 4096, push title 120, push body 1000, topic 128 characters | JSON Schema in `tools.py` |
| Push notification `data` | 4096 bytes serialized compact UTF-8 JSON | `validation.validate_arguments` |
| Error message length | ~500 characters, single line | `errors.sanitize_text` |

### Input validation and injection

* Tool arguments are checked against each tool's JSON Schema by a hand-written validator (types, required fields, `additionalProperties: false`, length limits, anchored patterns, integer bounds) plus semantic segment rules (no `.`/`..`, not blank, no surrounding whitespace) and JSON object size limits for push `data`.
* Rejected arguments produce a JSON-RPC `-32602` error before any file or network access.
* URL path segments are built with `urllib.parse.quote(segment, safe="")`; query values with `urllib.parse.urlencode`. No value is ever interpolated into a URL, header, or shell unquoted. The server does not invoke a shell or any subprocess.
* JSON is parsed strictly: `NaN`, `Infinity`, `-Infinity`, out-of-range floats and invalid UTF-8 are rejected.
* Output is serialised with `ensure_ascii=True`, so lone surrogates from a remote payload cannot break stdout encoding.

### Response handling

* Successful (2xx) responses must have a media type starting with `application/json`. HTML error pages, captive portals and `application/problem+json` are reported as errors and never parsed.
* If a 2xx JSON response is not an object, the tool call fails with `isError: true` (MCP `structuredContent` must be an object).
* Error text from the server is collapsed to one line, truncated and redacted; code and message are length-limited.

### What this server does not do

* It does not authenticate or authorise users; `sydia-server` validates the bearer token and enforces its own policies (allowed architectures, size limits, …).
* It does not serve package files or indexes; that is `sydia-server`'s HTTP surface.
* It does not retry, follow redirects, cache responses, or persist any state to disk.
* It does not verify the contents of a `.deb`; validation happens on `sydia-server` (and the server's checksum check is what ties the uploaded bytes to `X-Sydia-SHA256`).

## Operator checklist

- [ ] Use `https://` for any non-loopback `sydia-server`, or reach a loopback-bound server through an SSH tunnel or local proxy.
- [ ] Keep `SYDIA_ADMIN_TOKEN` in the MCP client's environment block or your shell environment (opencode: `{env:SYDIA_ADMIN_TOKEN}`), not in a committed file.
- [ ] Use a dedicated admin token per deployment and rotate it if a config file or log might have exposed it.
- [ ] Restrict `SYDIA_MCP_ALLOWED_PATHS` to the directories that actually contain build outputs.
- [ ] Keep `SYDIA_MCP_MAX_UPLOAD_BYTES` at or below the limit you are willing to buffer in memory.
- [ ] Leave `SYDIA_ALLOW_INSECURE_HTTP` unset unless you truly need cleartext HTTP to a non-loopback host.
- [ ] Run the MCP server as an unprivileged user; it needs only read access to the `.deb` files you publish.
