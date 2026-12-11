"""One append-only task lineage for ordinary and blank decisions on both SQL stores."""

from collections.abc import Mapping
from typing import cast

from sqlalchemy import RowMapping, Select, insert, select

from eaief.kernel.errors import InvalidValue, MissingRecord, StorageConflict, StorageIntegrity
from eaief.kernel.refs import Ref
from eaief.model import BlankOutputDelivery, Delivery
from eaief.model.verification import Outcome
from eaief.ports.delivery_storage import Decision, Dependency, Role, StoredClaim
from eaief.ports.source_manifest import byte_address

from .connection import Scope
from .records import decode, wire
from .schema import delivery_indexes

decisions = delivery_indexes["delivery_decisions"]
dependencies = delivery_indexes["delivery_dependencies"]
claims = delivery_indexes["delivery_claims"]


class SQLDeliveryData:
    def __init__(self, scope: Scope):
        self.scope = scope

    def _local(self, target: Ref, kind: str) -> None:
        if target.tenant != self.scope.tenant or target.kind != kind:
            raise MissingRecord("Delivery unavailable.")

    def _ref(self, identifier: str, revision: int) -> Ref:
        return Ref("other_registered", identifier, revision, self.scope.tenant)

    def _read(self, row: Mapping[str, object] | RowMapping) -> Decision:
        raw = row["wire"]
        if not isinstance(raw, bytes) or byte_address(raw) != row["wire_digest"]:
            raise StorageIntegrity("Delivery wire digest mismatch.")
        decision: Decision
        if row["model"] == "BlankOutputDelivery":
            decision = decode(BlankOutputDelivery, raw, self.scope)
        elif row["model"] == "Delivery":
            decision = decode(Delivery, raw, self.scope)
        else:
            raise StorageIntegrity("Unknown stored delivery form.")
        if decision.observation is None or (
            decision.id,
            decision.revision,
            decision.task.id,
            decision.task.revision,
            decision.observation.id,
            decision.observation.revision,
            decision.revision,
        ) != (
            row["identifier"],
            row["revision"],
            row["task_id"],
            row["task_revision"],
            row["observation_id"],
            row["observation_revision"],
            row["sequence"],
        ):
            raise StorageIntegrity("Delivery and indexed addresses disagree.")
        return decision

    async def get(self, reference: Ref) -> Decision:
        self._local(reference, "other_registered")
        with self.scope.operation():
            query = select(decisions).where(
                decisions.c.tenant == self.scope.tenant,
                decisions.c.identifier == reference.id,
                decisions.c.revision == reference.revision,
            )
            row = (await self.scope.db.execute(query)).mappings().one_or_none()
            if row is None:
                raise MissingRecord("Delivery unavailable.")
            return self._read(row)

    async def request(self, key: str) -> Decision | None:
        with self.scope.operation():
            query = select(decisions).where(
                decisions.c.tenant == self.scope.tenant, decisions.c.request_id == key
            )
            row = (await self.scope.db.execute(query)).mappings().one_or_none()
            return None if row is None else self._read(row)

    def _lineage(self, task: Ref) -> Select[tuple[str, int]]:
        self._local(task, "task")
        return select(decisions.c.identifier, decisions.c.revision).where(
            decisions.c.tenant == self.scope.tenant,
            decisions.c.task_id == task.id,
            decisions.c.task_revision == task.revision,
        )

    async def head(self, task: Ref) -> Ref | None:
        with self.scope.operation():
            row = (
                await self.scope.db.execute(
                    self._lineage(task).order_by(decisions.c.sequence.desc()).limit(1)
                )
            ).first()
            return self._ref(row.identifier, row.revision) if row else None

    async def versions(self, task: Ref) -> tuple[Ref, ...]:
        with self.scope.operation():
            rows = await self.scope.db.execute(self._lineage(task).order_by(decisions.c.sequence))
            return tuple(self._ref(r.identifier, r.revision) for r in rows)

    async def dependents(self, parent: Ref, role: Role) -> tuple[Ref, ...]:
        kind = {
            "package": "evidence",
            "witness": "evidence",
            "context": "context",
            "observation": "model_observation",
            "source_object": "information",
        }[role]
        self._local(parent, kind)
        with self.scope.operation():
            query = (
                select(dependencies.c.identifier, dependencies.c.revision)
                .where(
                    dependencies.c.tenant == self.scope.tenant,
                    dependencies.c.role == role,
                    dependencies.c.parent_id == parent.id,
                    dependencies.c.parent_revision == parent.revision,
                )
                .distinct()
                .order_by(dependencies.c.identifier, dependencies.c.revision)
            )
            return tuple(
                self._ref(r.identifier, r.revision) for r in await self.scope.db.execute(query)
            )

    async def witnesses(self, decision: Ref, present: frozenset[str]) -> frozenset[Ref]:
        self._local(decision, "other_registered")
        with self.scope.operation():
            query = select(dependencies.c.parent_id, dependencies.c.parent_revision).where(
                dependencies.c.tenant == self.scope.tenant,
                dependencies.c.identifier == decision.id,
                dependencies.c.revision == decision.revision,
                dependencies.c.role == "witness",
                dependencies.c.claim_id.in_(present),
            )
            return frozenset(
                Ref("evidence", r.parent_id, r.parent_revision, decision.tenant)
                for r in await self.scope.db.execute(query)
            )

    async def claims(self, decision: Ref) -> tuple[StoredClaim, ...]:
        self._local(decision, "other_registered")
        with self.scope.operation():
            query = (
                select(claims)
                .where(
                    claims.c.tenant == self.scope.tenant,
                    claims.c.identifier == decision.id,
                    claims.c.revision == decision.revision,
                )
                .order_by(claims.c.claim_id)
            )
            return tuple(
                StoredClaim(
                    self._ref(r.claim_id, r.claim_revision),
                    self._ref(r.assessment_id, r.assessment_revision),
                    cast(Outcome, r.outcome),
                    r.material,
                    r.present,
                )
                for r in await self.scope.db.execute(query)
            )

    async def append(
        self,
        row: Decision,
        key: str,
        parents: frozenset[Dependency],
        items: tuple[StoredClaim, ...],
    ) -> None:
        with self.scope.operation(write=True):
            previous = await self.head(row.task)
            if (
                row.previous != previous
                or row.revision != (previous.revision + 1 if previous else 1)
                or (previous is not None and previous.id != row.id)
            ):
                raise StorageConflict("The delivery lineage changed.")
            if (
                row.tenant != self.scope.tenant
                or row.observation is None
                or row.observation.tenant != row.tenant
                or any(p.parent.tenant != row.tenant for p in parents)
            ):
                raise InvalidValue("Delivery inputs must belong to the transaction tenant.")
            if tuple(i.assessment for i in items) != row.assessments or {
                (i.claim, i.assessment, i.present) for i in items
            } != {(p.claim, p.assessment, p.present) for p in row.claim_presence}:
                raise InvalidValue("Claim indexing must cover the entire decision.")
            identity = dict(tenant=row.tenant, identifier=row.id, revision=row.revision)
            raw = wire(row)
            await self.scope.db.execute(
                insert(decisions).values(
                    **identity,
                    model=type(row).__name__,
                    wire=raw,
                    wire_digest=byte_address(raw),
                    task_id=row.task.id,
                    task_revision=row.task.revision,
                    sequence=row.revision,
                    request_id=key,
                    observation_id=row.observation.id,
                    observation_revision=row.observation.revision,
                )
            )
            if parents:
                await self.scope.db.execute(
                    insert(dependencies),
                    [
                        dict(
                            **identity,
                            role=p.role,
                            parent_id=p.parent.id,
                            parent_revision=p.parent.revision,
                            claim_id=p.claim_id,
                        )
                        for p in parents
                    ],
                )
            if items:
                await self.scope.db.execute(
                    insert(claims),
                    [
                        dict(
                            **identity,
                            claim_id=i.claim.id,
                            claim_revision=i.claim.revision,
                            assessment_id=i.assessment.id,
                            assessment_revision=i.assessment.revision,
                            outcome=i.outcome,
                            material=i.material,
                            present=i.present,
                        )
                        for i in items
                    ],
                )
