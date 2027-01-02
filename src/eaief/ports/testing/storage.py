"""Portable behavioral conformance cases for third-party store and blob adapters."""

from dataclasses import dataclass, replace

from eaief.kernel.context import RequestContext
from eaief.kernel.errors import MissingRecord, StorageConflict
from eaief.kernel.refs import Ref
from eaief.model import AuditRecord, Command, Event, Revision
from eaief.ports.storage import BlobStore, BulkReader, Store, transaction


@dataclass(frozen=True)
class StorageExample:
    """Caller-supplied fresh, tenant-consistent fixture for the storage conformance run."""

    context: RequestContext
    other: RequestContext
    record: Revision
    reference: Ref
    command: Command
    event: Event
    audit_record: AuditRecord


def require(condition: bool, detail: str) -> None:
    if not condition:
        raise AssertionError(detail)


async def check_storage(store: Store, example: StorageExample) -> None:
    """Exercise durable commit, rollback, isolation and each transaction-local storage port."""
    ctx, record, ref = example.context, example.record, example.reference
    unit = await store.begin(ctx)
    await (await unit.repository(type(record))).append(record, 0)
    await unit.rollback()
    async with transaction(store, ctx) as unit:
        repo = await unit.repository(type(record))
        require(await repo.history(ref.id) == (), "Rollback leaked a revision.")
        await repo.append(record, 0)
        await (await unit.outbox()).append(example.event)
        audit = await unit.audit()
        await audit.append(example.audit_record)

        async def effect() -> Ref:
            return ref

        bindings = await unit.idempotency("conformance")
        require(
            await bindings.execute(example.command, effect) == ref, "Unexpected command result."
        )
        lease_set = await unit.leases()
        lease = await lease_set.acquire(ref, "first", 60)
        await lease_set.release(lease)
        successor = await lease_set.acquire(ref, "second", 60)
        require(successor.fence > lease.fence, "Released lease reused a fence.")
        await lease_set.release(successor)
    async with transaction(store, ctx) as unit:
        repo = await unit.repository(type(record))
        require(
            await repo.get(ref) == record and await repo.history(ref.id) == (record,),
            "Revision did not round trip.",
        )
        if isinstance(repo, BulkReader):
            missing = replace(ref, revision=ref.revision + 1)
            hits = await repo.get_many((ref, ref, missing))
            require(missing not in hits, "Prefetch returned a missing revision.")
            require(not hits or hits == {ref: record}, "Prefetch disagrees with get.")
            other_kind = "execution" if ref.kind == "plan" else "plan"
            wrong = replace(ref, kind=other_kind)
            require(not await repo.get_many((wrong,)), "Prefetch ignored the reference kind.")
            require(not await repo.get_many(()), "Empty prefetch returned a record.")
        require(
            record in await repo.list() and await repo.count() >= 1,
            "Enumeration lost the aggregate.",
        )
        require(await (await unit.audit()).verify() == 1, "Audit chain did not verify.")
        require(
            await (await unit.idempotency("conformance")).lookup(example.command.idempotency_key)
            is not None,
            "Request binding was lost.",
        )
        queue = await unit.outbox()
        claim = await queue.claim("reader", 60)
        if claim is None or await queue.read(claim) != example.event:
            raise AssertionError("Committed event unavailable.")
        await queue.acknowledge(claim)
        require(await queue.claim("reader", 60) is None, "Acknowledged event remained pending.")
    async with transaction(store, example.other, write=False) as unit:
        repo = await unit.repository(type(record))
        require(await repo.history(ref.id) == (), "Another tenant saw revision history.")
        if isinstance(repo, BulkReader):
            require(not await repo.get_many((ref,)), "Prefetch crossed tenant boundaries.")
        try:
            await repo.get(ref)
        except MissingRecord:
            pass
        else:
            raise AssertionError("Another tenant received the record.")
    try:
        async with transaction(store, ctx) as unit:
            await (await unit.repository(type(record))).append(record, 0)
    except StorageConflict:
        return
    raise AssertionError("Stale expected revision was accepted.")


async def check_blobs(
    store: BlobStore, context: RequestContext, other: RequestContext, content: bytes
) -> None:
    """Verify stable addresses, a positive round trip and isolation between two fresh tenants."""
    address = await store.put(context, content)
    require(await store.put(context, content) == address, "The content address changed.")
    require(await store.get(context, address) == content, "Different content was returned.")
    try:
        await store.get(other, address)
    except MissingRecord:
        return
    raise AssertionError("Blob existence leaked into a different tenant.")
