# styxx-handoff/1 — Agent-to-Agent Handoff Protocol

**Version:** 1.0
**Status:** Stable
**Wire format:** JSON (UTF-8)
**Transport:** any (HTTP, stdio, queue, file — the protocol is transport-agnostic)

## Table of Contents

1. [Overview](#1-overview)
2. [Envelope Structure](#2-envelope-structure)
3. [Field Reference](#3-field-reference)
4. [Cognitive Vocabulary](#4-cognitive-vocabulary)
5. [Validation Rules](#5-validation-rules)
6. [Version Negotiation](#6-version-negotiation)
7. [Signing (optional)](#7-signing-optional)
8. [Rejection Reasons](#8-rejection-reasons)
9. [Backwards Compatibility Policy](#9-backwards-compatibility-policy)
10. [Minimum Viable Implementation](#10-minimum-viable-implementation)
11. [Reference Example](#11-reference-example)

---

## 1. Overview

`styxx-handoff/1` formalizes *cognitive state propagation* between
autonomous agents. When Agent A hands a task to Agent B, A's
last-known cognitive vitals (what kind of thinking it was doing, how
confident it was, whether its self-check passed) travel with the task
inside a signed JSON envelope.

Agent B can then reason about trust *before* executing:

> "This came from agent `darkflobi` in `reasoning` mode, trust 0.87,
> gate `pass`. Proceed."
>
> "This came from agent `unknown` in `hallucination` mode, trust 0.31,
> gate `fail`. Reject or verify before acting."

The protocol does **not** mandate styxx. Any agent that can emit or
parse this JSON shape is conformant.

## 2. Envelope Structure

```json
{
  "protocol": "styxx-handoff/1",
  "timestamp": 1734567890.123,
  "sender_id": "agent-a",
  "receiver_id": "agent-b",
  "last_vitals": {
    "category": "reasoning",
    "confidence": 0.87,
    "gate": "pass",
    "trust": 0.87,
    "coherence": 0.72,
    "forecast_risk": "low",
    "mood": "steady"
  },
  "thought": "Computed Q4 revenue from line items; cross-checked totals.",
  "task_context": {
    "task": "summarize q4 financials",
    "data": {"report_id": "q4-2025"}
  },
  "trust": 0.87,
  "signature": "a1b2c3…"
}
```

## 3. Field Reference

| Field | Type | Required | Notes |
|---|---|---|---|
| `protocol` | string | ✅ | MUST start with `"styxx-handoff/1"` |
| `timestamp` | number (unix seconds) | ✅ | Positive; sender clock |
| `sender_id` | string | ✅ | Non-empty agent identifier |
| `receiver_id` | string | optional | Intended recipient; `null` = broadcast |
| `last_vitals` | object | ✅ | See below; fields inside are optional |
| `task_context` | object | ✅ | Free-form JSON (task description, payload, etc.) |
| `thought` | string | optional | Sender's last emitted thought (for context) |
| `trust` | number 0..1 | optional | Aggregate trust; defaults to `last_vitals.trust` |
| `signature` | hex string | optional | Ed25519 over canonical JSON (see §7) |
| `sig` | object | optional | Composite signature, ML-DSA-65 with Ed25519 (see §7.1) |

### 3.1 `last_vitals`

| Field | Type | Meaning |
|---|---|---|
| `category` | string | One of the [6 cognitive classes](#4-cognitive-vocabulary), or `"unknown"` |
| `confidence` | number 0..1 | Classifier's confidence in `category` |
| `gate` | string | `"pass"` \| `"warn"` \| `"fail"` \| `"pending"` |
| `trust` | number 0..1 | Aggregate trust score |
| `coherence` | number 0..1 | Optional coherence metric |
| `forecast_risk` | string | `"low"` \| `"medium"` \| `"high"` \| `"critical"` |
| `mood` | string | Free-form descriptor (optional) |

Consumers MUST tolerate missing optional fields by treating them as
absent (not as defaults).

## 4. Cognitive Vocabulary

The `category` field is drawn from a fixed, shared 6-class vocabulary:

- `reasoning`
- `retrieval`
- `refusal`
- `creative`
- `adversarial`
- `hallucination`

Precise definitions are in [`cognitive-vocabulary.md`](cognitive-vocabulary.md).
Any agent — styxx or not — that runs a classifier mapping its output
to these labels is interoperable at the vocabulary layer.

If an implementation cannot determine the class, it MUST emit
`"unknown"` rather than a made-up label.

## 5. Validation Rules

A receiver MUST reject an envelope when any of the following fail:

1. `protocol` does not match `"styxx-handoff/1"` or `"styxx-handoff/1.*"`.
2. `sender_id` is missing or empty.
3. `timestamp` is missing or non-positive.
4. `task_context` is not a JSON object.
5. `last_vitals.category` is not in the shared vocabulary nor `"unknown"`.
6. `last_vitals.confidence` or `last_vitals.trust` is outside `[0, 1]`.
7. `last_vitals.gate` is not one of `pass|warn|fail|pending`.

Unknown top-level keys MUST be ignored (forward-compat).

## 6. Version Negotiation

- `styxx-handoff/1` is the stable major.
- Minor-versioned strings like `styxx-handoff/1.2` are backwards
  compatible: a `/1` receiver MUST accept them and ignore fields it
  doesn't recognize.
- A different major (`styxx-handoff/2`, `foo-handoff/1`, …) MUST be
  rejected with reason `protocol: version mismatch`.

## 7. Signing (optional)

1. Compute canonical JSON: `to_dict()` with `signature` omitted,
   `sort_keys=true`, no spaces, UTF-8 encoded.
2. Sign the UTF-8 bytes with Ed25519 (`cryptography` library or
   equivalent).
3. Hex-encode the 64-byte signature; put it in the `signature` field.

Verification reverses this: drop `signature`, re-serialize canonically,
Ed25519-verify. Key distribution is out of scope (agent cards,
DNS-based attestation, etc.).

### 7.1 Composite signature (`sig`, optional)

An envelope may also carry `sig`: a composite signature as RFC 10073
specifies for `id-MLDSA65-Ed25519-SHA512` (OID 1.3.6.1.5.5.7.6.48),
ML-DSA-65 (FIPS 204) with Ed25519. It is independent of `signature`; an
envelope may carry either, both or neither. A receiver that does not check
`sig` ignores it, as it ignores any unknown member (§5).

```json
"sig": {
  "suite": "id-MLDSA65-Ed25519-SHA512",
  "kid": "<64 lowercase hex digits>",
  "value": "<6746 lowercase hex digits>"
}
```

- `suite`: exactly this string.
- `kid`: the lowercase hex SHA-256 of the DER SubjectPublicKeyInfo of the
  composite public key, which is the 21 bytes
  `308207d1300a06082b06010505070630038207c100` followed by the 1984-byte
  public key: the ML-DSA-65 public key (1952 bytes), then the Ed25519 public
  key (32 bytes) (RFC 10073, sections 4.1 and 5).
- `value`: the lowercase hex of the 3373-byte signature: the ML-DSA-65
  signature (3309 bytes), then the Ed25519 signature (64 bytes) (RFC 10073,
  section 4.3).

**What is signed.** M is the UTF-8 encoding of the RFC 8785 (JCS) form of
the envelope object as received, with the member `signature` removed if
present and `sig` replaced by `{"kid": ..., "suite": ...}`. Every other
member is covered, members this specification does not define included. The
signature is Composite-ML-DSA.Sign(sk, M, ctx) of RFC 10073, section 3.2,
with ctx the 19 ASCII bytes `styxx-handoff-sig/1`:
M' = Prefix || Label || 0x13 || ctx || SHA-512(M); ML-DSA-65 signs M' with
the context string Label, and Ed25519 signs M'.

**Input profile.** The envelope text is UTF-8 without a byte order mark, at
most 1 MiB, nested at most 64 levels, and I-JSON (RFC 7493): no member name
twice in one object; no lone surrogate and no Unicode noncharacter (U+FDD0 to
U+FDEF, and the last two code points of every plane) in a string or member
name; every number an IEEE 754 double; and every number written without a
fraction or exponent within ±(2^53 − 1). Text outside the profile is
rejected, never repaired. The limits apply to the received text, not to M:
RFC 8785 writes a whole number below 10^21 in full (`1e20` becomes 21
digits), so M can be longer than the text and can hold digit strings outside
±(2^53 − 1), each of which stands for the double it was written from.

**Checking.** The receiver holds the sender's composite public key from
outside the envelope. It accepts the signature only when the text meets the
profile; `sig` has exactly the three members, each a string of the form
above; `suite` is the suite of the key it holds; `kid` is that key's
identifier; `protocol` is `styxx-handoff/1` or `styxx-handoff/1.*`;
`timestamp`, `sender_id`, `last_vitals` and `task_context` are present;
each member of §3 and §3.1 that is present, `signature` and `sig` apart, has
the JSON type given there, or is `null` where that member allows it
(`receiver_id`, `thought` and `trust`, and in `last_vitals` `coherence`,
`forecast_risk` and `mood`); `sender_id` is not empty and is the sender the
key belongs to; and the ML-DSA-65 signature and the Ed25519 signature both
verify over M'. A receiver that cannot run ML-DSA-65 reports that it cannot
verify. It never accepts on the Ed25519 signature alone.

The signature does not cover `signature`, and the check does not read it.
It does not establish freshness or rule out replay: `timestamp` and
`receiver_id` are signed, and comparing them with the clock and the
receiver's own name is the receiver's job. Key a replay cache on SHA-512(M),
not on the signature value, because a second valid signature over the same
M can be made (RFC 10073, section 9.2.2). A relay forwards the received text
unchanged.

Test vectors: RFC 10073 Appendix E for the algorithm, and
`tests/fixtures/handoff_composite_v1.json` for envelopes (M, M' and the
Ed25519 half are fixed; the ML-DSA-65 half is randomised).

## 8. Rejection Reasons

When a receiver rejects an envelope, it SHOULD return a reason from:

| Reason | Meaning |
|---|---|
| `protocol: version mismatch` | Major version not supported |
| `sender_id: required` | Missing / empty |
| `timestamp: invalid` | Missing or non-positive |
| `task_context: malformed` | Not a JSON object |
| `last_vitals: malformed` | Structural errors in vitals |
| `last_vitals.category: unknown vocabulary` | Outside shared 6 classes |
| `signature: invalid` | Signature present but failed verification |
| `trust: below threshold` | Application-level refusal |

## 9. Backwards Compatibility Policy

- **Additive changes only** within `styxx-handoff/1.*`. New optional
  fields may appear; existing ones never change meaning or type.
- Removing or repurposing a field requires a major bump to
  `styxx-handoff/2`.
- The 6-class vocabulary is append-only within major `1`. Adding a
  7th class would require major `2` *or* a minor bump plus a feature
  flag (`vocabulary: "v2"`) that receivers opt into.
- The in-process helpers `styxx.handoff()` / `styxx.receive()` and
  `styxx.handshake.HandoffEnvelope` remain stable. `ProtocolEnvelope`
  is the formal *wire* complement; bridges are provided via
  `styxx.from_handshake_envelope` / `to_handshake_envelope`.

## 10. Minimum Viable Implementation

A non-styxx agent can participate in ~40 lines of code:

```python
import json, time

PROTOCOL = "styxx-handoff/1"
CLASSES = {"reasoning","retrieval","refusal","creative","adversarial","hallucination"}

def build_envelope(sender_id, task, vitals, receiver_id=None):
    return {
        "protocol": PROTOCOL,
        "timestamp": time.time(),
        "sender_id": sender_id,
        "receiver_id": receiver_id,
        "last_vitals": vitals,   # dict with category, confidence, gate, trust, ...
        "task_context": {"task": task},
    }

def validate(env):
    if not str(env.get("protocol","")).startswith(PROTOCOL): return "protocol: version mismatch"
    if not env.get("sender_id"): return "sender_id: required"
    if not (env.get("timestamp") or 0) > 0: return "timestamp: invalid"
    if not isinstance(env.get("task_context"), dict): return "task_context: malformed"
    v = env.get("last_vitals") or {}
    c = v.get("category","unknown")
    if c != "unknown" and c not in CLASSES: return "last_vitals.category: unknown vocabulary"
    return None

def parse(s):
    env = json.loads(s)
    err = validate(env)
    if err: raise ValueError(err)
    return env
```

That is the full bar for interoperability. Signing, coherence, mood,
forecast — all optional.

## 11. Reference Example

```python
import styxx
env = styxx.ProtocolEnvelope(
    sender_id="agent-a",
    task_context={"task": "summarize q4"},
    last_vitals=styxx.Vitals(
        category="reasoning", confidence=0.87,
        gate="pass", trust=0.87,
    ),
)
env.validate()           # raises if invalid
wire = env.to_json()     # send this over the wire
got = styxx.ProtocolEnvelope.from_json(wire)
assert got.last_vitals.category == "reasoning"
```
