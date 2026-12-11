"""Observe both engines' native index plans and round-trip the baseline governance wires."""

import json
from pathlib import Path

import pytest
from sqlalchemy import insert, text

from eaief import model
from eaief.adapters.storage.records import wire
from eaief.adapters.storage.schema import action_indexes
from eaief.kernel.refs import Ref
from eaief.ports import transaction
from tests.storage.action_examples import action_fields
from tests.storage.examples import context

pytestmark = [pytest.mark.integration, pytest.mark.anyio, pytest.mark.ac("WP12-A3")]


@pytest.mark.case("tenant-leading-index-plans")
async def test_all_governed_lookup_keys_have_bounded_native_plans(database):
    ctx = context()
    async with transaction(database.store, ctx) as unit:
        for name, table in action_indexes.items():
            await unit.scope.db.execute(
                insert(table),
                [{"tenant": ctx.tenant, **action_fields(name, i)} for i in range(1024)],
            )
    async with database.admin.begin() as con:
        for name in action_indexes:
            await con.exec_driver_sql(f"ANALYZE {name}")
    cases = (
        ("action_links", "relation='plan' AND owner='task-18' AND sequence=2"),
        ("action_links", "relation='plan' AND owner='task-18' ORDER BY sequence DESC LIMIT 1"),
        ("action_links", "relation='plan' AND kind='plan' AND identifier='plan-37' AND revision=1"),
        ("action_recovery", "execution='execution-37'"),
        ("action_recovery", "compensation_claim='original-37'"),
        (
            "action_recovery",
            "state='submitted' AND lease_expires<=37 ORDER BY lease_expires,execution LIMIT 1",
        ),
    )
    async with transaction(database.store, ctx, write=False) as unit:
        for name, key in cases:
            sql = f"SELECT * FROM {name} WHERE tenant=:tenant AND {key}"
            args = {"tenant": ctx.tenant}
            assert len((await unit.scope.db.execute(text(sql), args)).all()) == 1
            if database.name == "sqlite":
                rows = await unit.scope.db.execute(text("EXPLAIN QUERY PLAN " + sql), args)
                plan = " ".join(r[3] for r in rows)
                assert "SEARCH" in plan and "INDEX" in plan and "SCAN" not in plan, plan
            else:
                raw = await unit.scope.db.scalar(text("EXPLAIN (FORMAT JSON) " + sql), args)
                plan = raw if isinstance(raw, str) else json.dumps(raw)
                assert "Index Name" in plan and "Seq Scan" not in plan, plan
            print(database.name, name, key, plan)


@pytest.mark.case("historic-wire-store-round-trip")
async def test_historical_governance_revisions_survive_storage(database):
    from eaief.adapters.storage.records import KINDS
    from eaief.model import Revision

    rows = json.loads(
        (Path(__file__).parents[1] / "storage/governed_wires.json").read_text(encoding="utf-8")
    )
    ctx = context()
    async with transaction(database.store, ctx) as unit:
        for name, raw in rows.items():
            cls = getattr(model, name)
            if issubclass(cls, Revision):
                await (await unit.repository(cls)).append(cls.model_validate_json(raw), 0)
    async with transaction(database.store, ctx, write=False) as unit:
        for name, raw in rows.items():
            cls = getattr(model, name)
            if issubclass(cls, Revision):
                values = json.loads(raw)
                ref = Ref(
                    KINDS.get(cls.prefix, "other_registered"),
                    values["id"],
                    values["revision"],
                    ctx.tenant,
                )
                row = await (await unit.repository(cls)).get(ref)
                assert wire(row) == raw.encode() and row.digest == values["digest"]
