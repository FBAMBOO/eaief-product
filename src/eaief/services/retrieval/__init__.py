"""The governed Index port over a store's native retrieval projection."""

from collections.abc import AsyncIterable, AsyncIterator
from contextlib import asynccontextmanager

import anyio

from eaief.kernel.context import RequestContext
from eaief.kernel.errors import ConfigurationError, InvalidValue, PolicyDenied, StorageConflict
from eaief.kernel.refs import Ref
from eaief.model import (
    EmbeddingSegment,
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
from eaief.ports.embedding import ReferencedEmbedder
from eaief.ports.index_storage import IndexData, index_data, retrieval_snapshot, validate_query
from eaief.ports.ranking import (
    checked_rerank,
    embed_batch,
    embedding_space,
    segment_locator,
    vector_bytes,
    with_fields,
)
from eaief.services.catalog.witnesses import audience
from eaief.services.policy import Enforcement
from eaief.services.policy.enforcement import authority
from eaief.services.registry.catalog import tenant_ref
from eaief.services.sources.objects import admitted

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


async def admitted_hits(unit: SecurityUnit, hits: tuple[IndexHit, ...]) -> tuple[IndexHit, ...]:
    """Drop projection rows of revisions a withdrawal followed, by the rule fetch applies (239.3).

    The projection no longer writes such rows; this also holds for a projection written before.
    """
    seen: dict[Ref, bool] = {}
    for hit in hits:
        if hit.revision_ref not in seen:
            seen[hit.revision_ref] = await admitted(unit, hit.revision_ref)
    return tuple(hit for hit in hits if seen[hit.revision_ref])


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
        if isinstance(self.embedder, ReferencedEmbedder):
            prepared = await self._referenced_entries(context, entries)
            assert prepared is not None
            return prepared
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

    async def _referenced_entries(
        self, context: RequestContext, entries: tuple[IndexEntry, ...]
    ) -> tuple[IndexEntry, ...] | None:
        """Resolve locators before asking the provider. Its egress writer needs its own transaction."""
        adapter = self.embedder
        if adapter is None or not isinstance(adapter, ReferencedEmbedder):
            return None
        if any(entry.revision_ref.tenant != context.tenant for entry in entries):
            raise InvalidValue("Every index input must belong to the requesting tenant.")
        space, dimension = embedding_space(await adapter.describe(context))
        segments = []
        positions = []
        async with retrieval_snapshot(self.policy.store, context) as unit:
            available = await (await index_data(unit)).vector_available()
            objects = await unit.repository(InformationObject)
            for idx, entry in enumerate(entries):
                if entry.vector or entry.embedder is not None or entry.dimension is not None:
                    if not available:
                        raise ConfigurationError("The vector method is unavailable.")
                    if (entry.embedder, entry.dimension) != (space, dimension):
                        raise InvalidValue("The entry belongs to another embedding space.")
                    vector_bytes(entry.vector, dimension)
                elif available:
                    obj = await objects.get(entry.revision_ref)
                    segments.append(
                        EmbeddingSegment(
                            object_ref=entry.revision_ref, locator=segment_locator(obj, entry)
                        )
                    )
                    positions.append(idx)
        prepared = list(entries)
        if segments:
            outcomes = await adapter.embed_segments(context, tuple(segments))
            if len(outcomes) != len(segments):
                raise InvalidValue("The embedder changed the batch length.")
            for idx, outcome in zip(positions, outcomes, strict=True):
                if outcome.vector is not None:
                    vector_bytes(outcome.vector, dimension)
                    prepared[idx] = with_fields(
                        entries[idx], vector=outcome.vector, dimension=dimension, embedder=space
                    )
        return tuple(prepared)

    async def method_hits(
        self,
        context: RequestContext,
        data: IndexData,
        view: Audience,
        query: SearchQuery,
        *,
        plan: Ref | None = None,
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
            if isinstance(self.embedder, ReferencedEmbedder):
                outcome = await self.embedder.embed_query(context, query.text, plan=plan)
                if outcome.vector is None:
                    raise ConfigurationError("The vector method is unavailable.")
                coords = outcome.vector
                vector_bytes(coords, dimension)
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
        prepared = await self._referenced_entries(context, entries)
        async with self._writer(context, decision) as data:
            state = await data.state()
            changed = False
            if prepared is None:
                prepared = await self.prepare(context, data, entries)
            for entry in prepared:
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
        reading = (
            retrieval_snapshot(self.policy.store, context)
            if isinstance(self.embedder, ReferencedEmbedder) and query.method in ("vector", "fused")
            else transaction(self.policy.store, context, write=False)
        )
        async with reading as unit:
            view = await audience(unit, context, decision.policy_epoch)
            data = await index_data(unit)
            hits = await admitted_hits(unit, await self.method_hits(context, data, view, query))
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
                prepared = await self._referenced_entries(context, tuple(batch))
                async with self._writer(context, decision) as data:
                    if prepared is None:
                        prepared = await self.prepare(context, data, tuple(batch))
                    for entry in prepared:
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
        key = "eaief.retrieval.index"
        prepared_by_event = None
        if isinstance(self.embedder, ReferencedEmbedder):
            async with retrieval_snapshot(self.policy.store, context) as preview:
                upcoming = await (await catalogue_data(preview)).pending(key, limit)
                originals = {}
                for notice in upcoming:
                    event = notice.event
                    if isinstance(event.data, RevisionNotice):
                        originals[event.id] = await object_entries(
                            preview, event.subject, event.data.record.revision
                        )
            prepared_by_event = {}
            for event_id, original in originals.items():
                prepared = await self._referenced_entries(context, original)
                assert prepared is not None
                prepared_by_event[event_id] = (original, prepared)
        async with self._authorized_unit(context, decision) as unit:
            data = await index_data(unit)
            streams = await catalogue_data(unit)
            # Catalogue bindings are content addresses. This named subscriber has its own cursors.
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
                original = await object_entries(unit, event.subject, event.data.record.revision)
                if prepared_by_event is None:
                    entries = await self.prepare(context, data, original)
                else:
                    snapshot = prepared_by_event.get(event.id)
                    if snapshot is None or original != snapshot[0]:
                        raise StorageConflict("Index inputs changed during embedding.")
                    entries = snapshot[1]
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
