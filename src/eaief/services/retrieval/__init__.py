"""The governed Index port over a store's native retrieval projection."""

from collections.abc import AsyncIterable, AsyncIterator
from contextlib import asynccontextmanager

import anyio

from eaief.kernel.context import RequestContext
from eaief.kernel.errors import ConfigurationError, InvalidValue, PolicyDenied
from eaief.kernel.refs import Ref
from eaief.model import (
    IndexEntry,
    IndexHit,
    InformationObject,
    PolicyDecision,
    RevisionNotice,
    SearchQuery,
)
from eaief.model.object_access import Audience
from eaief.ports import Embedder, Reranker, SecurityUnit, transaction
from eaief.ports.catalogue_storage import catalogue_data
from eaief.ports.index_storage import IndexData, index_data, validate_query
from eaief.ports.ranking import (
    checked_rerank,
    embed_batch,
    embedding_space,
    vector_bytes,
    with_fields,
)
from eaief.services.catalog.witnesses import audience
from eaief.services.policy import Enforcement
from eaief.services.policy.enforcement import authority
from eaief.services.registry.catalog import tenant_ref

from .maintenance import object_entries
from .ranking import DEFAULT_FUSION_TIE, FusionTie, fuse

_BATCH_SIZE = 32


async def _batches(entries: AsyncIterable[IndexEntry]) -> AsyncIterator[list[IndexEntry]]:
    batch = []
    async for entry in entries:
        batch.append(entry)
        if len(batch) == _BATCH_SIZE:
            yield batch
            batch = []
    if batch:
        yield batch


class GovernedIndex:
    """Authorize maintenance and queries and bind their access data to one store view."""

    def __init__(
        self,
        policy: Enforcement,
        *,
        embedder: Embedder | None = None,
        reranker: Reranker | None = None,
        fusion_constant: int = 60,
        fusion_tie: FusionTie = DEFAULT_FUSION_TIE,
    ) -> None:
        if type(fusion_constant) is not int or fusion_constant < 1:
            raise ConfigurationError("Choose a positive reciprocal-rank constant.")
        if fusion_tie not in ("lexical-first", "vector-first", "identifier"):
            raise ConfigurationError("Choose a declared reciprocal-rank tie rule.")
        self.policy = policy
        self.embedder = embedder
        self.reranker = reranker
        self.fusion_constant = fusion_constant
        self.fusion_tie = fusion_tie

    async def prepare(
        self, context: RequestContext, data: IndexData, entries: tuple[IndexEntry, ...]
    ) -> tuple[IndexEntry, ...]:
        supplied = any(
            e.vector or e.embedder is not None or e.dimension is not None for e in entries
        )
        if self.embedder is None or not await data.vector_available():
            if supplied:
                raise ConfigurationError("The vector method is unavailable.")
            return entries
        identity, dimension = embedding_space(await self.embedder.describe(context))
        missing = []
        for entry in entries:
            if entry.vector or entry.embedder is not None or entry.dimension is not None:
                if (entry.embedder, entry.dimension) != (identity, dimension):
                    raise InvalidValue("The entry belongs to another embedding space.")
                vector_bytes(entry.vector, dimension)
            else:
                missing.append(entry.text)
        computed = iter(await embed_batch(self.embedder, context, tuple(missing), dimension))
        return tuple(
            entry
            if entry.vector
            else with_fields(entry, vector=next(computed), dimension=dimension, embedder=identity)
            for entry in entries
        )

    async def method_hits(
        self, context: RequestContext, data: IndexData, view: Audience, query: SearchQuery
    ) -> tuple[IndexHit, ...]:
        validate_query(query)
        method = query.method or ("vector" if query.vector else "lexical")
        if method == "lexical":
            if query.vector or query.embedder is not None or query.dimension is not None:
                raise InvalidValue("A lexical query cannot carry an embedding.")
            return await data.lexical(view, query)
        if self.embedder is None or not await data.vector_available():
            raise ConfigurationError("The vector method is unavailable.")
        identity, dimension = embedding_space(await self.embedder.describe(context))
        if query.vector or query.embedder is not None or query.dimension is not None:
            if (query.embedder, query.dimension) != (identity, dimension):
                raise InvalidValue("The query belongs to another embedding space.")
            vector_bytes(query.vector, dimension)
            needle = query
        else:
            (coords,) = await embed_batch(self.embedder, context, (query.text,), dimension)
            needle = with_fields(query, vector=coords, embedder=identity, dimension=dimension)
        vectors = await data.vector(view, needle)
        if method == "vector":
            return vectors
        plain = with_fields(query, vector=(), embedder=None, dimension=None, method="lexical")
        return fuse(
            await data.lexical(view, plain),
            vectors,
            self.fusion_constant,
            query.limit,
            self.fusion_tie,
        )

    @asynccontextmanager
    async def _authorized_unit(
        self, context: RequestContext, decision: PolicyDecision
    ) -> AsyncIterator[SecurityUnit]:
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
            yield unit

    @asynccontextmanager
    async def _writer(
        self, context: RequestContext, decision: PolicyDecision
    ) -> AsyncIterator[IndexData]:
        async with self._authorized_unit(context, decision) as unit:
            yield await index_data(unit)

    async def upsert(self, context: RequestContext, entries: tuple[IndexEntry, ...]) -> None:
        """Commit one tenant's batch or roll back the whole projection change."""
        decision = await self.policy.enforce(
            context, "admin.index.upsert", tenant_ref(context.tenant)
        )
        async with self._writer(context, decision) as data:
            state = await data.state()
            changed = False
            for entry in await self.prepare(context, data, entries):
                changed |= await data.put(state.generation, entry)
            if changed:
                await data.publish(state, state.generation)

        if len(entries) >= _BATCH_SIZE:
            async with self._writer(context, decision) as data:
                await data.refresh_statistics()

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
            data = await index_data(unit)
            hits = await self.method_hits(context, data, view, query)
            return (
                await checked_rerank(self.reranker, context, query, hits) if self.reranker else hits
            )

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
                    for entry in await self.prepare(context, data, tuple(batch)):
                        await data.put(generation, entry)
                staged = True
            async with self._writer(context, decision) as data:
                await data.refresh_statistics()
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

    async def consume(self, context: RequestContext, limit: int = 32) -> int:
        """Commit one ordered notice per object stream and its independent cursor with the batch."""
        if type(limit) is not int or limit < 1:
            raise InvalidValue("Choose a positive notice batch size.")
        decision = await self.policy.enforce(
            context, "admin.index.maintain", tenant_ref(context.tenant)
        )
        async with self._authorized_unit(context, decision) as unit:
            data = await index_data(unit)
            streams = await catalogue_data(unit)
            # Catalogue bindings are content addresses. This named subscriber has its own cursors.
            key = "eaief.retrieval.index"
            pending = await streams.pending(key, limit)
            state = await data.state()
            segments_written = 0
            for notice in pending:
                event = notice.event
                if (
                    event.source != "urn:eaief:ingestion"
                    or event.type != "eaief.information.validated.v1"
                    or not isinstance(event.data, RevisionNotice)
                    or event.data.record.kind != "information"
                ):
                    raise InvalidValue("Unexpected event in the information-object notice stream.")
                await data.remove_object(state.generation, event.subject)
                entries = await self.prepare(
                    context,
                    data,
                    await object_entries(unit, event.subject, event.data.record.revision),
                )
                segments_written += len(entries)
                for entry in entries:
                    await data.put(state.generation, entry)
                await streams.advance(key, notice, False)
            if pending:
                await data.publish(state, state.generation, len(pending))
        if max(len(pending), segments_written) >= _BATCH_SIZE:
            async with self._writer(context, decision) as data:
                await data.refresh_statistics()
        return len(pending)

    async def rebuild_from_store(self, context: RequestContext) -> None:
        """Read one store snapshot, then stage its contents outside the read transaction."""

        async def stored() -> AsyncIterator[IndexEntry]:
            async with transaction(self.policy.store, context, write=False) as unit:
                objects = await (await unit.repository(InformationObject)).list()
                groups = [await object_entries(unit, obj.id) for obj in objects]
            for group in groups:
                for entry in group:
                    yield entry

        await self.rebuild(context, stored())
