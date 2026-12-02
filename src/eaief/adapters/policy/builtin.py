"""Bounded ABAC interpreter and common decision assembly for policy adapters."""

import json
from collections import OrderedDict
from dataclasses import dataclass
from typing import TypeAlias

from eaief.kernel.clock import Clock
from eaief.kernel.context import RequestContext
from eaief.kernel.errors import InvalidValue, PolicyDenied
from eaief.kernel.ids import IdGenerator
from eaief.model import JsonObject, PolicyDecision, PolicyRequest
from eaief.model.policy import (
    INACTIVE,
    AttributeCondition,
    Bundle,
    Condition,
    Effect,
    Rule,
    attribute,
    compiled_bundle,
    epoch,
    policy_decision,
)

Attributes: TypeAlias = dict[str, str | list[str]]


@dataclass(frozen=True)
class Match:
    rules: tuple[str, ...]
    error: str | None = None


def inputs(context: RequestContext, request: PolicyRequest, rules: list[Rule]) -> Attributes:
    """Validate every applicable operand, including terms after a false comparison."""
    result: Attributes = {}
    for rule in rules:
        for term in rule.when:
            if isinstance(term, AttributeCondition):
                right = attribute(context, request, term.value_attribute)
                if not isinstance(right, str):
                    raise InvalidValue(f"Wrong type for attribute {term.value_attribute}.")
                result[term.value_attribute] = right
            value = attribute(context, request, term.attribute)
            if term.op == "equals" and isinstance(value, str):
                result[term.attribute] = value
            elif (
                term.op == "contains"
                and isinstance(value, (list, tuple))
                and all(isinstance(i, str) for i in value)
            ):
                result[term.attribute] = [str(i) for i in value]
            else:
                raise InvalidValue(f"Wrong type for attribute {term.attribute}.")
    return result


def operand(term: Condition | AttributeCondition, attributes: Attributes) -> str:
    """Get the string operand after validating all comparison inputs."""
    if isinstance(term, Condition):
        return term.value
    value = attributes[term.value_attribute]
    if not isinstance(value, str):
        raise InvalidValue(f"Wrong type for attribute {term.value_attribute}.")
    return value


class BuiltinEngine:
    """Evaluate loaded tenant bundles. Each decision is bound to its content digest."""

    def __init__(self, clock: Clock) -> None:
        self.clock = clock
        self.ids = IdGenerator(clock)
        self._reasons: OrderedDict[tuple[str, str, str], tuple[str, ...]] = OrderedDict()
        self._bundles: dict[str, tuple[str, Bundle]] = {}

    async def load(self, context: RequestContext, policy: JsonObject) -> None:
        """Install only a fully validated revision for this explicit tenant."""
        self._bundles[context.tenant] = epoch(policy), compiled_bundle(policy)

    async def match(self, rules: list[Rule], attributes: Attributes, address: str) -> Match:
        """Evaluate a bounded conjunction of literal comparisons for each candidate."""
        matched = []
        for rule in rules:
            if all(
                (
                    attributes[t.attribute] == operand(t, attributes)
                    if t.op == "equals"
                    else operand(t, attributes) in attributes[t.attribute]
                )
                for t in rule.when
            ):
                matched.append(rule.id)
        return Match(tuple(matched))

    async def decide(self, context: RequestContext, request: PolicyRequest) -> PolicyDecision:
        """Return deny on missing policy, unknown data, evaluation failure or conflicting rules."""
        loaded = self._bundles.get(context.tenant)
        address = epoch(INACTIVE) if loaded is None else loaded[0]
        effect: Effect = "deny"
        rules: tuple[str, ...] = ()
        obligations: tuple[str, ...] = ()
        explanation: tuple[str, ...] = ()
        attributes: Attributes = {}
        if loaded is None:
            explanation = ("No active policy.",)
        elif request.resource.tenant != context.tenant:
            explanation = ("Resource belongs to another tenant.",)
        else:
            bundle = loaded[1]
            candidates = [r for r in bundle.rules if r.applies(request)]
            try:
                attributes = inputs(context, request, candidates)
                matched = await self.match(candidates, attributes, address)
                selected = [r for r in candidates if r.id in matched.rules]
                if {r.id for r in selected} != set(matched.rules):
                    raise InvalidValue("Unknown rule in policy response.")
                rules = tuple(r.id for r in selected)
                if matched.error:
                    explanation = (matched.error,)
                elif (
                    request.action == "egress" or request.action.startswith("egress.")
                ) and not bundle.destination_allows(request):
                    explanation = (
                        "Classification exceeds or does not resolve to the destination ceiling.",
                    )
                elif selected and all(r.effect == "permit" for r in selected):
                    obligations = tuple(sorted({o for r in selected for o in r.obligations}))
                    effect = "permit_with_obligations" if obligations else "permit"
                else:
                    explanation = ("Forbid rule matched." if selected else "No rule matched.",)
            except InvalidValue as error:
                explanation = (str(error),)
            except Exception:
                explanation = ("Policy evaluation unavailable.",)
        decision = policy_decision(
            self.clock, self.ids, context, request, address, effect, rules, obligations
        )
        key = (context.tenant, decision.id, decision.digest)
        self._reasons[key] = (
            *rules,
            *explanation,
            *(
                f"{attribute} = {json.dumps(value, ensure_ascii=False)}"
                for attribute, value in sorted(attributes.items())
            ),
        )
        if len(self._reasons) > 256:
            self._reasons.popitem(last=False)
        return decision

    async def explain(self, context: RequestContext, decision: PolicyDecision) -> tuple[str, ...]:
        """Return the decision's reasons within its tenant. The service enforces read permission."""
        if context.tenant != decision.tenant:
            raise PolicyDenied()
        key = (context.tenant, decision.id, decision.digest)
        if key not in self._reasons:
            raise InvalidValue("Decision evidence unavailable.")
        return self._reasons[key]
