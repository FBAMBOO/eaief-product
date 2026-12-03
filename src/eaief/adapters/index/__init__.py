"""Native SQLite FTS5 and PostgreSQL lexical projections over governed object revisions."""

from heapq import nsmallest
from typing import Literal

from sqlalchemy import delete, func, select, text
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.dialects.sqlite import insert as sqlite_insert

from eaief.kernel.canonical import digest
from eaief.kernel.errors import ConfigurationError, InvalidValue, StorageConflict
from eaief.kernel.refs import Ref
from eaief.model import IndexEntry, IndexHit, InformationObject, SearchQuery
from eaief.model.object_access import Audience
from eaief.model.payloads import SOURCE_DOCUMENT
from eaief.ports.index_storage import IndexState

from ..storage.connection import Scope
from ..storage.records import RevisionRepository
from ..storage.schema import retrieval_indexes
from .lexical import lexemes, lexical_statement, score, words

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

    async def state(self) -> IndexState:
        """Read the published generation and mutation version under the tenant lock."""
        with self.scope.operation():
            row = (
                await self.scope.db.execute(
                    select(positions.c.generation, positions.c.version).where(
                        positions.c.tenant == self.scope.tenant
                    )
                )
            ).one_or_none()
            return IndexState() if row is None else IndexState(row.generation, row.version)

    async def publish(self, prior: IndexState, generation: str) -> None:
        """Fence concurrent rebuilds and edits before publishing a generation."""
        with self.scope.operation(write=True):
            if await self.state() != prior:
                raise StorageConflict("The published projection changed during rebuild.")
            insert = pg_insert(positions) if self.postgres else sqlite_insert(positions)
            values = {"generation": generation, "version": prior.version + 1}
            await self.scope.db.execute(
                insert.values(tenant=self.scope.tenant, **values).on_conflict_do_update(
                    index_elements=["tenant"], set_=values
                )
            )

    async def put(self, generation: str, entry: IndexEntry) -> bool:
        """Address the segment using its authoritative source locator and immutable revision."""
        with self.scope.operation(write=True):
            if entry.vector:
                raise ConfigurationError("The vector method is unavailable.")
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
                lexemes=func.to_tsvector("simple", term_list) if self.postgres else term_list,
            )
            result = await self.scope.db.execute(
                statement.on_conflict_do_nothing(
                    index_elements=["tenant", "generation", "object_id", "revision", "locator_key"],
                )
            )
            return result.rowcount == 1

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
            if query.filters:
                raise InvalidValue("Unsupported lexical filter.")
            terms = set(words(query.text))
            sql, params = lexical_statement(self.postgres, view, query, terms)
            if not terms:
                return ()
            rows = (await self.scope.db.execute(text(sql), params)).mappings()
            hits = []
            for row in rows:
                standing: list[Literal["superseded", "revoked", "expired"]] = []
                if row["old"] or row["state"] == "superseded":
                    standing.append("superseded")
                if row["state"] == "revoked":
                    standing.append("revoked")
                if row["expired"]:
                    standing.append("expired")
                hits.append(
                    IndexHit(
                        revision_ref=Ref(
                            "information", row["object_id"], row["revision"], self.scope.tenant
                        ),
                        locator=row["locator"],
                        score=score(terms, row["body"]),
                        standing=tuple(standing),
                    )
                )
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
