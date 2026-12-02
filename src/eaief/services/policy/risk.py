"""Conservative risk classification over a bundle's finite partial order."""

from eaief.model.policy import Lattice

RISK = ("low", "moderate", "high", "critical")
EFFECT = {
    "none": 0,
    "read": 0,
    "reversible_write": 1,
    "external_communication": 2,
    "irreversible_write": 3,
}
SCOPE = {"single": 0, "group": 1, "tenant": 2, "external": 3}


def classify_risk(lattice: Lattice, effect: str, classification: str, scope: str) -> str:
    """Return the maximum of the three ranks. Unknown inputs have critical risk."""
    lower = lattice.lower.get(classification)
    level = 3 if lower is None else min(3, len(lower) - 1)
    return RISK[max(EFFECT.get(effect, 3), level, SCOPE.get(scope, 3))]
