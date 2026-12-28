"""S6 independent accounting: what the store says about each item, task and delivery.

Rows are read directly. Nothing here asks a service what it did, and the expected sets come from
the dataset's key.
"""

import json
from collections import Counter
from dataclasses import asdict, dataclass

from sqlalchemy import inspect, select

from eaief import model as m
from eaief.adapters.storage.schema import knowledge_indexes, metadata, security_state
from eaief.kernel.canonical import digest
from eaief.kernel.refs import Ref
from eaief.ports import transaction
from tests.storage.examples import bind_admin


@dataclass(frozen=True)
class Account:
    """One reading of a tenant's store. Identifiers are the stored ones."""

    items: dict  # item: its states in revision order
    slots: dict  # series: the item it holds
    moves: Counter  # item: transitions recorded
    pending: frozenset  # tasks held by an open effect
    effects: dict  # target: the (cause, operation, status) of each notice naming it
    flags: dict  # target: the status of each flag on it
    invalid: frozenset  # digests of invalidated packages
    tasks: dict  # task: its latest record
    deliveries: dict  # delivery: the stored row
    holds: frozenset  # holds in force
    audited: Counter  # audit actions committed
    preserved: int


def latest(rows):
    found = {}
    for row in rows:
        if row.id not in found or row.revision > found[row.id].revision:
            found[row.id] = row
    return found


async def account(w):
    async with transaction(w.database.store, w.ctx, write=False) as unit:
        db, tenant = unit.scope.db, w.ctx.tenant

        async def table(name):
            t = knowledge_indexes["knowledge_" + name]
            return (await db.execute(select(t).filter_by(tenant=tenant))).all()

        async def rows(kind):
            return await (await unit.repository(kind)).list()

        items = {}
        repo = await unit.repository(m.KnowledgeItem)
        for key in {r.id for r in await rows(m.KnowledgeItem)}:
            items[key] = tuple(str(r.state) for r in await repo.history(key))
        effects = {}
        for notice in latest(await rows(m.InvalidationNotice)).values():
            for e in notice.effects or ():
                row = (notice.cause.id, e.operation, e.status)
                effects.setdefault(e.target.id, set()).add(row)
        flags = {}
        for flag in latest(await rows(m.KnowledgeFlag)).values():
            flags.setdefault(flag.target.id, []).append(flag.status)
        t = security_state.c
        invalid = await db.scalars(
            select(t.key).where(t.tenant == tenant, t.namespace == "context-invalidated")
        )
        c = metadata.tables["audit_entries"].c
        audits = [json.loads(r) for r in await db.scalars(select(c.wire).where(c.tenant == tenant))]
        deliveries = metadata.tables["delivery_decisions"]
        return Account(
            items,
            {r.series: r.item for r in await table("active") if r.item},
            Counter(r.item.id for r in await rows(m.KnowledgeTransition)),
            frozenset(r.identifier for r in await table("effects") if r.pending),
            {k: tuple(sorted(v)) for k, v in effects.items()},
            flags,
            frozenset(invalid),
            latest(await rows(m.Task)),
            {
                r.identifier: tuple(r)
                for r in await db.execute(select(deliveries).filter_by(tenant=tenant))
            },
            frozenset(h.id for h in latest(await rows(m.Hold)).values() if not h.released_at),
            Counter(a["action"] for a in audits if a["outcome"] == "committed"),
            sum(r.body is not None for r in await table("preserved_segments")),
        )


async def everything(w):
    """Every row the tenant owns, in every table, read as the database owner.

    `transaction_scope` names the tenant of the reading transaction itself and is no data.
    """
    async with w.database.admin.begin() as con:
        await bind_admin(con, w.ctx)
        found = {}
        present = await con.run_sync(lambda c: inspect(c).get_table_names())
        for name, table in metadata.tables.items():
            if name in present and "tenant" in table.c and name != "transaction_scope":
                rows = await con.execute(select(table).where(table.c.tenant == w.ctx.tenant))
                found[name] = Counter(repr(tuple(r)) for r in rows)
        return found


def package_key(package):
    return digest(asdict(Ref("context", package.id, package.revision, package.tenant)))


def compare(labels, tasks, before, after, expected, made=frozenset()):
    """Compare what changed in the store with the key, in both directions.

    `labels` maps an item or task label to its identifier; `tasks` maps a delivered task's label
    to its delivery and package. `made` are the items the change itself published.
    """
    names = {identifier: label for label, identifier in labels.items()}
    assert len(names) == len(labels)

    def changed(now, then):
        return {k for k in now.keys() | then.keys() if now.get(k) != then.get(k)}

    def label(keys):
        unknown = keys - names.keys()
        assert not unknown, f"Changed outside the dataset: {unknown}"
        return sorted(names[k] for k in keys)

    assert after.items.keys() - before.items.keys() == made
    assert all(after.items[k][-1] == "active" for k in made)
    moved = changed(after.items, before.items) - made
    assert {names[k]: after.items[k][-1] for k in moved} == expected["items"]
    # Each stopped item moved once, whatever number of paths lead to it.
    assert all(len(after.items[k]) == len(before.items[k]) + 1 for k in moved)
    assert {k: n for k, n in (after.moves - before.moves).items() if k not in made} == (
        dict.fromkeys(moved, 1)
    )
    assert not {i for i in after.slots.values() if after.items[i][-1] != "active"}
    products = {delivery: name for name, (delivery, _) in tasks.items()}
    marked = changed(after.flags, before.flags)
    assert all(after.flags[k] == ["open"] for k in marked)
    assert label(marked - products.keys()) == expected["review"]
    assert sorted(products[k] for k in marked & products.keys()) == expected["flagged"]
    assert label(after.pending - before.pending) == expected["held"]
    assert before.pending <= after.pending
    told = changed(after.effects, before.effects) & after.tasks.keys()
    assert label(told - after.pending) == expected["closed"]
    assert label(told & after.pending - before.pending) == expected["held"]
    packages = {package_key(p): name for name, (_, p) in tasks.items()}
    invalid = after.invalid - before.invalid
    assert sorted(packages[k] for k in invalid) == expected["invalid"]
    # A stop changes no answer and moves no task by itself.
    assert after.deliveries == before.deliveries and after.tasks == before.tasks
    assert len(after.holds) == len(expected["holds"])
    touched = {*expected["items"], *expected["review"], *expected["held"], *expected["closed"]}
    assert sorted(labels.keys() - touched) == expected["untouched"]
