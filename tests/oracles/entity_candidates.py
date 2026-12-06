"""Construction-time answers for the entity registry and the persisted gate decision."""

from typing import NamedTuple

# Source status, source covers subject, rule scope, raw candidates, hard gap, witnesses.
ENTITY_CASES = (
    ("draft", True, "matching", 1, "unverified", 0),
    ("final", False, "matching", 1, "unverified", 0),
    ("draft", True, "other_subject", 1, "unverified", 0),
    ("final", True, "other_domain", 1, "unverified", 0),
    ("final", True, "matching", 1, None, 1),
    (None, True, "matching", 0, "missing", 0),
)


class EntityRuleCase(NamedTuple):
    """Inputs and independent answers for an entity selector that omits record status."""

    record_status: str
    candidates: int
    decision: str
    gaps: tuple[str, ...]
    witnesses: int
    source_predicate: str = "entity"
    rule_subject: str = "North station"
    rule_predicate: str = "entity"
    minimum_status: str = "raw"


ENTITY_RULE_CASES = {
    "draft": EntityRuleCase("draft", 1, "blocked", ("unverified",), 0),
    "final": EntityRuleCase("final", 1, "ready", (), 1),
    "source-predicate": EntityRuleCase(
        "final", 1, "blocked", ("unverified",), 0, source_predicate="inspection"
    ),
    "rule-subject": EntityRuleCase(
        "final", 1, "blocked", ("unverified",), 0, rule_subject="South station"
    ),
    "rule-predicate": EntityRuleCase(
        "final", 1, "blocked", ("unverified",), 0, rule_predicate="inspection"
    ),
    "retired-minimum": EntityRuleCase(
        "final", 1, "blocked", ("unverified",), 0, minimum_status="superseded"
    ),
}

# An unreadable member contributes exactly what an absent member contributes.
# Among readable records, only eligible final mappings participate in a conflict.
MIXED_MAPPING = ("ready", (), 1)
INVISIBLE_MAPPING = ("blocked", ("missing",), 0)
