"""Environment-driven configuration and URL safety guards.

The MCP server must start and answer ``tools/list`` even when its environment
is incomplete or invalid: a client (and the human watching it) should always
be able to discover the tools and read a clear error from each failing call.
:func:`load_config_lenient` therefore never raises; it records what is wrong
in ``Config.*_error`` fields and the tool layer turns those into ``isError``
tool results. :func:`load_config` is the strict variant used by tests and
embedding code: it raises :class:`ConfigError` for any invalid setting.
"""

from __future__ import annotations

import math
import os
from collections.abc import Mapping
from dataclasses import dataclass
from urllib.parse import urlsplit

__all__ = [
    "DEFAULT_MAX_UPLOAD_BYTES",
    "DEFAULT_TIMEOUT_SECONDS",
    "ENV_ADMIN_TOKEN",
    "ENV_ALLOWED_PATHS",
    "ENV_ALLOW_INSECURE_HTTP",
    "ENV_MAX_UPLOAD_BYTES",
    "ENV_SERVER_URL",
    "ENV_TIMEOUT",
    "LOOPBACK_HOSTS",
    "MIN_UPLOAD_TIMEOUT_SECONDS",
    "Config",
    "ConfigError",
    "load_config",
    "load_config_lenient",
    "normalize_base_url",
    "parse_allowed_paths",
]

ENV_SERVER_URL = "SYDIA_SERVER_URL"
ENV_ADMIN_TOKEN = "SYDIA_ADMIN_TOKEN"
ENV_ALLOWED_PATHS = "SYDIA_MCP_ALLOWED_PATHS"
ENV_MAX_UPLOAD_BYTES = "SYDIA_MCP_MAX_UPLOAD_BYTES"
ENV_TIMEOUT = "SYDIA_MCP_TIMEOUT"
ENV_ALLOW_INSECURE_HTTP = "SYDIA_ALLOW_INSECURE_HTTP"

#: Default cap for a single uploaded ``.deb`` (128 MiB).
DEFAULT_MAX_UPLOAD_BYTES = 128 * 1024 * 1024
#: Default timeout for ordinary API requests, in seconds.
DEFAULT_TIMEOUT_SECONDS = 60.0
#: Uploads always get at least this many seconds.
MIN_UPLOAD_TIMEOUT_SECONDS = 300.0

#: Hosts for which plain ``http`` is acceptable without an explicit opt-in.
LOOPBACK_HOSTS = frozenset({"localhost", "127.0.0.1", "::1"})

_TRUTHY = frozenset({"1", "true", "yes", "on"})


class ConfigError(ValueError):
    """An environment setting is missing where required, or malformed."""


@dataclass(frozen=True)
class Config:
    """Resolved configuration snapshot.

    ``base_url`` and ``admin_token`` are ``None`` when the corresponding
    environment variable is missing or invalid. When a value is invalid (as
    opposed to merely absent), the matching ``*_error`` field explains why so
    that tool calls can surface the real problem instead of claiming the
    variable is unset.
    """

    base_url: str | None = None
    admin_token: str | None = None
    allowed_paths: tuple[str, ...] = ()
    max_upload_bytes: int = DEFAULT_MAX_UPLOAD_BYTES
    timeout: float = DEFAULT_TIMEOUT_SECONDS
    allow_insecure_http: bool = False
    url_error: str | None = None
    token_error: str | None = None
    paths_error: str | None = None
    limits_error: str | None = None

    @property
    def upload_timeout(self) -> float:
        """Timeout for uploads: ``max(300, SYDIA_MCP_TIMEOUT)`` seconds."""
        return max(MIN_UPLOAD_TIMEOUT_SECONDS, self.timeout)

    def problems(self) -> tuple[str, ...]:
        """All recorded configuration problems, in a stable order."""
        found = (
            self.url_error,
            self.token_error,
            self.paths_error,
            self.limits_error,
        )
        return tuple(item for item in found if item)


def normalize_base_url(raw: str, *, allow_insecure_http: bool = False) -> str:
    """Validate and normalise a sydia-server base URL.

    Rules:

    * scheme must be ``http`` or ``https`` (case-insensitive, lower-cased);
    * userinfo (``user:pass@``) is rejected so credentials never end up in a
      URL, a log line or a redirect target;
    * query strings and fragments are rejected;
    * a path prefix is allowed (``https://host/prefix``), trailing slashes
      are stripped, and the prefix must not contain empty, ``.`` or ``..``
      segments or raw non-ASCII / whitespace characters;
    * plain ``http`` is accepted only for loopback hosts
      (``localhost``, ``127.0.0.1``, ``::1``) unless
      ``allow_insecure_http`` is true (``SYDIA_ALLOW_INSECURE_HTTP=1``).

    Returns the normalised URL without a trailing slash. Raises
    :class:`ConfigError` with a human-readable reason otherwise.
    """
    if not isinstance(raw, str):
        raise ConfigError("must be a string")
    # Tolerate stray spaces or tabs around the value, but never newlines or
    # other control characters: those are rejected below.
    value = raw.strip(" \t")
    if not value:
        raise ConfigError("must not be empty")
    if any(ord(ch) <= 0x20 or ord(ch) == 0x7F for ch in value):
        raise ConfigError("must not contain whitespace or control characters")
    if "?" in value or "#" in value:
        raise ConfigError("must not contain a query string or fragment")
    try:
        parts = urlsplit(value)
    except ValueError:
        raise ConfigError("is not a valid URL") from None
    scheme = parts.scheme.lower()
    if scheme not in ("http", "https"):
        raise ConfigError("must use the http or https scheme")
    netloc = parts.netloc
    if "@" in netloc or parts.username is not None or parts.password is not None:
        raise ConfigError("must not contain userinfo (user:password@)")
    try:
        hostname = parts.hostname
        port = parts.port
    except ValueError:
        raise ConfigError("contains an invalid port") from None
    if not hostname:
        raise ConfigError("must include a host name")
    if port is not None and not 1 <= port <= 65535:
        raise ConfigError("contains an invalid port")
    host = hostname.lower()
    if any(ch in host for ch in "/\\ @?#[]") or any(ord(ch) <= 0x20 or ord(ch) == 0x7F for ch in host):
        raise ConfigError("contains an invalid host name")
    if scheme == "http" and host not in LOOPBACK_HOSTS and not allow_insecure_http:
        raise ConfigError(
            "plain http is only allowed for loopback hosts "
            f"({', '.join(sorted(LOOPBACK_HOSTS))}); use https, or set "
            f"{ENV_ALLOW_INSECURE_HTTP}=1 to explicitly allow insecure http "
            f"to {host!r}"
        )

    path = parts.path
    if path:
        if not path.startswith("/"):
            raise ConfigError("has an invalid path prefix")
        if any(ord(ch) < 0x21 or ord(ch) > 0x7E for ch in path):
            raise ConfigError("path prefix must contain only printable ASCII characters")
        segments = path.split("/")[1:]
        for index, segment in enumerate(segments):
            if segment == "" and index != len(segments) - 1:
                raise ConfigError("path prefix must not contain empty segments")
            if segment in (".", ".."):
                raise ConfigError("path prefix must not contain '.' or '..' segments")
        path = path.rstrip("/")

    host_for_url = f"[{host}]" if ":" in host else host
    authority = host_for_url if port is None else f"{host_for_url}:{port}"
    return f"{scheme}://{authority}{path}"


def parse_allowed_paths(raw: str | None, cwd: str | None = None) -> tuple[str, ...]:
    """Parse ``SYDIA_MCP_ALLOWED_PATHS`` into a tuple of resolved directories.

    ``raw`` is a colon-separated list of absolute directory paths. When it is
    missing or blank the default is the current working directory at startup
    (``cwd``, or :func:`os.getcwd`). Every entry is resolved with
    :func:`os.path.realpath` so that later containment checks compare real
    paths. Relative entries and empty entries (for example a trailing colon)
    are rejected rather than guessed at.
    """
    if raw is None or raw.strip() == "":
        base = cwd if cwd is not None else os.getcwd()
        return (os.path.realpath(base),)
    if "\x00" in raw:
        raise ConfigError("must not contain NUL bytes")
    roots: list[str] = []
    for entry in raw.split(":"):
        if entry == "":
            raise ConfigError("contains an empty entry")
        if not os.path.isabs(entry):
            raise ConfigError(f"entry {entry!r} is not an absolute path")
        real = os.path.realpath(entry)
        if real not in roots:
            roots.append(real)
    return tuple(roots)


def _parse_config(env: Mapping[str, str], cwd: str, *, strict: bool) -> Config:
    allow_insecure = env.get(ENV_ALLOW_INSECURE_HTTP, "").strip().lower() in _TRUTHY

    # --- SYDIA_SERVER_URL -------------------------------------------------
    raw_url = env.get(ENV_SERVER_URL)
    base_url: str | None = None
    url_error: str | None = None
    if raw_url is None or raw_url.strip(" \t") == "":
        url_error = (
            f"{ENV_SERVER_URL} is not configured; set it to the base URL of "
            "sydia-server (for example https://repo.example.com)"
        )
    else:
        try:
            base_url = normalize_base_url(raw_url, allow_insecure_http=allow_insecure)
        except ConfigError as exc:
            url_error = f"invalid {ENV_SERVER_URL}: {exc}"
            if strict:
                raise ConfigError(url_error) from None

    # --- SYDIA_ADMIN_TOKEN ------------------------------------------------
    raw_token = env.get(ENV_ADMIN_TOKEN)
    admin_token: str | None = None
    token_error: str | None = None
    if raw_token is None or raw_token.strip(" \t") == "":
        token_error = (
            f"{ENV_ADMIN_TOKEN} is not configured; set it to the sydia-server "
            "admin bearer token (it is sent only to SYDIA_SERVER_URL)"
        )
    else:
        candidate = raw_token.strip(" \t")
        if any(ord(ch) <= 0x20 or ord(ch) >= 0x7F for ch in candidate):
            token_error = (
                f"invalid {ENV_ADMIN_TOKEN}: must not contain whitespace, "
                "control characters or non-ASCII characters"
            )
            if strict:
                raise ConfigError(token_error)
        else:
            admin_token = candidate

    # --- SYDIA_MCP_ALLOWED_PATHS ------------------------------------------
    raw_paths = env.get(ENV_ALLOWED_PATHS)
    allowed_paths: tuple[str, ...] = ()
    paths_error: str | None = None
    try:
        allowed_paths = parse_allowed_paths(raw_paths, cwd)
    except ConfigError as exc:
        paths_error = f"invalid {ENV_ALLOWED_PATHS}: {exc}"
        if strict:
            raise ConfigError(paths_error) from None

    # --- SYDIA_MCP_MAX_UPLOAD_BYTES / SYDIA_MCP_TIMEOUT -------------------
    max_upload_bytes = DEFAULT_MAX_UPLOAD_BYTES
    timeout = DEFAULT_TIMEOUT_SECONDS
    limits_error: str | None = None

    raw_max = env.get(ENV_MAX_UPLOAD_BYTES)
    if raw_max is not None and raw_max.strip() != "":
        try:
            parsed_max = int(raw_max.strip(), 10)
        except ValueError:
            parsed_max = 0
        if parsed_max <= 0:
            limits_error = f"invalid {ENV_MAX_UPLOAD_BYTES}: must be a positive integer number of bytes"
            if strict:
                raise ConfigError(limits_error)
        else:
            max_upload_bytes = parsed_max

    raw_timeout = env.get(ENV_TIMEOUT)
    if raw_timeout is not None and raw_timeout.strip() != "":
        try:
            timeout = float(raw_timeout.strip())
        except ValueError:
            timeout = float("nan")
        if not math.isfinite(timeout) or timeout <= 0:
            timeout = DEFAULT_TIMEOUT_SECONDS
            if limits_error is None:
                limits_error = f"invalid {ENV_TIMEOUT}: must be a positive number of seconds"
            if strict:
                raise ConfigError(f"invalid {ENV_TIMEOUT}: must be a positive number of seconds")

    return Config(
        base_url=base_url,
        admin_token=admin_token,
        allowed_paths=allowed_paths,
        max_upload_bytes=max_upload_bytes,
        timeout=timeout,
        allow_insecure_http=allow_insecure,
        url_error=url_error,
        token_error=token_error,
        paths_error=paths_error,
        limits_error=limits_error,
    )


def load_config(env: Mapping[str, str] | None = None, *, cwd: str | None = None) -> Config:
    """Strictly load configuration.

    Missing ``SYDIA_SERVER_URL`` or ``SYDIA_ADMIN_TOKEN`` are allowed here
    (``base_url`` / ``admin_token`` are ``None`` and the matching ``*_error``
    explains what is missing); every *invalid* setting raises
    :class:`ConfigError`.
    """
    source = os.environ if env is None else env
    base = os.getcwd() if cwd is None else cwd
    return _parse_config(source, base, strict=True)


def load_config_lenient(env: Mapping[str, str] | None = None, *, cwd: str | None = None) -> Config:
    """Load configuration without ever raising.

    Malformed settings are recorded in the corresponding ``*_error`` fields
    and neutralised (``None`` / empty / defaults) so the MCP server can still
    start and explain the problem from each failing tool call.
    """
    source = os.environ if env is None else env
    base = os.getcwd() if cwd is None else cwd
    return _parse_config(source, base, strict=False)
