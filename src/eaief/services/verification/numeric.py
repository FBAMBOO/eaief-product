"""Recompute numeric claims over cited, captured values with exact rational arithmetic."""

import re
from collections.abc import Mapping, Sequence
from dataclasses import asdict, dataclass
from fractions import Fraction
from math import prod

from pydantic import JsonValue

from eaief.kernel.context import RequestContext
from eaief.kernel.errors import ConfigurationError, InvalidValue
from eaief.kernel.plugins import PluginManifest
from eaief.kernel.refs import Ref
from eaief.model import Claim, ClaimAssessment, ContextPackage, Evidence, JsonObject, Proposition
from eaief.model.verification import NumericRule, Outcome

from .formats import select_pointer, tokens
from .witnesses import Witness


def rational(value: JsonValue) -> Fraction:
    if isinstance(value, bool) or not isinstance(value, (str, int, float)):
        raise ValueError("A finite decimal figure is required.")
    text = str(value)
    if isinstance(value, str) and not re.fullmatch(r"-?(?:0|[1-9][0-9]*)(?:\.[0-9]+)?", text):
        raise ValueError("Invalid decimal figure.")
    return Fraction(text)


def compute(operation: str, operands: Sequence[Fraction]) -> Fraction:
    if not operands:
        raise ValueError("Missing operands.")
    if operation == "sum":
        return sum(operands, Fraction(0))
    if operation == "product":
        return prod(operands, start=Fraction(1))
    if operation == "mean":
        return sum(operands, Fraction(0)) / len(operands)
    if len(operands) == 2:
        left, right = operands
        if operation == "difference":
            return left - right
        if operation == "quotient":
            return left / right
    raise ValueError("Unknown operation or incorrect arity.")


def selected(witness: Witness, pointer: str) -> JsonValue:
    """Selectors address JSON members in the captured governed record."""
    root = tokens(witness.pointer)
    path = tokens(pointer)
    if path[: len(root)] != root:
        raise InvalidValue("A selector is outside the captured conclusion.")
    suffix = path[len(root) :]
    escaped = "".join("/" + token.replace("~", "~0").replace("/", "~1") for token in suffix)
    return select_pointer(witness.value, escaped)


@dataclass(frozen=True)
class Computation:
    outcome: Outcome
    code: str
    inputs: JsonObject


def recompute(declared: Proposition, witnesses: Mapping[Ref, Witness]) -> Computation:
    operands = []
    values: list[JsonValue] = []
    units: list[JsonValue] = []
    rule: NumericRule | None = None
    facts: dict[str, JsonValue] = {
        "operation": declared.operation,
        "asserted": declared.value,
        "unit": declared.unit,
        "sources": [
            {
                "evidence": asdict(ref),
                "pointer": w.pointer,
                "value": w.value,
                "captured": w.captured,
                "rule": w.format.numeric.model_dump(mode="json")
                if w.format and w.format.numeric
                else None,
            }
            for ref, w in witnesses.items()
        ],
        "operands": values,
        "units": units,
    }

    def result(outcome: Outcome, code: str) -> Computation:
        return Computation(outcome, code, JsonObject(facts))

    if not declared.operands:
        return result("unsupported", "operand_unavailable")
    for operand in declared.operands:
        witness = witnesses.get(operand.evidence)
        if witness is None or not witness.captured:
            return result("unsupported", "operand_unavailable")
        current = witness.format.numeric if witness.format else None
        if current is None or (rule is not None and rule != current):
            return result("not_verifiable", "numeric_rule_unavailable")
        rule = current
        facts["rule"] = rule.model_dump(mode="json")
        if declared.operation not in rule.operations:
            return result("not_verifiable", "unregistered_operation")
        try:
            if "/record" + operand.pointer not in rule.operands:
                return result("unsupported", "operand_unavailable")
            value = selected(witness, operand.pointer)
            unit = selected(witness, rule.unit.removeprefix("/record"))
            units.append(unit)
            values.append(value)
            if not isinstance(unit, str) or unit != declared.unit:
                return result("not_verifiable", "unit_mismatch")
            operands.append(rational(value))
        except InvalidValue:
            return result("unsupported", "operand_unavailable")
        except (ValueError, ArithmeticError):
            return result("not_verifiable", "invalid_number")
    assert rule is not None and declared.operation is not None
    try:
        exact = compute(declared.operation, operands)
        facts["exact"] = str(exact)
        rounded = exact
        if rule.places is not None:
            scale = 10**rule.places
            rounded = Fraction(round(exact * scale), scale)
        facts["recomputed"] = str(rounded)
        delta = abs(rational(declared.value) - rounded)
        if delta <= rational(rule.tolerance):
            return result("supported", "figure_recomputed")
        return result("contradicted", "figure_disagrees")
    except (ValueError, ArithmeticError):
        return result("not_verifiable", "invalid_computation")


class NumericVerifier:
    def __init__(self, witnesses: Mapping[Ref, Witness] | None = None) -> None:
        self.witnesses = witnesses or {}
        self.trace: JsonObject | None = None

    async def extract(
        self, context: RequestContext, answer: str, package: ContextPackage
    ) -> tuple[Claim, ...]:
        from .verifiers import declared_claims

        return declared_claims(context, answer, package, {"numeric"})

    async def assess(
        self, context: RequestContext, claim: Claim, evidence: tuple[Evidence, ...]
    ) -> ClaimAssessment:
        from .verifiers import contribution

        if claim.proposition is None or claim.proposition.kind != "numeric":
            return contribution(claim, (), "not_verifiable", "numeric_rule_unavailable")
        refs = tuple(Ref("evidence", e.id, e.revision, e.tenant) for e in evidence)
        trial = recompute(
            claim.proposition, {ref: self.witnesses[ref] for ref in refs if ref in self.witnesses}
        )
        self.trace = trial.inputs
        return contribution(claim, refs, trial.outcome, trial.code)


class _NumericFactory:
    manifest = PluginManifest(
        name="numeric-recomputation",
        version="1",
        port="ClaimVerifier",
        capabilities=("numeric",),
        configuration_schema={"type": "object", "additionalProperties": False},
    )

    def __call__(self, config: Mapping[str, JsonValue]) -> NumericVerifier:
        if config:
            raise ConfigurationError("Configure arithmetic in the registered record format.")
        return NumericVerifier()


numeric_recomputation = _NumericFactory()
