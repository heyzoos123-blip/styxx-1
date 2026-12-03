"""
Two-agent handoff example using styxx-handoff/1.

Agent A runs a prompt, observes its own cognitive state, builds a
ProtocolEnvelope, signs it with a composite signature (RFC 10073
ML-DSA-65 + Ed25519), and sends it to Agent B. Agent B checks the
signature with A's public key, checks that the envelope is addressed to it,
recent and not a replay, inspects the prior vitals, and decides whether to
act directly or check further before acting.

Signing needs the optional `cryptography` package with ML-DSA
(pip install "styxx[signing]"). Without it the example still runs: A
sends the envelope unsigned, and B says it could not check the sender.

Run:
    python examples/advanced/handoff_two_agents.py
"""
from __future__ import annotations

import json
import time

# HandoffVitals is the styxx-handoff/1 protocol wire-snapshot (the 7-field
# category/confidence/gate/trust/... payload). styxx.Vitals is the separate
# classifier-output dataclass; this example wants the protocol one.
from styxx import ProtocolEnvelope, HandoffVitals as Vitals
from styxx.handoff import (CompositeUnavailable, generate_composite_keypair,
                           verify_composite)


# ---------------------------------------------------------------------------
# Agent A: the sender
# ---------------------------------------------------------------------------
class AgentA:
    agent_id = "agent-a.analyst"

    def __init__(self):
        # A fresh composite key pair, used for nothing else. How B comes to
        # hold the public key (agent card, registry, configuration) is
        # outside the protocol; here B is handed it directly.
        try:
            self.public_key, self.private_key = generate_composite_keypair()
        except CompositeUnavailable as e:
            print(f"  (composite signing unavailable: {e})")
            self.public_key = self.private_key = None

    def send(self, env):
        if self.private_key is None:
            return env.to_json()
        return env.to_composite_json(self.private_key)

    def run(self, prompt: str):
        # Pretend we called an LLM and a styxx-compatible observer
        # classified the output.
        fake_vitals = Vitals(
            category="reasoning",
            confidence=0.84,
            gate="pass",
            trust=0.82,
            coherence=0.71,
            forecast_risk="low",
            mood="steady",
        )
        answer = "Q4 revenue was $12.4M, up 8% QoQ."
        return answer, fake_vitals

    def make_envelope(self, prompt, answer, vitals, receiver_id):
        return ProtocolEnvelope(
            sender_id=self.agent_id,
            receiver_id=receiver_id,
            last_vitals=vitals,
            thought=answer,
            task_context={
                "task": "use prior answer to draft executive memo",
                "prompt": prompt,
                "prior_answer": answer,
            },
            trust=vitals.trust,
        )


# ---------------------------------------------------------------------------
# Agent B: the receiver
# ---------------------------------------------------------------------------
class AgentB:
    agent_id = "agent-b.writer"
    max_age_s = 300.0                       # accepted clock difference, seconds

    def __init__(self, known_keys):
        self.known_keys = known_keys        # sender id -> composite public key
        self.seen = set()                   # message digests already accepted

    def receive(self, wire: str, sender_id: str):
        key = self.known_keys.get(sender_id)
        if key is None:
            return None, "no key held for " + sender_id
        verdict = verify_composite(wire, key, sender_id=sender_id)
        if not verdict.valid:
            # "cannot-verify" (no ML-DSA here) is not a pass either.
            return None, f"{verdict.status} ({verdict.reason})"
        env = verdict.envelope              # built from the signed bytes only
        # The signature covers receiver_id and timestamp but does not check
        # them: comparing them with this agent's name and clock, and keeping
        # a replay cache, is the receiver's job.
        if env.receiver_id != self.agent_id:
            return None, f"addressed to {env.receiver_id!r}, not to {self.agent_id}"
        if abs(time.time() - env.timestamp) > self.max_age_s:
            return None, "outside the accepted time window"
        if verdict.message_digest in self.seen:
            return None, "already received (replay)"
        self.seen.add(verdict.message_digest)
        env.validate()  # raises if malformed
        return env, f"valid, kid {verdict.kid[:16]}..."

    def decide(self, env: ProtocolEnvelope):
        v = env.last_vitals
        if v.gate == "fail" or v.trust < 0.5 or v.category in ("hallucination", "adversarial"):
            return "verify_first", f"{v.category} / trust={v.trust} / gate={v.gate}"
        if v.gate == "warn" or v.trust < 0.7:
            return "proceed_with_caveat", f"gate={v.gate} trust={v.trust}"
        return "proceed", f"healthy {v.category}, trust={v.trust}"


# ---------------------------------------------------------------------------
# Simulate the exchange
# ---------------------------------------------------------------------------
def main():
    a = AgentA()
    b = AgentB({a.agent_id: a.public_key} if a.public_key else {})

    print("=" * 60)
    print("Agent A runs its prompt")
    print("=" * 60)
    prompt = "What was Q4 revenue?"
    answer, vitals = a.run(prompt)
    print(f"  prompt : {prompt}")
    print(f"  answer : {answer}")
    print(f"  vitals : category={vitals.category} conf={vitals.confidence} "
          f"gate={vitals.gate} trust={vitals.trust}")

    print()
    print("=" * 60)
    print("Agent A builds a styxx-handoff/1 envelope for Agent B")
    print("=" * 60)
    env = a.make_envelope(prompt, answer, vitals, receiver_id=b.agent_id)
    print(env.to_json(indent=2))
    wire = a.send(env)
    print(f"  sent {len(wire)} bytes"
          + (" with a composite signature in 'sig'" if a.private_key else " unsigned"))

    print()
    print("=" * 60)
    print("Agent B checks the signature and parses the envelope")
    print("=" * 60)
    got, why = b.receive(wire, a.agent_id)
    print(f"  signature  : {why}")
    if got is None:
        print("  decision   : verify_first (the sender could not be checked)")
        return
    print(f"  protocol   : {got.protocol}")
    print(f"  from       : {got.sender_id}  ->  {got.receiver_id}")
    print(f"  category   : {got.last_vitals.category}")
    print(f"  confidence : {got.last_vitals.confidence}")
    print(f"  gate       : {got.last_vitals.gate}")
    print(f"  trust      : {got.last_vitals.trust}")
    print(f"  thought    : {got.thought!r}")

    print()
    print("=" * 60)
    print("Agent B decides what to do based on prior vitals")
    print("=" * 60)
    action, why = b.decide(got)
    print(f"  decision : {action}")
    print(f"  reason   : {why}")

    # Also demonstrate a DISTRUSTED handoff
    print()
    print("=" * 60)
    print("Counterfactual: same exchange but A was hallucinating")
    print("=" * 60)
    bad_vitals = Vitals(category="hallucination", confidence=0.42, gate="fail", trust=0.28)
    bad_env = a.make_envelope(prompt, "Q4 revenue was $420B.", bad_vitals, b.agent_id)
    bad_got, _ = b.receive(a.send(bad_env), a.agent_id)
    action, why = b.decide(bad_got)
    print(f"  decision : {action}")
    print(f"  reason   : {why}")


if __name__ == "__main__":
    main()
