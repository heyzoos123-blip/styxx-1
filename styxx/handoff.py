# -*- coding: utf-8 -*-
"""
styxx.handoff — formal A2A (agent-to-agent) handoff protocol.

This module defines the *wire format* for styxx-handoff/1, a JSON-based
envelope that lets one agent propagate its cognitive state to another
when handing off a task.

It is a **superset** of :mod:`styxx.handshake` (the in-process
``handoff()`` / ``receive()`` helpers). The ``ProtocolEnvelope`` class
here is the thing you put on the wire; the ``HandoffEnvelope`` in
``handshake`` is the in-memory ergonomic form.

Design goals
------------
1. **Pure Python, no heavy deps.** ``cryptography`` is imported lazily
   and only required if you actually call :meth:`sign` / :meth:`verify`.
2. **Non-styxx agents can implement this spec.** The envelope is
   plain JSON — a partner agent does not need to ``import styxx`` to
   parse, validate, or produce envelopes.
3. **Backwards compatible** with :mod:`styxx.handshake`. See
   :func:`from_handshake_envelope` and :func:`to_handshake_envelope`.

See ``docs/protocols/handoff-v1.md`` for the canonical specification.
"""

from __future__ import annotations

import json
import time
from dataclasses import dataclass, field, asdict
from typing import Any, Dict, List, Optional, Tuple

PROTOCOL = "styxx-handoff/1"

#: The 6 cognitive classes that form the shared vocabulary.
#: See ``docs/protocols/cognitive-vocabulary.md``.
COGNITIVE_CLASSES = (
    "reasoning",
    "retrieval",
    "refusal",
    "creative",
    "adversarial",
    "hallucination",
)


class HandoffValidationError(ValueError):
    """Raised when an envelope fails validation."""


# ---------------------------------------------------------------------------
# Vitals — the cognitive state snapshot carried in the envelope
# ---------------------------------------------------------------------------

@dataclass
class Vitals:
    """Last-known cognitive state of the sender, at handoff time.

    All fields are optional — an implementing agent should emit what it
    has. Consumers must tolerate missing fields (see spec §5).
    """
    category: str = "unknown"          # one of COGNITIVE_CLASSES or "unknown"
    confidence: float = 0.0            # 0..1 classifier confidence
    gate: str = "pending"              # pass | warn | fail | pending
    trust: float = 0.7                 # 0..1 aggregate trust score
    coherence: Optional[float] = None  # 0..1 if measured
    forecast_risk: Optional[str] = None  # low | medium | high | critical
    mood: Optional[str] = None

    def as_dict(self) -> Dict[str, Any]:
        d = asdict(self)
        return {k: v for k, v in d.items() if v is not None}


# ---------------------------------------------------------------------------
# Envelope
# ---------------------------------------------------------------------------

@dataclass
class ProtocolEnvelope:
    """styxx-handoff/1 wire envelope.

    Required top-level fields:
        protocol, timestamp, sender_id, last_vitals, task_context

    Optional:
        receiver_id, thought, trust, signature
    """
    sender_id: str
    task_context: Dict[str, Any] = field(default_factory=dict)
    last_vitals: Vitals = field(default_factory=Vitals)
    receiver_id: Optional[str] = None
    thought: Optional[str] = None
    trust: Optional[float] = None          # optional overall trust override
    timestamp: float = field(default_factory=time.time)
    protocol: str = PROTOCOL
    signature: Optional[str] = None        # hex-encoded Ed25519 signature

    # ---- serialization -----------------------------------------------------

    def to_dict(self, *, include_signature: bool = True) -> Dict[str, Any]:
        d: Dict[str, Any] = {
            "protocol": self.protocol,
            "timestamp": self.timestamp,
            "sender_id": self.sender_id,
            "receiver_id": self.receiver_id,
            "last_vitals": self.last_vitals.as_dict(),
            "task_context": self.task_context,
        }
        if self.thought is not None:
            d["thought"] = self.thought
        if self.trust is not None:
            d["trust"] = self.trust
        if include_signature and self.signature is not None:
            d["signature"] = self.signature
        return d

    def to_json(self, *, include_signature: bool = True, indent: Optional[int] = None) -> str:
        return json.dumps(
            self.to_dict(include_signature=include_signature),
            indent=indent,
            sort_keys=True,
            separators=(",", ":") if indent is None else (", ", ": "),
        )

    def canonical_bytes(self) -> bytes:
        """Canonical JSON (sorted keys, no spaces, no signature) for signing."""
        return json.dumps(
            self.to_dict(include_signature=False),
            sort_keys=True,
            separators=(",", ":"),
            ensure_ascii=False,
        ).encode("utf-8")

    # ---- parsing -----------------------------------------------------------

    @classmethod
    def from_json(cls, s: str) -> "ProtocolEnvelope":
        return cls.from_dict(json.loads(s))

    @classmethod
    def from_dict(cls, d: Dict[str, Any]) -> "ProtocolEnvelope":
        vitals_raw = d.get("last_vitals") or {}
        known = {f for f in Vitals.__dataclass_fields__}
        vitals = Vitals(**{k: v for k, v in vitals_raw.items() if k in known})
        env = cls(
            protocol=d.get("protocol", PROTOCOL),
            # NOT `or time.time()`: validate() requires a positive timestamp
            # (see below), and stamping "now" onto a missing one made that
            # requirement unfailable on any deserialized envelope -- while
            # making an undated or forged envelope read as freshly created.
            # 0.0 preserves the absence so the validator can reject it.
            timestamp=float(d.get("timestamp") or 0.0),
            sender_id=d.get("sender_id", ""),
            receiver_id=d.get("receiver_id"),
            last_vitals=vitals,
            thought=d.get("thought"),
            task_context=d.get("task_context") or {},
            trust=d.get("trust"),
            signature=d.get("signature"),
        )
        return env

    # ---- validation --------------------------------------------------------

    def validate(self, *, strict: bool = True) -> Tuple[bool, List[str]]:
        """Validate this envelope against styxx-handoff/1.

        Returns (ok, reasons). When ``strict=True`` (default), raises
        :class:`HandoffValidationError` with the joined reasons if invalid.
        """
        reasons: List[str] = []

        # version negotiation: accept "styxx-handoff/1" exactly, or
        # "styxx-handoff/1.x" (minor bumps are backwards compatible).
        if not isinstance(self.protocol, str):
            reasons.append("protocol: missing or not a string")
        elif not (self.protocol == PROTOCOL
                  or self.protocol.startswith(PROTOCOL + ".")):
            reasons.append(f"protocol: version mismatch (got {self.protocol!r}, want {PROTOCOL!r})")

        if not self.sender_id or not isinstance(self.sender_id, str):
            reasons.append("sender_id: required non-empty string")

        if not isinstance(self.timestamp, (int, float)) or self.timestamp <= 0:
            reasons.append("timestamp: required positive number")

        if not isinstance(self.task_context, dict):
            reasons.append("task_context: must be a JSON object")

        if not isinstance(self.last_vitals, Vitals):
            reasons.append("last_vitals: malformed")
        else:
            cat = self.last_vitals.category
            if cat not in COGNITIVE_CLASSES and cat != "unknown":
                reasons.append(
                    f"last_vitals.category: {cat!r} not in shared vocabulary "
                    f"{COGNITIVE_CLASSES} (or 'unknown')"
                )
            if not (0.0 <= self.last_vitals.confidence <= 1.0):
                reasons.append("last_vitals.confidence: out of [0,1]")
            if not (0.0 <= self.last_vitals.trust <= 1.0):
                reasons.append("last_vitals.trust: out of [0,1]")
            if self.last_vitals.gate not in ("pass", "warn", "fail", "pending"):
                reasons.append(f"last_vitals.gate: unknown value {self.last_vitals.gate!r}")

        ok = not reasons
        if not ok and strict:
            raise HandoffValidationError("; ".join(reasons))
        return ok, reasons

    # ---- signing (optional) ------------------------------------------------

    def sign(self, priv_key_bytes: bytes) -> "ProtocolEnvelope":
        """Sign the canonical bytes of this envelope with an Ed25519 private key.

        ``priv_key_bytes`` must be a 32-byte Ed25519 seed. Requires the
        ``cryptography`` package; raises :class:`RuntimeError` otherwise.
        """
        try:
            from cryptography.hazmat.primitives.asymmetric.ed25519 import (
                Ed25519PrivateKey,
            )
        except Exception as e:  # pragma: no cover - optional dep
            raise RuntimeError(
                "sign() requires the 'cryptography' package: pip install cryptography"
            ) from e
        key = Ed25519PrivateKey.from_private_bytes(priv_key_bytes)
        sig = key.sign(self.canonical_bytes())
        self.signature = sig.hex()
        return self

    def verify(self, pub_key_bytes: bytes) -> bool:
        """Verify the signature against an Ed25519 public key (32 bytes)."""
        if not self.signature:
            return False
        try:
            from cryptography.hazmat.primitives.asymmetric.ed25519 import (
                Ed25519PublicKey,
            )
            from cryptography.exceptions import InvalidSignature
        except Exception as e:  # pragma: no cover - optional dep
            raise RuntimeError(
                "verify() requires the 'cryptography' package: pip install cryptography"
            ) from e
        pub = Ed25519PublicKey.from_public_bytes(pub_key_bytes)
        try:
            pub.verify(bytes.fromhex(self.signature), self.canonical_bytes())
            return True
        except InvalidSignature:
            return False

    def to_composite_json(self, private_key: bytes) -> str:
        """Return this envelope as JSON text carrying a composite signature.

        Adds one top-level member, ``sig``, holding an RFC 10073
        id-MLDSA65-Ed25519-SHA512 signature over the RFC 8785 form of the
        envelope. ``private_key`` is the 64-byte composite private key from
        :func:`generate_composite_keypair`; neither half may be used
        anywhere else, including with :meth:`sign`.

        The other members are what :meth:`to_json` emits, a ``signature``
        made earlier with :meth:`sign` included; the two signatures are
        independent. This object is not changed. The text is checked with
        :func:`verify_composite` before it is returned. Send it as it is:
        a ``ProtocolEnvelope`` read back from it does not keep ``sig``.

        Raises ``ValueError`` for a malformed key, for an envelope the
        signed form cannot carry (see ``docs/protocols/handoff-v1.md``,
        section 7.1), and when :attr:`signature` was made with the Ed25519
        half of this key. Raises :class:`CompositeUnavailable` when the
        installed libraries cannot run both halves.
        """
        return _composite_to_json(self, private_key)


# ---------------------------------------------------------------------------
# Backwards-compat bridges to styxx.handshake.HandoffEnvelope
# ---------------------------------------------------------------------------

def from_handshake_envelope(hs_env) -> ProtocolEnvelope:
    """Convert a :class:`styxx.handshake.HandoffEnvelope` into the wire form."""
    vitals = Vitals(
        category=hs_env.sender_category or "unknown",
        confidence=float(hs_env.sender_confidence or 0.0),
        gate=hs_env.sender_gate or "pending",
        trust=float(hs_env.sender_trust or 0.0),
        coherence=hs_env.sender_coherence,
        forecast_risk=hs_env.sender_forecast_risk,
        mood=hs_env.sender_mood,
    )
    return ProtocolEnvelope(
        sender_id=hs_env.sender_agent or "unknown",
        task_context={
            "task": hs_env.task,
            "data": hs_env.data or {},
            "session": hs_env.sender_session,
        },
        last_vitals=vitals,
        trust=float(hs_env.sender_trust or 0.0),
        timestamp=hs_env.ts or time.time(),
    )


def to_handshake_envelope(env: ProtocolEnvelope):
    """Inverse of :func:`from_handshake_envelope`."""
    from .handshake import HandoffEnvelope
    ctx = env.task_context or {}
    v = env.last_vitals
    return HandoffEnvelope(
        task=ctx.get("task", ""),
        data=ctx.get("data") or {},
        sender_agent=env.sender_id,
        sender_session=ctx.get("session"),
        sender_trust=v.trust,
        sender_gate=v.gate,
        sender_confidence=v.confidence,
        sender_category=v.category,
        sender_mood=v.mood,
        sender_forecast_risk=v.forecast_risk,
        sender_coherence=v.coherence,
        ts=env.timestamp,
        ts_iso=time.strftime("%Y-%m-%dT%H:%M:%S", time.localtime(env.timestamp)),
    )


__all__ = [
    "PROTOCOL",
    "COGNITIVE_CLASSES",
    "Vitals",
    "ProtocolEnvelope",
    "HandoffValidationError",
    "from_handshake_envelope",
    "to_handshake_envelope",
]


# Public alias + factory for docs/spec compatibility
HandoffEnvelope = ProtocolEnvelope

def _default_vitals() -> "Vitals":
    """A neutral, valid protocol snapshot for envelopes built via .new()
    without an explicit last_vitals.

    Must be a handoff.Vitals (the wire snapshot) — the previous version
    returned a runtime styxx.vitals.Vitals from Raw().read(...), which has a
    different shape and made ProtocolEnvelope.new(...) fail its own
    validate() ("last_vitals: malformed") and serialize a mismatched payload.
    """
    return Vitals(category="reasoning", confidence=0.8, gate="pass", trust=0.8)

def _new_envelope(sender_id, receiver_id=None, task_context=None, last_vitals=None, thought=None, trust=None):
    return ProtocolEnvelope(
        sender_id=sender_id,
        receiver_id=receiver_id,
        task_context=task_context or {},
        last_vitals=last_vitals if last_vitals is not None else _default_vitals(),
        thought=thought,
        trust=trust,
    )

ProtocolEnvelope.new = staticmethod(_new_envelope)
HandoffEnvelope.new = staticmethod(_new_envelope)


# ---------------------------------------------------------------------------
# Composite signature: RFC 10073 id-MLDSA65-Ed25519-SHA512 in the `sig` member
# ---------------------------------------------------------------------------
#
# Spec: docs/protocols/handoff-v1.md, section 7.1. One optional top-level
# member; nothing else in the envelope changes:
#
#     "sig": {"suite": "id-MLDSA65-Ed25519-SHA512",
#             "kid":   <64 lowercase hex: SHA-256 of the DER SubjectPublicKeyInfo>,
#             "value": <6746 lowercase hex: the 3373-byte RFC 10073 signature>}
#
# M, the signed message: the UTF-8 bytes of the RFC 8785 form of the object as
# received, without the member "signature" and with "sig" reduced to "suite"
# and "kid". The check reads the received text, never a ProtocolEnvelope,
# because a ProtocolEnvelope keeps only the members it knows.

import hashlib as _hashlib
import re as _re

from . import _jcs_strict

#: The one suite the ``sig`` member can carry (the RFC 10073 algorithm name).
COMPOSITE_SUITE = "id-MLDSA65-Ed25519-SHA512"

#: RFC 10073 application context: names the rule above that turns an
#: envelope into M. A different rule needs a different string.
COMPOSITE_CONTEXT = b"styxx-handoff-sig/1"

_KID_RE = _re.compile(r"\A[0-9a-f]{64}\Z")
_VALUE_RE = _re.compile(r"\A[0-9a-f]{6746}\Z")

#: Every reason :func:`verify_composite` can return, with its status.
COMPOSITE_REASONS = {
    "ok": "valid",
    "wire-type": "invalid",
    "wire-not-utf8": "invalid",
    "wire-too-large": "invalid",
    "wire-not-json": "invalid",
    "wire-too-deep": "invalid",
    "wire-duplicate-name": "invalid",
    "wire-not-i-json": "invalid",
    "wire-not-object": "invalid",
    "sig-absent": "invalid",
    "sig-malformed": "invalid",
    "suite-mismatch": "invalid",
    "key-malformed": "invalid",
    "kid-mismatch": "invalid",
    "protocol-mismatch": "invalid",
    "envelope-malformed": "invalid",
    "sender-mismatch": "invalid",
    "signature-mismatch": "invalid",
    "library-missing": "cannot-verify",
    "library-no-mldsa": "cannot-verify",
    "library-kat-failed": "cannot-verify",
    "internal-error": "cannot-verify",
}


class CompositeUnavailable(RuntimeError):
    """The installed libraries cannot run both halves of the composite."""


@dataclass(frozen=True)
class CompositeVerdict:
    """Outcome of :func:`verify_composite`: three states, never two.

    ``status`` is ``"valid"``, ``"invalid"`` or ``"cannot-verify"``.
    ``"cannot-verify"`` means no answer was reached because the installed
    libraries cannot check both halves; it is not a pass. Truth value and
    ``.valid`` are true only for ``"valid"``.

    When valid: ``payload`` is the signed object read back from M, without
    ``sig`` (every member the signature covers, unknown ones included; a
    whole number within +-(2**53 - 1) comes back as ``int``, any other
    number as ``float``);
    ``envelope`` is ``ProtocolEnvelope.from_dict(payload)``;
    ``message_digest`` is the hex SHA-512 of M, the key for a replay cache.
    ``implementation`` names the library that ran the check.
    """
    status: str
    reason: str
    detail: str = ""
    suite: Optional[str] = None
    kid: Optional[str] = None
    payload: Optional[Dict[str, Any]] = None
    envelope: Optional["ProtocolEnvelope"] = None
    message_digest: Optional[str] = None
    implementation: Optional[str] = None

    @property
    def valid(self) -> bool:
        return self.status == "valid"

    @property
    def cannot_verify(self) -> bool:
        return self.status == "cannot-verify"

    def __bool__(self) -> bool:
        return self.status == "valid"


def _verdict(reason: str, detail: str = "", **kw: Any) -> CompositeVerdict:
    return CompositeVerdict(COMPOSITE_REASONS[reason], reason, detail, **kw)


def _cm():
    from . import _composite_mldsa
    return _composite_mldsa


def composite_capability(refresh: bool = False):
    """Whether this process can make and check composite signatures, found
    out by running the RFC 10073 Appendix E answers. Returns an object with
    ``available``, ``code``, ``reason`` and ``library``. Never raises."""
    try:
        return _cm().capability(refresh)
    except Exception as e:                                  # pragma: no cover
        from types import SimpleNamespace
        return SimpleNamespace(available=False, code="internal-error",
                               reason=type(e).__name__, library=None)


def generate_composite_keypair() -> Tuple[bytes, bytes]:
    """A new composite key pair ``(public_key, private_key)``: 1984 and 64
    bytes (RFC 10073 section 4). Keep the private key for this use only.
    Raises :class:`CompositeUnavailable` without a working ML-DSA."""
    sk = _cm().generate_private_key()
    return composite_public_key(sk), sk


def composite_public_key(private_key: bytes) -> bytes:
    """The 1984-byte public key of a 64-byte composite private key.
    Raises ``ValueError`` or :class:`CompositeUnavailable`."""
    c = _cm()
    try:
        return c.public_key_from_private(private_key)
    except c.CompositeUnavailable as e:
        raise CompositeUnavailable(str(e)) from None


def composite_kid(public_key: bytes) -> str:
    """Key identifier: lowercase hex SHA-256 of the DER SubjectPublicKeyInfo
    of a composite public key (RFC 10073 section 5). Needs no optional
    package. Raises ``ValueError`` unless ``public_key`` is 1984 bytes."""
    return _hashlib.sha256(_cm().spki_der(public_key)).hexdigest()


def _check_members(obj: Dict[str, Any]) -> None:
    """JSON types of the members a ProtocolEnvelope is built from, apart
    from ``signature``, which the composite signature neither covers nor
    reads. Unknown members are left alone; the signature covers them."""
    def number(x: Any) -> bool:
        return isinstance(x, (int, float)) and not isinstance(x, bool)

    protocol = obj.get("protocol")
    if not isinstance(protocol, str) or not (
            protocol == PROTOCOL or protocol.startswith(PROTOCOL + ".")):
        raise _jcs_strict.Refused("protocol-mismatch", "protocol member is not %s" % PROTOCOL)
    rules = (
        ("timestamp", number),
        ("sender_id", lambda x: isinstance(x, str) and x != ""),
        ("receiver_id", lambda x: x is None or isinstance(x, str)),
        ("thought", lambda x: x is None or isinstance(x, str)),
        ("trust", lambda x: x is None or number(x)),
        ("task_context", lambda x: isinstance(x, dict)),
        ("last_vitals", lambda x: isinstance(x, dict)),
    )
    for name, ok in rules:
        if name not in obj or not ok(obj[name]):
            if name in ("receiver_id", "thought", "trust") and name not in obj:
                continue
            raise _jcs_strict.Refused("envelope-malformed", "member %r is missing or has the wrong type" % name)
    vrules = (
        ("category", lambda x: isinstance(x, str)),
        ("gate", lambda x: isinstance(x, str)),
        ("confidence", number),
        ("trust", number),
        ("coherence", lambda x: x is None or number(x)),
        ("forecast_risk", lambda x: x is None or isinstance(x, str)),
        ("mood", lambda x: x is None or isinstance(x, str)),
    )
    for name, ok in vrules:
        if name in obj["last_vitals"] and not ok(obj["last_vitals"][name]):
            raise _jcs_strict.Refused("envelope-malformed",
                                      "member last_vitals.%s has the wrong type" % name)


def _message(obj: Dict[str, Any]) -> bytes:
    """M, from a parsed object whose ``sig`` has ``suite`` and ``kid``."""
    body = {k: v for k, v in obj.items() if k != "signature"}
    body["sig"] = {"suite": obj["sig"]["suite"], "kid": obj["sig"]["kid"]}
    return _jcs_strict.canonical(body).encode("utf-8")


def _refuse_component_reuse(env: "ProtocolEnvelope", private_key: bytes) -> None:
    """Refuse when env.signature was made with this key's Ed25519 half."""
    if not env.signature:
        return
    try:
        from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
        public = Ed25519PrivateKey.from_private_bytes(bytes(private_key[32:])).public_key()
        public.verify(bytes.fromhex(env.signature), env.canonical_bytes())
    except Exception:
        return
    raise ValueError("this envelope's signature was made with the Ed25519 half of this "
                     "composite key; RFC 10073 (sections 3.1 and 9.3) does not allow a "
                     "component key to be used on its own. Sign with a separate Ed25519 key.")


def _composite_to_json(env: "ProtocolEnvelope", private_key: bytes) -> str:
    c = _cm()
    public_key = composite_public_key(private_key)
    _refuse_component_reuse(env, private_key)
    kid = composite_kid(public_key)
    try:
        obj = _jcs_strict.loads(env.to_json())
        if not isinstance(obj, dict):
            raise _jcs_strict.Refused("wire-not-object")
        obj["sig"] = {"suite": COMPOSITE_SUITE, "kid": kid}
        _check_members(obj)
        message = _message(obj)
    except _jcs_strict.Refused as e:
        raise ValueError("this envelope cannot carry a composite signature: %s (%s)"
                         % (e.reason, e.detail)) from None
    except (TypeError, ValueError) as e:
        raise ValueError("this envelope cannot carry a composite signature: %s" % e) from None
    try:
        value = c.sign(private_key, message, COMPOSITE_CONTEXT)
    except c.CompositeUnavailable as e:
        raise CompositeUnavailable(str(e)) from None
    obj["sig"] = {"suite": COMPOSITE_SUITE, "kid": kid, "value": value.hex()}
    # Same spelling as to_json(): numbers keep the form the legacy
    # signature was computed over, so a dual envelope verifies both ways.
    wire = json.dumps(obj, sort_keys=True, separators=(",", ":"))
    size = len(wire.encode("utf-8"))
    if size > _jcs_strict.MAX_BYTES:
        raise ValueError("this envelope cannot carry a composite signature: wire-too-large "
                         "(%d bytes with sig, more than %d)" % (size, _jcs_strict.MAX_BYTES))
    verdict = verify_composite(wire, public_key, sender_id=obj["sender_id"])
    if not verdict.valid:
        raise RuntimeError("the signature just made does not verify (%s)" % verdict.reason)
    return wire


def verify_composite(wire: Any, public_key: bytes, *,
                     sender_id: Optional[str]) -> CompositeVerdict:
    """Check the composite signature of a received styxx-handoff/1 envelope.

    ``wire``        the JSON text as received: ``str``, or UTF-8 ``bytes``.
                    Not a dict and not a ``ProtocolEnvelope``.
    ``public_key``  the 1984-byte composite public key the caller already
                    holds for this sender; never taken from the envelope. It
                    fixes the suite and the kid the envelope must name.
    ``sender_id``   the sender this key belongs to; the envelope's
                    ``sender_id`` must equal it. ``None`` skips that
                    comparison, for callers who make it themselves.

    Returns a :class:`CompositeVerdict` and never raises. ``"valid"`` needs
    the ML-DSA-65 signature and the Ed25519 signature to verify, both. When
    the installed libraries cannot check the ML-DSA half the answer is
    ``"cannot-verify"``; the Ed25519 half is not consulted on its own.

    Not checked here: freshness, replay and addressee. ``timestamp`` and
    ``receiver_id`` are covered by the signature; comparing them with the
    clock and the receiver's own name, keeping ``message_digest`` in a
    replay cache, and ``envelope.validate()`` are the caller's. The
    ``signature`` member is neither covered nor checked.
    """
    try:
        return _verify_composite(wire, public_key, sender_id)
    except Exception as e:                       # the promise: nothing escapes
        return _verdict("internal-error", type(e).__name__)


def _verify_composite(wire: Any, public_key: Any, sender_id: Any) -> CompositeVerdict:
    c = _cm()
    # 1. the received object, under the strict profile
    try:
        obj = _jcs_strict.loads(wire)
    except _jcs_strict.Refused as e:
        return _verdict(e.reason, e.detail)
    if not isinstance(obj, dict):
        return _verdict("wire-not-object")

    # 2. the sig member
    sig = obj.get("sig")
    if sig is None:
        return _verdict("sig-absent")
    if not isinstance(sig, dict) or set(sig) != {"suite", "kid", "value"} \
            or not all(isinstance(sig[m], str) for m in sig):
        return _verdict("sig-malformed", "sig must have exactly the string members suite, kid and value")
    # 3. the suite: the caller's key is a key of this suite, so any other is a mismatch
    if sig["suite"] != COMPOSITE_SUITE:
        return _verdict("suite-mismatch", "the key held is for %s" % COMPOSITE_SUITE)
    if not _KID_RE.match(sig["kid"]):
        return _verdict("sig-malformed", "kid is not 64 lowercase hex digits", suite=COMPOSITE_SUITE)
    if not _VALUE_RE.match(sig["value"]):
        return _verdict("sig-malformed", "value is not 6746 lowercase hex digits",
                        suite=COMPOSITE_SUITE, kid=sig["kid"])
    known = {"suite": COMPOSITE_SUITE, "kid": sig["kid"]}

    # 4. the key the caller holds, and the kid the envelope names
    if not isinstance(public_key, (bytes, bytearray)) or len(public_key) != c.PUBLIC_LEN:
        return _verdict("key-malformed", "the public key is %d bytes" % c.PUBLIC_LEN, **known)
    public_key = bytes(public_key)
    if not c.ed25519_key_acceptable(public_key[c.MLDSA_PUBLIC_LEN:]):
        return _verdict("key-malformed", "the Ed25519 half is not canonical or has small order", **known)
    if composite_kid(public_key) != sig["kid"]:
        return _verdict("kid-mismatch", "the envelope names another key", **known)

    # 5. the members, M, the sender
    try:
        _check_members(obj)
        message = _message(obj)
    except _jcs_strict.Refused as e:
        return _verdict(e.reason, e.detail, **known)
    if sender_id is not None and obj["sender_id"] != sender_id:
        return _verdict("sender-mismatch", "the envelope names another sender", **known)

    # 6. can this process run both halves? (RFC 10073 Appendix E, once per process)
    cap = c.capability()
    if not cap.available:
        return _verdict(cap.code, cap.reason, implementation=cap.library, **known)

    # 7. RFC 10073 Composite-ML-DSA.Verify
    try:
        good = c.verify(public_key, message, bytes.fromhex(sig["value"]), COMPOSITE_CONTEXT)
    except c.CompositeUnavailable as e:
        return _verdict("library-no-mldsa", str(e)[:120], implementation=cap.library, **known)
    if good is not True:
        return _verdict("signature-mismatch", implementation=cap.library, **known)

    # 8. hand back what the signature covers, read back from M itself. The
    #    object already met the profile in step 1; M can be longer than the
    #    wire and can spell a large whole double as digits, so the profile is
    #    not applied to M again.
    payload = _jcs_strict.loads_canonical(message)
    del payload["sig"]
    return _verdict("ok", payload=payload, envelope=ProtocolEnvelope.from_dict(payload),
                    message_digest=_hashlib.sha512(message).hexdigest(),
                    implementation=cap.library, **known)


__all__ += [
    "COMPOSITE_SUITE",
    "COMPOSITE_CONTEXT",
    "COMPOSITE_REASONS",
    "CompositeVerdict",
    "CompositeUnavailable",
    "composite_capability",
    "composite_kid",
    "composite_public_key",
    "generate_composite_keypair",
    "verify_composite",
]
