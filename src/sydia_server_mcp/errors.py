"""Exception hierarchy and text sanitising helpers.

Every error that can reach a tool result is converted to a concise, single
line of text. Error text must never contain the admin bearer token or
arbitrary control characters coming from a remote server, so all remote text
passes through :func:`sanitize_text` with the token supplied as ``secret``.
"""

from __future__ import annotations

from http import HTTPStatus

__all__ = [
    "ApiError",
    "ResponseError",
    "SydiaError",
    "ToolError",
    "TransportError",
    "redact_secret",
    "sanitize_text",
    "status_phrase",
]

DEFAULT_MESSAGE_LIMIT = 500


class SydiaError(Exception):
    """Base class for all operational errors reported as tool errors."""


class ToolError(SydiaError):
    """A tool-level failure (bad local file, missing configuration, ...)."""


class TransportError(SydiaError):
    """The request never produced an HTTP response (DNS, connect, TLS, timeout)."""


class ResponseError(SydiaError):
    """The server answered, but not with the JSON contract we expect."""


class ApiError(SydiaError):
    """A non-2xx response from sydia-server.

    ``code`` is the server-provided ``error.code`` when available, otherwise a
    snake_case HTTP status phrase. ``message`` is already sanitised and
    redacted.
    """

    def __init__(self, status: int, code: str | None, message: str) -> None:
        self.status = int(status)
        self.code = code or status_phrase(self.status)
        self.message = message
        super().__init__(str(self))

    def __str__(self) -> str:
        return f"sydia-server error ({self.status} {self.code}): {self.message}"


def status_phrase(status: int) -> str:
    """Return a stable snake_case reason for an HTTP status code."""
    try:
        phrase = HTTPStatus(status).phrase
    except ValueError:
        return "unknown"
    return phrase.lower().replace(" ", "_").replace("-", "_")


def redact_secret(text: str, secret: str | None) -> str:
    """Replace every occurrence of ``secret`` in ``text`` with ``[REDACTED]``."""
    if secret:
        return text.replace(secret, "[REDACTED]")
    return text


def sanitize_text(
    text: str,
    *,
    secret: str | None = None,
    limit: int = DEFAULT_MESSAGE_LIMIT,
) -> str:
    """Collapse ``text`` to one safe, bounded line with secrets redacted.

    * control characters (including newlines and NUL) become spaces;
    * runs of whitespace collapse to a single space and the ends are trimmed;
    * ``secret`` is redacted;
    * the result is truncated to ``limit`` characters with an ellipsis.
    """
    cleaned = "".join(ch if (ch >= " " and ch != "\x7f") else " " for ch in text)
    cleaned = " ".join(cleaned.split())
    cleaned = redact_secret(cleaned, secret)
    if limit > 0 and len(cleaned) > limit:
        if limit == 1:
            return "…"
        cleaned = cleaned[: limit - 1].rstrip() + "…"
    return cleaned
