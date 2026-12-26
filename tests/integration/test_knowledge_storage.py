"""Observe the migrated application as the tenant role on both databases."""

import json
from datetime import timedelta
from pathlib import Path

import pytest
from sqlalchemy import event, insert

from eaief import model
from eaief.adapters.storage.operations import migrate
from eaief.adapters.storage.records import KINDS, wire
from eaief.adapters.storage.schema import knowledge_indexes
from eaief.kernel.canonical import digest
from eaief.kernel.refs import Ref
from eaief.ports import transaction
from eaief.ports.knowledge_storage import knowledge_data
from tests.storage.examples import Examples, context

pytestmark = [pytest.mark.integration, pytest.mark.anyio, pytest.mark.ac("AC-22")]


@pytest.mark.case("knowledge-populated")
async def test_upgrade_keeps_old_wires_and_indexes_existing_holds(database):
    ctx = context()
    fixtures = json.loads((Path(__file__).parents[1] / "storage/knowledge_wires.json").read_bytes())
    async with database.admin.begin() as conn:
        for name in knowledge_indexes:
            await conn.exec_driver_sql(f"DROP TABLE {name}")
        await conn.exec_driver_sql("UPDATE alembic_version SET version_num='0012'")
    retained = {}
    async with transaction(database.store, ctx) as unit:
        for name, raw in fixtures.items():
            cls = getattr(model, name)
            if not issubclass(cls, model.Revision) or cls is model.ContextPackage:
                continue
            row = cls.model_validate_json(raw)
            await (await unit.repository(cls)).append(row, 0)
            retained[cls] = Ref(
                KINDS.get(cls.prefix, "other_registered"), row.id, row.revision, ctx.tenant
            )
    for _ in range(2):
        assert "0013" in await migrate(database.admin, "upgrade")
    async with transaction(database.store, ctx) as unit:
        for cls, ref in retained.items():
            assert (
                wire(await (await unit.repository(cls)).get(ref)) == fixtures[cls.__name__].encode()
            )
        data = await knowledge_data(unit)
        hold = model.Hold.model_validate_json(fixtures["Hold"])
        assert await data.holds(hold.target, database.clock.now()) == (retained[model.Hold],)
        assert await data.end_hold(retained[model.Hold], database.clock.now()) == 0
        assert not await data.holds(hold.target, database.clock.now())


@pytest.mark.case("knowledge-index-plans")
async def test_plans_are_indexed_for_the_application_role(database):
    ctx = context()
    examples = Examples(database.clock, ctx)
    now = database.clock.now()
    item = Ref("knowledge", examples.ids.new("knw"), 1, ctx.tenant)
    refs = [
        Ref(kind, examples.ids.new(prefix), 1, ctx.tenant)
        for kind, prefix in (("knowledge", "knw"), ("evidence", "evd"), ("information", "obj"))
    ]
    hold = model.Hold(
        **examples.envelope("hld"),
        target=item,
        reason="Keep the record.",
        expires_at=now + timedelta(seconds=1),
    )
    async with transaction(database.store, ctx) as unit:
        data = await knowledge_data(unit)
        await data.swap("workshop", "sample", None, item)
        await data.link(set(refs), item)
        await data.hold(hold, {item})
        for table, factory in (
            (
                "knowledge_active",
                lambda i: dict(
                    scope_key=digest(i), series_key=digest(i), scope=str(i), series=str(i)
                ),
            ),
            (
                "knowledge_dependencies",
                lambda i: dict(
                    parent_kind=refs[i % 3].kind,
                    parent_id=str(i),
                    parent_revision=1,
                    child_kind="knowledge",
                    child_id=str(i),
                    child_revision=1,
                ),
            ),
            (
                "knowledge_hold_coverage",
                lambda i: dict(
                    kind=item.kind,
                    identifier=str(i),
                    live=True,
                    hold_id=str(i),
                    hold_revision=1,
                    expiry=None,
                ),
            ),
            (
                "knowledge_notices",
                lambda i: dict(sequence=i, notice=examples.ids.new("inv"), revision=1, done=i != 7),
            ),
        ):
            await unit.scope.db.execute(
                insert(knowledge_indexes[table]),
                [dict(tenant=ctx.tenant, **factory(i)) for i in range(1024)],
            )
    async with database.admin.begin() as conn:
        for name in knowledge_indexes:
            await conn.exec_driver_sql(f"ANALYZE {name}")
    async with transaction(database.store, ctx, write=False) as unit:
        db = unit.scope.db
        captured = []

        def capture(conn, clause, multi, params, opts):
            captured.append(
                str(clause.compile(dialect=conn.dialect, compile_kwargs={"literal_binds": True}))
            )

        event.listen(db.sync_connection, "before_execute", capture)
        data = await knowledge_data(unit)
        assert await data.active("workshop", "sample") == item
        for parent in refs:
            assert await data.dependants(parent) == (item,)
        assert (await data.holds(item, now))[0].id == hold.id
        assert len(await data.pending(10)) == 1
        event.remove(db.sync_connection, "before_execute", capture)
        assert len(captured) == 6
        for query in captured:
            if database.name == "sqlite":
                plan = " ".join(
                    r[3] for r in await db.exec_driver_sql("EXPLAIN QUERY PLAN " + query)
                )
                assert "SEARCH" in plan and "INDEX" in plan and "SCAN" not in plan, plan
            else:
                rows = await db.exec_driver_sql("EXPLAIN (FORMAT JSON) " + query)
                plan = json.dumps(rows.scalar_one())
                assert "Index Name" in plan and "Seq Scan" not in plan, plan
            print(database.name, query, plan)
