"""Closed catalogue results and witness disclosure."""

from typing import Literal

from pydantic import JsonValue

from eaief.kernel.refs import Ref
from eaief.model.base import Value
from eaief.model.references import ConflictRef, EvidenceRef

from .witnesses import Observation


class Fact(Value):
    kind: Literal["fact"] = "fact"
    value: JsonValue
    witnesses: tuple[EvidenceRef, ...]


class ConflictResult(Value):
    kind: Literal["conflict"] = "conflict"
    witnesses: tuple[EvidenceRef, ...]
    conflict: ConflictRef | None = None


class Unknown(Value):
    kind: Literal["unknown"] = "unknown"
    reason: Literal[
        "no_record",
        "no_authoritative_record",
        "not_final",
        "witness_withheld",
        "restricted",
        "ambiguous_subject",
    ]
    witnesses: tuple[EvidenceRef, ...] = ()
    candidates: tuple[str, ...] = ()


Resolution = Fact | ConflictResult | Unknown


def ordered(refs: tuple[Ref, ...]) -> tuple[Ref, ...]:
    return tuple(sorted(set(refs), key=lambda ref: (ref.id, ref.revision)))


def disclosure(rows: tuple[Observation, ...]) -> Unknown | None:
    allowed = ordered(tuple(row.ref for row in rows if row.readable and not row.withheld))
    if any(not row.readable for row in rows):
        return Unknown(reason="restricted", witnesses=allowed)
    if any(row.withheld for row in rows):
        return Unknown(reason="witness_withheld", witnesses=allowed)
    return None
