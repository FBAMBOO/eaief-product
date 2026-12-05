"""Construction-time answers for the entity registry and the persisted gate decision."""

# Source status, source covers subject, rule scope, raw candidates, hard gap, witnesses.
ENTITY_CASES = (
    ("draft", True, "matching", 1, "unverified", 0),
    ("final", False, "matching", 1, "unverified", 0),
    ("draft", True, "other_subject", 1, "unverified", 0),
    ("final", True, "other_domain", 1, "unverified", 0),
    ("final", True, "matching", 1, None, 1),
    (None, True, "matching", 0, "missing", 0),
)

# An unreadable member contributes exactly what an absent member contributes.
# Among readable records, only eligible final mappings participate in a conflict.
MIXED_MAPPING = ("ready", (), 1)
INVISIBLE_MAPPING = ("blocked", ("missing",), 0)
