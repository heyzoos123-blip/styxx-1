"""RFC 10073 id-MLDSA65-Ed25519-SHA512 against its Appendix E vector
(styxx/_data/rfc10073_mldsa65_ed25519.json, the RFC's test case without x5c
and sk_pkcs8). Byte layout checks need no optional package; the signature
checks need cryptography with ML-DSA and skip without it."""
from __future__ import annotations

import base64
import hashlib
import json
from pathlib import Path

import pytest

import styxx
from styxx import _composite_mldsa as C

DATA = Path(styxx.__file__).parent / "_data" / "rfc10073_mldsa65_ed25519.json"
V = {k: base64.b64decode(v) for k, v in json.loads(DATA.read_text()).items() if k in ("m", "ctx", "pk", "sk", "s", "sWithContext")}


def need_mldsa():
    cap = C.capability()
    if not cap.available:
        pytest.skip("could not import ML-DSA: " + cap.code + ": " + cap.reason)


def test_vector_file_is_the_rfc_case():
    assert hashlib.sha256(DATA.read_bytes()).hexdigest() == "7b2cebbf0e340aecce8506558d1fe9e43ed7a5ec7cdcfd0e19a66bf7cdeacc43"
    assert [len(V[k]) for k in ("pk", "sk", "s", "sWithContext")] == [1984, 64, 3373, 3373]
    assert V["m"] == b"The quick brown fox jumps over the lazy dog."


def test_constants_and_layout():
    assert C.PREFIX == b"CompositeAlgorithmSignatures2025" and len(C.PREFIX) == 32
    assert C.LABEL == b"COMPSIG-MLDSA65-Ed25519-SHA512" and len(C.LABEL) == 30
    assert (C.PUBLIC_LEN, C.PRIVATE_LEN, C.SIGNATURE_LEN) == (1984, 64, 3373)
    mp = C.message_representative(V["m"], b"")
    assert mp == C.PREFIX + C.LABEL + b"\x00" + hashlib.sha512(V["m"]).digest()
    assert len(C.spki_der(V["pk"])) == 2005
    assert hashlib.sha256(C.spki_der(V["pk"])).hexdigest() == "741e9189543b49f89aad6d81ea14acb74b3c32bd94373fb4cd84062549990fc4"


def test_ed25519_screen():
    assert not C.ed25519_key_acceptable(bytes(32))
    assert not C.ed25519_key_acceptable(b"\x01" + bytes(31))
    assert not C.ed25519_key_acceptable(bytes.fromhex("eeffffffffffffffffffffffffffffffffffffffffffffffffffffffffffff7f"))
    assert C.ed25519_key_acceptable(V["pk"][1952:])


def test_rfc_signatures_verify_and_variants_do_not():
    need_mldsa()
    pk, m, ctx = V["pk"], V["m"], V["ctx"]
    assert C.verify(pk, m, V["s"], b"") is True
    assert C.verify(pk, m, V["sWithContext"], ctx) is True
    assert C.verify(pk, m, V["sWithContext"], b"") is False
    assert C.verify(pk, m + b"!", V["s"], b"") is False
    for i in (0, 3308, 3309, 3372):
        bad = bytearray(V["s"]); bad[i] ^= 1
        assert C.verify(pk, m, bytes(bad), b"") is False, i


def test_rfc_private_key_derives_pk_and_signs_anew():
    need_mldsa()
    assert C.public_key_from_private(V["sk"]) == V["pk"]
    sig = C.sign(V["sk"], V["m"], V["ctx"])
    assert sig[3309:] == V["sWithContext"][3309:]           # Ed25519 is deterministic
    assert C.verify(V["pk"], V["m"], sig, V["ctx"]) is True


@pytest.mark.parametrize("args", [
    (b"", b"", b"", b""), (None, b"", b"", b""), ("x", b"", b"", b""),
    (bytes(1984), b"m", bytes(3373), b"c" * 256),
])
def test_verify_is_false_on_malformed_input(args):
    assert C.verify(*args) is False
