"""Indexed reads and append-only compare-and-swap slots under the tenant writer."""

import json
from dataclasses import asdict
from datetime import UTC, datetime, timedelta

from sqlalchemy import RowMapping, insert, select, update

from eaief.kernel.canonical import canonical_json, digest
from eaief.kernel.errors import EAIEFError, InvalidValue, StorageIntegrity
from eaief.kernel.refs import Ref
from eaief.model import JsonObject
from eaief.ports.action_storage import ActionLink

from .connection import Scope
from .schema import action_indexes

links = action_indexes["action_links"]


def link_digest(relation: str, owner: str, link: ActionLink) -> str:
    """Bind the complete indexed reference and support to its immutable slot."""
    return digest(
        {
            "relation": relation,
            "owner": owner,
            "sequence": link.sequence,
            "target": asdict(link.target),
            "document": link.document.unpack(),
        }
    )


def decode(row: RowMapping | None) -> ActionLink | None:
    """Verify a stored link or raise StorageIntegrity before exposing its content."""
    if row is None:
        return None
    try:
        document = JsonObject(json.loads(row["document"]))
        target = Ref(row["kind"], row["identifier"], row["revision"], row["tenant"])
        link = ActionLink(row["sequence"], target, document)
        if row["digest"] == link_digest(row["relation"], row["owner"], link):
            return link
    except (EAIEFError, TypeError, ValueError):
        pass
    raise StorageIntegrity("The governed action index failed verification.")


class SQLActionData:
    """Store tenant-local action relationships under the transaction writer lock."""

    def __init__(self, scope: Scope) -> None:
        self.scope = scope

    async def get(self, relation: str, owner: str, sequence: int) -> ActionLink | None:
        with self.scope.operation():
            query = select(links).filter_by(
                tenant=self.scope.tenant, relation=relation, owner=owner, sequence=sequence
            )
            return decode((await self.scope.db.execute(query)).mappings().one_or_none())

    async def latest(self, relation: str, owner: str) -> ActionLink | None:
        with self.scope.operation():
            query = select(links).filter_by(
                tenant=self.scope.tenant, relation=relation, owner=owner
            )
            query = query.order_by(links.c.sequence.desc()).limit(1)
            return decode((await self.scope.db.execute(query)).mappings().one_or_none())

    async def append(self, relation: str, owner: str, link: ActionLink) -> None:
        with self.scope.operation(write=True):
            ref = link.target
            if ref.tenant != self.scope.tenant or link.sequence < 1:
                raise InvalidValue("An action link must identify a positive tenant-local revision.")
            await self.scope.db.execute(
                insert(links).values(
                    tenant=ref.tenant,
                    relation=relation,
                    owner=owner,
                    sequence=link.sequence,
                    kind=ref.kind,
                    identifier=ref.id,
                    revision=ref.revision,
                    document=canonical_json(link.document.unpack()),
                    digest=link_digest(relation, owner, link),
                )
            )

    async def track(
        self, execution: str, state: str, expires: datetime, compensation_claim: str | None
    ) -> None:
        recovery = action_indexes["action_recovery"]
        with self.scope.operation(write=True):
            key = {"tenant": self.scope.tenant, "execution": execution}
            prior = await self.scope.db.scalar(select(recovery.c.execution).filter_by(**key))
            query = update(recovery).filter_by(**key) if prior else insert(recovery).values(**key)
            await self.scope.db.execute(
                query.values(
                    state=state,
                    lease_expires=_ticks(expires),
                    compensation_claim=compensation_claim,
                )
            )

    async def due(self, state: str, now: datetime, limit: int) -> tuple[str, ...]:
        if limit < 1:
            raise InvalidValue("Recovery requires a positive page size.")
        recovery = action_indexes["action_recovery"]
        with self.scope.operation():
            query = (
                select(recovery.c.execution)
                .filter_by(tenant=self.scope.tenant, state=state)
                .where(recovery.c.lease_expires <= _ticks(now))
                .order_by(recovery.c.lease_expires, recovery.c.execution)
                .limit(limit)
            )
            return tuple((await self.scope.db.scalars(query)).all())

    async def compensation(self, original: str) -> str | None:
        recovery = action_indexes["action_recovery"]
        with self.scope.operation():
            result: str | None = await self.scope.db.scalar(
                select(recovery.c.execution).filter_by(
                    tenant=self.scope.tenant, compensation_claim=original
                )
            )
            return result


def _ticks(value: datetime) -> int:
    return (value - datetime(1970, 1, 1, tzinfo=UTC)) // timedelta(microseconds=1)
