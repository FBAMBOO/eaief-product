import json
from datetime import UTC, datetime
from types import SimpleNamespace

import anyio
import pytest

from eaief.adapters.http import Limits
from eaief.adapters.policy.cedar import CedarEngine
from eaief.adapters.policy.opa import OPAEngine
from eaief.kernel.clock import ControllableClock
from eaief.kernel.refs import Ref
from eaief.model import JsonObject, PolicyRequest
from eaief.model.policy import epoch
from tests.policy.examples import permit
from tests.storage.examples import Examples, context

pytestmark = [
    pytest.mark.unit,
    pytest.mark.anyio,
    pytest.mark.ac("WP04-A3"),
    pytest.mark.case("adapter-failures"),
]


def example():
    clock = ControllableClock(datetime(2025, 1, 1, tzinfo=UTC))
    ctx = context()
    request = PolicyRequest(
        action="read",
        resource=Ref("task", Examples(clock, ctx).subject, 1, ctx.tenant),
        attributes=JsonObject({}),
    )
    bundle = JsonObject(
        {
            "rules": [permit("read")],
            "lattice": {"default": "public", "levels": {"public": []}},
            "destinations": {},
        }
    )
    return clock, ctx, request, bundle


@pytest.mark.parametrize(
    "case",
    [
        "timeout",
        "connection",
        "http",
        "undefined",
        "non-json",
        "invalid-result",
        "unexpected-field",
        "wrong-epoch",
        "wrong-rules",
        "non-string",
        "unknown-rule",
        "duplicate",
        "duplicate-field",
        "oversize",
    ],
)
async def test_opa_refuses_invalid_transport_or_decision_with_positive_control(case):
    clock, ctx, req, bundle = example()
    good = {"epoch": epoch(bundle), "rules": ["permit-action"]}

    class Reply:
        bad = True

        async def post(self, body, headers):
            assert json.loads(body)["input"]["epoch"] == epoch(bundle)
            if not self.bad:
                return 200, json.dumps({"result": good}).encode()
            if case == "timeout":
                await anyio.sleep_forever()
            if case == "connection":
                raise ConnectionError
            value = {
                "undefined": {},
                "invalid-result": {"result": True},
                "unexpected-field": {"result": good | {"extra": 1}},
                "wrong-epoch": {"result": good | {"epoch": "old"}},
                "wrong-rules": {"result": good | {"rules": False}},
                "non-string": {"result": good | {"rules": [True]}},
                "unknown-rule": {"result": good | {"rules": ["unbound"]}},
                "duplicate": {"result": good | {"rules": ["permit-action"] * 2}},
            }.get(case, {"result": good})
            wire = json.dumps(value).encode()
            if case == "duplicate-field":
                wire = b'{"result":null,' + wire[1:]
            return (
                503 if case == "http" else 200,
                b"{" if case == "non-json" else (b" " * 400 + wire if case == "oversize" else wire),
            )

    reply = Reply()
    engine = OPAEngine(clock, reply, Limits(connect=0.03, total=0.05, response_bytes=300))
    await engine.load(ctx, bundle)
    refused = await engine.decide(ctx, req)
    assert (
        refused.effect == "deny" and await engine.explain(ctx, refused) and not refused.obligations
    )
    reply.bad = False
    assert (await engine.decide(ctx, req)).effect == "permit"


async def test_cedar_raw_allow_with_diagnostic_is_denied_and_clean_allow_delivered(monkeypatch):
    clock, ctx, req, bundle = example()

    class Binding:
        PolicySet = SimpleNamespace(from_str=str)
        Decision = SimpleNamespace(NoDecision="NoDecision")

        def __init__(self):
            self.errors = ["Synthetic evaluation diagnostic"]

        def is_authorized(self, *_):
            return SimpleNamespace(
                decision="Allow", allowed=True, diagnostics=SimpleNamespace(errors=self.errors)
            )

    binding = Binding()
    monkeypatch.setattr("eaief.adapters.policy.cedar.import_module", lambda _: binding)
    cedar = CedarEngine(clock)
    await cedar.load(ctx, bundle)
    assert (await cedar.decide(ctx, req)).effect == "deny"
    binding.errors = []
    assert (await cedar.decide(ctx, req)).effect == "permit"
