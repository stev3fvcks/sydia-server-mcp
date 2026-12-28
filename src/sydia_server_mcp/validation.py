"""Hand-written JSON Schema validation for MCP tool arguments.

Only the subset of JSON Schema used by this server's tool definitions is
implemented, explicitly and without third-party dependencies:

* ``type``: ``object``, ``string``, ``integer``, ``boolean``
* ``properties``, ``required``, ``additionalProperties: false``
* ``minLength`` / ``maxLength`` (counted in Unicode code points)
* ``pattern`` (anchored regular expressions)

On top of the generic checks, strings must be valid UTF-8 (no unpaired
surrogates), and the tool layer adds stricter rules for path segments:
non-blank, trimmed, at most 256 characters, and never ``.`` or ``..`` -- on
top of the schema pattern that already forbids ``/``, ``\\``, NUL and other
control characters. These checks are defence in depth; the HTTP client still
percent-encodes every segment.
"""

from __future__ import annotations

import re
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:  # pragma: no cover - import cycle only for type checkers
    from .tools import Tool

__all__ = [
    "CONTROL_FREE_OPTIONAL_PATTERN",
    "CONTROL_FREE_PATTERN",
    "MAX_SEGMENT_LENGTH",
    "SEGMENT_PATTERN",
    "ValidationError",
    "segment_problem",
    "validate_arguments",
    "validate_instance",
]

#: Maximum length (in characters) of a repo, package name, version or arch.
MAX_SEGMENT_LENGTH = 256

#: Regex matching a non-empty string without C0 control characters, DEL or NUL.
CONTROL_FREE_PATTERN = "^[^\x00-\x1f\x7f]+$"

#: Same as :data:`CONTROL_FREE_PATTERN` but an empty string is allowed.
CONTROL_FREE_OPTIONAL_PATTERN = "^[^\x00-\x1f\x7f]*$"

#: Regex for URL path segments: no ``/``, no ``\``, no control characters.
SEGMENT_PATTERN = "^[^/\\\\\x00-\x1f\x7f]+$"

_PATTERN_HINTS = {
    SEGMENT_PATTERN: "must not contain '/', '\\', NUL or control characters",
    CONTROL_FREE_PATTERN: "must not contain NUL or control characters",
    CONTROL_FREE_OPTIONAL_PATTERN: "must not contain NUL or control characters",
}


class ValidationError(ValueError):
    """Tool arguments do not satisfy the tool's JSON Schema or extra rules."""


def _validate(schema: dict[str, Any], value: Any, path: str) -> None:
    expected = schema.get("type")
    if expected == "object":
        if not isinstance(value, dict):
            raise ValidationError(f"{path}: expected an object")
        properties: dict[str, Any] = schema.get("properties", {})
        for required in schema.get("required", []):
            if required not in value:
                raise ValidationError(f"{path}.{required}: is required")
        if schema.get("additionalProperties") is False:
            for key in value:
                if key not in properties:
                    raise ValidationError(f"{path}: unexpected property {key!r}")
        for key, subschema in properties.items():
            if key in value:
                _validate(subschema, value[key], f"{path}.{key}")
        return

    if expected == "string":
        if not isinstance(value, str):
            raise ValidationError(f"{path}: expected a string")
        try:
            value.encode("utf-8")
        except UnicodeEncodeError:
            raise ValidationError(f"{path}: contains invalid Unicode (unpaired surrogate)") from None
        min_length = schema.get("minLength")
        if min_length is not None and len(value) < min_length:
            if min_length == 1:
                raise ValidationError(f"{path}: must not be empty")
            raise ValidationError(f"{path}: must be at least {min_length} characters")
        max_length = schema.get("maxLength")
        if max_length is not None and len(value) > max_length:
            raise ValidationError(f"{path}: must be at most {max_length} characters")
        pattern = schema.get("pattern")
        if pattern is not None and re.search(pattern, value) is None:
            hint = _PATTERN_HINTS.get(pattern, "does not match the allowed pattern")
            raise ValidationError(f"{path}: {hint}")
        return

    if expected == "integer":
        if isinstance(value, bool) or not isinstance(value, int):
            raise ValidationError(f"{path}: expected an integer")
        return

    if expected == "boolean":
        if not isinstance(value, bool):
            raise ValidationError(f"{path}: expected a boolean")
        return

    raise ValidationError(f"{path}: schema uses an unsupported type {expected!r}")


def validate_instance(schema: dict[str, Any], value: Any, path: str = "arguments") -> None:
    """Validate ``value`` against the supported JSON Schema subset."""
    _validate(schema, value, path)


def segment_problem(value: str) -> str | None:
    """Return why ``value`` is not acceptable as a path segment, or ``None``.

    Assumes the schema pattern already passed (no slashes, backslashes, NUL
    or control characters). Adds the semantic rules: not ``.``/``..``, not
    blank, and no leading/trailing whitespace.
    """
    if value in (".", ".."):
        return "must not be '.' or '..'"
    if value.strip() == "":
        return "must not be blank"
    if value != value.strip():
        return "must not start or end with whitespace"
    return None


def validate_arguments(tool: "Tool", arguments: Any) -> None:
    """Validate tool-call arguments against ``tool``'s schema and extra rules.

    Raises :class:`ValidationError` with a message naming the offending
    argument (``arguments.repo: ...``).
    """
    if not isinstance(arguments, dict):
        raise ValidationError("arguments: expected an object")
    validate_instance(tool.input_schema, arguments, "arguments")
    for field in tool.segment_fields:
        if field in arguments:
            problem = segment_problem(arguments[field])
            if problem is not None:
                raise ValidationError(f"arguments.{field}: {problem}")
