"""The repository's handoff example signs and checks an envelope end to end
when ML-DSA is available, and says why it cannot otherwise."""
from __future__ import annotations

import runpy
from pathlib import Path

import pytest

from styxx.handoff import composite_capability

EXAMPLE = Path(__file__).resolve().parent.parent / "examples" / "advanced" / "handoff_two_agents.py"


def test_example_signs_and_verifies_end_to_end(capsys):
    runpy.run_path(str(EXAMPLE), run_name="__main__")
    out = capsys.readouterr().out
    cap = composite_capability()
    if cap.available:
        assert "with a composite signature in 'sig'" in out
        assert "signature  : valid, kid " in out
        assert "decision : proceed" in out
        assert "decision : verify_first" in out          # the counterfactual
    else:
        assert "composite signing unavailable: " + cap.code in out
        assert "decision   : verify_first (the sender could not be checked)" in out


def test_receiver_checks_addressee_freshness_and_replay():
    cap = composite_capability()
    if not cap.available:
        pytest.skip("could not import ML-DSA: " + cap.code + ": " + cap.reason)
    ns = runpy.run_path(str(EXAMPLE), run_name="handoff_example")
    a = ns["AgentA"]()
    b = ns["AgentB"]({a.agent_id: a.public_key})
    answer, vitals = a.run("q")
    wire = a.send(a.make_envelope("q", answer, vitals, receiver_id=b.agent_id))
    assert b.receive(wire, a.agent_id)[0] is not None
    assert b.receive(wire, a.agent_id) == (None, "already received (replay)")
    other = a.send(a.make_envelope("q", answer, vitals, receiver_id="agent-c"))
    assert b.receive(other, a.agent_id) == (None, "addressed to 'agent-c', not to agent-b.writer")
    old = a.make_envelope("q", answer, vitals, receiver_id=b.agent_id)
    old.timestamp -= 3600
    assert b.receive(a.send(old), a.agent_id) == (None, "outside the accepted time window")
