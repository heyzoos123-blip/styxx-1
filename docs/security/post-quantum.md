# Post-quantum signatures, and the cryptography styxx uses

This page explains `styxx/_data/cbom.cdx.json`, the cryptographic bill of
materials (CBOM) that ships in the styxx wheel. The bill is a CycloneDX 1.7
file. `scripts/cbom.py` writes it from a table of mechanisms and a scan of the
package's code, and `tests/test_cbom.py` fails when the code uses a mechanism
the table does not list, when the table lists one the code no longer uses, or
when the committed file is not what the script writes. A test also checks
that this page names every component of the bill.

## What changed

A `styxx-handoff/1` envelope can now carry an optional member, `sig`, holding
a composite signature: ML-DSA-65 (FIPS 204) and Ed25519 (RFC 8032) combined
as RFC 10073 specifies for `id-MLDSA65-Ed25519-SHA512`. The signature covers
the whole envelope as received, in its RFC 8785 canonical form, apart from the
older `signature` member. The wire format is in
[`docs/protocols/handoff-v1.md`](../protocols/handoff-v1.md), section 7.1.

Nothing else changes. The `signature` member, the bytes it is computed over,
`sign()`, `verify()` and `validate()` behave as before, and envelopes signed
by earlier versions verify as before. A reader running an earlier version
ignores `sig`.

Inside the package, nothing signs handoff envelopes on its own: signing is
something your code calls. The repository's example
`examples/advanced/handoff_two_agents.py` signs an envelope and checks it end
to end, and a test runs it.

## Terms

"Quantum computer" below means one large enough to run Shor's algorithm
against the key sizes in use. None is known to exist. Each mechanism is
described in one of these terms:

- **broken**: such a computer would let its holder forge signatures or
  recover keys;
- **weakened, not broken**: it makes attacks cheaper, with a margin that
  remains large at the sizes used here;
- **designed to resist known quantum attacks**: no quantum algorithm is known
  that breaks it; this is an assumption, not a guarantee;
- **classical limitation**: a weakness that exists today without any quantum
  computer.

## What this release says, and what it does not

1. A composite signature in `sig` is reported valid only when its ML-DSA-65
   part and its Ed25519 part both verify. Forging one needs both parts broken,
   or a collision in SHA-512 (RFC 10073, section 9.2.1).
2. If the installed `cryptography` package cannot run ML-DSA-65, the answer is
   `cannot-verify`, never a pass on the Ed25519 part alone. Whether it can is
   found out by running the RFC 10073 Appendix E test vector, not by reading
   a version number.
3. A quantum computer that breaks Ed25519 could forge the `signature` member
   of any `styxx-handoff/1` envelope under a published Ed25519 key, including
   every envelope signed before this change. It could not forge a composite
   signature while ML-DSA-65 holds.
4. An envelope from which `sig` was removed is reported `invalid` by
   `verify_composite`. Nothing in an envelope makes a receiver ask for
   `sig`: a receiver that accepts envelopes without it accepts envelopes an
   attacker stripped. Decide per sender, before reading the envelope, which
   check you require, and do not fall back.
5. A signature shows which key signed the bytes. It does not show when, and
   it does not show that what the bytes say is true.
6. styxx makes no claim of conformance to CNSA 2.0 or to any other
   government suite (see "What a strict customer will ask").

## Mechanism by mechanism

| Component in the bill | What styxx uses it for | Against a quantum computer |
|---|---|---|
| id-MLDSA65-Ed25519-SHA512 | The `sig` member of handoff envelopes (RFC 10073 composite) | Holds while ML-DSA-65 holds |
| ML-DSA-65 | The post-quantum part of the composite, through the optional `cryptography` package | Designed to resist known quantum attacks |
| Ed25519 | The `signature` member of handoff envelopes, and the classical part of the composite | Broken |
| SHA-512 | The composite's pre-hash, and `message_digest`, the replay key of a verified envelope; named in the time-stamp code | Weakened, not broken |
| SHA-384 | Named in the time-stamp code | Weakened, not broken |
| SHA-256 | Content addresses, digests, commitments and hash chains across the package; the composite key identifier (`kid`) | Weakened, not broken |
| SHA-224 | Named in the time-stamp code | Weakened, not broken |
| SHA-1 | Git object identifiers, computed to match git's; named in the time-stamp code | Classical limitation: SHA-1 collisions can be computed today |
| RIPEMD-160 | Named in the time-stamp code | Classical limitation: a 160-bit output gives 80-bit collision resistance |
| Operating system random generator (os.urandom, secrets) | Keys, salts and nonces | Not affected |
| TLS (HTTPS client) | Network fetches | Broken where the key exchange or the certificate signature is classical; Python, OpenSSL and the server choose these, not styxx |
| RFC 3161 time-stamp tokens | Time evidence for preregistrations, through the `openssl` command-line tool | Broken where the authority signs with RSA or ECDSA: a token naming any time could be made |
| OpenTimestamps proofs | Time evidence for preregistrations | Weakened, not broken, along the hash path; trust rests on the Bitcoin chain the proof ends in |
| Solana account of the styxx.clock anchors | The account whose memos `styxx.clock` reads through RPC servers | Broken: the account address is an Ed25519 public key |
| cryptography | The optional package (extra `signing`) that runs ML-DSA-65 and Ed25519 | Not an algorithm; listed so that the bill names what the signatures run on |

On SHA-256: Grover's algorithm cuts a preimage search to about 2^128 quantum
operations, and the best known quantum collision search to about 2^85, and
the latter assumes a very large quantum memory. Neither is near practical.
The collision bound matters only where the party that chose the hashed bytes
is the party the hash is meant to bind.

## Why this suite

- RFC 10073 section 10.4 recommends `id-MLDSA65-Ed25519-SHA512` for
  applications that need the signature primitive to be strongly unforgeable.
  Ed25519 signing is deterministic and needs no per-signature random number.
- ML-DSA-65 meets NIST security category 3. ML-DSA-87 with Ed448 would add
  665 bytes to the public key, 1,368 bytes to every signature, and about 1.6
  times the verification time on the machine where this was measured. This choice assumes that envelopes are
  checked when they arrive, not kept for years as evidence; if you keep them
  as evidence, plan to re-sign or time-stamp them under stronger algorithms
  before these weaken.
- RFC 10073 is written for X.509 certificates. styxx uses its algorithm
  (sections 2 to 4) unchanged, checks it against the RFC's Appendix E test
  vector, and borrows its SubjectPublicKeyInfo encoding only to define the key
  identifier. The JSON envelope around it is styxx's own, specified in
  `docs/protocols/handoff-v1.md`.

## Signing and checking

```python
from styxx.handoff import (ProtocolEnvelope, generate_composite_keypair,
                           verify_composite, composite_capability)

print(composite_capability())          # can this installation run ML-DSA?
public_key, private_key = generate_composite_keypair()   # keep private_key for this use only
wire = ProtocolEnvelope(sender_id="agent-a", task_context={"task": "t"}).to_composite_json(private_key)

verdict = verify_composite(wire, public_key, sender_id="agent-a")
if verdict.valid:
    envelope = verdict.envelope        # built from the signed bytes only
else:
    print(verdict.status, verdict.reason)   # "invalid" or "cannot-verify", never a pass
```

Signing and checking need `pip install "styxx[signing]"` and a `cryptography`
build that includes ML-DSA (its wheels do from version 48). How the receiver
comes to hold the sender's public key is outside the protocol.

## What a strict customer will ask

NIST IR 8547 (October 2026), Table 2, lists EdDSA as "Deprecated after 2030"
and "Disallowed after 2035" under NIST standards. Section 3.2.2 says the
verification of a dual signature "requires all of the component signatures to
be successfully verified", which is what `verify_composite` does. Section 3.2
says hybrids are "typically expected to be temporary measures that lead to a
second transition to cryptographic tools that use only PQC algorithms"; this
suite is such a hybrid, and that later step is not part of this release.

A customer bound by CNSA 2.0 will ask for ML-DSA-87, for SHA-384 or SHA-512
throughout, for a FIPS 140-3 validated cryptographic module, and
for signing keys held in hardware that does not export them. styxx offers
none of these today: the suite pairs ML-DSA-65 with Ed25519, the key
identifier uses SHA-256, the code runs on whichever `cryptography` build is
installed, and a private key is 64 bytes that your own code holds.

## Limits

- ML-DSA's security rests on the hardness of module-lattice problems, which
  are under active study. If ML-DSA-65 were broken, the composite would be no
  stronger than Ed25519.
- A composite signature is not strongly unforgeable against a quantum
  adversary (RFC 10073, section 9.2.2): a second valid signature over the same
  envelope can be made. Do not use the signature value as an identifier; use
  `verdict.message_digest`, the SHA-512 of the signed bytes, for replay
  caches.
- The Ed25519 part of a composite signature also verifies on its own over
  RFC 10073's message representative, which begins with a fixed 32-byte
  prefix (RFC 10073, section 9.2.3). It cannot pass as a `signature` member,
  whose signed bytes begin with `{`.
- Never build a composite key from an Ed25519 key that is used anywhere else
  (RFC 10073, section 9.3). `to_composite_json` refuses when it can see such
  reuse in the envelope it signs; it cannot see reuse elsewhere.
- `verify_composite` checks the signature, the key identifier, the sender and
  the member types. Freshness, replay and the addressee are the caller's:
  `timestamp` and `receiver_id` are signed, and comparing them is yours.
- A relay must forward the received text. A `ProtocolEnvelope` read from it
  keeps only the members it knows, so re-serialising drops `sig`.

## Sources

- RFC 10073, Composite ML-DSA for use in X.509 Public Key Infrastructure.
- FIPS 204, Module-Lattice-Based Digital Signature Standard (ML-DSA).
- RFC 8032, Edwards-Curve Digital Signature Algorithm (EdDSA).
- RFC 8785, JSON Canonicalization Scheme (JCS); RFC 7493, The I-JSON Message Format.
- NIST IR 8547, Transition to Post-Quantum Cryptography Standards, October 2026, https://doi.org/10.6028/NIST.IR.8547.
- CycloneDX 1.7 specification (released 21 October 2025).
