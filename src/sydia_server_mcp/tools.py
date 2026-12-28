"""Tool catalogue, handlers and MCP tool-result formatting.

Each tool maps a validated argument object to one sydia-server API call. The
handlers raise :class:`~sydia_server_mcp.errors.SydiaError` subclasses (or
:class:`ToolError` directly) for operational failures, which
:func:`execute_tool` converts into an MCP tool result with ``isError: true``.
Argument validation happens earlier, in the protocol layer, and produces
JSON-RPC ``-32602`` errors instead.
"""

from __future__ import annotations

import hashlib
import os
import stat
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field
from typing import Any

from .config import Config
from .errors import (
    ApiError,
    ResponseError,
    ToolError,
    TransportError,
    sanitize_text,
)
from .httpclient import SydiaClient
from .jsonutil import strict_json_dumps
from .validation import (
    CONTROL_FREE_OPTIONAL_PATTERN,
    CONTROL_FREE_PATTERN,
    MAX_SEGMENT_LENGTH,
    PUSH_TEXT_PATTERN,
    SEGMENT_PATTERN,
    TOPIC_PATTERN,
)

__all__ = [
    "MAX_PATH_LENGTH",
    "MAX_PRICE_CENTS",
    "MAX_PUSH_BODY_LENGTH",
    "MAX_PUSH_DATA_BYTES",
    "MAX_PUSH_TITLE_LENGTH",
    "MAX_PUSH_TOPIC_LENGTH",
    "MAX_QUERY_LENGTH",
    "MIN_PRICE_CENTS",
    "TOOLS",
    "TOOLS_BY_NAME",
    "Tool",
    "ToolContext",
    "execute_tool",
    "resolve_package_path",
    "tool_error_result",
]

#: Longest accepted local path for ``publish_package`` (characters).
MAX_PATH_LENGTH = 4096
#: Longest accepted ``list_packages`` search query (characters).
MAX_QUERY_LENGTH = 512
#: Valid inclusive ``price_cents`` range for ``set_product_price``.
MIN_PRICE_CENTS = 1
MAX_PRICE_CENTS = 100_000_000
#: Maximum push notification field lengths and serialized data size.
MAX_PUSH_TITLE_LENGTH = 120
MAX_PUSH_BODY_LENGTH = 1000
MAX_PUSH_TOPIC_LENGTH = 128
MAX_PUSH_DATA_BYTES = 4096


# ---------------------------------------------------------------- context
@dataclass
class ToolContext:
    """Everything a handler needs: the configuration and a client factory."""

    config: Config
    client_factory: Callable[[Config], SydiaClient] = SydiaClient

    def client(self) -> SydiaClient:
        return self.client_factory(self.config)


@dataclass(frozen=True)
class Tool:
    """One MCP tool: name, description, JSON Schema and handler."""

    name: str
    description: str
    input_schema: dict[str, Any]
    handler: Callable[[ToolContext, dict[str, Any]], dict[str, Any]]
    segment_fields: tuple[str, ...] = field(default_factory=tuple)
    json_object_byte_limits: tuple[tuple[str, int], ...] = field(default_factory=tuple)

    def to_mcp(self) -> dict[str, Any]:
        """The ``tools/list`` entry for this tool."""
        return {
            "name": self.name,
            "description": self.description,
            "inputSchema": self.input_schema,
        }


# ---------------------------------------------------------------- schemas
def _segment_schema(description: str) -> dict[str, Any]:
    return {
        "type": "string",
        "minLength": 1,
        "maxLength": MAX_SEGMENT_LENGTH,
        "pattern": SEGMENT_PATTERN,
        "description": description,
    }


_REPO_SCHEMA = _segment_schema("Repository name as returned by list_repositories (e.g. 'stable').")
_NAME_SCHEMA = _segment_schema("Package name, e.g. 'com.example.tweak'.")
_VERSION_SCHEMA = _segment_schema("Package version, e.g. '1.0.0'.")
_ARCH_SCHEMA = _segment_schema("Package architecture, e.g. 'iphoneos-arm64'.")
_PRICE_CENTS_SCHEMA = {
    "type": "integer",
    "minimum": MIN_PRICE_CENTS,
    "maximum": MAX_PRICE_CENTS,
    "description": (
        "Price in minor currency units (for example cents); an integer from "
        f"{MIN_PRICE_CENTS} to {MAX_PRICE_CENTS} inclusive."
    ),
}
_PUSH_TITLE_SCHEMA = {
    "type": "string",
    "minLength": 1,
    "maxLength": MAX_PUSH_TITLE_LENGTH,
    "pattern": PUSH_TEXT_PATTERN,
    "description": (
        f"Notification title, 1-{MAX_PUSH_TITLE_LENGTH} characters, no control "
        "characters other than newline or tab."
    ),
}
_PUSH_BODY_SCHEMA = {
    "type": "string",
    "minLength": 1,
    "maxLength": MAX_PUSH_BODY_LENGTH,
    "pattern": PUSH_TEXT_PATTERN,
    "description": (
        f"Notification body, 1-{MAX_PUSH_BODY_LENGTH} characters, no control "
        "characters other than newline or tab."
    ),
}
_PUSH_TOPIC_SCHEMA = {
    "type": "string",
    "minLength": 1,
    "maxLength": MAX_PUSH_TOPIC_LENGTH,
    "pattern": TOPIC_PATTERN,
    "description": (
        "Optional push topic: '*' for a broadcast, or an ASCII letter or digit "
        "followed by ASCII letters, digits, '.', '_' or '-' (at most "
        f"{MAX_PUSH_TOPIC_LENGTH} characters). Omit for a broadcast."
    ),
}
_PUSH_DATA_SCHEMA = {
    "type": "object",
    "description": (
        "Optional JSON object attached to the notification; at most "
        f"{MAX_PUSH_DATA_BYTES} bytes when serialized as compact UTF-8 JSON."
    ),
}


def _schema(properties: dict[str, Any], required: list[str] | None = None) -> dict[str, Any]:
    return {
        "type": "object",
        "properties": properties,
        "required": required if required is not None else list(properties),
        "additionalProperties": False,
    }


# ---------------------------------------------------------------- config gates
def _require_url(config: Config) -> None:
    if config.base_url:
        return
    raise ToolError(
        config.url_error
        or "SYDIA_SERVER_URL is not configured; set it to the base URL of sydia-server"
    )


def _require_token(config: Config) -> None:
    if config.admin_token:
        return
    raise ToolError(
        config.token_error
        or "SYDIA_ADMIN_TOKEN is not configured; set it to the sydia-server admin bearer token"
    )


def _require_limits(config: Config) -> None:
    if config.limits_error:
        raise ToolError(config.limits_error)


def _require_paths(config: Config) -> None:
    if config.paths_error:
        raise ToolError(config.paths_error)
    if not config.allowed_paths:
        raise ToolError(
            "SYDIA_MCP_ALLOWED_PATHS did not yield any directory; refusing to read local files"
        )


# ---------------------------------------------------------------- file access
def _is_within(root: str, target: str) -> bool:
    """True if ``target`` is ``root`` or lies underneath it (both real paths)."""
    try:
        return os.path.commonpath([root, target]) == root
    except ValueError:
        return False


def resolve_package_path(raw_path: str, allowed_paths: Sequence[str]) -> str:
    """Resolve and authorise a local ``.deb`` path for ``publish_package``.

    * Relative paths are resolved against the first allowed root.
    * ``os.path.realpath`` is applied before the containment check, so a
      symlink inside an allowed root that points outside is rejected.
    * Containment is checked before existence, so the tool does not reveal
      whether files outside the allowlist exist.

    Returns the resolved real path, or raises :class:`ToolError`.
    """
    if os.path.isabs(raw_path):
        candidate = raw_path
    else:
        candidate = os.path.join(allowed_paths[0], raw_path)
    try:
        resolved = os.path.realpath(candidate)
    except (OSError, ValueError) as exc:
        raise ToolError(f"cannot resolve package path: {sanitize_text(str(exc), limit=200)}") from None

    if not any(_is_within(root, resolved) for root in allowed_paths):
        raise ToolError(
            "path is outside the allowed roots configured by SYDIA_MCP_ALLOWED_PATHS: "
            f"{sanitize_text(raw_path, limit=200)!r}"
        )

    try:
        info = os.stat(resolved)
    except FileNotFoundError:
        raise ToolError(f"package file not found: {sanitize_text(raw_path, limit=200)}") from None
    except OSError as exc:
        reason = sanitize_text(exc.strerror or str(exc), limit=200)
        raise ToolError(f"cannot access package file {sanitize_text(raw_path, limit=200)!r}: {reason}") from None

    if stat.S_ISDIR(info.st_mode):
        raise ToolError(
            f"path is a directory, not a .deb file: {sanitize_text(raw_path, limit=200)}"
        )
    if not stat.S_ISREG(info.st_mode):
        raise ToolError(
            f"path is not a regular file: {sanitize_text(raw_path, limit=200)}"
        )
    return resolved


def _read_package_bytes(resolved: str, raw_path: str, max_bytes: int) -> bytes:
    shown = sanitize_text(raw_path, limit=200)
    try:
        size = os.stat(resolved).st_size
    except OSError as exc:
        reason = sanitize_text(exc.strerror or str(exc), limit=200)
        raise ToolError(f"cannot access package file {shown!r}: {reason}") from None
    if size > max_bytes:
        raise ToolError(
            f"package file is too large: {size} bytes exceeds the limit of {max_bytes} bytes "
            "(SYDIA_MCP_MAX_UPLOAD_BYTES)"
        )
    try:
        with open(resolved, "rb") as handle:
            # Read one byte past the limit so a file that grows after stat()
            # is still rejected instead of being streamed unbounded.
            data = handle.read(max_bytes + 1)
    except OSError as exc:
        reason = sanitize_text(exc.strerror or str(exc), limit=200)
        raise ToolError(f"cannot read package file {shown!r}: {reason}") from None
    if len(data) > max_bytes:
        raise ToolError(
            "package file is too large: it grew past the limit of "
            f"{max_bytes} bytes (SYDIA_MCP_MAX_UPLOAD_BYTES) while being read"
        )
    return data


# ---------------------------------------------------------------- handlers
def _get_server_health(ctx: ToolContext, arguments: dict[str, Any]) -> dict[str, Any]:
    _require_url(ctx.config)
    _require_limits(ctx.config)
    return ctx.client().health()


def _list_repositories(ctx: ToolContext, arguments: dict[str, Any]) -> dict[str, Any]:
    _require_url(ctx.config)
    _require_limits(ctx.config)
    _require_token(ctx.config)
    return ctx.client().list_repositories()


def _get_repository(ctx: ToolContext, arguments: dict[str, Any]) -> dict[str, Any]:
    _require_url(ctx.config)
    _require_limits(ctx.config)
    _require_token(ctx.config)
    return ctx.client().get_repository(arguments["repo"])


def _list_packages(ctx: ToolContext, arguments: dict[str, Any]) -> dict[str, Any]:
    _require_url(ctx.config)
    _require_limits(ctx.config)
    _require_token(ctx.config)
    query = arguments.get("query")
    return ctx.client().list_packages(arguments["repo"], query if query else None)


def _get_package(ctx: ToolContext, arguments: dict[str, Any]) -> dict[str, Any]:
    _require_url(ctx.config)
    _require_limits(ctx.config)
    _require_token(ctx.config)
    return ctx.client().get_package(
        arguments["repo"],
        arguments["name"],
        arguments["version"],
        arguments["architecture"],
    )


def _publish_package(ctx: ToolContext, arguments: dict[str, Any]) -> dict[str, Any]:
    config = ctx.config
    _require_url(config)
    _require_limits(config)
    _require_token(config)
    _require_paths(config)
    raw_path: str = arguments["path"]
    resolved = resolve_package_path(raw_path, config.allowed_paths)
    data = _read_package_bytes(resolved, raw_path, config.max_upload_bytes)
    digest = hashlib.sha256(data).hexdigest()
    return ctx.client().publish_package(arguments["repo"], data, digest)


def _delete_package(ctx: ToolContext, arguments: dict[str, Any]) -> dict[str, Any]:
    _require_url(ctx.config)
    _require_limits(ctx.config)
    _require_token(ctx.config)
    return ctx.client().delete_package(
        arguments["repo"],
        arguments["name"],
        arguments["version"],
        arguments["architecture"],
    )


def _rebuild_repository(ctx: ToolContext, arguments: dict[str, Any]) -> dict[str, Any]:
    _require_url(ctx.config)
    _require_limits(ctx.config)
    _require_token(ctx.config)
    return ctx.client().rebuild_repository(arguments["repo"])


def _list_store_products(ctx: ToolContext, arguments: dict[str, Any]) -> dict[str, Any]:
    _require_url(ctx.config)
    _require_limits(ctx.config)
    _require_token(ctx.config)
    return ctx.client().list_store_products(arguments["repo"])


def _set_product_price(ctx: ToolContext, arguments: dict[str, Any]) -> dict[str, Any]:
    _require_url(ctx.config)
    _require_limits(ctx.config)
    _require_token(ctx.config)
    return ctx.client().set_product_price(
        arguments["repo"],
        arguments["name"],
        arguments["price_cents"],
    )


def _remove_product_price(ctx: ToolContext, arguments: dict[str, Any]) -> dict[str, Any]:
    _require_url(ctx.config)
    _require_limits(ctx.config)
    _require_token(ctx.config)
    return ctx.client().remove_product_price(
        arguments["repo"],
        arguments["name"],
    )


def _list_store_orders(ctx: ToolContext, arguments: dict[str, Any]) -> dict[str, Any]:
    _require_url(ctx.config)
    _require_limits(ctx.config)
    _require_token(ctx.config)
    return ctx.client().list_store_orders(arguments["repo"])


def _send_push_notification(ctx: ToolContext, arguments: dict[str, Any]) -> dict[str, Any]:
    _require_url(ctx.config)
    _require_limits(ctx.config)
    _require_token(ctx.config)
    return ctx.client().send_push_notification(
        arguments["repo"],
        arguments["title"],
        arguments["body"],
        topic=arguments.get("topic"),
        data=arguments.get("data"),
    )


# ---------------------------------------------------------------- catalogue
TOOLS: tuple[Tool, ...] = (
    Tool(
        name="get_server_health",
        description=(
            "Check that the configured sydia-server is reachable and healthy "
            "(GET /healthz). Does not require an admin token. Returns the server's "
            "status, name and version."
        ),
        input_schema=_schema({}),
        handler=_get_server_health,
    ),
    Tool(
        name="list_repositories",
        description=(
            "List every APT repository hosted by sydia-server, including each "
            "repository's origin, label, description, components, suites, "
            "architectures and package count."
        ),
        input_schema=_schema({}),
        handler=_list_repositories,
    ),
    Tool(
        name="get_repository",
        description=(
            "Fetch metadata for one repository (origin, label, description, "
            "components, suites, architectures, package count). Use "
            "list_repositories to discover valid repository names."
        ),
        input_schema=_schema({"repo": _REPO_SCHEMA}),
        handler=_get_repository,
        segment_fields=("repo",),
    ),
    Tool(
        name="list_packages",
        description=(
            "List the packages in a repository, optionally filtered by a search "
            "query (the server matches 'query' against package metadata). Each "
            "entry includes name, version, architecture, section, description, "
            "maintainer, sha256, size, installed_size, filename and depends."
        ),
        input_schema=_schema(
            {
                "repo": _REPO_SCHEMA,
                "query": {
                    "type": "string",
                    "maxLength": MAX_QUERY_LENGTH,
                    "pattern": CONTROL_FREE_OPTIONAL_PATTERN,
                    "description": (
                        "Optional search text passed as the 'q' query parameter "
                        f"(at most {MAX_QUERY_LENGTH} characters, no control characters)."
                    ),
                },
            },
            required=["repo"],
        ),
        handler=_list_packages,
        segment_fields=("repo",),
    ),
    Tool(
        name="get_package",
        description=(
            "Fetch the summary of one exact package release in a repository. "
            "Returns an error if the package is absent."
        ),
        input_schema=_schema(
            {
                "repo": _REPO_SCHEMA,
                "name": _NAME_SCHEMA,
                "version": _VERSION_SCHEMA,
                "architecture": _ARCH_SCHEMA,
            }
        ),
        handler=_get_package,
        segment_fields=("repo", "name", "version", "architecture"),
    ),
    Tool(
        name="publish_package",
        description=(
            "Upload a local .deb file into a repository (PUT "
            "/api/v1/repos/{repo}/packages). 'path' must be an absolute path, or "
            "a path relative to the first allowed root, that resolves to a "
            "regular file inside SYDIA_MCP_ALLOWED_PATHS and is no larger than "
            "SYDIA_MCP_MAX_UPLOAD_BYTES. The SHA-256 checksum is computed "
            "locally and sent as X-Sydia-SHA256. sydia-server parses the "
            "control file and rejects duplicates (409 already_exists) or "
            "invalid packages. Call rebuild_repository afterwards to refresh "
            "the APT indexes."
        ),
        input_schema=_schema(
            {
                "repo": _REPO_SCHEMA,
                "path": {
                    "type": "string",
                    "minLength": 1,
                    "maxLength": MAX_PATH_LENGTH,
                    "pattern": CONTROL_FREE_PATTERN,
                    "description": (
                        "Path to the .deb file: absolute, or relative to the first "
                        "directory in SYDIA_MCP_ALLOWED_PATHS. Must resolve (after "
                        "symlinks) to a regular file inside an allowed directory."
                    ),
                },
            }
        ),
        handler=_publish_package,
        segment_fields=("repo",),
    ),
    Tool(
        name="delete_package",
        description=(
            "Delete one exact package release from a repository (DELETE "
            "/api/v1/repos/{repo}/packages/{name}/{version}/{architecture}). "
            "Call rebuild_repository afterwards to refresh the APT indexes."
        ),
        input_schema=_schema(
            {
                "repo": _REPO_SCHEMA,
                "name": _NAME_SCHEMA,
                "version": _VERSION_SCHEMA,
                "architecture": _ARCH_SCHEMA,
            }
        ),
        handler=_delete_package,
        segment_fields=("repo", "name", "version", "architecture"),
    ),
    Tool(
        name="rebuild_repository",
        description=(
            "Regenerate the APT repository indexes (Packages, Release, ...) for "
            "a repository after packages have been published or deleted. Returns "
            "the repository name, the package count and the index files written."
        ),
        input_schema=_schema({"repo": _REPO_SCHEMA}),
        handler=_rebuild_repository,
        segment_fields=("repo",),
    ),
    Tool(
        name="list_store_products",
        description=(
            "List the paid products configured for one repository's store (GET "
            "/api/v1/repos/{repo}/store/products). Each product includes repo, "
            "name, price_cents, currency and timestamps. Requires commerce to "
            "be enabled on sydia-server."
        ),
        input_schema=_schema({"repo": _REPO_SCHEMA}),
        handler=_list_store_products,
        segment_fields=("repo",),
    ),
    Tool(
        name="set_product_price",
        description=(
            "Mark a package as paid or update its price in a repository's store "
            "(PUT /api/v1/repos/{repo}/store/products/{name}) with JSON body "
            "{\"price_cents\": <integer>}. price_cents must be an integer from 1 "
            "to 100000000 inclusive. sydia-server stores the price, removes the "
            "package from the public repository and rebuilds the APT indexes; "
            "returns {product, indexes}."
        ),
        input_schema=_schema(
            {
                "repo": _REPO_SCHEMA,
                "name": _NAME_SCHEMA,
                "price_cents": _PRICE_CENTS_SCHEMA,
            }
        ),
        handler=_set_product_price,
        segment_fields=("repo", "name"),
    ),
    Tool(
        name="remove_product_price",
        description=(
            "Remove a package's price from a repository's store (DELETE "
            "/api/v1/repos/{repo}/store/products/{name}) and rebuild the APT "
            "indexes so the package returns to the public repository. Returns "
            "{deleted: true, indexes}."
        ),
        input_schema=_schema({"repo": _REPO_SCHEMA, "name": _NAME_SCHEMA}),
        handler=_remove_product_price,
        segment_fields=("repo", "name"),
    ),
    Tool(
        name="list_store_orders",
        description=(
            "List all customer orders for one repository's store (GET "
            "/api/v1/repos/{repo}/store/orders). Each order includes id, "
            "account_id, repo, product, amount_cents, currency, status, "
            "created_at, paid_at, provider_txn_id and simulated. Requires "
            "commerce to be enabled on sydia-server."
        ),
        input_schema=_schema({"repo": _REPO_SCHEMA}),
        handler=_list_store_orders,
        segment_fields=("repo",),
    ),
    Tool(
        name="send_push_notification",
        description=(
            "Queue a push notification for a repository (POST "
            "/api/v1/repos/{repo}/push/notifications) and return 201 "
            "{message: {seq, ...}}. title is 1-120 characters and body is "
            "1-1000 characters. The optional topic is '*' (broadcast) or an "
            "ASCII letter/digit followed by ASCII letters, digits, '.', '_' or "
            "'-' (at most 128 characters); omit it for a broadcast. The "
            "optional data value must be a JSON object of at most 4096 bytes "
            "when serialized."
        ),
        input_schema=_schema(
            {
                "repo": _REPO_SCHEMA,
                "title": _PUSH_TITLE_SCHEMA,
                "body": _PUSH_BODY_SCHEMA,
                "topic": _PUSH_TOPIC_SCHEMA,
                "data": _PUSH_DATA_SCHEMA,
            },
            required=["repo", "title", "body"],
        ),
        handler=_send_push_notification,
        segment_fields=("repo",),
        json_object_byte_limits=(("data", MAX_PUSH_DATA_BYTES),),
    ),
)

TOOLS_BY_NAME: dict[str, Tool] = {tool.name: tool for tool in TOOLS}


# ---------------------------------------------------------------- results
def tool_error_result(message: str) -> dict[str, Any]:
    """Build a ``tools/call`` result describing a tool-level failure."""
    return {
        "content": [{"type": "text", "text": message}],
        "isError": True,
    }


def tool_success_result(payload: dict[str, Any]) -> dict[str, Any]:
    """Build a ``tools/call`` result for a successful call."""
    return {
        "content": [{"type": "text", "text": strict_json_dumps(payload, indent=2)}],
        "structuredContent": payload,
    }


def execute_tool(ctx: ToolContext, tool: Tool, arguments: dict[str, Any]) -> dict[str, Any]:
    """Run ``tool`` and return an MCP ``tools/call`` result (never raises).

    Operational errors become ``isError`` results. Unexpected exceptions are
    deliberately not caught here: the protocol layer logs their traceback to
    stderr and converts them into a generic ``isError`` result as well, so a
    bug can never take the stdio loop down.
    """
    try:
        payload = tool.handler(ctx, arguments)
    except (ToolError, ApiError, TransportError, ResponseError) as exc:
        return tool_error_result(str(exc))
    except OSError as exc:
        reason = sanitize_text(exc.strerror or str(exc), limit=300)
        return tool_error_result(f"local I/O error: {reason}")
    if not isinstance(payload, dict):
        return tool_error_result(
            "sydia-server returned an unexpected JSON value (expected an object)"
        )
    return tool_success_result(payload)
