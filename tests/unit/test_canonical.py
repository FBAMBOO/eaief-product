import hashlib
import json
import random

import pytest

from eaief.kernel.canonical import canonical_json, digest
from eaief.kernel.errors import InvalidValue

pytestmark = pytest.mark.unit


@pytest.mark.parametrize("seed", range(12))
def test_digest_invariant_under_key_order_and_equivalent_number_formats(seed):
    generator = random.Random(seed)
    for _ in range(80):
        integer = generator.randint(-(2**53 - 1), 2**53 - 1)
        keys = ["beta", "\u03b1", "😀", f"field-{generator.randrange(1000)}"]
        generator.shuffle(keys)
        numbers = (str(integer), f"{integer}.0", f"{integer}e0")
        representations = [
            {key: {"values": [json.loads(number), True, None]} for key in order}
            for number, order in zip(numbers, (keys, keys[::-1], sorted(keys)), strict=True)
        ]
        original = canonical_json(representations[0])
        for equivalent in representations:
            assert canonical_json(equivalent) == original
            assert digest(equivalent) == "sha256:" + hashlib.sha256(original).hexdigest()
        assert digest(integer) != digest(str(integer))


def test_rfc8785_number_format_and_utf16_key_order():
    assert (
        canonical_json([1e-7, 1e-6, 1e20, 1e21, -0.0])
        == b"[1e-7,0.000001,100000000000000000000,1e+21,0]"
    )
    assert canonical_json({"\ue000": 1, "😀": 2}) == '{"😀":2,"\ue000":1}'.encode()
    assert digest(-0.0) == digest(0)


@pytest.mark.parametrize(
    "bad", [float("inf"), float("nan"), 2**53, "\ud800", {"\ud800": 1}, {1: "x"}, object()]
)
def test_noncanonical_values_are_rejected(bad):
    with pytest.raises(InvalidValue):
        digest(bad)
