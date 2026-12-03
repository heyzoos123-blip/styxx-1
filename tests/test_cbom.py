"""styxx/_data/cbom.cdx.json (CycloneDX 1.7) describes the code it ships with.
Fails on a cryptographic mechanism the generator does not classify, on a
listed mechanism the code no longer uses, and on a committed file that
differs from what scripts/cbom.py --write produces. A new file that uses an
already listed mechanism changes nothing. Standard library only."""
from __future__ import annotations

import importlib.util
import json
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
_spec = importlib.util.spec_from_file_location("_styxx_cbom", ROOT / "scripts" / "cbom.py")
cbom = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(cbom)
FILE = ROOT / "styxx" / "_data" / "cbom.cdx.json"
BOM = json.loads(FILE.read_text(encoding="utf-8"))


def test_code_and_table_agree():
    assert cbom.problems(str(ROOT)) == []


def test_committed_file_is_what_the_generator_writes():
    assert FILE.read_bytes() == cbom.build(), "run: python scripts/cbom.py --write"


@pytest.mark.parametrize("source, n", [
    ("import hashlib\nx = hashlib.sha256(b'').hexdigest()\n", 0),
    ("import hmac\n", 1),
    ("from hashlib import md5 as h\nx = h(b'')\n", 1),
    ("from cryptography.hazmat.primitives.asymmetric import rsa\n", 1),
])
def test_planted_use(tmp_path, source, n):
    (tmp_path / "styxx").mkdir()
    (tmp_path / "styxx" / "_planted.py").write_text(source)
    assert len(cbom.problems(str(ROOT), str(tmp_path))) == n


def test_shape():
    assert (BOM["bomFormat"], BOM["specVersion"]) == ("CycloneDX", "1.7")
    assert "version" not in BOM["metadata"]["component"] and "@" not in BOM["metadata"]["component"]["purl"]
    refs = [c["bom-ref"] for c in BOM["components"]]
    assert len(refs) == len(set(refs))
    known = set(refs) | {BOM["metadata"]["component"]["bom-ref"]}
    assert all(r in known for d in BOM["dependencies"] for r in [d["ref"]] + d["dependsOn"])
    for c in BOM["components"]:
        if c["type"] != "cryptographic-asset":
            continue
        cp = c["cryptoProperties"]
        assert cp["assetType"] in ("algorithm", "certificate", "protocol", "related-crypto-material")
        ap = cp.get("algorithmProperties", {})
        assert "curve" not in ap                                  # deprecated in 1.7
        assert ap.get("primitive", "hash") in ("drbg", "mac", "block-cipher", "stream-cipher", "signature", "hash",
                                               "pke", "xof", "kdf", "key-agree", "kem", "ae", "combiner",
                                               "key-wrap", "other", "unknown")
        assert 0 <= ap.get("nistQuantumSecurityLevel", 0) <= 6
        assert {p["name"] for p in c["properties"]} == {"styxx:quantum", "styxx:role", "styxx:explained-in"}


def test_composite_entry_is_the_code():
    from styxx import _composite_mldsa as C
    entry = {c["bom-ref"]: c for c in BOM["components"]}["crypto/algorithm/mldsa65-ed25519-sha512"]
    assert (entry["name"], entry["cryptoProperties"]["oid"]) == (C.NAME, C.OID)


def test_human_page_names_every_component():
    page = (ROOT / "docs" / "security" / "post-quantum.md").read_text(encoding="utf-8")
    missing = [c["name"] for c in BOM["components"] if c["name"] not in page]
    assert missing == []
