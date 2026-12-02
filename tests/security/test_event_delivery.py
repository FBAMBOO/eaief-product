import base64
import logging
import secrets
from datetime import timedelta

import anyio
import pytest
from pydantic import SecretStr
from standardwebhooks.webhooks import Webhook, WebhookVerificationError

from eaief.adapters.events import InProcessSink, LogSink
from eaief.adapters.events.webhook import WebhookSink
from eaief.adapters.http import Limits
from eaief.adapters.storage.outbox import dispatch_one
from eaief.kernel.clock import ControllableClock, SystemClock
from eaief.kernel.errors import ConfigurationError, DeliveryFailed
from eaief.kernel.secrets import SecretReference
from eaief.ports import transaction
from eaief.ports.testing import event_sink_kit
from tests.storage.examples import Examples, context

pytestmark = [
    pytest.mark.anyio,
    pytest.mark.security,
    pytest.mark.ac("WP04-A7"),
    pytest.mark.case("signed-delivery"),
]


class Keys:
    def __init__(self):
        self.values = {
            key: SecretStr("whsec_" + base64.b64encode(secrets.token_bytes(32)).decode())
            for key in ("current", "previous")
        }

    async def resolve(self, name):
        return self.values[name]


class Capture:
    def __init__(self):
        self.calls = []
        self.status = 202

    async def post(self, body, headers):
        self.calls.append((body, headers))
        return self.status, b""


def signed(clock, receiver, keys):
    refs = tuple(SecretReference("test", n) for n in keys.values)
    return WebhookSink(receiver, clock, refs, {"test": keys}, Limits())


async def test_reference_receiver_verifies_rotation_and_rejects_forgery_and_replay(caplog):
    now = SystemClock().now()
    clock = ControllableClock(now)
    ctx = context()
    event = Examples(clock, ctx).event()
    keys, receiver = Keys(), Capture()
    sink = signed(clock, receiver, keys)
    await sink.publish(ctx, event)
    body, headers = receiver.calls[-1]
    assert len(headers["webhook-signature"].split()) == 2 and headers["webhook-id"] == event.id
    for secret in keys.values.values():
        verifier = Webhook(secret.get_secret_value())
        assert verifier.verify(body, headers)["id"] == event.id
        with pytest.raises(WebhookVerificationError):
            verifier.verify(body + b" ", headers)
        with pytest.raises(WebhookVerificationError):
            verifier.verify(
                body,
                headers
                | {"webhook-signature": "v1," + base64.b64encode(secrets.token_bytes(32)).decode()},
            )
        assert secret.get_secret_value() not in repr(sink) + caplog.text
    clock.advance(timedelta(minutes=-10))
    await sink.publish(ctx, event)
    with pytest.raises(WebhookVerificationError, match="timestamp"):
        verifier.verify(*receiver.calls[-1])
    clock.set(now)
    await sink.publish(ctx, event)
    assert verifier.verify(*receiver.calls[-1])["id"] == event.id


@pytest.mark.parametrize("kind", ["in-process", "log", "webhook"])
async def test_sink_kit_and_real_outbox_dispatch(database, kind, caplog):
    ctx = context()
    event = Examples(database.clock, ctx).event()
    deliveries = []
    capture = Capture()
    logger = logging.getLogger("synthetic-event")
    caplog.set_level(logging.INFO, logger=logger.name)

    async def handle(_, message):
        deliveries.append(message.id)

    if kind == "in-process":
        sink = InProcessSink((handle,))
    elif kind == "log":
        sink = LogSink(logger)
    else:
        sink = signed(database.clock, capture, Keys())

    async def observe():
        if kind == "webhook":
            return tuple(h["webhook-id"] for _, h in capture.calls)
        if kind == "log":
            return tuple(r.event_id for r in caplog.records if r.name == logger.name)
        return tuple(deliveries)

    await event_sink_kit.check_behaviour(sink, ctx, event, observe)
    async with transaction(database.store, ctx) as u:
        await (await u.outbox()).append(event)
    assert await dispatch_one(database.store, ctx, sink, "worker", 15)
    assert not await dispatch_one(database.store, ctx, sink, "worker", 15)
    assert await observe() == (event.id,) * 3
    if kind == "log":
        record = next(r for r in caplog.records if r.name == logger.name)
        assert record.event_type == event.type and record.event_subject == event.subject
        assert event.data.reason not in str(record.__dict__) and event.source not in str(
            record.__dict__
        )


@pytest.mark.parametrize("kind", ["handler", "webhook-status", "webhook-error", "webhook-timeout"])
async def test_failed_delivery_reaches_other_handlers_and_outbox_retries(database, kind):
    captured = []
    fail = True
    ctx = context()
    event = Examples(database.clock, ctx).event()

    async def first(*_):
        if fail:
            raise ValueError("Synthetic handler refusal")

    async def second(_, event):
        captured.append(event.id)

    class Receiver:
        async def post(self, body, headers):
            captured.append(headers["webhook-id"])
            if fail and kind == "webhook-error":
                raise ConnectionError
            if fail and kind == "webhook-timeout":
                await anyio.sleep_forever()
            return (503 if fail else 204), b""

    sink = (
        InProcessSink((first, second))
        if kind == "handler"
        else signed(database.clock, Receiver(), Keys())
    )
    if isinstance(sink, WebhookSink):
        sink.limits = Limits(0.03, 0.04)
    async with transaction(database.store, ctx) as u:
        await (await u.outbox()).append(event)
    with pytest.raises(DeliveryFailed):
        await dispatch_one(database.store, ctx, sink, "worker", 5)
    assert captured == [event.id]
    fail = False
    database.clock.advance(timedelta(seconds=6))
    assert await dispatch_one(database.store, ctx, sink, "retry", 5)
    assert captured == [event.id, event.id]


@pytest.mark.parametrize(
    "case",
    [
        "unlisted",
        "cleartext",
        "userinfo",
        "fragment",
        "private",
        "link-local",
        "mixed-dns",
        "redirect",
        "oversize",
        "connect-timeout",
        "total-timeout",
        "premature-close",
    ],
)
async def test_pinned_destination_controls_and_bounded_read(monkeypatch, case):
    host = "receiver.example"
    allowed = frozenset({host})
    bad = True
    dials = []
    # Synthesized addresses are passed only to an in-memory stream.
    public = "64.0.0.1"

    async def resolve(*args, **kwargs):
        answers = (
            {
                "private": ["127.0.0.1"],
                "link-local": ["169.254.1.1"],
                "mixed-dns": [public, "::1"],
            }.get(case, [public])
            if bad
            else [public]
        )
        return [(None, None, None, None, (ip, 443)) for ip in answers]

    class Stream:
        async def __aenter__(self):
            return self

        async def __aexit__(self, *_):
            pass

        async def send(self, data):
            pass

        async def receive(self, size):
            if bad and case == "total-timeout":
                await anyio.sleep_forever()
            if bad and case == "premature-close":
                raise anyio.EndOfStream
            status = b"307 Temporary Redirect" if bad and case == "redirect" else b"200 OK"
            body = b"long" if bad and case == "oversize" else b"x"
            return (
                b"HTTP/1.1 "
                + status
                + b"\r\nContent-Length: "
                + str(len(body)).encode()
                + b"\r\n\r\n"
                + body
            )

    async def connect(ip, port, **kwargs):
        dials.append((ip, port, kwargs))
        if bad and case == "connect-timeout":
            await anyio.sleep_forever()
        return Stream()

    monkeypatch.setattr(anyio, "getaddrinfo", resolve)
    monkeypatch.setattr(anyio, "connect_tcp", connect)
    limits = Limits(0.03, 0.06, 2)
    url = f"https://{host}/deliver"
    bad_url = {
        "unlisted": "https://absent.example/",
        "cleartext": f"http://{host}/",
        "userinfo": f"https://user@{host}/",
        "fragment": url + "#part",
    }.get(case, url)
    clock = SystemClock()
    ctx = context()
    event = Examples(clock, ctx).event()
    keys = Keys()

    def sink(target):
        return WebhookSink.destination(
            target, allowed, clock, (SecretReference("test", "current"),), {"test": keys}, limits
        )

    with pytest.raises((ConfigurationError, DeliveryFailed)):
        await sink(bad_url).publish(ctx, event)
    if case in (
        "unlisted",
        "cleartext",
        "userinfo",
        "fragment",
        "private",
        "link-local",
        "mixed-dns",
    ):
        assert dials == []
    if case == "redirect":
        assert len(dials) == 1
    bad = False
    await sink(url).publish(ctx, event)
    assert dials[-1] == (public, 443, {"tls_hostname": host})


async def test_invalid_configuration_and_unavailable_signing_secret_have_clean_controls():
    from eaief.adapters.http import HTTPPost

    for connect, total, cap in [(0, 1, 1), (2, 1, 1), (1, float("inf"), 1), (1, 2, 0)]:
        with pytest.raises(ConfigurationError):
            Limits(connect, total, cap)
    with pytest.raises(ConfigurationError):
        InProcessSink(())
    keys = Keys()
    clock = SystemClock()
    reference = SecretReference("test", "current")
    for refs in ((), (reference, reference), (reference,) * 3):
        with pytest.raises(ConfigurationError):
            WebhookSink(Capture(), clock, refs, {}, Limits())
    ctx = context()
    event = Examples(clock, ctx).event()
    for secret in ("whsec_", "incorrect-base64!"):
        keys.values["current"] = SecretStr(secret)
        receiver = Capture()
        sink = WebhookSink(receiver, clock, (reference,), {"test": keys}, Limits())
        with pytest.raises(DeliveryFailed) as refused:
            await sink.publish(ctx, event)
        assert not receiver.calls and secret not in str(refused.value)
    assert (
        HTTPPost(
            "http://receiver.example", frozenset({"receiver.example"}), Limits(), allow_http=True
        ).tls
        is False
    )
    receiver = Capture()
    await signed(clock, receiver, Keys()).publish(ctx, event)
    assert len(receiver.calls) == 1
