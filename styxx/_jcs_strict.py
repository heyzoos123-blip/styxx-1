# -*- coding: utf-8 -*-
"""
styxx._jcs_strict -- strict JSON in, RFC 8785 out (private).

``loads`` reads JSON text under the I-JSON profile (RFC 7493), which RFC 8785
requires of its input, plus two limits of this package:

* UTF-8 text with no byte order mark;
* no member name twice in one object (also when one spelling uses escapes);
* no lone surrogate and no Unicode noncharacter (U+FDD0 to U+FDEF, and the
  last two code points of every plane) in a string or member name;
* every number an IEEE 754 double; an integer written without a fraction or
  exponent lies within +-(2**53 - 1); no NaN or Infinity;
* at most ``MAX_BYTES`` bytes of UTF-8 and at most ``MAX_DEPTH`` levels of
  nesting.

``canonical`` writes the RFC 8785 JSON Canonicalization Scheme form of a
value ``loads`` returned. Both raise :class:`Refused` with a reason code and
nothing else. ``loads_canonical`` reads that form back. Not part of the
public API.
"""

from __future__ import annotations

import json
import math
import re
from typing import Any, Dict, List, Tuple

MAX_BYTES = 1 << 20          # 1 MiB of UTF-8
MAX_DEPTH = 64               # objects and arrays, the outermost counted as 1
MAX_SAFE_INTEGER = (1 << 53) - 1
#: Unicode noncharacters, which RFC 7493 section 2.1 excludes from names and strings.
_NONCHARACTER = re.compile("[\ufdd0-\ufdef%s]" % "".join(
    chr((plane << 16) | 0xFFFE) + chr((plane << 16) | 0xFFFF) for plane in range(17)))


class Refused(ValueError):
    """The input is outside the profile. ``reason`` is a short code."""

    def __init__(self, reason: str, detail: str = "") -> None:
        ValueError.__init__(self, reason, detail)
        self.reason = reason
        self.detail = detail


def _pairs(items: List[Tuple[str, Any]]) -> Dict[str, Any]:
    out: Dict[str, Any] = {}
    for k, v in items:
        if k in out:
            raise Refused("wire-duplicate-name", "a member name occurs twice in one object")
        out[k] = v
    return out


def _int(text: str) -> int:
    if len(text.lstrip("-")) > 16:
        raise Refused("wire-not-i-json", "integer outside +-(2**53 - 1)")
    n = int(text)
    if abs(n) > MAX_SAFE_INTEGER:
        raise Refused("wire-not-i-json", "integer outside +-(2**53 - 1)")
    return n


def _float(text: str) -> float:
    x = float(text)
    if not math.isfinite(x):
        raise Refused("wire-not-i-json", "number outside the IEEE 754 double range")
    return x


def _constant(name: str) -> Any:
    raise Refused("wire-not-json", "%s is not JSON" % name)


def _check_string(v: str) -> None:
    try:
        v.encode("utf-8")
    except UnicodeEncodeError:
        raise Refused("wire-not-i-json", "string with a lone surrogate") from None
    if _NONCHARACTER.search(v):
        raise Refused("wire-not-i-json", "string with a Unicode noncharacter")


def _walk(value: Any) -> None:
    """Depth limit, lone surrogates and noncharacters, without recursion."""
    stack = [(value, 1)]
    while stack:
        v, depth = stack.pop()
        if isinstance(v, str):
            _check_string(v)
        elif isinstance(v, (dict, list)):
            if depth > MAX_DEPTH:
                raise Refused("wire-too-deep", "nesting deeper than %d" % MAX_DEPTH)
            if isinstance(v, dict):
                for k, item in v.items():
                    stack.append((k, depth))
                    stack.append((item, depth + 1))
            else:
                stack.extend((item, depth + 1) for item in v)


def loads(wire: Any) -> Any:
    """Parse ``wire`` (``str`` or UTF-8 ``bytes``) under the profile above."""
    if isinstance(wire, (bytes, bytearray)):
        if len(wire) > MAX_BYTES:
            raise Refused("wire-too-large", "more than %d bytes" % MAX_BYTES)
        try:
            text = bytes(wire).decode("utf-8")
        except UnicodeDecodeError:
            raise Refused("wire-not-utf8", "the bytes are not UTF-8") from None
    elif isinstance(wire, str):
        if len(wire) > MAX_BYTES:
            raise Refused("wire-too-large", "more than %d bytes" % MAX_BYTES)
        try:
            size = len(wire.encode("utf-8"))
        except UnicodeEncodeError:
            raise Refused("wire-not-utf8", "the text holds a lone surrogate") from None
        if size > MAX_BYTES:
            raise Refused("wire-too-large", "more than %d bytes" % MAX_BYTES)
        text = wire
    else:
        raise Refused("wire-type", "expected the received JSON text, got %s" % type(wire).__name__)
    if text.startswith("\ufeff"):
        raise Refused("wire-not-json", "byte order mark")
    try:
        value = json.loads(text, object_pairs_hook=_pairs, parse_int=_int,
                           parse_float=_float, parse_constant=_constant)
    except Refused:
        raise
    except RecursionError:
        raise Refused("wire-too-deep", "nesting deeper than %d" % MAX_DEPTH) from None
    except ValueError as e:
        raise Refused("wire-not-json", str(e)[:120]) from None
    _walk(value)
    return value


def _canonical_int(text: str) -> Any:
    n = int(text)
    return n if abs(n) <= MAX_SAFE_INTEGER else float(n)


def loads_canonical(data: bytes) -> Any:
    """Read back UTF-8 text that :func:`canonical` wrote from a value
    :func:`loads` accepted. The profile is not applied again: the value
    already met it, and the canonical text can be longer than the input
    was, because RFC 8785 writes a whole double below 1e21 in full (``1e20``
    becomes 21 digits). Such a number is outside +-(2**53 - 1) only when it
    came from a double (``canonical`` refuses larger integers), so it is
    read back as that double; a whole number within the range comes back
    as ``int``."""
    return json.loads(bytes(data).decode("utf-8"), parse_int=_canonical_int)


def _number(x: float) -> str:
    """ECMAScript Number::toString of a finite double (RFC 8785 3.2.2.3)."""
    if x == 0:
        return "0"                                      # covers -0
    sign = "-" if x < 0 else ""
    mantissa, _, exp = repr(abs(x)).partition("e")      # shortest round trip
    whole, _, frac = mantissa.partition(".")
    digits = (whole + frac).lstrip("0")
    k = len(digits.rstrip("0"))
    point = (int(exp) if exp else 0) - len(frac) + (len(digits) - k)
    digits = digits[:k]
    n = k + point                                       # value = 0.d1..dk * 10**n
    if k <= n <= 21:
        return sign + digits + "0" * (n - k)
    if 0 < n <= 21:
        return sign + digits[:n] + "." + digits[n:]
    if -6 < n <= 0:
        return sign + "0." + "0" * (-n) + digits
    e = n - 1
    return (sign + digits[0] + ("." + digits[1:] if k > 1 else "")
            + "e" + ("+" if e >= 0 else "-") + str(abs(e)))


def canonical(value: Any) -> str:
    """RFC 8785 form of a value from :func:`loads` (or of the same JSON types)."""
    out: List[str] = []
    stack: List[Any] = [value]
    while stack:
        v = stack.pop()
        if isinstance(v, _Raw):
            out.append(v.text)
        elif v is None:
            out.append("null")
        elif v is True:
            out.append("true")
        elif v is False:
            out.append("false")
        elif isinstance(v, str):
            _check_string(v)
            out.append(json.dumps(v, ensure_ascii=False))
        elif isinstance(v, int):
            if abs(v) > MAX_SAFE_INTEGER:
                raise Refused("wire-not-i-json", "integer outside +-(2**53 - 1)")
            out.append(str(v))
        elif isinstance(v, float):
            if not math.isfinite(v):
                raise Refused("wire-not-i-json", "non-finite number")
            out.append(_number(v))
        elif isinstance(v, list):
            parts: List[Any] = [_Raw("[")]
            for i, item in enumerate(v):
                if i:
                    parts.append(_Raw(","))
                parts.append(item)
            parts.append(_Raw("]"))
            stack.extend(reversed(parts))
        elif isinstance(v, dict):
            if not all(isinstance(k, str) for k in v):
                raise Refused("wire-not-i-json", "member name that is not a string")
            parts = [_Raw("{")]
            for i, k in enumerate(sorted(v, key=lambda name: name.encode("utf-16-be", "surrogatepass"))):
                if i:
                    parts.append(_Raw(","))
                parts.append(k)
                parts.append(_Raw(":"))
                parts.append(v[k])
            parts.append(_Raw("}"))
            stack.extend(reversed(parts))
        else:
            raise Refused("wire-not-i-json", "%s is not a JSON type" % type(v).__name__)
    return "".join(out)


class _Raw:
    __slots__ = ("text",)

    def __init__(self, text: str) -> None:
        self.text = text
