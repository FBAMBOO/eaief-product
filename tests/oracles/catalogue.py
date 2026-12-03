"""Literal enumeration of temporal records from a test history, independent of EAIEF code."""

from dataclasses import dataclass
from datetime import datetime


@dataclass(frozen=True)
class Record:
    locator: str
    revision: int
    subjects: frozenset[str]
    predicate: str
    value: int
    start: datetime
    end: datetime | None
    recorded: datetime
    status: str
    authority: frozenset[str]
    predicates: frozenset[str]
    replaces: tuple[str, int] | None = None


def answer(records, subjects, attribute, valid, known):
    visible = [r for r in records if r.recorded <= known]
    closed = {r.replaces for r in visible}
    matches = [
        r
        for r in visible
        if (r.locator, r.revision) not in closed
        and valid >= r.start
        and (r.end is None or valid < r.end)
        and r.subjects == frozenset(subjects)
        and r.predicate == attribute
    ]
    authorized = [r for r in matches if r.subjects <= r.authority and attribute in r.predicates]
    final = [r for r in authorized if r.status == "final"]
    if final:
        values = sorted({r.value for r in final})
        kind, reason, value = (
            ("fact", None, values[0]) if len(values) == 1 else ("conflict", None, None)
        )
        support = final
    else:
        kind, value = "unknown", None
        reason = (
            "not_final" if authorized else "no_authoritative_record" if matches else "no_record"
        )
        support = authorized or matches
    return kind, reason, value, sorted((r.locator, r.revision) for r in support)
