"""A finite transition table over construction-time labels, independent of the product loop."""

from dataclasses import dataclass
from random import Random


@dataclass(frozen=True)
class Scenario:
    profile: str
    hard: str
    soft: bool
    pages: tuple[tuple[str, str], ...]
    limit: int
    capacity: int
    deadline: int


def scenarios(seed):
    r = Random(seed)
    cases = [
        Scenario("active", "missing", False, (("record", "support"),), 3, 3, 1),
        Scenario("active", "missing", True, (("record", "support"),), 2, 2, 1),
        Scenario("active", "missing", False, (("notice", "other"),), 3, 3, 1),
        Scenario("active", "missing", False, (("absent", "empty"),), 2, 2, 1),
        Scenario("active", "missing", False, (("record", "support"),), 2, 0, 1),
        Scenario("active", "missing", False, (("notice", "other"),), 1, 3, 1),
        Scenario("active", "missing", False, (), 0, 0, 0),
        Scenario("active", "input", False, (), 0, 0, 0),
        Scenario("empty", "none", False, (), 0, 0, 0),
        Scenario("active", "none", True, (), 0, 0, 0),
        Scenario("candidate", "input", False, (), 0, 0, 0),
    ]
    for _ in range(3):
        pages = tuple(
            r.choice((("record", "support"), ("notice", "other"), ("absent", "empty")))
            for _ in range(3)
        )
        cases.append(
            Scenario(
                "active",
                "missing",
                bool(r.randrange(2)),
                pages,
                r.randrange(1, 4),
                r.randrange(4),
                1,
            )
        )
    r.shuffle(cases)
    return cases


def expected(s):
    seen, evidence = set(), set()
    met = False
    rounds = 0
    while True:
        if s.hard == "none" or met:
            stop = "sufficient"
        elif s.hard == "input":
            stop = "awaiting_input"
        elif s.deadline <= 0:
            stop = "deadline"
        elif rounds == s.limit:
            stop = "round_limit"
        else:
            query, result = s.pages[min(rounds, len(s.pages) - 1)]
            if query in seen:
                stop = "repeated_key"
            elif rounds == s.capacity:
                stop = "budget_exhausted"
            else:
                seen.add(query)
                rounds += 1
                if result == "support":
                    met = True
                    continue
                if result != "empty" and result not in evidence:
                    evidence.add(result)
                    continue
                stop = "no_progress"
        break
    decision = (
        "not_evaluated"
        if s.profile == "empty"
        else "awaiting_input"
        if s.hard == "input" or s.profile == "candidate"
        else "not_applicable"
        if s.hard == "none"
        else "blocked"
        if not met
        else "conditional"
        if s.soft
        else "ready"
    )
    return stop, decision, rounds
