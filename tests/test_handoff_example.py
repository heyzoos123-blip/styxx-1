"""The repository's handoff example signs and checks an envelope end to end
when ML-DSA is available, and says why it cannot otherwise."""
from __future__ import annotations

import runpy
from pathlib import Path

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
