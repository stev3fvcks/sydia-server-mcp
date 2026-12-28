"""Strict JSON helpers shared by the protocol layer and the HTTP client.

Python's :mod:`json` module is deliberately lenient in a few places that
matter for a protocol endpoint and for untrusted server responses:

* it accepts ``NaN``, ``Infinity`` and ``-Infinity``;
* it parses numbers such as ``1e400`` into ``inf``.

Both would later break ``json.dumps(..., allow_nan=False)`` and are not valid
JSON, so :func:`strict_json_loads` rejects them. Output is always emitted with
``ensure_ascii=True`` so that lone surrogates coming from a remote payload can
never crash stdout encoding.
"""

from __future__ import annotations

import json
import math
from typing import Any

__all__ = ["strict_json_dumps", "strict_json_loads"]


def _reject_constant(name: str) -> Any:
    raise ValueError(f"non-standard JSON constant {name!r} is not allowed")


def _parse_finite_float(text: str) -> float:
    value = float(text)
    if not math.isfinite(value):
        raise ValueError("JSON number is out of range")
    return value


def strict_json_loads(text: str) -> Any:
    """Parse ``text`` as strict JSON (RFC 8259).

    Raises :class:`ValueError` (including :class:`json.JSONDecodeError`, which
    is a subclass) for malformed JSON, non-standard constants and non-finite
    numbers. :class:`RecursionError` may propagate for pathologically nested
    input and is handled by callers.
    """
    return json.loads(
        text,
        parse_constant=_reject_constant,
        parse_float=_parse_finite_float,
    )


def strict_json_dumps(value: Any, *, indent: int | None = None) -> str:
    """Serialise ``value`` as strict, ASCII-only JSON.

    ``allow_nan=False`` guarantees the result is valid JSON; ``ensure_ascii``
    keeps the output safe for any stdout encoding and escapes lone surrogates
    instead of raising :class:`UnicodeEncodeError`.
    """
    if indent is None:
        return json.dumps(
            value,
            ensure_ascii=True,
            allow_nan=False,
            separators=(",", ":"),
        )
    return json.dumps(value, ensure_ascii=True, allow_nan=False, indent=indent)
