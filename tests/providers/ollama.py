"""Constructed native Ollama fixtures and local stub responses."""

import json
from pathlib import Path

from eaief.kernel.canonical import canonical_json
from eaief.model import ModelInputRecord, ModelObservation, PolicyDecision
from eaief.ports import transaction
from eaief.ports.source_manifest import byte_address
from tests.contract.test_model_streaming import Exchange

FILES = Path(__file__).with_name("exchanges")
CHAT = json.loads((FILES / "ollama-chat.json").read_bytes())
STREAM = json.loads((FILES / "ollama-stream.json").read_bytes())
LINES = tuple(canonical_json(frame) + b"\n" for frame in STREAM["response"])


def exchange(kind):
    if kind == "stream":
        return Exchange(parts=LINES, media="application/x-ndjson")
    return Exchange(parts=(canonical_json(CHAT["response"]),), media="application/json")


async def serve_structured(
    reader, writer, *, store, ctx, observations, native, stream, received, keys
):
    """Accept only the native request and inspect committed records before replying."""
    headers = await reader.readuntil(b"\r\n\r\n")
    assert headers.startswith(b"POST /api/chat HTTP/1.1\r\n")
    authorization = next(
        (
            line.split(b":", 1)[1].strip()
            for line in headers.splitlines()
            if line.lower().startswith(b"authorization:")
        ),
        b"",
    )
    if authorization != b"Bearer " + keys.value.get_secret_value().encode():
        raise AssertionError("The native stub did not receive its configured credential.")
    length = next(
        int(line.split(b":", 1)[1])
        for line in headers.splitlines()
        if line.lower().startswith(b"content-length:")
    )
    raw = await reader.readexactly(length)
    received.append(raw)
    async with transaction(store, ctx, False) as unit:
        journal = await unit.repository(ModelObservation)
        history = await journal.history(observations[-1][0].id)
        assert len(history) == 1
        reservation = history[0]
        source = await (await unit.repository(ModelInputRecord)).get(reservation.input_record)
        decision = await (await unit.repository(PolicyDecision)).get(reservation.egress_decision)
    assert reservation.call.state == "incomplete" and reservation.tenant == ctx.tenant
    assert decision.effect == "permit" and decision.tenant == ctx.tenant
    assert source.observed_input == raw.decode() and source.input_digest == byte_address(raw)
    accepted = json.loads(raw) == native
    if accepted:
        reply = CHAT["response"] | {"message": {"role": "assistant", "content": "4"}}
        body = canonical_json(reply) + (b"\n" if stream else b"")
        media = "application/x-ndjson" if stream else "application/json"
        status = 200
    else:
        status, media, body = (
            400,
            "application/json",
            b'{"error":"Expected native chat."}',
        )
    writer.write(
        f"HTTP/1.1 {status} Result\r\nContent-Type: {media}\r\nContent-Length: {len(body)}\r\nConnection: close\r\n\r\n".encode()
        + body
    )
    await writer.drain()
