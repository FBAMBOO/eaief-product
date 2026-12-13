"""Conservative risk classification over a bundle's finite partial order."""

import re
from collections.abc import Callable
from dataclasses import dataclass, field

from eaief.model import JsonObject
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


@dataclass(frozen=True, slots=True)
class SubmissionRisk:
    """Trusted descriptor and target floor, combined with the admitted intent's classification."""

    effect: str
    classification: str
    scope: str
    minimum_classification: str
    minimum_scope: str
    observe: Callable[[str], None] | None = field(default=None, compare=False, repr=False)

    def evaluate(self, lattice: Lattice) -> tuple[JsonObject, bool]:
        rank = classify_risk(lattice, self.effect, self.classification, self.scope)
        accepted = (
            self.effect in EFFECT
            and self.minimum_classification in lattice.lower.get(self.classification, ())
            and self.scope in SCOPE
            and self.minimum_scope in SCOPE
            and SCOPE[self.scope] >= SCOPE[self.minimum_scope]
        )
        if self.observe is not None:
            self.observe(rank)
        return JsonObject(
            {
                "effect": self.effect,
                "classification": self.classification,
                "scope": self.scope,
                "risk": rank,
            }
        ), accepted

    @staticmethod
    def supports(obligations: tuple[str, ...]) -> bool:
        return not obligations or (
            len(obligations) == 1
            and re.fullmatch(r"approval\.[0-9a-f]{64}", obligations[0]) is not None
        )
