"""Native SQLite FTS5 and PostgreSQL lexical projections over governed object revisions."""

import json
from collections.abc import Iterator, Mapping
from contextlib import AbstractAsyncContextManager, contextmanager
from functools import lru_cache
from heapq import nsmallest
from struct import unpack
from time import monotonic
from typing import Any, Literal

from sqlalchemy import delete, func, select
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.dialects.sqlite import insert as sqlite_insert

from eaief.kernel.canonical import digest
from eaief.kernel.errors import ConfigurationError, InvalidValue, OperationTimeout, StorageConflict
from eaief.kernel.refs import Ref
from eaief.model import IndexEntry, IndexHit, InformationObject, SearchQuery
from eaief.model.object_access import Audience
from eaief.model.payloads import SOURCE_DOCUMENT
from eaief.ports.index_storage import IndexState, SegmentStamp
from eaief.ports.ranking import vector_bytes

from ..storage.connection import Scope
from ..storage.records import RevisionRepository
from ..storage.schema import retrieval_indexes
from .deadline import bounded_read, query_rows, statement_deadline
from .lexical import lexemes, lexical_statement, score, words
from .statistics import refresh_statistics
from .vector import (
    grid_coordinates,
    native_vector_available,
    squared_distance,
    stored_coordinates,
    vector_score,
)

segments = retrieval_indexes["index_segments"]
positions = retrieval_indexes["index_positions"]


def segment_locator(obj: InformationObject, entry: IndexEntry) -> str:
    """Bind text to one actual parser segment in the referenced immutable source document."""
    if obj.payload.type_id == SOURCE_DOCUMENT:
        items = obj.payload.content.unpack().get("segments")
        if isinstance(items, list):
            matches = [
                item["locator"]
                for item in items
                if isinstance(item, dict)
                and isinstance(item.get("locator"), str)
                and item.get("text") == entry.text
                and (entry.locator is None or item["locator"] == entry.locator)
            ]
            if len(matches) == 1 and isinstance(matches[0], str):
                return matches[0]
    raise InvalidValue("The indexed text must identify one captured source segment.")


class LexicalProjection:
    """Read or replace segments in the active store transaction. Errors invalidate failed writes."""

    def __init__(self, scope: Scope) -> None:
        self.scope = scope
        self.postgres = scope.db.dialect.name == "postgresql"
        # Cache only bounded, immutable coordinates for the life of this projection.
        # Each call still enumerates all and only the entries eligible under its current view.
        self._coordinates = lru_cache(maxsize=256)(stored_coordinates)
        self._native_vector: bool | None = None
        self._verified: tuple[Ref, ...] | None = None

    @contextmanager
    def verified(self, refs: tuple[Ref, ...] | None) -> Iterator[None]:
        previous = self._verified
        self._verified = refs
        try:
            yield
        finally:
            self._verified = previous

    async def candidates(
        self, view: Audience, query: SearchQuery, cap: int
    ) -> tuple[tuple[Ref, str], ...]:
        """Enumerate eligible source objects in stable identity order, before any ranking."""
        with self.scope.operation():
            terms = set(words(query.text))
            queries = []
            bindings: dict[str, object] = {"cap": cap}
            if terms and query.method != "vector":
                sql, params = lexical_statement(self.postgres, view, query, terms)
                queries.append(sql)
                bindings.update(params)
            if query.method in ("vector", "fused"):
                sql, params = lexical_statement(self.postgres, view, query, terms, vector=True)
                queries.append(sql)
                bindings.update(params)
            if not queries:
                return ()
            order = '"C"' if self.postgres else "BINARY"
            sql = " UNION ALL ".join(queries)
            stmt = f"""SELECT object_id, revision, source_locator FROM ({sql}) AS eligible
                       GROUP BY object_id, revision, source_locator
                       ORDER BY object_id COLLATE {order}, revision, source_locator LIMIT :cap"""
            rows = await query_rows(self.scope, stmt, bindings, statement_deadline())
            return tuple(
                (
                    Ref("information", r["object_id"], r["revision"], self.scope.tenant),
                    r["source_locator"],
                )
                for r in rows
            )

    def bounded_read(self, deadline: float) -> AbstractAsyncContextManager[None]:
        outer = statement_deadline()
        return bounded_read(self.scope, min(outer, deadline) if outer is not None else deadline)

    async def refresh_statistics(self) -> None:
        """Refresh committed projections with the optional statistics capability."""
        with self.scope.operation(write=True):
            await refresh_statistics(self.scope.db, self.scope.clock)

    async def vector_available(self) -> bool:
        if self._native_vector is None:
            self._native_vector = await native_vector_available(self.scope)
        return self._native_vector

    async def state(self) -> IndexState:
        """Read the published generation and mutation version under the tenant lock."""
        with self.scope.operation():
            row = (
                await self.scope.db.execute(
                    select(positions.c.generation, positions.c.version, positions.c.sequence).where(
                        positions.c.tenant == self.scope.tenant
                    )
                )
            ).one_or_none()
            return (
                IndexState()
                if row is None
                else IndexState(row.generation, row.version, row.sequence)
            )

    async def segment_stamp(
        self, generation: str, ref: Ref, locator: str, *, vector: bool
    ) -> SegmentStamp | None:
        """Check the returned immutable segment and, for vector ranks, its mutable embedding."""
        if ref.tenant != self.scope.tenant or ref.kind != "information":
            raise InvalidValue("Choose a local information revision.")
        with self.scope.operation():
            columns = (
                (segments.c.embedder, segments.c.dimension, segments.c.embedding)
                if vector
                else (segments.c.locator,)
            )
            row = (
                await self.scope.db.execute(
                    select(*columns).where(
                        segments.c.tenant == self.scope.tenant,
                        segments.c.generation == generation,
                        segments.c.object_id == ref.id,
                        segments.c.revision == ref.revision,
                        segments.c.locator_key == digest(locator),
                        segments.c.locator == locator,
                    )
                )
            ).one_or_none()
            if row is None:
                return None
            return (row[0], row[1], row[2]) if vector else (None, None, None)

    async def publish(self, prior: IndexState, generation: str, consumed: int = 0) -> None:
        """Fence concurrent rebuilds and edits before publishing a generation."""
        with self.scope.operation(write=True):
            if await self.state() != prior:
                raise StorageConflict("The published projection changed during rebuild.")
            insert = pg_insert(positions) if self.postgres else sqlite_insert(positions)
            values = {
                "generation": generation,
                "version": prior.version + 1,
                "sequence": prior.sequence + consumed,
            }
            await self.scope.db.execute(
                insert.values(tenant=self.scope.tenant, **values).on_conflict_do_update(
                    index_elements=["tenant"], set_=values
                )
            )

            if self.postgres and generation != prior.generation:
                # A posting with no segment in this tenant cannot be reached by a segment's
                # delete trigger. Collect it in the same transaction as the successful swap.
                postings = retrieval_indexes["index_postings"]
                owned_segment = (
                    select(segments.c.segment_id)
                    .where(
                        segments.c.tenant == postings.c.tenant,
                        segments.c.segment_id == postings.c.segment_id,
                    )
                    .exists()
                )
                await self.scope.db.execute(
                    delete(postings).where(postings.c.tenant == self.scope.tenant, ~owned_segment)
                )

    async def put(self, generation: str, entry: IndexEntry) -> bool:
        """Address the segment using its authoritative source locator and immutable revision."""
        with self.scope.operation(write=True):
            embedding = None
            if entry.vector:
                if not entry.embedder or entry.dimension is None:
                    raise InvalidValue("An indexed vector must declare its embedding space.")
                encoded = vector_bytes(entry.vector, entry.dimension)
                embedding = (
                    json.dumps(unpack(f"<{entry.dimension}f", encoded)).encode("utf-8")
                    if self.postgres
                    else encoded
                )
            elif entry.dimension is not None or entry.embedder is not None:
                raise InvalidValue("A declared embedding space requires a vector.")
            ref = entry.revision_ref
            obj = await RevisionRepository(self.scope, InformationObject).get(ref)
            locator = segment_locator(obj, entry)
            term_list = " ".join(lexemes(set(words(entry.text))))
            insert = pg_insert(segments) if self.postgres else sqlite_insert(segments)
            statement = insert.values(
                tenant=self.scope.tenant,
                generation=generation,
                object_id=ref.id,
                revision=ref.revision,
                locator_key=digest(locator),
                locator=locator,
                source_id=obj.provenance.source.id,
                head_key=digest(obj.provenance.locator),
                body=entry.text,
                embedder=entry.embedder,
                dimension=entry.dimension,
                embedding=embedding,
                lexemes=func.to_tsvector("simple", term_list) if self.postgres else term_list,
            )
            key = ["tenant", "generation", "object_id", "revision", "locator_key"]
            update = (
                statement.on_conflict_do_update(
                    index_elements=key,
                    set_={
                        "embedder": entry.embedder,
                        "dimension": entry.dimension,
                        "embedding": embedding,
                    },
                    where=(
                        segments.c.embedding.is_distinct_from(embedding)
                        | segments.c.embedder.is_distinct_from(entry.embedder)
                        | segments.c.dimension.is_distinct_from(entry.dimension)
                    ),
                )
                if embedding is not None
                else statement.on_conflict_do_nothing(index_elements=key)
            )
            result = await self.scope.db.execute(update)
            return result.rowcount == 1

    async def remove_object(self, generation: str, identifier: str) -> None:
        with self.scope.operation(write=True):
            await self.scope.db.execute(
                delete(segments).where(
                    segments.c.tenant == self.scope.tenant,
                    segments.c.generation == generation,
                    segments.c.object_id == identifier,
                )
            )

    async def remove(self, generation: str, ref: Ref) -> bool:
        """Remove every segment of exactly one local revision."""
        with self.scope.operation(write=True):
            if ref.tenant != self.scope.tenant or ref.kind != "information":
                raise InvalidValue("Choose a local information revision.")
            result = await self.scope.db.execute(
                delete(segments).where(
                    segments.c.tenant == self.scope.tenant,
                    segments.c.generation == generation,
                    segments.c.object_id == ref.id,
                    segments.c.revision == ref.revision,
                )
            )

            return result.rowcount > 0

    async def discard(self, generation: str) -> None:
        """Clear only the current tenant's projection inside a replacement transaction."""
        with self.scope.operation(write=True):
            await self.scope.db.execute(
                delete(segments).where(
                    segments.c.tenant == self.scope.tenant, segments.c.generation == generation
                )
            )

    async def lexical(self, view: Audience, query: SearchQuery) -> tuple[IndexHit, ...]:
        """Score only live, readable native matches and use stable identities to break ties."""
        with self.scope.operation():
            if view.caller.tenant != self.scope.tenant:
                raise InvalidValue("Choose the current tenant.")
            if query.vector:
                raise ConfigurationError("The vector method is unavailable.")
            terms = set(words(query.text))
            sql, params = lexical_statement(
                self.postgres, view, query, terms, verified=self._verified
            )
            if not terms:
                return ()
            rows = await query_rows(self.scope, sql, params, statement_deadline())
            hits = []
            for row in rows:
                hits.append(_hit(self.scope.tenant, row, score(terms, row["body"]), "lexical"))
            return tuple(
                nsmallest(
                    query.limit,
                    hits,
                    key=lambda h: (
                        -h.score,
                        h.revision_ref.id,
                        h.revision_ref.revision,
                        h.locator or "",
                    ),
                )
            )

    async def vector(self, view: Audience, query: SearchQuery) -> tuple[IndexHit, ...]:
        with self.scope.operation():
            if (
                view.caller.tenant != self.scope.tenant
                or query.dimension is None
                or not query.embedder
            ):
                raise InvalidValue("Choose a tenant-bound query and embedding space.")
            encoded = vector_bytes(query.vector, query.dimension)
            if not await self.vector_available():
                raise ConfigurationError("The vector method is unavailable.")
            sql, params = lexical_statement(
                self.postgres, view, query, set(), vector=True, verified=self._verified
            )
            needle = grid_coordinates(encoded)
            needle_norm = sum(value * value for value in needle.values())
            deadline = statement_deadline()
            rows = await query_rows(self.scope, sql, params, deadline)
            ranked = []
            for row in rows:
                if deadline is not None and monotonic() >= deadline:
                    raise OperationTimeout("The retrieval statement exceeded its deadline.")
                stored = bytes(row["embedding"])
                decode = (
                    self._coordinates
                    if query.dimension <= 256 and len(stored) <= 8192
                    else stored_coordinates
                )
                coordinates = decode(stored, query.dimension, self.postgres)
                ranked.append((squared_distance(needle, needle_norm, coordinates), row))
            closest = nsmallest(
                query.limit,
                ranked,
                key=lambda x: (x[0], x[1]["object_id"], x[1]["revision"], x[1]["locator"] or ""),
            )
            return tuple(
                _hit(self.scope.tenant, row, vector_score(d), "vector") for d, row in closest
            )


def _hit(
    tenant: str, row: Mapping[Any, Any], value: float, method: Literal["vector", "lexical"]
) -> IndexHit:
    standing: list[Literal["superseded", "revoked", "expired"]] = []
    if row["old"] or row["state"] == "superseded":
        standing.append("superseded")
    if row["state"] == "revoked":
        standing.append("revoked")
    if row["expired"]:
        standing.append("expired")
    return IndexHit(
        revision_ref=Ref("information", row["object_id"], row["revision"], tenant),
        locator=row["locator"],
        source=Ref("source", row["source_id"], row["source_revision"], tenant),
        score=value,
        method=method,
        standing=tuple(standing),
    )
