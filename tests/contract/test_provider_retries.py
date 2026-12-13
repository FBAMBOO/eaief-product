"""Constructed transient/provider refusals at the public OpenAI-compatible boundaries."""

import json
import math
from datetime import UTC, datetime
from email.utils import format_datetime

import pytest

from eaief.adapters.models.retries import RetryPolicy, retry_after, retryable_status
from eaief.kernel.canonical import canonical_json
from eaief.kernel.errors import ConfigurationError, DeliveryFailed, PolicyDenied
from tests.contract.test_embedding_observation_recovery import FIXTURE as EMBEDDING
from tests.contract.test_embedding_observation_recovery import TEXTS, VECTORS, embedder
from tests.contract.test_model_observation_recovery import EXCHANGE, TEXT, Writes, provider, request
from tests.contract.test_model_streaming import FIRST, Exchange, lookups, peer
from tests.policy.examples import permit
from tests.providers.clock import ManualTime
from tests.providers.credentials import assert_redacted
from tests.providers.invocations import assert_invoked
from tests.security.test_provider_transport import Keys

pytestmark = [
    pytest.mark.contract,
    pytest.mark.ac("WP08-A1", "WP08-A2", "WP08-A4", "WP08-A5", "WP08-A6"),
    pytest.mark.case("guarded-provider-retry"),
]


class Backoff:
    def __init__(self):
        self.timer = ManualTime()
        self.sleeps = []
        self.during = None

    async def sleep(self, seconds):
        self.sleeps.append(seconds)
        self.timer.advance(seconds)
        if self.during:
            await self.during()

    def policy(self):
        return RetryPolicy(2, 0.5, 1.0, lambda: 0.5, self.sleep)


def success(operation):
    if operation == "stream":
        return Exchange()
    value = EMBEDDING if operation == "embedding" else EXCHANGE
    return Exchange(parts=(canonical_json(value["response"]),), media="application/json")


async def call(adapter, ctx, operation, delivered):
    if operation == "embedding":
        delivered.extend(await adapter.embed(ctx, TEXTS))
    elif operation == "stream":
        stream = await adapter.complete(ctx, request(stream=True))
        async for chunk in stream:
            delivered.append((chunk.text, chunk.final))
    else:
        result = await adapter.complete(ctx, request())
        delivered.append((result.text, result.final))


@pytest.mark.anyio
@pytest.mark.parametrize("operation", ["completion", "stream", "embedding"])
async def test_retry_rechecks_policy_and_records_one_identity(
    world, monkeypatch, caplog, operation, request
):
    destination, keys, backoff = world.target(prefix="dst"), Keys(), Backoff()
    writes = Writes(monkeypatch)
    raw_error = canonical_json({"error": {"message": keys.value.get_secret_value()}})
    decisions = []

    async def install(allowed):
        await world.install(
            permit("*" if allowed else "observation.read"), destinations={destination.id: "public"}
        )

    async with peer() as (url, received, connections, replies):
        adapter = (
            embedder(world, destination, url, keys, classify=lambda _ctx, _text: "public")
            if operation == "embedding"
            else provider(world, destination, url, keys)
        )
        adapter.transport.retries = backoff.policy()
        adapter.transport.clock = backoff.timer.clock
        dns = lookups(adapter, monkeypatch)
        for allowed in (False, True):
            await install(True)
            before = len(received)
            start = len(writes.changes)
            backoff.during = None if allowed else lambda: install(False)
            replies.append(Exchange(parts=(raw_error,), status=503, retry_after="2"))
            if allowed:
                replies.append(success(operation))
            delivered = []
            problem = None
            ctx = world.request()
            if allowed:
                await call(adapter, ctx, operation, delivered)
                expected = {
                    "completion": [(TEXT, True)],
                    "stream": [("Four ", False), ("cases.", False), ("", True)],
                    "embedding": list(VECTORS),
                }
                assert delivered == expected[operation]
            else:
                error = ConfigurationError if operation == "embedding" else PolicyDenied
                with pytest.raises(error) as refusal:
                    await call(adapter, ctx, operation, delivered)
                problem = refusal.value
                assert not delivered
                assert keys.value.get_secret_value() not in str(refusal.value)
            rows = [row for row, _ in writes.changes[start:]]
            await assert_redacted(keys, world, ctx, rows, caplog, problem)
            request.node.user_properties.extend(
                [
                    (
                        "raw",
                        json.dumps(
                            {
                                "permit_after_wait": allowed,
                                "connections": len(connections) - before,
                                "dns": len(dns) - before,
                                "requests": len(received) - before,
                                "statuses": [503, 200] if allowed else [503],
                            }
                        ),
                    ),
                    (
                        "delivered",
                        json.dumps(
                            {
                                "permit_after_wait": allowed,
                                "result": delivered,
                                "state": rows[-1].call.state,
                                "cost": rows[-1].call.cost.basis,
                            }
                        ),
                    ),
                ]
            )
            assert len({row.id for row in rows}) == 1 and not replies
            await assert_invoked(world, rows[0].id)
            assert (
                len(received)
                == len(connections)
                == len(keys.names)
                == len(dns)
                == before + 1 + int(allowed)
            )
            assert [row.call.state for row in rows] == (
                ["incomplete", "incomplete", "completed"] if allowed else ["incomplete", "denied"]
            )
            assert len({row.egress_decision.id for row in rows[:2]}) == 2
            decisions.extend(row.egress_decision.id for row in rows[:2])
            observed = await adapter.readback(ctx, rows[-1].id)
            attempts = [attempt.unpack() for attempt in observed.call.attempts]
            assert [v["status"] for v in attempts] == ([503, 200] if allowed else [503])
            assert (
                attempts[0]["decision"] == rows[0].egress_decision.id
                and attempts[0]["usage_basis"] == "unknown"
            )
            assert (
                observed.call.cost.basis == observed.call.prompt_tokens.basis == "unknown"
                and observed.call.cost.amount is None
            )
            if allowed:
                assert received[-2] == received[-1]
                assert (
                    attempts[-1]["decision"] == observed.egress_decision.id
                    and attempts[-1]["prompt_basis"] == "actual"
                )
            assert all(keys.value.get_secret_value() not in row.model_dump_json() for row in rows)
        assert backoff.sleeps == [2, 2] and len(set(decisions)) == 4
        assert keys.value.get_secret_value() not in caplog.text


@pytest.mark.anyio
async def test_retryable_limits_and_first_stream_fragment(world, monkeypatch):
    dest, keys = world.target(prefix="dst"), Keys()
    await world.install(permit("*"), destinations={dest.id: "public"})
    writes = Writes(monkeypatch)
    async with peer() as (url, received, connections, replies):
        model = provider(world, dest, url, keys)
        dns = lookups(model, monkeypatch)
        backoff = Backoff()
        model.transport.retries = backoff.policy()
        model.transport.clock = backoff.timer.clock
        rates = canonical_json({"error": {"code": "rate_limit_exceeded"}})
        quota = canonical_json({"error": {"code": "insufficient_quota"}})
        for exchanges, expected_delivered, sleeps in [
            ([Exchange(parts=(quota,), status=429)], [], []),
            ([Exchange(parts=(rates,), status=401)], [], []),
            ([Exchange(parts=(rates,), status=429, retry_after="3600")], [], []),
            ([Exchange(parts=(FIRST,))], [("Four ", False)], []),
            ([Exchange(status=503), Exchange(status=503), Exchange(status=503)], [], [0.25, 0.5]),
            (
                [Exchange(parts=(rates,), status=429), success("stream")],
                [("Four ", False), ("cases.", False), ("", True)],
                [0.25],
            ),
        ]:
            start = len(connections)
            backoff.sleeps.clear()
            replies.extend(exchanges)
            delivered = []
            if expected_delivered and expected_delivered[-1][1]:
                await call(model, world.request(), "stream", delivered)
            else:
                with pytest.raises(DeliveryFailed):
                    await call(model, world.request(), "stream", delivered)
            assert delivered == expected_delivered
            assert backoff.sleeps == sleeps and not replies
            assert len(dns) == len(received) == len(connections) == start + len(exchanges)
            if expected_delivered and not expected_delivered[-1][1]:
                row = writes.changes[-1][0]
                assert (
                    row.call.state == "failed"
                    and row.output == "Four "
                    and row.call.output_complete is False
                )


def test_backoff_jitter_and_http_date():
    now = datetime(2025, 1, 1, tzinfo=UTC)
    assert retry_after(format_datetime(now.replace(second=3), usegmt=True), now) == 3
    assert retry_after("0", now) == retry_after("untrusted", now) == retry_after("1.7", now) == 0
    assert math.isinf(retry_after("9" * 600, now))
    assert not retryable_status(429, b"invalid") and not retryable_status(429, b"[]")
    assert not retryable_status(429, b'{"error":{"code":"quota"}}')
    for config in [(True, 1, 1), (-1, 1, 1), (1, 0, 1), (1, 2, 1), (1, 1, float("inf"))]:
        with pytest.raises(ConfigurationError):
            RetryPolicy(*config)
    with pytest.raises(ConfigurationError):
        RetryPolicy(1, 1, 2, lambda: math.nan).delay(1, 0)
