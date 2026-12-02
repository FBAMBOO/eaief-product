"""Independently compute the OPA decision-API reply and compare portable literal semantics."""

import json

import anyio
from hypothesis import example, given, settings
from hypothesis import strategies as st

from eaief.adapters.http import Limits
from eaief.adapters.policy.builtin import BuiltinEngine
from eaief.adapters.policy.opa import OPAEngine
from eaief.model import JsonObject, PolicyRequest
from tests.policy.examples import permit


class DecisionEndpoint:
    async def post(self, body, headers):
        data = json.loads(body)["input"]
        attrs = data["attributes"]

        def matches(term):
            right = attrs[term["value_attribute"]] if "value_attribute" in term else term["value"]
            left = attrs[term["attribute"]]
            return left == right if term["op"] == "equals" else right in left

        hits = [r["id"] for r in data["rules"] if all(matches(t) for t in r["when"])]
        return 200, json.dumps({"result": {"epoch": data["epoch"], "rules": hits}}).encode()


def portable(clock):
    return BuiltinEngine(clock), OPAEngine(clock, DecisionEndpoint(), Limits())


def document(*rules):
    return JsonObject(
        {
            "rules": list(rules),
            "lattice": {"default": "open", "levels": {"open": []}},
            "destinations": {},
        }
    )


async def literal_property(clock, ctx, ref, *adapters):
    engines = (*portable(clock), *adapters)

    async def check(value):
        for op in ("equals", "contains"):
            data = document(
                permit(
                    "read",
                    when=[{"attribute": "resource.attributes.tag", "op": op, "value": value}],
                )
            )
            for engine in engines:
                await engine.load(ctx, data)
            for other, effect in ((value, "permit"), (value + "!", "deny")):
                attr = other if op == "equals" else [other]
                req = PolicyRequest(
                    action="read", resource=ref, attributes=JsonObject({"tag": attr})
                )
                effects = [(await engine.decide(ctx, req)).effect for engine in engines]
                assert effects == [effect] * len(engines), (ascii(value), op, effects)

    @settings(max_examples=12, deadline=None, derandomize=True, database=None)
    @given(st.text(alphabet=st.characters(exclude_categories=("Cs",)), max_size=32))
    @example("\x00")
    @example("\b")
    @example("\f")
    @example("\x1f")
    @example("\U0001f30d")
    @example('\t\x7f"\\\u2028')
    def exercise(value):
        anyio.from_thread.run(check, value)

    await anyio.to_thread.run_sync(exercise)
