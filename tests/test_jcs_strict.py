"""The strict profile (RFC 7493 I-JSON plus size and depth limits) and the
RFC 8785 canonical form used by the composite signature. Standard library only."""
from __future__ import annotations

import json
import struct
from pathlib import Path

import pytest

from styxx import _jcs_strict as J


def reason(wire):
    with pytest.raises(J.Refused) as e:
        J.loads(wire)
    return e.value.reason


@pytest.mark.parametrize("wire, why", [
    ('{"a":1,"a":2}', "wire-duplicate-name"),
    ('{"a":1,"\\u0061":2}', "wire-duplicate-name"),
    ('{"a":"\\ud800"}', "wire-not-i-json"),
    ('{"a":"\\ufffe"}', "wire-not-i-json"),
    ('{"\\ufdd0":1}', "wire-not-i-json"),
    ('{"a":["\\udbff\\udfff"]}', "wire-not-i-json"),
    ('{"a":"x\U0001FFFF"}', "wire-not-i-json"),
    ('{"a":9007199254740992}', "wire-not-i-json"),
    ('{"a":-9007199254740992}', "wire-not-i-json"),
    ('{"a":1e400}', "wire-not-i-json"),
    ('{"a":NaN}', "wire-not-json"),
    ('{"a":Infinity}', "wire-not-json"),
    ("\ufeff{}", "wire-not-json"),
    ("{", "wire-not-json"),
    ("[" * 65 + "]" * 65, "wire-too-deep"),
    ("[" * 100000 + "]" * 100000, "wire-too-deep"),
    ("x" * ((1 << 20) + 1), "wire-too-large"),
    (b"\xff", "wire-not-utf8"),
    ("\ud800", "wire-not-utf8"),
    ({"a": 1}, "wire-type"),
    (None, "wire-type"),
])
def test_refused(wire, why):
    assert reason(wire) == why


def test_characters_next_to_the_noncharacters_are_accepted():
    s = "\ufdcf\ufdf0\ufffd\U0001FFFD\U0010FFFD"
    assert J.loads('{"a":"\\ufdcf\\ufdf0\\ufffd\\ud83f\\udffd\\udbff\\udffd"}') == {"a": s}
    assert J.canonical({"a": s}) == '{"a":"' + s + '"}'
    with pytest.raises(J.Refused):
        J.canonical({"a": "\uffff"})


def test_limits_are_inclusive():
    assert J.loads("[" * 64 + "]" * 64) is not None
    assert J.loads('{"a":9007199254740991,"b":-9007199254740991}')["a"] == 9007199254740991
    pad = (1 << 20) - len('{"a":""}')
    assert J.loads('{"a":"' + "x" * pad + '"}')


@pytest.mark.parametrize("value, text", [
    ({"b": 1, "a": [True, False, None]}, '{"a":[true,false,null],"b":1}'),
    ({"€": 1, "\U0001F600": 2, "דּ": 3}, '{"€":1,"\U0001F600":2,"דּ":3}'),
    ({"s": " \x7f\x1f\"\\"}, '{"s":" \x7f\\u001f\\"\\\\"}'),
    ([1.0, -0.0, 1e21, 1e-7, 123.456, 100], "[1,0,1e+21,1e-7,123.456,100]"),
])
def test_canonical(value, text):
    assert J.canonical(value) == text


def test_numbers_agree_with_v8():
    fx = json.loads((Path(__file__).parent / "fixtures" / "jcs_numbers_v8.json").read_text())
    for bits, want in fx["cases"]:
        x = struct.unpack("<d", bytes.fromhex(bits))[0]
        assert J._number(x) == want, bits


def test_canonical_text_reads_back_as_the_same_numbers():
    value = J.loads('{"a":1e20,"b":2.0,"c":1152921504606846976e0,"d":-9007199254740991,"e":0.5}')
    text = J.canonical(value)
    assert text == '{"a":100000000000000000000,"b":2,"c":1152921504606847000,"d":-9007199254740991,"e":0.5}'
    back = J.loads_canonical(text.encode("utf-8"))
    assert back == {"a": 1e20, "b": 2, "c": 2.0 ** 60, "d": -9007199254740991, "e": 0.5}
    assert [type(back[k]) for k in "abcde"] == [float, int, float, int, float]
    assert J.canonical(back) == text


def test_canonical_of_a_parse_is_independent_of_spelling():
    a = J.canonical(J.loads('{"x":1.0,"y":1E2,"z":"\\u00e9"}'))
    b = J.canonical(J.loads('{ "z" : "é", "y" : 100, "x" : 1 }'))
    assert a == b == '{"x":1,"y":100,"z":"é"}'
