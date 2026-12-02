"""Temporary synthetic controls for the issue 21 repetition workflow."""

import inspect
import json
import os

import anyio
import pytest


@pytest.fixture(autouse=True)
def schedule(monkeypatch):
    from eaief.adapters.storage.audit import AuditChain
    from eaief.kernel.errors import StorageError
    from eaief.services.policy import Enforcement

    mode = os.environ.get("ISSUE21_CONTROL")
    if mode == "drop":
        append = AuditChain.append
        dropped = False

        async def append_or_fail(chain, entry):
            nonlocal dropped
            if entry.outcome == "deny" and not dropped:
                dropped = True
                raise StorageError("Synthetic dropped denial append")
            return await append(chain, entry)

        monkeypatch.setattr(AuditChain, "append", append_or_fail)
    elif mode == "serial":
        prepare = Enforcement._prepare
        serial = anyio.Lock()
        wrapped = set()

        async def prepare_serial(self, caller, address, document):
            revision = await prepare(self, caller, address, document)
            engine = revision.adapter.engine
            if type(engine).__name__ == "Measured" and id(engine) not in wrapped:
                wrapped.add(id(engine))
                decide = engine.decide
                measured = inspect.unwrap(decide)
                # Release the rendezvous so the intact peak assertion sees six completed, serial permits.
                inspect.getclosurevars(measured).nonlocals["all_inside"].set()

                async def one_at_a_time(*args, **kwargs):
                    async with serial:
                        return await decide(*args, **kwargs)

                monkeypatch.setattr(engine, "decide", one_at_a_time)
            return revision

        monkeypatch.setattr(Enforcement, "_prepare", prepare_serial)


@pytest.mark.anyio
async def test_single_permit_receipt(world):
    from sqlalchemy import select

    from eaief.adapters.storage.schema import audit_entries

    before = await world.chain()
    delivered = await world.service.enforce(world.ctx, "admin.inspect", world.tenant)
    stored, audit, _ = await world.evidence(delivered.id)
    async with world.database.admin.connect() as connection:
        wire = await connection.scalar(
            select(audit_entries.c.wire).where(
                audit_entries.c.tenant == world.ctx.tenant,
                audit_entries.c.sequence == before + 1,
            )
        )
    entry = json.loads(wire)
    print(
        json.dumps(
            {
                "raw": audit.details.unpack()["raw_effect"],
                "delivery": delivered.effect,
                "decision_id": delivered.id,
                "audited_id": entry["decision"]["id"],
                "audit_effect": entry["outcome"],
                "chain_gain": await world.chain() - before,
            }
        )
    )
    assert stored == delivered
    assert audit.details.unpack()["raw_effect"] == delivered.effect == entry["outcome"] == "permit"
    assert entry["decision"]["id"] == delivered.id
    assert entry["details"]["decision_digest"] == delivered.digest
    assert await world.chain() == before + 1
