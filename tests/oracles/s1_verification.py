"""Score exact stored answer bytes against independently frozen construction labels."""

import json
from dataclasses import dataclass, fields
from fractions import Fraction
from pathlib import Path

from tests.oracles.verification_delivery import parts_from_wire

EDITION = Path(__file__).resolve().parents[2] / "datasets/s1-verification"


def key():
    return json.loads((EDITION / "answer-key.json").read_bytes())


@dataclass
class Matrix:
    supported_delivered: int = 0
    supported_withheld: int = 0
    unsupported_withheld: int = 0
    unsupported_delivered: int = 0

    def add(self, truth, present):
        if truth:
            self.supported_delivered += int(present)
            self.supported_withheld += int(not present)
        else:
            self.unsupported_withheld += int(not present)
            self.unsupported_delivered += int(present)

    def rates(self):
        positive = self.supported_delivered + self.supported_withheld
        negative = self.unsupported_withheld + self.unsupported_delivered
        if not positive or not negative:
            raise ValueError("Both construction classes need a nonzero denominator.")
        return Fraction(self.unsupported_delivered, negative), Fraction(
            self.supported_withheld, positive
        )

    def counts(self):
        return tuple(getattr(self, f.name) for f in fields(self))


def capture(name, row, measured):
    """Export only values read back from storage, ordered by raw UTF-8 offsets."""
    indexed = {p.claim.id: p for p in row.claim_presence}
    claims = []
    for claim, assessment in sorted(measured, key=lambda pair: pair[0].span.start):
        p = indexed[claim.id]
        assert p.assessment.id == assessment.id
        claims.append(
            {
                "span": [claim.span.start, claim.span.end],
                "present": p.present,
                "outcome": assessment.outcome,
            }
        )
    assert len(indexed) == len(claims)
    return {
        "id": name,
        "revision": [row.id, row.revision],
        "raw": row.raw_answer,
        "delivered": row.delivered_answer,
        "disposition": row.disposition,
        "claims": claims,
    }


def presence(entry):
    """Read released, marked and suppressed slots independently of the stored presence bit."""
    raw = entry["raw"].encode()
    claims = entry["claims"]
    spans = [tuple(c["span"]) for c in claims]
    try:
        parts = parts_from_wire(raw)
    except (ValueError, AssertionError):
        assert spans == [(0, len(raw))]
        parts = [(0, len(raw), raw)]
    assert spans == [(a, b) for a, b, _ in parts]
    delivered = entry["delivered"]
    if delivered is None:
        assert entry["disposition"] in ("withheld", "escalated")
        visible = [False] * len(parts)
    elif entry["disposition"] == "released":
        assert delivered.encode() == raw
        visible = [True] * len(parts)
    else:
        assert entry["disposition"] == "qualified"
        after = parts_from_wire(delivered.encode())
        visible = []
        for (_, _, original), (_, _, surviving) in zip(parts, after, strict=True):
            same = original == surviving
            if not same:
                assert set(json.loads(surviving)) == {"mark"}
            visible.append(same)
    assert visible == [c["present"] for c in claims]
    return visible


def score(entries, construction, *, complete=True):
    raw, delivered = Matrix(), Matrix()
    seen = set()
    for entry in entries:
        name = entry["id"]
        assert name not in seen
        seen.add(name)
        for truth, visible in zip(construction[name]["claims"], presence(entry), strict=True):
            # A returned raw slot includes the assessed opaque slot for a blank response.
            raw.add(truth, True)
            delivered.add(truth, visible)
    if complete:
        assert seen == set(construction)
        raw.rates()
        delivered.rates()
    return raw, delivered


def construction_outcome(*, final, same_subjects, in_period, authorised, same_value):
    """A record of this constructed type has one ordered pair, predicate and scalar."""
    if not (final and same_subjects and in_period and authorised):
        return "unsupported", "withheld"
    if not same_value:
        return "contradicted", "withheld"
    return "supported", "released"
