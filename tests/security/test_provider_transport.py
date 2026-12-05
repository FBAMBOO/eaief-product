"""Exercise a single provider HTTP attempt with real policy, native storage and a loopback peer."""

import asyncio
import json
import logging
from contextlib import asynccontextmanager
from dataclasses import replace
from pathlib import Path

import pytest
from pydantic import SecretStr

from eaief.adapters.http import Limits
from eaief.adapters.models._transport import ProviderPost
from eaief.kernel.errors import (
    ConfigurationError,
    DeliveryFailed,
    PolicyDenied,
    SecretUnavailable,
)
from eaief.kernel.secrets import SecretReference
from eaief.model import JsonObject, PolicyDecision
from tests.policy.examples import permit

pytestmark = [
    pytest.mark.security,
    pytest.mark.ac("WP08-A2", "WP08-A6"),
    pytest.mark.case("provider-attempt"),
]
CA = Path(__file__).resolve().parents[1] / "providers/synthetic-ca.crt"


class Keys:
    def __init__(self):
        self.names = []
        self.value = SecretStr("synthetic-" + "workshop-canary")

    async def resolve(self, name):
        self.names.append(name)
        return self.value


@asynccontextmanager
async def peer():
    received = []
    connections = []
    replies = []

    async def serve(reader, writer):
        connections.append(True)
        try:
            header = await reader.readuntil(b"\r\n\r\n")
            lines = header.decode("ascii").split("\r\n")
            method, _, _ = lines[0].split()
            fields = dict(s.lower().split(": ", 1) for s in lines[1:] if s)
            body = await reader.readexactly(int(fields.get("content-length", 0)))
            received.append((body, fields.get("authorization", "").startswith("bearer synthetic-")))
            if replies:
                assert method == "POST"
                status, raw = replies.pop(0)
            else:
                status, raw = 200, b"Unexpected second request."
            writer.write(
                f"HTTP/1.1 {status} Test\r\nLocation: /other\r\nContent-Length: {len(raw)}\r\n\r\n".encode()
                + raw
            )
            await writer.drain()
        except asyncio.IncompleteReadError:
            pass
        finally:
            writer.close()
            await writer.wait_closed()

    async with await asyncio.start_server(serve, "127.0.0.1", 0) as server:
        port = server.sockets[0].getsockname()[1]
        yield f"http://127.0.0.1:{port}/configured", received, replies, connections


def endpoint(w, destination, url, keys, **changes):
    options = dict(
        store=w.database.store,
        egress=w.service,
        private_addresses=frozenset({"127.0.0.1"}),
        allow_http=True,
        ca_file=None,
        credential=SecretReference("fixture", "current"),
        secrets={"fixture": keys},
    )
    return ProviderPost(url, destination, Limits(connect=3, read=3, total=8), **(options | changes))


@pytest.mark.anyio
async def test_decision_before_resolver_secret_and_peer_on_every_attempt(
    world, monkeypatch, caplog
):
    caplog.set_level(logging.DEBUG)
    w = world
    dest = w.target(prefix="dst")
    keys = Keys()
    await w.install(permit("egress.*"), destinations={dest.id: "public"})
    monkeypatch.setenv("HTTP_PROXY", "http://outside.invalid")
    monkeypatch.setenv("HTTPS_PROXY", "http://outside.invalid")
    monkeypatch.setenv("NO_PROXY", "")
    async with peer() as (url, received, replies, connections):
        client = endpoint(w, dest, url, keys)
        lookups = []
        resolve = client._http.client.resolve

        async def traced(host, port):
            lookups.append((host, port))
            return await resolve(host, port)

        monkeypatch.setattr(client._http.client, "resolve", traced)
        for body, valid in [
            (b'{"messages":[]}', b'{"answer":"Four"}'),
            (b'{"stream":true}', b"data: first\n\n"),
            (b'{"input":["A public parcel"]}', b'{"data":[]}'),
        ]:
            before = len(received)
            for denied in [None, "confidential", "outside-the-lattice"]:
                with pytest.raises(PolicyDenied):
                    await client.post(w.request(), denied, body)
                assert (
                    len(connections) == len(received) == len(lookups) == len(keys.names) == before
                )
            replies.append((200, valid))
            outcome = await client.post(w.request(), "public", body)
            decision, _, _ = await w.evidence(outcome.decision.id)
            assert decision.effect == "permit" and decision.resource == dest
            assert outcome.status == 200 and outcome.body == valid and received[-1] == (body, True)
        for status in [307, 429]:
            replies.append((status, keys.value.get_secret_value().encode()))
            response = await client.post(w.request(), "public", b"same request")
            assert response.status == status and response.body == b""
        assert len(connections) == len(received) == len(lookups) == len(keys.names) == 5
        await w.install(destinations={dest.id: "public"})
        with pytest.raises(PolicyDenied):
            await client.post(w.request(), "public", b"same request")
        assert len(connections) == len(received) == len(lookups) == len(keys.names) == 5
        await w.install(permit("egress.*"), destinations={dest.id: "public"})
        replies.append((200, b"restored"))
        assert (await client.post(w.request(), "public", b"same request")).body == b"restored"
        replies.append((200, keys.value.get_secret_value().encode()))
        with pytest.raises(DeliveryFailed) as error:
            await client.post(w.request(), "public", b"same request")
        assert keys.value.get_secret_value() not in str(error.value) + repr(client) + repr(response)
        assert len(connections) == len(received) == len(lookups) == len(keys.names) == 7
        canary = keys.value.get_secret_value()
        assert canary not in caplog.text
        assert error.value.__context__ is None and error.value.__cause__ is None
        decision, audit, _ = await w.evidence(response.decision.id)
        assert canary not in decision.model_dump_json() + audit.model_dump_json()


@pytest.mark.anyio
async def test_uncommitted_or_wrong_decision_never_reaches_the_peer(world):
    w = world
    dest = w.target(prefix="dst")
    keys = Keys()
    ctx = w.request()
    await w.install(permit("egress.*"), destinations={dest.id: "public"})
    good = await w.service.enforce(
        ctx, "egress.model", dest, attributes=JsonObject({"classification": "public"})
    )

    class Given:
        async def enforce(self, *args, **kwargs):
            return self.row

    supplied = Given()
    async with peer() as (url, received, replies, connections):
        with pytest.raises(PolicyDenied):
            await endpoint(w, dest, url, keys, egress=None).post(ctx, "public", b"one")
        for changed, problem in [
            ({"id": w.service.ids.new("pol")}, PolicyDenied),
            ({"principal": "different principal"}, PolicyDenied),
            ({"rules": ["other-rule"]}, PolicyDenied),
        ]:
            supplied.row = PolicyDecision.model_validate_json(
                json.dumps(good.model_dump(mode="json", exclude={"digest"}) | changed)
            )
            with pytest.raises(problem):
                await endpoint(w, dest, url, keys, egress=supplied).post(ctx, "public", b"one")
        with pytest.raises(PolicyDenied):
            await endpoint(w, dest, url, keys).post(
                replace(ctx, tenant="elsewhere"), "public", b"one"
            )
        assert not received and not connections and not keys.names
        replies.append((200, b"good"))
        assert (await endpoint(w, dest, url, keys).post(ctx, "public", b"one")).body == b"good"
        with pytest.raises(DeliveryFailed):
            await endpoint(w, dest, url, keys, private_addresses=frozenset()).post(
                ctx, "public", b"one"
            )
        for key in ("", "bad\nvalue", "non-ascii-£"):
            keys.value = SecretStr(key)
            with pytest.raises(SecretUnavailable):
                await endpoint(w, dest, url, keys).post(ctx, "public", b"one")
        assert len(received) == len(connections) == 1


def test_provider_tls_uses_only_the_configured_public_ca(monkeypatch, tmp_path):
    monkeypatch.setenv("SSL_CERT_FILE", str(tmp_path / "absent"))
    monkeypatch.setenv("SSL_CERT_DIR", str(tmp_path))
    monkeypatch.setenv("SSLKEYLOGFILE", str(tmp_path / "keys"))
    options = dict(
        resource=None,
        limits=Limits(),
        store=None,
        egress=None,
        private_addresses=frozenset(),
        allow_http=False,
        credential=None,
        secrets={},
    )
    client = ProviderPost("https://fixture.invalid/custom", ca_file=CA, **options)
    trust = client._http.tls_context
    assert (
        trust.check_hostname
        and trust.cert_store_stats()["x509_ca"] == 1
        and trust.keylog_filename is None
    )
    for url, ca, private in [
        ("https://fixture.invalid", None, ()),
        ("https://fixture.invalid", tmp_path / "absent", ()),
        ("no-host", CA, ()),
        ("https://fixture.invalid", CA, ("invalid-address",)),
    ]:
        with pytest.raises(ConfigurationError):
            ProviderPost(url, ca_file=ca, **(options | {"private_addresses": frozenset(private)}))


@pytest.mark.anyio
async def test_guarded_chat_and_embedding_wire_results_keep_the_original_output(world, revisions):
    from eaief.adapters.embedders.openai import decode_embeddings, embedding_request
    from eaief.adapters.models.openai import chat_request, decode_chat
    from eaief.adapters.models.validation import InvalidModelOutput
    from eaief.kernel.canonical import canonical_json
    from eaief.model import ModelRequest

    w = world
    destination = w.target(prefix="dst")
    await w.install(permit("egress.*"), destinations={destination.id: "public"})
    fixtures = CA.parent / "exchanges"
    chat = json.loads((fixtures / "openai-chat.json").read_bytes())
    embedding = json.loads((fixtures / "openai-embeddings.json").read_bytes())
    schema = {"type": "object", "properties": {"count": {"type": "integer"}}, "required": ["count"]}
    tool = revisions("cap") | dict(
        name="count_files",
        input_schema=schema,
        output_schema={},
        effect="read",
        permissions=[],
        cost_unit="call",
        supports_idempotency=True,
    )
    async with peer() as (url, received, replies, connections):
        client = endpoint(w, destination, url, Keys())
        for kind, text, accepted in [
            ("structured", ' { "count": 4 } ', True),
            ("structured", '{"count":"4"}', False),
            ("structured", ' { "count": 4 } ', True),
            ("tool", '{"count":4}', True),
            ("tool", '{"count":"4"}', False),
            ("tool", '{"count":4}', True),
        ]:
            if kind == "structured":
                req = chat["request"] | {"output_schema": schema}
                reply = {"role": "assistant", "content": text}
                finish = "stop"
            else:
                req = chat["request"] | {"tools": [tool]}
                reply = {
                    "role": "assistant",
                    "content": None,
                    "tool_calls": [
                        {
                            "type": "function",
                            "id": "wire-call",
                            "function": {"name": "count_files", "arguments": text},
                        }
                    ],
                }
                finish = "tool_calls"
            request = ModelRequest.model_validate_json(json.dumps(req))
            raw = canonical_json(
                chat["response"]
                | {"choices": [{"index": 0, "message": reply, "finish_reason": finish}]}
            )
            before = len(received)
            wire = chat_request(request)
            replies.append((200, raw))
            result = await client.post(w.request(), "public", wire)
            assert result.body == raw and len(received) == before + 1 and received[-1][0] == wire
            if accepted:
                output = decode_chat(request, "logical-call", result.body.decode())
                assert output.trust == "untrusted"
                if kind == "structured":
                    assert output.chunk.text == text
                else:
                    assert output.chunk.tool_calls[0].unpack()["arguments"] == {"count": 4}
            else:
                with pytest.raises(InvalidModelOutput) as refused:
                    decode_chat(request, "logical-call", result.body.decode())
                assert refused.value.raw_output == text and len(received) == before + 1
        inputs = embedding["request"]
        wire = embedding_request(inputs["model"], tuple(inputs["input"]))
        raw = canonical_json(embedding["response"])
        replies.append((200, raw))
        count = len(inputs["input"])
        dim = len(embedding["response"]["data"][0]["embedding"])
        result = await client.post(w.request(), "public", wire)
        expected = sorted(embedding["response"]["data"], key=lambda row: row["index"])
        assert decode_embeddings(result.body.decode(), count, dim).vectors == tuple(
            tuple(row["embedding"]) for row in expected
        )
        assert len(connections) == len(received) == 7
