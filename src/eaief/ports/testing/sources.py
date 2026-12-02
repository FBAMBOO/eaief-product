"""Behavioural conformance for pinned source views, change cursors and source-private reads."""

from collections.abc import Awaitable, Callable, Mapping
from dataclasses import dataclass, replace

from eaief.kernel.context import RequestContext
from eaief.kernel.errors import EAIEFError, InvalidValue
from eaief.kernel.refs import Ref
from eaief.model import ChangeCursor, SearchQuery, Snapshot, SourceRecord
from eaief.ports import SourceConnector
from eaief.ports.source_runtime import FeedPosition


@dataclass(frozen=True)
class SourceExample:
    """Independent exact locator/byte oracles for two successive states of one test source."""

    source: Ref
    first: Mapping[str, bytes]
    second: Mapping[str, bytes]
    advance: Callable[[], Awaitable[SourceConnector]]


def _assert(ok: bool, detail: str) -> None:
    if not ok:
        raise InvalidValue(detail)


def _ref(snap: Snapshot) -> Ref:
    return Ref("other_registered", snap.id, snap.revision, snap.tenant)


async def _refused(operation: Awaitable[object]) -> None:
    try:
        await operation
    except EAIEFError:
        return
    raise InvalidValue("Connector delivered a refused operation.")


async def _check_view(
    adapter: SourceConnector, ctx: RequestContext, snap: Snapshot, expected: Mapping[str, bytes]
) -> None:
    ref = _ref(snap)
    seen: dict[str, bytes] = {}
    position = None
    for _ in range(len(expected) + 1):
        page = await adapter.discover(ctx, ref, position, 1)
        _assert(len(page.records) <= 1, "Connector exceeded its discovery limit.")
        for record in page.records:
            key = record.locator
            _assert(
                key in expected and key not in seen and record.snapshot == ref,
                "Unexpected discovery identity.",
            )
            seen[key] = record.raw_bytes(len(expected[key]))
            _assert(await adapter.fetch(ctx, ref, key) == record, "Fetch and discovery disagree.")
            _assert(await adapter.verify_acl(ctx, key), "Visible locator failed its ACL check.")
            matches = await adapter.search(ctx, ref, SearchQuery(text=key, limit=len(expected)))
            _assert(
                any(m == record for m in matches.records),
                "Exact locator search missed a visible record.",
            )
        if page.next_cursor is None:
            break
        _assert(page.next_cursor != position and bool(page.records), "Discovery failed to advance.")
        position = page.next_cursor
    else:
        raise InvalidValue("Discovery did not terminate.")
    _assert(seen == expected, "Discovery returned different bytes from the oracle.")
    other = replace(ctx, tenant=ctx.tenant + "-other")
    await _refused(adapter.discover(other, ref, None, 1))
    await _refused(adapter.fetch(ctx, ref, "../outside"))
    await _refused(adapter.discover(ctx, ref, None, 0))
    _assert(
        (await adapter.discover(ctx, ref, None, 1)).records != () or not expected,
        "Valid control after refusal failed.",
    )


async def check_source(
    adapter: SourceConnector, context: RequestContext, example: SourceExample
) -> None:
    """Exercise legal and refused reads, changes and deletions with one-item pages, then revoke."""
    _assert(bool(example.first) and bool(example.second), "Supply two populated oracle snapshots.")
    manifest = await adapter.describe(context)
    _assert(
        manifest.port == "SourceConnector" and manifest.tenant == context.tenant,
        "Incorrect source declaration.",
    )
    caps = await adapter.capabilities(context)
    _assert(
        {"discover", "fetch", "change_feed", "tombstones"} <= set(caps.operations),
        "Missing source capabilities.",
    )
    _assert(
        (await adapter.probe(context)).status == "healthy"
        and (await adapter.health(context)).status == "healthy",
        "Source unavailable.",
    )
    first = await adapter.snapshot(context)
    _assert(first.source == example.source, "Snapshot has the wrong source.")
    await _check_view(adapter, context, first, example.first)
    updated = await example.advance()
    second = await updated.snapshot(context)
    await _check_view(updated, context, second, example.second)
    old_key = next(iter(example.first))
    historic = await updated.fetch(context, _ref(first), old_key)
    _assert(
        historic.raw_bytes(len(example.first[old_key])) == example.first[old_key],
        "Pinned bytes changed.",
    )
    changes = {k: v for k, v in example.second.items() if example.first.get(k) != v}
    deletions = example.first.keys() - example.second.keys()
    _assert(
        bool(changes) and len(deletions) >= 2, "Supply changed bytes and at least two deletions."
    )
    start = FeedPosition(first.id, second.id).encode()

    def cursor(position: str) -> ChangeCursor:
        return ChangeCursor(
            id="cur_" + second.id.partition("_")[2],
            revision=1,
            tenant=context.tenant,
            created_at=second.observed_at,
            created_by=context.principal,
            source=second.source,
            position=position,
        )

    changed: list[SourceRecord] = []
    position = start
    for _ in range(len(changes) + 1):
        page = await updated.change_feed(context, cursor(position), 1)
        _assert(len(page.records) <= 1, "Change feed exceeded its page size.")
        changed.extend(page.records)
        if page.next_cursor is None:
            break
        _assert(
            page.next_cursor != position and bool(page.records), "Change feed failed to advance."
        )
        position = page.next_cursor
    else:
        raise InvalidValue("Change feed did not terminate.")
    _assert(
        len(changed) == len(changes) and {r.locator for r in changed} == changes.keys(),
        "Wrong changed identities.",
    )
    for record in changed:
        _assert(
            record.snapshot == _ref(second)
            and record.raw_bytes(len(changes[record.locator])) == changes[record.locator],
            "Wrong changed bytes.",
        )
    removed: list[str] = []
    position = start
    for _ in range(len(deletions) + 1):
        batch = await updated.tombstones(context, cursor(position), 1)
        if not batch:
            break
        _assert(len(batch) == 1, "Deletion page exceeded its limit.")
        _assert(
            await updated.tombstones(context, cursor(position), 1) == batch,
            "Tombstone replay changed its identity or position.",
        )
        tomb = batch[0]
        _assert(
            tomb.source == second.source
            and tomb.tenant == context.tenant
            and tomb.position is not None
            and tomb.position != position,
            "Unresumable tombstone.",
        )
        removed.append(tomb.locator)
        assert tomb.position is not None
        position = tomb.position
    _assert(
        len(removed) == len(deletions) and set(removed) == deletions, "Wrong or repeated deletion."
    )
    await updated.revoke(context, second.source)
    await _refused(updated.fetch(context, _ref(second), next(iter(example.second))))
    await updated.close(context)
    if updated is not adapter:
        await adapter.close(context)
