# -*- coding: utf-8 -*-
"""
styxx._composite_mldsa -- RFC 10073 Composite ML-DSA, one algorithm (private).

Composite-ML-DSA KeyGen, Sign and Verify (RFC 10073 section 3) and the byte
forms of section 4, for exactly one registered algorithm:

    id-MLDSA65-Ed25519-SHA512      OID 1.3.6.1.5.5.7.6.48

The message representative, the two component calls, the label used as the
ML-DSA context and the concatenations are the RFC's. Public entry points live
in ``styxx.handoff``; this module is not part of the public API.

Limits, stated plainly:

* A composite signature verifies only when the ML-DSA-65 signature AND the
  Ed25519 signature both verify. Nothing here reports on one half alone.
* It needs the optional ``cryptography`` package built with ML-DSA. Whether
  the installed build can do the job is found out by running it on the
  RFC 10073 Appendix E answers (``capability()``), never by reading a
  version number. Without it ``verify`` raises ``CompositeUnavailable``.
* It stores no keys. A private key is 64 bytes the caller keeps.
* The component keys of a composite key must not be used anywhere else,
  including as a plain Ed25519 key (RFC 10073 sections 3.1 and 9.3).
"""

from __future__ import annotations

import base64
import hashlib
import json
import os
import secrets
from dataclasses import dataclass
from typing import Optional

#: RFC 10073 section 2.2: ASCII "CompositeAlgorithmSignatures2025".
PREFIX = b"CompositeAlgorithmSignatures2025"

NAME = "id-MLDSA65-Ed25519-SHA512"
OID = "1.3.6.1.5.5.7.6.48"
LABEL = b"COMPSIG-MLDSA65-Ed25519-SHA512"        # RFC 10073 section 7
MLDSA_PUBLIC_LEN = 1952
MLDSA_SIGNATURE_LEN = 3309
ED25519_LEN = 32
ED25519_SIGNATURE_LEN = 64
PUBLIC_LEN = MLDSA_PUBLIC_LEN + ED25519_LEN       # 1984
PRIVATE_LEN = 32 + ED25519_LEN                    # 64: ML-DSA seed || Ed25519 seed
SIGNATURE_LEN = MLDSA_SIGNATURE_LEN + ED25519_SIGNATURE_LEN   # 3373
#: DER header of the SubjectPublicKeyInfo (RFC 10073 section 5).
SPKI_PREFIX = bytes.fromhex("308207d1300a06082b06010505070630038207c100")

_VECTOR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "_data",
                       "rfc10073_mldsa65_ed25519.json")


class CompositeUnavailable(RuntimeError):
    """The installed libraries cannot run both halves of the composite."""


def message_representative(message: bytes, ctx: bytes) -> bytes:
    """M' = Prefix || Label || len(ctx) || ctx || SHA-512(M)  (RFC 10073 3.2)."""
    if len(ctx) > 255:
        raise ValueError("ctx is longer than 255 bytes")
    return PREFIX + LABEL + bytes([len(ctx)]) + bytes(ctx) + hashlib.sha512(bytes(message)).digest()


def spki_der(public_key: bytes) -> bytes:
    """DER SubjectPublicKeyInfo of a composite public key (RFC 10073 section 5)."""
    if not isinstance(public_key, (bytes, bytearray)) or len(public_key) != PUBLIC_LEN:
        raise ValueError("a %s public key is %d bytes" % (NAME, PUBLIC_LEN))
    return SPKI_PREFIX + bytes(public_key)


# ---------------------------------------------------------------------------
# Ed25519 public key screen: the two checks libsodium makes before verifying
# ---------------------------------------------------------------------------

_P = (1 << 255) - 19
#: Encodings (sign bit cleared) of the points of order 1, 2, 4 and 8, as in
#: libsodium's ge25519_has_small_order.
_SMALL_ORDER = tuple(bytes.fromhex(h) for h in (
    "0000000000000000000000000000000000000000000000000000000000000000",
    "0100000000000000000000000000000000000000000000000000000000000000",
    "26e8958fc2b227b045c3f489f2ef98f0d5dfac05d3c63339b13802886d53fc05",
    "c7176a703d4dd84fba3c0b760d10670f2a2053fa2c39ccc64ec7fd7792ac037a",
    "ecffffffffffffffffffffffffffffffffffffffffffffffffffffffffffff7f",
    "edffffffffffffffffffffffffffffffffffffffffffffffffffffffffffff7f",
    "eeffffffffffffffffffffffffffffffffffffffffffffffffffffffffffff7f",
))


def ed25519_key_acceptable(key: bytes) -> bool:
    """False for a non-canonical encoding (y >= p) or a point of small order."""
    if len(key) != ED25519_LEN:
        return False
    masked = bytes(key[:31]) + bytes([key[31] & 0x7F])
    if int.from_bytes(masked, "little") >= _P:
        return False
    return masked not in _SMALL_ORDER


# ---------------------------------------------------------------------------
# capability: found out by running the RFC 10073 Appendix E answers
# ---------------------------------------------------------------------------

@dataclass(frozen=True)
class Capability:
    available: bool
    code: str                        # "ok" | "library-missing" | "library-no-mldsa" | "library-kat-failed"
    reason: str
    library: Optional[str] = None    # e.g. "cryptography 50.0.1 (OpenSSL 4.0.2 ...)"


_capability_cache: Optional[Capability] = None


def _primitives():
    from cryptography.exceptions import InvalidSignature, UnsupportedAlgorithm
    from cryptography.hazmat.primitives.asymmetric import ed25519, mldsa
    return ed25519, mldsa, InvalidSignature, UnsupportedAlgorithm


def _raw_public(key) -> bytes:
    from cryptography.hazmat.primitives import serialization
    return key.public_bytes(encoding=serialization.Encoding.Raw,
                            format=serialization.PublicFormat.Raw)


def _halves_verify(public_key: bytes, message: bytes, signature: bytes, ctx: bytes):
    """(ML-DSA half verifies, Ed25519 half verifies), each checked on its own."""
    ed25519, mldsa, InvalidSignature, _ = _primitives()
    m_prime = message_representative(message, ctx)
    ml_pk = mldsa.MLDSA65PublicKey.from_public_bytes(public_key[:MLDSA_PUBLIC_LEN])
    ed_pk = ed25519.Ed25519PublicKey.from_public_bytes(public_key[MLDSA_PUBLIC_LEN:])
    try:
        ml_pk.verify(signature[:MLDSA_SIGNATURE_LEN], m_prime, LABEL)
        ml = True
    except InvalidSignature:
        ml = False
    try:
        ed_pk.verify(signature[MLDSA_SIGNATURE_LEN:], m_prime)
        ed = True
    except InvalidSignature:
        ed = False
    return ml, ed


def _flip(b: bytes, i: int) -> bytes:
    x = bytearray(b)
    x[i] ^= 1
    return bytes(x)


def _known_answers() -> Optional[str]:
    """None when the library reproduces RFC 10073 Appendix E, else what failed."""
    with open(_VECTOR, "rb") as f:
        rec = json.loads(f.read().decode("ascii"))
    d = {k: base64.b64decode(rec[k]) for k in ("m", "ctx", "pk", "sk", "s", "sWithContext")}
    m, ctx, pk, sk = d["m"], d["ctx"], d["pk"], d["sk"]
    ed25519, mldsa, _, _ = _primitives()
    derived = (_raw_public(mldsa.MLDSA65PrivateKey.from_seed_bytes(sk[:32]).public_key())
               + _raw_public(ed25519.Ed25519PrivateKey.from_private_bytes(sk[32:]).public_key()))
    if derived != pk:
        return "key generation from the RFC 10073 seeds"
    checks = (
        ("s, empty context", d["s"], b"", (True, True)),
        ("sWithContext", d["sWithContext"], ctx, (True, True)),
        ("s with one ML-DSA bit changed", _flip(d["s"], 100), b"", (False, True)),
        ("s with one Ed25519 bit changed", _flip(d["s"], MLDSA_SIGNATURE_LEN + 10), b"", (True, False)),
        ("sWithContext under the empty context", d["sWithContext"], b"", (False, False)),
    )
    for what, sig, c, want in checks:
        if _halves_verify(pk, m, sig, c) != want:
            return what
    return None


def _probe() -> Capability:
    try:
        import cryptography
    except Exception as e:
        return Capability(False, "library-missing",
                          "could not import the 'cryptography' package (%s)" % type(e).__name__)
    lib = "cryptography %s" % getattr(cryptography, "__version__", "?")
    try:
        from cryptography.hazmat.backends.openssl import backend
        lib += " (%s)" % backend.openssl_version_text()
    except Exception:
        pass
    try:
        _primitives()
    except Exception as e:
        return Capability(False, "library-no-mldsa",
                          "this cryptography build has no ML-DSA (%s)" % type(e).__name__, lib)
    try:
        failed = _known_answers()
    except Exception as e:
        return Capability(False, "library-no-mldsa",
                          "ML-DSA-65 could not run (%s)" % type(e).__name__, lib)
    if failed is not None:
        return Capability(False, "library-kat-failed",
                          "the RFC 10073 Appendix E answer did not reproduce: " + failed, lib)
    return Capability(True, "ok", "ok", lib)


def capability(refresh: bool = False) -> Capability:
    """Can this process sign and verify the composite? Decided by running it."""
    global _capability_cache
    if _capability_cache is None or refresh:
        _capability_cache = _probe()
    return _capability_cache


def _require() -> None:
    cap = capability()
    if not cap.available:
        raise CompositeUnavailable(cap.code + ": " + cap.reason)


# ---------------------------------------------------------------------------
# RFC 10073 sections 3 and 4
# ---------------------------------------------------------------------------

def generate_private_key() -> bytes:
    """mldsaSeed || Ed25519 seed: two independent 32-byte draws (RFC 10073 4.2).

    Never assemble a composite key from a key that already exists.
    """
    return secrets.token_bytes(32) + secrets.token_bytes(ED25519_LEN)


def public_key_from_private(private_key: bytes) -> bytes:
    """mldsaPK || Ed25519 PK (RFC 10073 4.1) of a 64-byte composite private key."""
    if not isinstance(private_key, (bytes, bytearray)) or len(private_key) != PRIVATE_LEN:
        raise ValueError("a %s private key is %d bytes (ML-DSA seed || Ed25519 seed)"
                         % (NAME, PRIVATE_LEN))
    _require()
    ed25519, mldsa, _, _ = _primitives()
    ml = mldsa.MLDSA65PrivateKey.from_seed_bytes(bytes(private_key[:32]))
    ed = ed25519.Ed25519PrivateKey.from_private_bytes(bytes(private_key[32:]))
    return _raw_public(ml.public_key()) + _raw_public(ed.public_key())


def sign(private_key: bytes, message: bytes, ctx: bytes) -> bytes:
    """Composite-ML-DSA.Sign(sk, M, ctx) -> mldsaSig || Ed25519 sig."""
    if not isinstance(private_key, (bytes, bytearray)) or len(private_key) != PRIVATE_LEN:
        raise ValueError("a %s private key is %d bytes" % (NAME, PRIVATE_LEN))
    m_prime = message_representative(message, ctx)
    _require()
    ed25519, mldsa, _, _ = _primitives()
    ml = mldsa.MLDSA65PrivateKey.from_seed_bytes(bytes(private_key[:32]))
    ed = ed25519.Ed25519PrivateKey.from_private_bytes(bytes(private_key[32:]))
    sig = ml.sign(m_prime, LABEL) + ed.sign(m_prime)     # ML-DSA context = Label
    if len(sig) != SIGNATURE_LEN:
        raise RuntimeError("component signature of unexpected length")
    return sig


def verify(public_key: bytes, message: bytes, signature: bytes, ctx: bytes) -> bool:
    """Composite-ML-DSA.Verify(pk, M, s, ctx) -> True or False.

    False for every malformed input and for a signature either half of which
    does not verify. Raises CompositeUnavailable, deciding nothing, when the
    libraries cannot run both halves.
    """
    if not all(isinstance(x, (bytes, bytearray)) for x in (public_key, message, signature, ctx)):
        return False
    if len(ctx) > 255 or len(public_key) != PUBLIC_LEN or len(signature) != SIGNATURE_LEN:
        return False
    public_key, signature = bytes(public_key), bytes(signature)
    if not ed25519_key_acceptable(public_key[MLDSA_PUBLIC_LEN:]):
        return False
    _require()
    _, _, _, UnsupportedAlgorithm = _primitives()
    try:
        ml, ed = _halves_verify(public_key, bytes(message), signature, bytes(ctx))
    except UnsupportedAlgorithm as e:
        raise CompositeUnavailable(str(e)) from e
    except ValueError:
        return False                 # a public key either library refuses
    return ml is True and ed is True
