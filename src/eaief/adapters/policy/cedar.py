"""Cedar evaluation of the portable rule language using the optional native binding."""

from functools import lru_cache
from importlib import import_module
from typing import Literal

from eaief.kernel.clock import Clock
from eaief.kernel.errors import ConfigurationError
from eaief.model.policy import Rule

from .builtin import Attributes, BuiltinEngine, Match, operand


class CedarEngine(BuiltinEngine):
    """Evaluate each selected Cedar rule, preserving all matches and refusing any diagnostic."""

    def __init__(self, clock: Clock) -> None:
        super().__init__(clock)
        try:
            self.binding = import_module("cedarpy")
        except ImportError:
            raise ConfigurationError("Install the cedar extra.") from None

        self._program = lru_cache(maxsize=256)(self._compile)

    def _compile(self, effect: str, operators: tuple[Literal["equals", "contains"], ...]) -> object:
        # Only fixed syntax and positional field names enter the parsed program.
        expressions = [
            f"context.left{i} == context.right{i}"
            if op == "equals"
            else f"context.left{i}.contains(context.right{i})"
            for i, op in enumerate(operators)
        ]
        clause = " when { " + " && ".join(expressions) + " }" if expressions else ""
        policy = f"{effect}(principal,action,resource){clause};"
        # A neutral permit makes a matched forbid observable. Diagnostics take precedence.
        if effect == "forbid":
            policy += "permit(principal,action,resource);"
        return self.binding.PolicySet.from_str(policy)

    async def match(self, rules: list[Rule], attributes: Attributes, address: str) -> Match:
        matched: list[str] = []
        for rule in rules:
            context: Attributes = {}
            for index, term in enumerate(rule.when):
                context[f"left{index}"] = attributes[term.attribute]
                context[f"right{index}"] = operand(term, attributes)
            program = self._program(rule.effect, tuple(term.op for term in rule.when))
            request = {
                "principal": 'Principal::"caller"',
                "action": 'Action::"evaluate"',
                "resource": 'Resource::"target"',
                "context": context,
            }
            result = self.binding.is_authorized(request, program, [])
            if result.diagnostics.errors or result.decision == self.binding.Decision.NoDecision:
                return Match(tuple(matched), "Cedar evaluation diagnostic.")
            if result.allowed == (rule.effect == "permit"):
                matched.append(rule.id)
        return Match(tuple(matched))
