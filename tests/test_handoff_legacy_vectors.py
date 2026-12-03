"""styxx-handoff/1 Ed25519 envelopes behave exactly as styxx 8.0.3 made and
checked them. The fixture was frozen from the unmodified 8.0.3 module
(sha256 e9056651..., git blob e00cfdbe...). Needs cryptography only for the
signing rows."""
from __future__ import annotations

import json
from pathlib import Path

import pytest

from styxx.handoff import ProtocolEnvelope

V = json.loads((Path(__file__).parent / "fixtures" / "handoff_legacy_ed25519_8_0_3.json").read_text(encoding="utf-8"))
SEED = bytes.fromhex(V["test_key"]["seed_hex"])
PK = bytes.fromhex(V["test_key"]["public_key_hex"])
CASES = V["cases"]


def test_fixture_names_the_module_it_was_frozen_from():
    assert V["made_by"]["module_sha256"].startswith("e90566510cb2d310")
    assert len(CASES) == 6


@pytest.mark.parametrize("case", CASES, ids=[c["name"] for c in CASES])
def test_reserialisation_and_canonical_bytes_unchanged(case):
    env = ProtocolEnvelope.from_json(case["wire"])
    assert env.to_json() == case["reserialized"]
    assert env.canonical_bytes().hex() == case["canonical_bytes_hex"]
    assert env.signature == case["signature"]


@pytest.mark.parametrize("case", CASES, ids=[c["name"] for c in CASES])
def test_validate_unchanged(case):
    env = ProtocolEnvelope.from_json(case["wire"])
    try:
        env.validate()
        ok = True
    except Exception:
        ok = False
    assert ok is case["validate_ok"]


@pytest.mark.parametrize("case", CASES, ids=[c["name"] for c in CASES])
def test_signatures_unchanged(case):
    pytest.importorskip("cryptography")
    env = ProtocolEnvelope.from_json(case["wire"])
    assert env.verify(PK) is True
    for t in case["tampered"]:
        assert ProtocolEnvelope.from_json(t["wire"]).verify(PK) is False, t["what"]
    env.signature = None
    env.sign(SEED)
    assert env.signature == case["signature"]


def test_constructor_fields_unchanged():
    from dataclasses import fields
    assert [f.name for f in fields(ProtocolEnvelope)] == [
        "sender_id", "task_context", "last_vitals", "receiver_id", "thought", "trust",
        "timestamp", "protocol", "signature"]
