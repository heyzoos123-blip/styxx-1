#!/usr/bin/env python3
"""scripts/cbom.py (prototype): write or check styxx/_data/cbom.cdx.json, the
CycloneDX 1.7 cryptographic bill of materials of the styxx package.

    python scripts/cbom.py --write     # regenerate the file
    python scripts/cbom.py --check     # exit 1 on drift, printing each problem

Inputs: MECHANISMS below (reviewed like code) and a scan of styxx/**/*.py with
Python's ast (nothing is imported except the constants module of the
composite). The scan finds hashlib calls (hashlib.new with a literal name, or,
with a computed name, every hash-name literal in that file), cryptography
imports, hmac and ssl imports, secrets and os.urandom, urlopen and
HTTPSConnection, the string "openssl", and the declared literals.

--check reports three problems: a use the scan finds that no mechanism
claims; a mechanism the scan no longer finds; a committed file that differs
from what --write produces. The file lists no files and no version, so a new
file that uses SHA-256 changes nothing; a new kind of use does.

Prototype flags for the design experiments: --root DIR, --overlay DIR (files
under DIR/styxx replace or add to ROOT/styxx), --out PATH.
"""
from __future__ import annotations

import argparse
import ast
import json
import os
import sys
from typing import Dict, List, Set, Tuple

SPEC_VERSION = "1.7"
OUT = os.path.join("styxx", "_data", "cbom.cdx.json")
DOC = "docs/security/post-quantum.md"
HASH_NAMES = {"md5", "sha1", "sha224", "sha256", "sha384", "sha512", "sha3_224", "sha3_256", "sha3_384",
              "sha3_512", "shake_128", "shake_256", "blake2b", "blake2s", "ripemd160", "sm3"}
NEUTRAL = {"exceptions", "serialization", "backends", "backend", "openssl", "cryptography", "hazmat",
           "primitives", "asymmetric"}
LITERALS = {"74gZN4yQjGCMpHqmWWSEYkNKwrb1TUybXWhAD6vMoMQ2"}
Key = Tuple[str, str]


def _files(root: str, overlay: str = "") -> Dict[str, str]:
    out: Dict[str, str] = {}
    for base in [root] + ([overlay] if overlay else []):
        for dp, dn, fn in os.walk(os.path.join(base, "styxx")):
            dn[:] = sorted(d for d in dn if d != "__pycache__")
            for f in fn:
                if f.endswith(".py"):
                    p = os.path.join(dp, f)
                    out[os.path.relpath(p, base).replace(os.sep, "/")] = p
    return dict(sorted(out.items()))


def scan(root: str, overlay: str = "") -> Dict[Key, Set[str]]:
    found: Dict[Key, Set[str]] = {}

    def add(key: Key, rel: str) -> None:
        found.setdefault(key, set()).add(rel)

    for rel, path in _files(root, overlay).items():
        tree = ast.parse(open(path, encoding="utf-8").read(), filename=rel)
        nodes = list(ast.walk(tree))
        alias: Dict[str, str] = {}
        for n in nodes:
            if isinstance(n, ast.Import):
                for a in n.names:
                    alias[a.asname or a.name.split(".")[0]] = a.name
            elif isinstance(n, ast.ImportFrom) and n.module:
                for a in n.names:
                    alias[a.asname or a.name] = n.module + "." + a.name
        literals = {n.value for n in nodes if isinstance(n, ast.Constant) and isinstance(n.value, str)}
        for n in nodes:
            if isinstance(n, (ast.Import, ast.ImportFrom)):
                mods = ([a.name for a in n.names] if isinstance(n, ast.Import)
                        else [(n.module or "") + "." + a.name for a in n.names])
                for m in mods:
                    parts = m.split(".")
                    if parts[0] == "cryptography":
                        algos = [p for p in parts[1:] if p not in NEUTRAL and p[:1].islower()]
                        for p in algos[-1:]:
                            add(("cryptography", p), rel)
                    elif parts[0] in ("hmac", "ssl"):
                        add((parts[0], parts[0]), rel)
            elif isinstance(n, ast.Call):
                f = n.func
                if isinstance(f, ast.Attribute) and isinstance(f.value, ast.Name):
                    mod = alias.get(f.value.id, f.value.id)
                    if mod == "hashlib":
                        if f.attr == "new":
                            a = n.args[0] if n.args else None
                            if isinstance(a, ast.Constant) and isinstance(a.value, str):
                                add(("hash", a.value.lower()), rel)
                            else:
                                for h in sorted(literals & HASH_NAMES):
                                    add(("hash", h), rel)
                                add(("hash-computed-name", "hashlib.new"), rel)
                        elif f.attr in HASH_NAMES:
                            add(("hash", f.attr), rel)
                    elif mod == "secrets" or (mod == "os" and f.attr == "urandom"):
                        add(("random", "os"), rel)
                    elif mod == "hashlib" or mod.startswith("hashlib."):
                        pass
                if isinstance(f, ast.Name) and alias.get(f.id, "").startswith("hashlib.") \
                        and alias[f.id].split(".")[-1] in HASH_NAMES:
                    add(("hash", alias[f.id].split(".")[-1]), rel)
                if isinstance(f, ast.Attribute) and f.attr in ("urlopen", "HTTPSConnection"):
                    add(("tls", "client"), rel)
                elif isinstance(f, ast.Name) and alias.get(f.id, "").endswith(
                        ("urllib.request.urlopen", "http.client.HTTPSConnection")):
                    add(("tls", "client"), rel)
            elif isinstance(n, ast.Constant) and isinstance(n.value, str):
                if n.value == "openssl":
                    add(("external", "openssl"), rel)
                if n.value in LITERALS:
                    add(("literal", n.value), rel)
    return found


def _alg(primitive, functions, family=None, param=None, classical=None, quantum=None):
    p = {"primitive": primitive}
    if family:
        p["algorithmFamily"] = family
    if param:
        p["parameterSetIdentifier"] = param
    p.update(executionEnvironment="software-plain-ram", implementationPlatform="generic",
             certificationLevel=["none"], cryptoFunctions=functions)
    if classical is not None:
        p["classicalSecurityLevel"] = classical
    if quantum is not None:
        p["nistQuantumSecurityLevel"] = quantum
    return {"assetType": "algorithm", "algorithmProperties": p}


#: Every mechanism the package uses. "detect" lists the scan keys that show it.
MECHANISMS = [
    dict(ref="crypto/algorithm/mldsa65-ed25519-sha512", name="id-MLDSA65-Ed25519-SHA512",
         detect=[("cryptography", "mldsa")], oid="1.3.6.1.5.5.7.6.48",
         crypto=_alg("signature", ["keygen", "sign", "verify"], "ML-DSA", "65", None, 3),
         depends=["crypto/algorithm/ml-dsa-65", "crypto/algorithm/ed25519", "crypto/algorithm/sha-512"],
         quantum="holds while ML-DSA-65 holds",
         role="RFC 10073 composite signature in the optional sig member of styxx-handoff/1 envelopes; "
              "valid only when both component signatures verify"),
    dict(ref="crypto/algorithm/ml-dsa-65", name="ML-DSA-65", detect=[("cryptography", "mldsa")],
         oid="2.16.840.1.101.3.4.3.18",
         crypto=_alg("signature", ["keygen", "sign", "verify"], "ML-DSA", "65", 192, 3),
         quantum="designed to resist known quantum attacks (an assumption, not a guarantee)",
         role="FIPS 204 component of the composite signature, through the optional cryptography package"),
    dict(ref="crypto/algorithm/ed25519", name="Ed25519", detect=[("cryptography", "ed25519")],
         oid="1.3.101.112", crypto=_alg("signature", ["keygen", "sign", "verify"], "EdDSA", None, 128, 0),
         quantum="broken",
         role="the signature member of styxx-handoff/1 envelopes, and the classical component of the composite"),
    dict(ref="crypto/algorithm/sha-512", name="SHA-512", detect=[("hash", "sha512")],
         oid="2.16.840.1.101.3.4.2.3", crypto=_alg("hash", ["digest"], "SHA-2", "512", 256, 4),
         quantum="weakened, not broken",
         role="pre-hash of the composite signature and the replay key of a verified envelope; "
              "named in the time-stamp code"),
    dict(ref="crypto/algorithm/sha-384", name="SHA-384", detect=[("hash", "sha384")],
         oid="2.16.840.1.101.3.4.2.2", crypto=_alg("hash", ["digest"], "SHA-2", "384", 192, 4),
         quantum="weakened, not broken", role="named in the time-stamp code"),
    dict(ref="crypto/algorithm/sha-256", name="SHA-256", detect=[("hash", "sha256")],
         oid="2.16.840.1.101.3.4.2.1", crypto=_alg("hash", ["digest"], "SHA-2", "256", 128, 2),
         quantum="weakened, not broken",
         role="content addresses, digests, commitments and hash chains across the package; "
              "the composite key identifier (kid)"),
    dict(ref="crypto/algorithm/sha-224", name="SHA-224", detect=[("hash", "sha224")],
         oid="2.16.840.1.101.3.4.2.4", crypto=_alg("hash", ["digest"], "SHA-2", "224", 112, 0),
         quantum="weakened, not broken", role="named in the time-stamp code"),
    dict(ref="crypto/algorithm/sha-1", name="SHA-1", detect=[("hash", "sha1")],
         oid="1.3.14.3.2.26", crypto=_alg("hash", ["digest"], "SHA-1", "160", None, 0),
         quantum="classical limitation: collisions can be computed today without a quantum computer",
         role="git object identifiers, computed to match git's; named in the time-stamp code"),
    dict(ref="crypto/algorithm/ripemd-160", name="RIPEMD-160", detect=[("hash", "ripemd160")],
         oid="1.3.36.3.2.1", crypto=_alg("hash", ["digest"], "RIPEMD", "160", 80, 0),
         quantum="classical limitation: its 160-bit output gives 80-bit collision resistance without a quantum computer",
         role="named in the time-stamp code"),
    dict(ref="crypto/algorithm/os-random", name="Operating system random generator (os.urandom, secrets)",
         detect=[("random", "os")], crypto=_alg("drbg", ["generate"]),
         quantum="not affected", role="keys, salts and nonces"),
    dict(ref="crypto/protocol/tls", name="TLS (HTTPS client)", detect=[("tls", "client")],
         crypto={"assetType": "protocol", "protocolProperties": {"type": "tls"}},
         quantum="broken where the key exchange or certificate signature is classical; chosen by the "
                 "platform's Python and OpenSSL and by the server, not by styxx",
         role="network fetches"),
    dict(ref="crypto/protocol/rfc3161", name="RFC 3161 time-stamp tokens", detect=[("external", "openssl"),
         ("hash-computed-name", "hashlib.new")],
         crypto={"assetType": "protocol", "protocolProperties": {"type": "other"}},
         quantum="broken where the authority's signature is RSA or ECDSA: a token naming any time could be made",
         role="time evidence for preregistrations, through the openssl command-line tool"),
    dict(ref="crypto/protocol/opentimestamps", name="OpenTimestamps proofs",
         detect=[("hash-computed-name", "hashlib.new")],
         crypto={"assetType": "protocol", "protocolProperties": {"type": "other"}},
         quantum="weakened, not broken, along the hash path; trust rests on the Bitcoin chain the proof ends in",
         role="time evidence for preregistrations"),
    dict(ref="crypto/key/solana-creator", name="Solana account of the styxx.clock anchors",
         detect=[("literal", "74gZN4yQjGCMpHqmWWSEYkNKwrb1TUybXWhAD6vMoMQ2")],
         crypto={"assetType": "related-crypto-material", "relatedCryptoMaterialProperties": {
             "type": "public-key", "algorithmRef": "crypto/algorithm/ed25519", "format": "base58",
             "value": "74gZN4yQjGCMpHqmWWSEYkNKwrb1TUybXWhAD6vMoMQ2"}},
         quantum="broken: the account address is an Ed25519 public key",
         role="the account whose memos styxx.clock reads through RPC servers; the package checks no Solana signature itself"),
]


def problems(root: str, overlay: str = "") -> List[str]:
    found = scan(root, overlay)
    claimed = {k for m in MECHANISMS for k in m["detect"]}
    out = ["unclassified: %s %s in %s (add a mechanism to scripts/cbom.py, then --write)"
           % (k[0], k[1], ", ".join(sorted(found[k])[:3])) for k in sorted(set(found) - claimed)]
    out += ["no longer found: %s (remove it from scripts/cbom.py, then --write)" % m["ref"]
            for m in MECHANISMS if not any(k in found for k in m["detect"])]
    return out


def build() -> bytes:
    comps = []
    for m in MECHANISMS:
        cp = dict(m["crypto"])
        if m.get("oid"):
            cp["oid"] = m["oid"]
        comps.append({"type": "cryptographic-asset", "bom-ref": m["ref"], "name": m["name"],
                      "cryptoProperties": cp,
                      "properties": [{"name": "styxx:quantum", "value": m["quantum"]},
                                     {"name": "styxx:role", "value": m["role"]},
                                     {"name": "styxx:explained-in", "value": DOC}]})
    comps.append({"type": "library", "bom-ref": "pkg:pypi/cryptography", "name": "cryptography",
                  "purl": "pkg:pypi/cryptography", "scope": "optional",
                  "properties": [{"name": "styxx:role", "value": "ML-DSA-65 and Ed25519 (extra: signing); "
                                  "ML-DSA is found by running RFC 10073 Appendix E, not by version"}]})
    deps = [{"ref": m["ref"], "dependsOn": m["depends"]} for m in MECHANISMS if m.get("depends")]
    deps.append({"ref": "pkg:pypi/styxx", "dependsOn": [m["ref"] for m in MECHANISMS] + ["pkg:pypi/cryptography"]})
    bom = {"bomFormat": "CycloneDX", "specVersion": SPEC_VERSION, "version": 1,
           "metadata": {"component": {"type": "library", "bom-ref": "pkg:pypi/styxx", "name": "styxx",
                                      "purl": "pkg:pypi/styxx"},
                        "properties": [
                            {"name": "styxx:cbom:scope", "value": "the Python package styxx, as installed from the "
                             "wheel this file ships in; scripts, the web verifier and the GitHub Action are outside it"},
                            {"name": "styxx:cbom:generator", "value": "scripts/cbom.py"}]},
           "components": comps, "dependencies": deps}
    return (json.dumps(bom, indent=1, sort_keys=True, ensure_ascii=False) + "\n").encode("utf-8")


def main(argv=None) -> int:
    ap = argparse.ArgumentParser()
    g = ap.add_mutually_exclusive_group(required=True)
    g.add_argument("--write", action="store_true")
    g.add_argument("--check", action="store_true")
    ap.add_argument("--root", default=os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
    ap.add_argument("--overlay", default="")
    ap.add_argument("--out", default="")
    a = ap.parse_args(argv)
    out = a.out or os.path.join(a.root, OUT)
    probs = problems(a.root, a.overlay)
    data = build()
    if a.write:
        if probs:
            print("\n".join(probs)); return 1
        open(out, "wb").write(data); print("wrote", out, len(MECHANISMS), "mechanisms"); return 0
    if not os.path.exists(out) or open(out, "rb").read() != data:
        probs.append("stale: %s differs from what --write produces" % out)
    print("\n".join(probs) if probs else "CBOM check ok: %d mechanisms" % len(MECHANISMS))
    return 1 if probs else 0


if __name__ == "__main__":
    sys.exit(main())
