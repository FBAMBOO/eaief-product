"""Canonical revision storage and tenant-filtered reads."""

import json
from collections.abc import Mapping
from typing import TypeVar

from sqlalchemy import RowMapping, and_, distinct, func, insert, select, tuple_

from eaief.kernel.canonical import canonical_json
from eaief.kernel.errors import (
    EAIEFError,
    InvalidValue,
    MissingRecord,
    StorageConflict,
    StorageIntegrity,
)
from eaief.kernel.refs import Ref
from eaief.model import (
    ContextPackage,
    InformationObject,
    ModelInputRecord,
    ModelObservation,
    PayloadRegistry,
    PolicyDecision,
    Revision,
    TypeDefinition,
)
from eaief.model.context_address import is_legacy_context
from eaief.ports.source_manifest import byte_address
from eaief.ports.source_storage import payload_registry
from eaief.ports.storage import Repository

from .connection import Scope
from .context_links import index_reference
from .schema import revisions
from .sources import SQLSourceData

R = TypeVar("R", bound=Revision)

# v3 uses other_registered for types without a more specific reference kind.
KINDS = dict(
    tsk="task",
    src="source",
    ctx="context",
    obj="information",
    evd="evidence",
    rel="relation",
    cnf="conflict",
    prf="requirement_profile",
    gap="gap",
    suf="gate",
    pln="plan",
    pol="policy_decision",
    apr="approval",
    exe="execution",
    rcp="receipt",
    val="validation",
    knw="knowledge",
    cap="capability",
    fbk="feedback",
    evt="event",
    hnd="handoff",
    obs="model_observation",
    typ="type_registration",
    opr="operation",
    crt="certificate",
    arq="approval_request",
    rtp="retrieval_plan",
    adp="adapter",
    spc="specification",
)


def wire(record: Revision) -> bytes:
    """Return the canonical complete wire envelope, including identity and authorship."""
    return canonical_json(record.model_dump(mode="json", by_alias=True))


def projected_state(record: Revision) -> str | None:
    """Expose the aggregate's primary state for SQL inspection and verify it on every read."""
    for name in ("state", "status", "lifecycle_status", "disposition"):
        value = getattr(record, name, None)
        if isinstance(value, str):
            return value
    return None


def revision_values(record: Revision, raw: bytes) -> dict[str, object]:
    return {
        "tenant": record.tenant,
        "model": type(record).__name__,
        "identifier": record.id,
        "revision": record.revision,
        "digest": record.digest,
        "state": projected_state(record),
        "wire_digest": byte_address(raw),
        "wire": raw,
    }


def decode(model: type[R], raw: bytes, scope: Scope, registry: PayloadRegistry | None = None) -> R:
    """Reject missing or incorrect digests, noncanonical bytes and invalid domain payloads."""
    try:
        record = model.model_validate_json(raw, context=registry or scope.registry)
        if record.tenant == scope.tenant and wire(record) == raw:
            return record
    except EAIEFError:
        pass
    raise StorageIntegrity("The stored wire record failed integrity verification.")


class RevisionRepository(Repository[R]):
    """Typed revision history addressed by tenant, aggregate type, identifier and revision."""

    def __init__(self, scope: Scope, model: type[R]) -> None:
        self.scope = scope
        self.model = model
        self.filter = and_(revisions.c.tenant == scope.tenant, revisions.c.model == model.__name__)

    async def _decode(self, raw: bytes, *, prefetch: bool = False) -> R:
        def from_wire(registry: PayloadRegistry | None = None) -> R:
            # Only synchronous model decoding is speculative. Registry reads,
            # deadlines and SQL execution stay outside this exception boundary.
            try:
                return decode(self.model, raw, self.scope, registry)
            except Exception:
                if not prefetch:
                    raise
                raise StorageIntegrity("Undecodable prefetched revision.") from None

        if self.model is InformationObject:
            try:
                payload = json.loads(raw)["payload"]
                name, revision = payload["type_id"], payload["type_revision"]
                if isinstance(name, str) and type(revision) is int:
                    registry = await payload_registry(
                        SQLSourceData(self.scope),
                        RevisionRepository(self.scope, TypeDefinition),
                        self.scope.tenant,
                        name,
                        revision,
                    )
                    return from_wire(registry)
            except (ValueError, KeyError, TypeError, RecursionError):
                raise StorageIntegrity("Invalid information payload envelope.") from None
        return from_wire()

    async def _read(self, row: Mapping[str, object] | RowMapping, *, prefetch: bool = False) -> R:
        raw = row["wire"]
        if not isinstance(raw, bytes):
            raise StorageIntegrity("Invalid stored wire bytes.")
        record = await self._decode(raw, prefetch=prefetch)
        if (record.id, record.revision, record.digest) != (
            row["identifier"],
            row["revision"],
            row["digest"],
        ):
            raise StorageIntegrity("The stored identity or digest disagrees with its columns.")
        if byte_address(raw) != row["wire_digest"]:
            raise StorageIntegrity("The complete revision envelope failed verification.")
        if row["state"] != projected_state(record):
            raise StorageIntegrity("The stored state disagrees with the revision.")
        return record

    def _visible(self, ref: Ref) -> bool:
        return ref.tenant == self.scope.tenant and ref.kind == KINDS.get(
            self.model.prefix, "other_registered"
        )

    async def get(self, ref: Ref) -> R:
        with self.scope.operation():
            if not self._visible(ref):
                raise MissingRecord("Revision unavailable.")
            query = select(revisions).where(
                self.filter, revisions.c.identifier == ref.id, revisions.c.revision == ref.revision
            )
            row = (await self.scope.db.execute(query)).mappings().one_or_none()
            if row is None:
                raise MissingRecord("Revision unavailable.")
            return await self._read(row)

    async def get_many(self, refs: tuple[Ref, ...]) -> dict[Ref, R]:
        """Fetch exact visible revisions. Leave invalid rows to the ordered get path."""
        with self.scope.operation():
            # Two parameters per key plus tenant and model, well below SQLite's limit.
            # Defer revisions outside the portable SQL integer range to a single get.
            keys = {
                (ref.id, ref.revision): ref
                for ref in refs
                if self._visible(ref) and ref.revision <= 2**31 - 1
            }
            ordered = list(keys)
            result = {}
            pair = tuple_(revisions.c.identifier, revisions.c.revision)
            for start in range(0, len(ordered), 100):
                query = select(revisions).where(self.filter, pair.in_(ordered[start : start + 100]))
                for row in (await self.scope.db.execute(query)).mappings():
                    ref = keys[row["identifier"], row["revision"]]
                    try:
                        result[ref] = await self._read(row, prefetch=True)
                    except StorageIntegrity:
                        # An earlier match may stop the caller before this record.
                        continue
            return result

    async def append(self, record: R, expected_revision: int) -> None:
        with self.scope.operation(write=True):
            if type(record) is not self.model or record.tenant != self.scope.tenant:
                raise InvalidValue("The revision must belong to this tenant and repository.")
            if isinstance(record, ContextPackage) and not is_legacy_context(record):
                raise InvalidValue("Append a projected package through context storage.")
            context_input = None
            if isinstance(record, ModelObservation):
                source = await RevisionRepository(self.scope, ModelInputRecord).get(
                    record.input_record
                )
                if source.context is not None:
                    context_input = record.input_record
                if record.egress_decision is None and source.direct is not None:
                    raise InvalidValue("A direct observation requires its egress decision.")
                if record.egress_decision is not None:
                    decision = await RevisionRepository(self.scope, PolicyDecision).get(
                        record.egress_decision
                    )
                    if decision.action != "egress" and not decision.action.startswith("egress."):
                        raise InvalidValue("An observation must identify an egress decision.")
            raw = wire(record)
            await self._decode(raw)
            latest = await self.scope.db.scalar(
                select(func.max(revisions.c.revision)).where(
                    self.filter, revisions.c.identifier == record.id
                )
            )
            if (
                type(expected_revision) is not int
                or expected_revision != (latest or 0)
                or record.revision != expected_revision + 1
            ):
                raise StorageConflict("The expected revision does not match the aggregate.")
            await self.scope.db.execute(insert(revisions).values(revision_values(record, raw)))
            if isinstance(record, ModelInputRecord) and record.context is not None:
                await index_reference(
                    self.scope, "package-input", record.context, record.id, record.revision
                )
            elif context_input is not None:
                await index_reference(
                    self.scope, "input-observation", context_input, record.id, record.revision
                )

    async def list(self) -> tuple[R, ...]:
        with self.scope.operation():
            heads = (
                select(revisions.c.identifier, func.max(revisions.c.revision).label("latest"))
                .where(self.filter)
                .group_by(revisions.c.identifier)
                .subquery()
            )
            query = (
                select(revisions)
                .join(
                    heads,
                    and_(
                        revisions.c.identifier == heads.c.identifier,
                        revisions.c.revision == heads.c.latest,
                    ),
                )
                .where(self.filter)
                .order_by(revisions.c.identifier)
            )
            return tuple(
                [await self._read(row) for row in (await self.scope.db.execute(query)).mappings()]
            )

    async def count(self) -> int:
        with self.scope.operation():
            return int(
                await self.scope.db.scalar(
                    select(func.count(distinct(revisions.c.identifier))).where(self.filter)
                )
                or 0
            )

    async def history(self, identifier: str) -> tuple[R, ...]:
        with self.scope.operation():
            query = (
                select(revisions)
                .where(self.filter, revisions.c.identifier == identifier)
                .order_by(revisions.c.revision)
            )
            return tuple(
                [await self._read(row) for row in (await self.scope.db.execute(query)).mappings()]
            )
