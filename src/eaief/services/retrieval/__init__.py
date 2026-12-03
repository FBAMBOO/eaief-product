"""The governed Index port over a store's native retrieval projection."""

from collections.abc import AsyncIterable, AsyncIterator
from contextlib import asynccontextmanager

import anyio

from eaief.kernel.context import RequestContext
from eaief.kernel.errors import PolicyDenied
from eaief.kernel.refs import Ref
from eaief.model import IndexEntry, IndexHit, PolicyDecision, SearchQuery
from eaief.ports import transaction
from eaief.ports.index_storage import IndexData, index_data
from eaief.services.catalog.witnesses import audience
from eaief.services.policy import Enforcement
from eaief.services.policy.enforcement import authority
from eaief.services.registry.catalog import tenant_ref


async def _batches(entries: AsyncIterable[IndexEntry]) -> AsyncIterator[list[IndexEntry]]:
    batch = []
    async for entry in entries:
        batch.append(entry)
        if len(batch) == 32:
            yield batch
            batch = []
    if batch:
        yield batch


class GovernedIndex:
    """Authorize maintenance and queries and bind their access data to one store view."""

    def __init__(self, policy: Enforcement) -> None:
        self.policy = policy

    @asynccontextmanager
    async def _writer(
        self, context: RequestContext, decision: PolicyDecision
    ) -> AsyncIterator[IndexData]:
        async with transaction(self.policy.store, context) as unit:
            current = await authority(unit, context)
            saved = await (await unit.security()).get("identity-decision", decision.id)
            if (
                current.caller is None
                or current.address != decision.policy_epoch
                or saved is None
                or current.binding != saved.unpack().get("binding")
            ):
                raise PolicyDenied("Index authority changed before maintenance.")
            yield await index_data(unit)

    async def upsert(self, context: RequestContext, entries: tuple[IndexEntry, ...]) -> None:
        """Commit one tenant's batch or roll back the whole projection change."""
        decision = await self.policy.enforce(
            context, "admin.index.upsert", tenant_ref(context.tenant)
        )
        async with self._writer(context, decision) as data:
            state = await data.state()
            changed = False
            for entry in entries:
                changed |= await data.put(state.generation, entry)
            if changed:
                await data.publish(state, state.generation)

    async def delete(self, context: RequestContext, revisions: tuple[Ref, ...]) -> None:
        """Remove only the specified local object revisions."""
        decision = await self.policy.enforce(
            context, "admin.index.delete", tenant_ref(context.tenant)
        )
        async with self._writer(context, decision) as data:
            state = await data.state()
            changed = False
            for ref in revisions:
                changed |= await data.remove(state.generation, ref)
            if changed:
                await data.publish(state, state.generation)

    async def query(self, context: RequestContext, query: SearchQuery) -> tuple[IndexHit, ...]:
        """Return eligible segments from the same guarded snapshot as the reader's authority."""
        decision = await self.policy.enforce(context, "retrieval.query", tenant_ref(context.tenant))
        async with transaction(self.policy.store, context, write=False) as unit:
            view = await audience(unit, context, decision.policy_epoch)
            return await (await index_data(unit)).lexical(view, query)

    async def rebuild(self, context: RequestContext, entries: AsyncIterable[IndexEntry]) -> None:
        """Replace the tenant projection at commit. A failed input leaves its old index intact."""
        decision = await self.policy.enforce(
            context, "admin.index.rebuild", tenant_ref(context.tenant)
        )
        async with self._writer(context, decision) as data:
            prior = await data.state()
        generation = self.policy.ids.new("idx")
        staged = False
        try:
            # Never hold the tenant writer while asking an input producer for its next entry.
            async for batch in _batches(entries):
                async with self._writer(context, decision) as data:
                    for entry in batch:
                        await data.put(generation, entry)
                staged = True
            async with self._writer(context, decision) as data:
                await data.publish(prior, generation)
                await data.discard(prior.generation)
        except BaseException:
            if staged:
                # Only this invocation knows its fresh generation. A cancelled commit can
                # have succeeded, so check the published pointer before collecting orphans.
                with anyio.CancelScope(shield=True):
                    async with transaction(self.policy.store, context) as unit:
                        data = await index_data(unit)
                        if (await data.state()).generation != generation:
                            await data.discard(generation)
            raise
