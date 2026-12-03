"""verify_composite and to_composite_json: every outcome, the attacks the
design names, and the promise never to raise. Tests marked "any library"
give the same verdict with or without cryptography; the rest skip, with the
reason, where the installed cryptography cannot run ML-DSA."""
from __future__ import annotations

import json
import random
import subprocess
import sys
from pathlib import Path

import pytest

from styxx import _composite_mldsa as C
from styxx import _jcs_strict as J
from styxx.handoff import (COMPOSITE_CONTEXT, COMPOSITE_REASONS, COMPOSITE_SUITE, ProtocolEnvelope, Vitals,
                           composite_capability, composite_kid, verify_composite)

FX = json.loads((Path(__file__).parent / "fixtures" / "handoff_composite_v1.json").read_text(encoding="utf-8"))
SK = bytes.fromhex(FX["keys"]["K1"]["private_key_hex"])
PK = bytes.fromhex(FX["keys"]["K1"]["public_key_hex"])
LEGACY_PK = bytes.fromhex(FX["keys"]["legacy"]["public_key_hex"])
POS = {c["name"]: c for c in FX["positive"]}
MIN = POS["minimal"]["wire"]


def need_mldsa():
    cap = composite_capability()
    if not cap.available:
        pytest.skip("could not import ML-DSA: " + cap.code + ": " + cap.reason)


def got(wire, pk=PK, sender="agent-a"):
    r = verify_composite(wire, pk, sender_id=sender)
    assert COMPOSITE_REASONS[r.reason] == r.status
    return r.status + "/" + r.reason


def edit(wire, f):
    o = json.loads(wire)
    f(o)
    return json.dumps(o, sort_keys=True, separators=(",", ":"))


def test_public_constants():
    assert COMPOSITE_SUITE == "id-MLDSA65-Ed25519-SHA512"
    assert COMPOSITE_CONTEXT == b"styxx-handoff-sig/1"
    assert set(COMPOSITE_REASONS.values()) == {"valid", "invalid", "cannot-verify"}
    assert [r for r, s in COMPOSITE_REASONS.items() if s == "cannot-verify"] == [
        "library-missing", "library-no-mldsa", "library-kat-failed", "internal-error"]
    assert composite_kid(PK) == FX["keys"]["K1"]["kid"]


@pytest.mark.parametrize("case", FX["positive"], ids=[c["name"] for c in FX["positive"]])
def test_fixture_bytes(case):
    """M, M' and the Ed25519 half are fixed; checks need no optional package."""
    from styxx.handoff import _message
    m = _message(J.loads(case["wire"]))
    assert m.decode("utf-8") == case["M"]
    assert C.message_representative(m, COMPOSITE_CONTEXT).hex() == case["m_prime_hex"]
    assert json.loads(case["wire"])["sig"]["value"][6618:] == case["ed25519_half_hex"]


@pytest.mark.parametrize("case", FX["positive"], ids=[c["name"] for c in FX["positive"]])
def test_positive(case):
    r = verify_composite(case["wire"], PK, sender_id="agent-a")
    if not composite_capability().available:
        assert r.status == "cannot-verify" and r.payload is None and not r
        return
    assert (r.status, r.reason, bool(r)) == ("valid", "ok", True)
    assert r.message_digest == case["message_digest"]
    assert r.payload == {k: v for k, v in J.loads(case["M"].encode()).items() if k != "sig"}
    assert "sig" not in r.payload and "signature" not in r.payload
    assert r.envelope.sender_id == "agent-a" and r.implementation


# ---- any library: structural verdicts --------------------------------------
STRUCTURAL = [
    ("sig removed", lambda w: edit(w, lambda o: o.pop("sig")), "invalid/sig-absent"),
    ("suite rewritten", lambda w: edit(w, lambda o: o["sig"].update(suite="id-MLDSA87-Ed448-SHAKE256")), "invalid/suite-mismatch"),
    ("kid rewritten", lambda w: edit(w, lambda o: o["sig"].update(kid="0" * 64)), "invalid/kid-mismatch"),
    ("kid upper case", lambda w: edit(w, lambda o: o["sig"].update(kid=o["sig"]["kid"].upper())), "invalid/sig-malformed"),
    ("value upper case", lambda w: edit(w, lambda o: o["sig"].update(value=o["sig"]["value"].upper())), "invalid/sig-malformed"),
    ("value one byte short", lambda w: edit(w, lambda o: o["sig"].update(value=o["sig"]["value"][:-2])), "invalid/sig-malformed"),
    ("extra member in sig", lambda w: edit(w, lambda o: o["sig"].update(x="1")), "invalid/sig-malformed"),
    ("sig not an object", lambda w: edit(w, lambda o: o.update(sig="x")), "invalid/sig-malformed"),
    ("protocol major 2", lambda w: edit(w, lambda o: o.update(protocol="styxx-handoff/2")), "invalid/protocol-mismatch"),
    ("timestamp a string", lambda w: edit(w, lambda o: o.update(timestamp="t")), "invalid/envelope-malformed"),
    ("sender_id missing", lambda w: edit(w, lambda o: o.pop("sender_id")), "invalid/envelope-malformed"),
    ("vitals confidence a bool", lambda w: edit(w, lambda o: o["last_vitals"].update(confidence=True)), "invalid/envelope-malformed"),
    ("duplicate name via escape", lambda w: w.replace('"task":"t"', '"task":"t","t\\u0061sk":"x"'), "invalid/wire-duplicate-name"),
    ("integer 2**53+1", lambda w: w.replace('"task":"t"', '"task":9007199254740993'), "invalid/wire-not-i-json"),
    ("lone surrogate", lambda w: w.replace('"task":"t"', '"task":"\\udc00"'), "invalid/wire-not-i-json"),
    ("noncharacter", lambda w: w.replace('"task":"t"', '"task":"\\uffff"'), "invalid/wire-not-i-json"),
    ("byte order mark", lambda w: "\ufeff" + w, "invalid/wire-not-json"),
    ("not JSON", lambda w: w[:-1], "invalid/wire-not-json"),
    ("an array", lambda w: "[" + w + "]", "invalid/wire-not-object"),
    ("too deep", lambda w: w.replace('"task":"t"', '"task":' + "[" * 70 + "]" * 70), "invalid/wire-too-deep"),
    ("too large", lambda w: w[:-1] + ',"pad":"' + "a" * (1 << 20) + '"}', "invalid/wire-too-large"),
    ("bytes not UTF-8", lambda w: w.encode()[:-1] + b"\xff", "invalid/wire-not-utf8"),
    ("a dict", lambda w: json.loads(w), "invalid/wire-type"),
]


@pytest.mark.parametrize("name, make, want", STRUCTURAL, ids=[s[0] for s in STRUCTURAL])
def test_structural_any_library(name, make, want):
    assert got(make(MIN)) == want


def test_key_and_sender_any_library():
    assert got(MIN, pk=PK[:-1]) == "invalid/key-malformed"
    assert got(MIN, pk=PK[:1952] + bytes.fromhex("ec" + "ff" * 30 + "7f")) == "invalid/key-malformed"   # order 2
    assert got(MIN, pk="x" * 1984) == "invalid/key-malformed"
    assert got(MIN, sender="agent-b") == "invalid/sender-mismatch"
    assert got(ProtocolEnvelope(sender_id="a")) == "invalid/wire-type"


def test_legacy_only_envelope_is_not_a_composite_pass():
    legacy_only = json.loads(POS["dual-with-legacy-signature"]["wire"])
    del legacy_only["sig"]
    assert got(json.dumps(legacy_only)) == "invalid/sig-absent"


# ---- with ML-DSA -----------------------------------------------------------
def test_tampering_with_signed_members():
    need_mldsa()
    for f in (lambda o: o.update(extra=1), lambda o: o["task_context"].update(more=1),
              lambda o: o.update(receiver_id="agent-z"), lambda o: o.update(timestamp=1700000001.0)):
        assert got(edit(MIN, f)) == "invalid/signature-mismatch"
    nfd = POS["non-ascii-nested"]["wire"].replace("caf\\u00e9", "cafe\\u0301")
    assert got(nfd) == "invalid/signature-mismatch"


def test_signature_member_is_neither_covered_nor_read():
    need_mldsa()
    for value in ("ab" * 64, 5, {"a": 1}, None, [True]):
        r = verify_composite(edit(MIN, lambda o: o.update(signature=value)), PK, sender_id="agent-a")
        assert (r.status, r.reason) == ("valid", "ok") and "signature" not in r.payload


def test_component_halves():
    need_mldsa()
    raw = bytes.fromhex(json.loads(MIN)["sig"]["value"])
    legacy = bytes.fromhex(json.loads(POS["dual-with-legacy-signature"]["wire"])["signature"])
    for value in (bytes(3309) + raw[3309:], raw[:3309] + bytes(64), raw[:3309] + legacy):
        assert got(edit(MIN, lambda o: o["sig"].update(value=value.hex()))) == "invalid/signature-mismatch"
    e = ProtocolEnvelope.from_json(MIN)
    e.signature = raw[3309:].hex()
    assert e.verify(PK[1952:]) is False          # the Ed25519 half is not a legacy signature


def test_number_spelling_gives_the_same_payload():
    need_mldsa()
    a = verify_composite(MIN, PK, sender_id="agent-a")
    b = verify_composite(MIN.replace('"confidence":1.0', '"confidence":1E0'), PK, sender_id="agent-a")
    assert a.valid and b.valid and a.payload == b.payload and a.message_digest == b.message_digest
    assert type(a.payload["last_vitals"]["confidence"]) is type(b.payload["last_vitals"]["confidence"]) is int


@pytest.mark.parametrize("x", [1e16, 2.0 ** 53, 2.0 ** 60, 1.7e18, -1e20, 1e21])
def test_large_whole_doubles_sign_and_verify(x):
    """RFC 8785 writes a whole double below 1e21 as plain digits in M."""
    need_mldsa()
    wire = ProtocolEnvelope(sender_id="agent-a", task_context={"x": x}).to_composite_json(SK)
    r = verify_composite(wire, PK, sender_id="agent-a")
    assert (r.status, r.reason) == ("valid", "ok")
    assert r.payload["task_context"]["x"] == x and type(r.payload["task_context"]["x"]) is float


def test_signed_bytes_may_be_longer_than_the_wire_limit():
    need_mldsa()
    wire = ProtocolEnvelope(sender_id="agent-a", task_context={"xs": [1e20] * 60000}).to_composite_json(SK)
    from styxx.handoff import _message
    assert len(wire.encode()) <= J.MAX_BYTES < len(_message(J.loads(wire)))
    r = verify_composite(wire, PK, sender_id="agent-a")
    assert (r.status, r.reason) == ("valid", "ok")
    assert r.payload["task_context"]["xs"] == [1e20] * 60000


def test_round_trip_and_dual_envelope():
    need_mldsa()
    seed = bytes.fromhex(FX["keys"]["legacy"]["seed_hex"])
    env = ProtocolEnvelope(sender_id="agent-a", task_context={"task": "t"},
                           last_vitals=Vitals(category="reasoning", confidence=0.9, gate="pass", trust=0.9))
    env.sign(seed)
    before = env.to_json()
    wire = env.to_composite_json(SK)
    assert env.to_json() == before
    assert verify_composite(wire, PK, sender_id="agent-a").valid
    assert ProtocolEnvelope.from_json(wire).verify(LEGACY_PK) is True


def test_signing_refuses_what_it_cannot_carry():
    need_mldsa()
    with pytest.raises(ValueError, match="wire-not-i-json"):
        ProtocolEnvelope(sender_id="a", task_context={"n": 2 ** 53}).to_composite_json(SK)
    with pytest.raises(ValueError, match="wire-not-i-json"):
        ProtocolEnvelope(sender_id="a", thought="\ufdd0").to_composite_json(SK)
    near_limit = ProtocolEnvelope(sender_id="a", task_context={"pad": "a" * (J.MAX_BYTES - 3000)})
    assert len(near_limit.to_json()) <= J.MAX_BYTES
    with pytest.raises(ValueError, match="wire-too-large"):
        near_limit.to_composite_json(SK)                 # sig adds about 6,900 bytes
    with pytest.raises(ValueError):
        ProtocolEnvelope(sender_id="a").to_composite_json(SK[:-1])
    env = ProtocolEnvelope(sender_id="a")
    env.sign(SK[32:])
    with pytest.raises(ValueError, match="Ed25519 half"):
        env.to_composite_json(SK)


def test_a_library_that_accepts_everything_is_caught(monkeypatch):
    need_mldsa()
    from cryptography.hazmat.primitives.asymmetric import mldsa
    real = mldsa.MLDSA65PublicKey

    class AcceptAll:
        @classmethod
        def from_public_bytes(cls, b):
            real.from_public_bytes(b)
            return cls()

        def verify(self, *a, **k):
            return None

    raw = bytes.fromhex(json.loads(MIN)["sig"]["value"])
    monkeypatch.setattr(mldsa, "MLDSA65PublicKey", AcceptAll)
    try:
        composite_capability(refresh=True)
        assert got(edit(MIN, lambda o: o["sig"].update(value=(bytes(3309) + raw[3309:]).hex()))) \
            == "cannot-verify/library-kat-failed"
    finally:
        monkeypatch.undo()
        composite_capability(refresh=True)
    assert got(MIN) == "valid/ok"


def test_never_raises():
    rng = random.Random(10073)
    base = MIN.encode()
    for _ in range(600):
        b = bytearray(base)
        for _ in range(rng.randint(1, 3)):
            i = rng.randrange(len(b))
            b[i] = rng.randrange(256)
        r = verify_composite(bytes(b), PK, sender_id="agent-a")
        assert r.status in ("valid", "invalid", "cannot-verify")
        if r.valid:
            assert J.canonical(J.loads(bytes(b))) == J.canonical(J.loads(base))
    for w in (None, 0, [], {}, b"", "", "null", "{}", "\ud800", MIN):
        for k in (None, b"", PK, "x", 5):
            for s in (None, "agent-a", 7):
                verify_composite(w, k, sender_id=s)


def test_import_loads_no_cryptography():
    code = "import sys, styxx.handoff; print(any(m.startswith('cryptography') for m in sys.modules))"
    out = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, check=True).stdout
    assert out.strip() == "False"
