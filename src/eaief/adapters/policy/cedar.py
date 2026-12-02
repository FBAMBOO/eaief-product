"""Cedar evaluation of the portable rule language using the optional native binding."""

import json
from importlib import import_module

from eaief.kernel.clock import Clock
from eaief.kernel.errors import ConfigurationError
from eaief.model.policy import Rule

from .builtin import Attributes, BuiltinEngine, Match


class CedarEngine(BuiltinEngine):
    """Evaluate each selected Cedar rule, preserving all matches and refusing any diagnostic."""

    def __init__(self, clock: Clock) -> None:
        super().__init__(clock)
        try:
            self.binding = import_module("cedarpy")
        except ImportError:
            raise ConfigurationError("Install the cedar extra.") from None

    async def match(self, rules: list[Rule], attributes: Attributes, address: str) -> Match:
        matched: list[str] = []
        request = {
            "principal": 'Principal::"caller"',
            "action": 'Action::"evaluate"',
            "resource": 'Resource::"target"',
            "context": attributes,
        }
        for rule in rules:
            expressions = []
            for t in rule.when:
                field = "context[" + json.dumps(t.attribute) + "]"
                literal = json.dumps(t.value, ensure_ascii=False)
                expressions.append(
                    f"{field} == {literal}" if t.op == "equals" else f"{field}.contains({literal})"
                )
            clause = " when { " + " && ".join(expressions) + " }" if expressions else ""
            policy = f"{rule.effect}(principal,action,resource){clause};"
            # A neutral permit makes a matched forbid observable as Deny. An erroring forbid
            # also leaves this permit standing, so diagnostics must be checked first.
            if rule.effect == "forbid":
                policy += "permit(principal,action,resource);"
            result = self.binding.is_authorized(request, policy, [])
            if result.diagnostics.errors or result.decision == self.binding.Decision.NoDecision:
                return Match(tuple(matched), "Cedar evaluation diagnostic.")
            if result.allowed == (rule.effect == "permit"):
                matched.append(rule.id)
        return Match(tuple(matched))
