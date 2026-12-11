"""Replace complete unsupported parts without reserializing the surviving answer."""

from dataclasses import dataclass

from eaief.kernel.canonical import canonical_json
from eaief.kernel.refs import Ref
from eaief.model import AnswerSpan, Claim, ClaimAssessment, DeliveryEdit, StrategyVersion

from .answers import parse_answer
from .verifiers import claim_ref

MARKING = StrategyVersion(name="eaief.qualification", version="1")


@dataclass(frozen=True)
class Qualified:
    answer: str
    edits: tuple[DeliveryEdit, ...]
    present: frozenset[Ref]


def qualify(raw: str, assessed: tuple[tuple[Claim, ClaimAssessment], ...]) -> Qualified | None:
    parsed = parse_answer(raw)
    if not parsed.recognised:
        return None
    wire = raw.encode()
    number = 0
    while (token := f"eaief.qualification/1#{number}#").encode() in wire:
        number += 1
    mark = canonical_json(
        {"mark": {"format": MARKING.name, "version": MARKING.version, "token": token}}
    )
    present: set[Ref] = set()
    edits = []
    blocks: list[bytes] = []
    offset = 0
    shift = 0
    covered: set[Ref] = set()
    for part in parsed.parts:
        inside = [
            (claim, result)
            for claim, result in assessed
            if claim.span and part.span.start <= claim.span.start <= claim.span.end <= part.span.end
        ]
        if not inside:
            return None
        covered.update(claim_ref(c) for c, _ in inside)
        if all(a.outcome == "supported" for _, a in inside):
            present.update(claim_ref(c) for c, _ in inside)
            continue
        # Replacing part of a JSON element could change its meaning. Replacing
        # a mixed element would also delete supported text.
        if len(inside) != 1 or inside[0][0].span != part.span:
            return None
        start, end = part.span.start, part.span.end
        blocks.extend((wire[offset:start], mark))
        edits.append(
            DeliveryEdit(
                claim=claim_ref(inside[0][0]),
                raw_span=AnswerSpan(start=start, end=end),
                inserted_at=start + shift,
                inserted=mark.decode(),
            )
        )
        shift += len(mark) - (end - start)
        offset = end
    if (
        len(covered) != len(assessed)
        or not edits
        or not any(c.material and claim_ref(c) in present for c, _ in assessed)
    ):
        return None
    blocks.append(wire[offset:])
    return Qualified(b"".join(blocks).decode(), tuple(edits), frozenset(present))
