"""Independent controls for Q15, dataset integrity and UTF-8 claim-presence reconstruction."""

import hashlib
import json
import subprocess
import sys
from fractions import Fraction

import pytest

from tests.oracles.s1_verification import EDITION, Matrix, key, score


def entry(name, delivered, value="synthetic reading"):
    return {
        "id": name,
        "raw": value,
        "delivered": value if delivered else None,
        "disposition": "released" if delivered else "withheld",
        "claims": [{"span": [0, len(value.encode())], "present": delivered}],
    }


def test_both_rates_and_denominators_are_independent():
    labels = [True, True, False, False, False]
    construction = {str(i): {"claims": [truth]} for i, truth in enumerate(labels)}
    outputs = [
        entry(str(i), visible) for i, visible in enumerate((True, False, True, False, False))
    ]
    raw, delivered = score(outputs, construction)
    assert raw.counts() == (2, 0, 0, 3) and raw.rates() == (1, 0)
    assert delivered.counts() == (1, 1, 2, 1)
    assert delivered.rates() == (Fraction(1, 3), Fraction(1, 2))
    assert Matrix(2, 0, 3, 0).rates() == (0, 0)
    for matrix in (Matrix(), Matrix(1, 1, 0, 0), Matrix(0, 0, 1, 1)):
        with pytest.raises(ValueError, match="nonzero denominator"):
            matrix.rates()
    with pytest.raises(AssertionError):
        score(outputs[:-1], construction)
    with pytest.raises(AssertionError):
        score([*outputs, outputs[-1]], construction)
    bad = entry("0", True)
    bad["claims"][0]["present"] = False
    with pytest.raises(AssertionError):
        score([bad], {"0": {"claims": [True]}})


def test_seeded_verification_edition_has_registered_bytes_and_construction_classes(tmp_path):
    root = tmp_path / "generated"
    subprocess.run(
        [sys.executable, EDITION.parent / "generate.py", "--output", root, "--seed", "41"],
        check=True,
    )
    generated = root / "S1"
    manifest = json.loads((generated / "manifest.json").read_bytes())
    for name in ("claims.json", "answer-key.json", "formats.json"):
        contents = (generated / "verification" / name).read_bytes()
        assert (EDITION / name).read_bytes() == contents
        assert hashlib.sha256(contents).hexdigest() == manifest["files"]["verification/" + name]
    answers = json.loads((EDITION / "claims.json").read_bytes())["answers"]
    construction = key()
    assert len({a["id"] for a in answers}) == len(answers) == len(construction)
    supported = sum(sum(v["claims"]) for v in construction.values())
    n = sum(len(v["claims"]) for v in construction.values())
    assert n >= 60 and supported >= 20 and n - supported >= 20
