"""Plain enumeration over generated source declarations. No production code or database imports."""

from dataclasses import dataclass


@dataclass(frozen=True)
class Reading:
    locator: str
    revision: int
    subject: str
    predicate: str
    value: int
    status: str
    start: int
    end: int | None
    recorded: int
    authority: bool
    predecessor: tuple[str, int] | None = None

    @property
    def witness(self):
        return self.locator, self.revision


@dataclass(frozen=True)
class Link:
    alias: str
    subject: str
    start: int
    end: int | None
    recorded: int
    locator: str


def enumerate_answer(readings, links, subject, predicate, at, known, held=()):
    def applies(item):
        return item.recorded <= known and item.start <= at and (item.end is None or at < item.end)

    names = {subject}
    proof = set()
    for link in links:
        if applies(link) and subject in (link.alias, link.subject):
            names.update((link.alias, link.subject))
            proof.add((link.locator, 1))
    closed = {r.predecessor for r in readings if r.recorded <= known}
    rows = [
        r
        for r in readings
        if r.subject in names
        and r.predicate == predicate
        and applies(r)
        and r.witness not in closed
    ]
    scoped = [r for r in rows if r.authority]
    candidates = [r for r in scoped if r.status == "final"]
    witnesses = proof | {r.witness for r in candidates or scoped or rows}
    blocked = {w for w in witnesses if w[0].split("#")[0] in held}
    if blocked:
        return "unknown", "witness_withheld", None, sorted(witnesses - blocked)
    if not candidates:
        reason = "not_final" if scoped else "no_authoritative_record" if rows else "no_record"
        return "unknown", reason, None, sorted(witnesses)
    values = {r.value for r in candidates}
    if len(values) == 1:
        return "fact", None, values.pop(), sorted(witnesses)
    return "conflict", None, None, sorted(witnesses)
