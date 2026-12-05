"""A reference ledger computed by summing a history of grants, never by updating counters."""

from dataclasses import dataclass
from fractions import Fraction


@dataclass
class Entry:
    bound: Fraction
    expires: int
    state: str = "reserved"
    booked: Fraction | None = None
    basis: str | None = None
    late: bool = False


def check_revision_admissions(events, initial_limit, revised_limit):
    """Replay the committed event order, checking each grant under its own revision."""
    revision, limit, grants = 1, initial_limit, 0
    for reason, event_revision, grant_revision in events:
        if reason.startswith("limit revised"):
            assert event_revision == revision + 1
            revision, limit = event_revision, revised_limit
        elif reason == "reserved":
            grants += 1
            assert event_revision == grant_revision == revision
            assert grants <= limit
    assert revision == 2
    return grants


class Wallet:
    def __init__(self, maximum):
        self.limit = Fraction(maximum)
        self.entries = []

    def balance(self):
        held = sum(e.bound for e in self.entries if e.state == "reserved")
        spent = sum(e.booked for e in self.entries if e.booked is not None)
        return held, spent, held + spent > self.limit

    def expire(self, index, now):
        entry = self.entries[index]
        if entry.state == "reserved" and entry.expires <= now:
            entry.state = "expired"

    def reserve(self, amount, now, ttl):
        for index in range(len(self.entries)):
            self.expire(index, now)
        held, spent, _ = self.balance()
        if held + spent + amount > self.limit:
            return False
        self.entries.append(Entry(Fraction(amount), now + ttl))
        return True

    def settle(self, index, now, amount, label):
        entry = self.entries[index]
        if entry.state == "settled":
            return entry.basis == label and (amount is None or entry.booked == amount)
        self.expire(index, now)
        entry.late = entry.state == "expired"
        entry.state = "settled"
        entry.basis = label
        entry.booked = entry.bound if amount is None else Fraction(amount)
        return True
