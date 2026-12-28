"""Minimal HTTP client for the sydia-server REST API.

Built directly on :mod:`http.client` rather than :mod:`urllib.request` so
that there is no redirect handling, no proxy discovery and no cookie jar to
disable: a request goes to the configured origin and nowhere else.

Security properties:

* the bearer token is only attached when ``auth=True``; ``/healthz`` never
  receives it;
* redirects (3xx) are never followed: they are reported as errors, so a
  misconfigured or malicious server cannot bounce the token to another
  origin;
* response bodies are read with a hard cap (16 MiB by default);
* successful responses must be ``application/json`` (HTML error pages and
  captive portals are reported, never parsed);
* error text is sanitised and the token is redacted before it leaves this
  module.
"""

from __future__ import annotations

import http.client
import socket
import ssl
from dataclasses import dataclass
from typing import Any
from urllib.parse import quote, urlencode, urlsplit

from . import __version__
from .config import Config
from .errors import (
    ApiError,
    ResponseError,
    ToolError,
    TransportError,
    sanitize_text,
    status_phrase,
)
from .jsonutil import strict_json_dumps, strict_json_loads

__all__ = [
    "MAX_RESPONSE_BYTES",
    "USER_AGENT",
    "SydiaClient",
]

#: Hard cap on how much of a response body is ever buffered (16 MiB).
MAX_RESPONSE_BYTES = 16 * 1024 * 1024

USER_AGENT = f"sydia-server-mcp/{__version__}"

JSON_CONTENT_TYPE = "application/json"
DEB_CONTENT_TYPE = "application/vnd.debian.binary-package"


def _encode_segment(value: str) -> str:
    """Percent-encode one URL path segment (``/`` becomes ``%2F``, etc.)."""
    return quote(value, safe="")


@dataclass(frozen=True)
class _RawResponse:
    status: int
    reason: str
    content_type: str
    body: bytes

    @property
    def media_type(self) -> str:
        """The lower-cased media type without parameters."""
        return self.content_type.split(";", 1)[0].strip().lower()


class SydiaClient:
    """Synchronous client for one configured sydia-server origin.

    One instance performs one request at a time and is cheap to construct;
    the tool layer builds one per call from the current :class:`Config`.
    """

    def __init__(self, config: Config, *, max_response_bytes: int = MAX_RESPONSE_BYTES) -> None:
        if not config.base_url:
            raise ToolError("SYDIA_SERVER_URL is not configured")
        parts = urlsplit(config.base_url)
        if parts.scheme not in ("http", "https") or not parts.hostname:
            # Config normalisation already guarantees this; guard anyway.
            raise ToolError("SYDIA_SERVER_URL is not a usable http(s) URL")
        self._config = config
        self._scheme = parts.scheme
        self._host = parts.hostname
        self._port = parts.port
        self._base_path = parts.path.rstrip("/")
        self._max_response_bytes = max_response_bytes

    # ------------------------------------------------------------------ HTTP
    def _new_connection(self, timeout: float) -> http.client.HTTPConnection:
        if self._scheme == "https":
            context = ssl.create_default_context()
            return http.client.HTTPSConnection(self._host, self._port, timeout=timeout, context=context)
        return http.client.HTTPConnection(self._host, self._port, timeout=timeout)

    def _target(self, path: str, query: dict[str, str] | None) -> str:
        if not path.startswith("/"):
            raise ValueError("request path must start with '/'")
        target = f"{self._base_path}{path}"
        if query:
            target = f"{target}?{urlencode(query)}"
        return target

    def _send(
        self,
        method: str,
        path: str,
        *,
        query: dict[str, str] | None = None,
        body: bytes | None = None,
        extra_headers: dict[str, str] | None = None,
        auth: bool = True,
        timeout: float | None = None,
    ) -> _RawResponse:
        effective_timeout = self._config.timeout if timeout is None else timeout
        headers: dict[str, str] = {
            "Accept": JSON_CONTENT_TYPE,
            "User-Agent": USER_AGENT,
            "Connection": "close",
        }
        if auth:
            token = self._config.admin_token
            if not token:
                raise ToolError("SYDIA_ADMIN_TOKEN is not configured")
            headers["Authorization"] = f"Bearer {token}"
        if extra_headers:
            headers.update(extra_headers)

        target = self._target(path, query)
        connection = self._new_connection(effective_timeout)
        try:
            connection.request(method, target, body=body, headers=headers)
            response = connection.getresponse()
            status = response.status
            reason = response.reason or ""
            content_type = response.getheader("Content-Type", "") or ""
            # Read at most one byte past the limit so oversize is detectable
            # without ever buffering the whole body.
            data = response.read(self._max_response_bytes + 1)
            if len(data) > self._max_response_bytes:
                raise ResponseError(
                    "response from sydia-server exceeded the "
                    f"{self._max_response_bytes} byte limit"
                )
            return _RawResponse(status=status, reason=reason, content_type=content_type, body=data)
        except (ToolError, ResponseError, TransportError):
            raise
        except (socket.timeout, TimeoutError):
            raise TransportError(
                f"request to sydia-server timed out after {effective_timeout:g}s"
            ) from None
        except ssl.SSLError as exc:
            raise TransportError(
                f"TLS error while talking to sydia-server: {sanitize_text(str(exc), limit=200)}"
            ) from None
        except (OSError, http.client.HTTPException) as exc:
            detail = sanitize_text(str(exc) or exc.__class__.__name__, limit=200)
            raise TransportError(
                f"could not reach sydia-server at {self._scheme}://{self._host}: {detail}"
            ) from None
        finally:
            try:
                connection.close()
            except Exception:  # pragma: no cover - close errors are irrelevant
                pass

    # ------------------------------------------------------------ decoding
    def _decode(self, response: _RawResponse) -> Any:
        status = response.status
        media_type = response.media_type
        secret = self._config.admin_token

        if 200 <= status < 300:
            if not media_type.startswith(JSON_CONTENT_TYPE):
                shown = media_type or "no content type"
                raise ResponseError(
                    "unexpected content type from sydia-server: expected "
                    f"application/json, got {shown!r} (HTTP {status}); refusing to parse the body"
                )
            try:
                text = response.body.decode("utf-8")
                payload = strict_json_loads(text)
            except (UnicodeDecodeError, ValueError) as exc:
                raise ResponseError(
                    f"sydia-server returned invalid JSON (HTTP {status}): "
                    f"{sanitize_text(str(exc), secret=secret, limit=200)}"
                ) from None
            except RecursionError:
                raise ResponseError(
                    f"sydia-server returned invalid JSON (HTTP {status}): nesting too deep"
                ) from None
            return payload

        if 300 <= status < 400:
            # Redirects are never followed: the body and Location header are
            # ignored on purpose.
            raise ApiError(status, None, "redirects are not followed for security reasons")

        code: str | None = None
        message: str | None = None
        if media_type.startswith(JSON_CONTENT_TYPE) and response.body:
            try:
                error_payload = strict_json_loads(response.body.decode("utf-8"))
            except (UnicodeDecodeError, ValueError, RecursionError):
                error_payload = None
            if isinstance(error_payload, dict) and isinstance(error_payload.get("error"), dict):
                error = error_payload["error"]
                raw_code = error.get("code")
                raw_message = error.get("message")
                if isinstance(raw_code, str) and raw_code.strip():
                    code = sanitize_text(raw_code, secret=secret, limit=64).replace(" ", "_")
                if isinstance(raw_message, str) and raw_message.strip():
                    message = raw_message

        if not code:
            code = status_phrase(status)
        if not message:
            reason = sanitize_text(response.reason, secret=secret, limit=80)
            suffix = f" {reason}" if reason else ""
            message = f"server returned HTTP {status}{suffix} without a JSON error body"
        raise ApiError(status, code, sanitize_text(message, secret=secret))

    def request(
        self,
        method: str,
        path: str,
        *,
        query: dict[str, str] | None = None,
        body: bytes | None = None,
        extra_headers: dict[str, str] | None = None,
        auth: bool = True,
        timeout: float | None = None,
    ) -> Any:
        """Perform one request and return the decoded JSON body.

        Raises :class:`ApiError` for non-2xx responses, :class:`ResponseError`
        for bodies that violate the JSON contract, :class:`TransportError`
        for network failures and :class:`ToolError` for missing credentials.
        """
        return self._decode(
            self._send(
                method,
                path,
                query=query,
                body=body,
                extra_headers=extra_headers,
                auth=auth,
                timeout=timeout,
            )
        )

    # ------------------------------------------------------------ API calls
    def health(self) -> Any:
        """``GET /healthz`` -- never sends the bearer token."""
        return self.request("GET", "/healthz", auth=False)

    def list_repositories(self) -> Any:
        return self.request("GET", "/api/v1/repos")

    def get_repository(self, repo: str) -> Any:
        return self.request("GET", f"/api/v1/repos/{_encode_segment(repo)}")

    def list_packages(self, repo: str, query: str | None = None) -> Any:
        params = {"q": query} if query else None
        return self.request("GET", f"/api/v1/repos/{_encode_segment(repo)}/packages", query=params)

    def get_package(self, repo: str, name: str, version: str, architecture: str) -> Any:
        return self.request("GET", self._package_path(repo, name, version, architecture))

    def publish_package(self, repo: str, data: bytes, sha256_hex: str) -> Any:
        """``PUT /api/v1/repos/{repo}/packages`` with the raw ``.deb`` bytes."""
        headers = {
            "Content-Type": DEB_CONTENT_TYPE,
            "X-Sydia-SHA256": sha256_hex,
        }
        return self.request(
            "PUT",
            f"/api/v1/repos/{_encode_segment(repo)}/packages",
            body=data,
            extra_headers=headers,
            timeout=self._config.upload_timeout,
        )

    def delete_package(self, repo: str, name: str, version: str, architecture: str) -> Any:
        return self.request("DELETE", self._package_path(repo, name, version, architecture))

    def rebuild_repository(self, repo: str) -> Any:
        return self.request("POST", f"/api/v1/repos/{_encode_segment(repo)}/rebuild", body=b"")

    def list_store_products(self, repo: str) -> Any:
        return self.request(
            "GET", f"/api/v1/repos/{_encode_segment(repo)}/store/products"
        )

    def set_product_price(self, repo: str, name: str, price_cents: int) -> Any:
        body = strict_json_dumps({"price_cents": price_cents}).encode("utf-8")
        return self.request(
            "PUT",
            f"/api/v1/repos/{_encode_segment(repo)}/store/products/{_encode_segment(name)}",
            body=body,
            extra_headers={"Content-Type": JSON_CONTENT_TYPE},
        )

    def remove_product_price(self, repo: str, name: str) -> Any:
        return self.request(
            "DELETE",
            f"/api/v1/repos/{_encode_segment(repo)}/store/products/{_encode_segment(name)}",
        )

    def list_store_orders(self, repo: str) -> Any:
        return self.request(
            "GET", f"/api/v1/repos/{_encode_segment(repo)}/store/orders"
        )

    def send_push_notification(
        self,
        repo: str,
        title: str,
        body: str,
        topic: str | None = None,
        data: dict[str, Any] | None = None,
    ) -> Any:
        payload: dict[str, Any] = {}
        if topic is not None:
            payload["topic"] = topic
        payload["title"] = title
        payload["body"] = body
        if data is not None:
            payload["data"] = data
        encoded = strict_json_dumps(payload).encode("utf-8")
        return self.request(
            "POST",
            f"/api/v1/repos/{_encode_segment(repo)}/push/notifications",
            body=encoded,
            extra_headers={"Content-Type": JSON_CONTENT_TYPE},
        )

    @staticmethod
    def _package_path(repo: str, name: str, version: str, architecture: str) -> str:
        return (
            f"/api/v1/repos/{_encode_segment(repo)}/packages/"
            f"{_encode_segment(name)}/{_encode_segment(version)}/{_encode_segment(architecture)}"
        )
