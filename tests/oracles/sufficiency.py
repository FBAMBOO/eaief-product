"""Construction-time answer keys. This module has no product evaluation dependency."""

# (case, subjects in source, proposition, status, authority, conclusion, gap, decision)
FINDINGS = (
    ("absent", (), "inspection", "final", True, None, "missing", "blocked"),
    ("one subject", ("North",), "inspection", "final", True, True, "missing", "blocked"),
    ("roles reversed", ("South", "North"), "inspection", "final", True, True, "missing", "blocked"),
    ("different pair", ("North", "East"), "inspection", "final", True, True, "missing", "blocked"),
    ("draft", ("North", "South"), "inspection", "draft", True, True, "unverified", "blocked"),
    ("withdrawn", ("North", "South"), "inspection", "withdrawn", True, True, "missing", "blocked"),
    (
        "outside authority",
        ("North", "South"),
        "inspection",
        "final",
        False,
        True,
        "unverified",
        "blocked",
    ),
    (
        "other proposition",
        ("North", "South"),
        "calibration",
        "final",
        True,
        True,
        "missing",
        "blocked",
    ),
    ("affirmative", ("North", "South"), "inspection", "final", True, True, None, "ready"),
    ("negative", ("North", "South"), "inspection", "final", True, False, None, "ready"),
)


def expected_decision(profile, hard, soft, unresolved=False):
    if profile in {"absent", "empty"}:
        return "not_evaluated"
    if profile == "candidate" or unresolved:
        return "awaiting_input"
    if not hard:
        return "not_applicable"
    if False in hard:
        return "blocked"
    return "conditional" if False in soft else "ready"


def unknown_applicability(priority, hard_met):
    """Decision, gap, number of conditions and whether clarification is requested."""
    if priority == "optional":
        return ("conditional" if hard_met else "not_applicable", "unknown", 1, False)
    return ("awaiting_input", "unknown", 0, True)
