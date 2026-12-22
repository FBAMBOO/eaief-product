"""Read committed notices independently of the adapter and the observation write spy."""

from sqlalchemy import select

from eaief.adapters.storage.schema import outbox
from eaief.kernel.refs import Ref
from eaief.model import Event, ModelObservation
from eaief.ports import transaction


async def invocations(world, subject=None):
    async with transaction(world.database.store, world.ctx, write=False) as unit:
        query = select(outbox.c.wire).where(outbox.c.tenant == world.ctx.tenant)
        if subject is not None:
            query = query.where(outbox.c.subject == subject)
        return [
            event
            for raw in await unit.scope.db.scalars(query)
            if (event := Event.model_validate_json(raw)).type == "eaief.model.invoked.v1"
        ]


async def assert_invoked(world, identifier, reservations=()):
    (event,) = await invocations(world, identifier)
    record = Ref("model_observation", identifier, 1, world.ctx.tenant)
    async with transaction(world.database.store, world.ctx, write=False) as unit:
        first = await (await unit.repository(ModelObservation)).get(record)
    assert first.call.state == "incomplete"
    assert event.created_by == first.created_by
    assert event.data.record == record
    assert event.data.reason == "booked_as_sent"
    assert event.data.evidence[:2] == (first.input_record, first.egress_decision)
    assert len(event.data.evidence) == 2 + len(reservations)
    assert set(event.data.evidence[2:]) == {
        Ref("other_registered", hold.id, 1, world.ctx.tenant) for hold in reservations
    }
