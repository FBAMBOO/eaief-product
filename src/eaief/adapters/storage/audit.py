"""Per-tenant audit chains with a separately stored terminal commitment."""

from sqlalchemy import insert, select, update

from eaief.kernel.canonical import digest
from eaief.kernel.errors import EAIEFError, InvalidValue, StorageConflict, StorageIntegrity
from eaief.model import AuditRecord, PolicyAuditRecord
from eaief.ports.storage import AuditLog

from .connection import Scope
from .records import decode, wire
from .schema import audit_entries, audit_heads


def chain_digest(record: AuditRecord, sequence: int) -> str:
    return digest(
        {
            "tenant": record.tenant,
            "sequence": sequence,
            "record": record.model_dump(mode="json", by_alias=True),
        }
    )


class AuditChain(AuditLog):
    """Append one immutable audit envelope and advance its independent head atomically."""

    def __init__(self, scope: Scope) -> None:
        self.scope = scope

    async def head(self) -> tuple[int, str | None]:
        with self.scope.operation():
            row = (
                (
                    await self.scope.db.execute(
                        select(audit_heads).where(audit_heads.c.tenant == self.scope.tenant)
                    )
                )
                .mappings()
                .one_or_none()
            )
            return (0, None) if row is None else (row["sequence"], row["chain_digest"])

    async def append(self, record: AuditRecord) -> None:
        with self.scope.operation(write=True):
            if any(
                tenant != self.scope.tenant
                for tenant in (record.tenant, record.resource.tenant, record.decision.tenant)
            ):
                raise InvalidValue(
                    "The audit record and its references must belong to this tenant."
                )
            raw = wire(record)
            decode(
                PolicyAuditRecord if isinstance(record, PolicyAuditRecord) else AuditRecord,
                raw,
                self.scope,
            )
            count, previous = await self.head()
            if record.previous_digest != previous:
                raise StorageConflict("The audit predecessor differs from the tenant head.")
            values = dict(sequence=count + 1, chain_digest=chain_digest(record, count + 1))
            await self.scope.db.execute(
                insert(audit_entries).values(tenant=self.scope.tenant, wire=raw, **values)
            )
            statement = (
                update(audit_heads).where(audit_heads.c.tenant == self.scope.tenant)
                if count
                else insert(audit_heads).values(tenant=self.scope.tenant)
            )
            await self.scope.db.execute(statement.values(**values))

    async def verify(self) -> int:
        with self.scope.operation():
            head, expected = await self.head()
            query = (
                select(audit_entries)
                .where(audit_entries.c.tenant == self.scope.tenant)
                .order_by(audit_entries.c.sequence)
            )
            count = 0
            previous = None
            for row in (await self.scope.db.execute(query)).mappings():
                count += 1
                try:
                    try:
                        record = decode(AuditRecord, row["wire"], self.scope)
                    except StorageIntegrity:
                        record = decode(PolicyAuditRecord, row["wire"], self.scope)
                    actual = chain_digest(record, count)
                    if (row["sequence"], record.previous_digest, row["chain_digest"]) != (
                        count,
                        previous,
                        actual,
                    ):
                        raise StorageIntegrity("Inconsistent audit chain.")
                except EAIEFError as error:
                    raise StorageIntegrity(
                        f"Audit verification failed at sequence {count}."
                    ) from error
                previous = actual
            if (count, previous) != (head, expected):
                first = min(count, head) + 1 if count != head else max(1, count)
                raise StorageIntegrity(f"Audit verification failed at sequence {first}.")
            return count
