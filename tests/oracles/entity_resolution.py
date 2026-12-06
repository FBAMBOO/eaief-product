"""Construction-time answers for the rail station registers and dependent findings."""

from typing import NamedTuple


class MappingAnswer(NamedTuple):
    entity: str | None
    witness: str | None
    raw_reason: str | None
    stored_state: str
    hard: bool
    stored_gap: str | None = None


MAPPINGS = {
    "rail": MappingAnswer("North station", "Rail register", None, "satisfied", True),
    "survey": MappingAnswer("North station", "Survey register", None, "satisfied", True),
    "district": MappingAnswer("South station", "District register", None, "satisfied", True),
    "optional": MappingAnswer("South station", "District register", None, "satisfied", False),
    "inactive": MappingAnswer("North station", "Rail register", None, "inapplicable", False),
    "active": MappingAnswer("North station", "Rail register", None, "satisfied", True),
    "undecided": MappingAnswer("North station", "Rail register", None, "gap", True, "unknown"),
    "two-fields": MappingAnswer(None, None, "unknown", "gap", True, "unknown"),
    "no-selector": MappingAnswer(None, None, "unknown", "gap", True, "unknown"),
    "other-field": MappingAnswer("North station", "Rail register", None, "satisfied", True),
}


class ResolutionCase(NamedTuple):
    mappings: tuple[str, ...]
    decision: str
    dependent_gap: str | None
    reading_witness: str | None


RESOLUTION_CASES = {
    "agreement": ResolutionCase(("rail", "survey"), "ready", None, "North station"),
    "north-then-south": ResolutionCase(("rail", "district"), "blocked", "unknown", None),
    "south-then-north": ResolutionCase(("district", "rail"), "blocked", "unknown", None),
    "optional-only": ResolutionCase(("optional",), "blocked", "missing", None),
    "inactive-only": ResolutionCase(("inactive",), "blocked", "missing", None),
    "active-conditional": ResolutionCase(("active",), "ready", None, "North station"),
    "undecided-conditional": ResolutionCase(("undecided",), "awaiting_input", "missing", None),
    "disagreement-persists": ResolutionCase(
        ("rail", "district", "survey"), "blocked", "unknown", None
    ),
    "hard-and-optional": ResolutionCase(("rail", "optional"), "ready", None, "North station"),
    "single-and-multiple-fields": ResolutionCase(
        ("rail", "two-fields"), "blocked", None, "North station"
    ),
    "different-field": ResolutionCase(("other-field",), "blocked", "missing", None),
    "selectorless-neighbour": ResolutionCase(
        ("rail", "no-selector"), "blocked", None, "North station"
    ),
}
