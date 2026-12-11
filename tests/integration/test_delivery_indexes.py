"""Exercise both engines' native plans for the full keys of migration 0010."""

import json

import pytest
from sqlalchemy import insert, text

from eaief.adapters.storage.schema import delivery_indexes
from eaief.ports import transaction
from tests.storage.examples import context

pytestmark = [
    pytest.mark.integration,
    pytest.mark.anyio,
    pytest.mark.ac("AC-19"),
    pytest.mark.case("delivery-full-key-lookups"),
]


def samples(i):
    return {
        "delivery_decisions": dict(
            identifier=f"delivery-{i}",
            revision=1,
            model="Delivery" if i % 2 else "BlankOutputDelivery",
            task_id=f"task-{i // 2}",
            task_revision=1,
            sequence=i % 2 + 1,
            request_id=f"request-{i}",
            observation_id=f"observation-{i}",
            observation_revision=2,
            wire=b"{}",
            wire_digest="plan sample",
        ),
        "delivery_dependencies": dict(
            identifier=f"delivery-{i}",
            revision=1,
            role="witness",
            claim_id="claim",
            parent_id=f"evidence-{i}",
            parent_revision=1,
        ),
        "delivery_claims": dict(
            identifier=f"delivery-{i}",
            revision=1,
            claim_id="claim",
            claim_revision=1,
            assessment_id=f"assessment-{i}",
            assessment_revision=1,
            outcome="not_verifiable",
            present=False,
            material=True,
        ),
    }


cases = [
    ("delivery_decisions", "identifier='delivery-37' AND revision=1", 1),
    ("delivery_decisions", "task_id='task-18' AND task_revision=1 ORDER BY sequence", 2),
    ("delivery_decisions", "request_id='request-37'", 1),
    ("delivery_decisions", "observation_id='observation-37' AND observation_revision=2", 1),
    (
        "delivery_dependencies",
        "role='witness' AND parent_id='evidence-37' AND parent_revision=1",
        1,
    ),
    (
        "delivery_dependencies",
        "identifier='delivery-37' AND revision=1 AND role='witness' AND claim_id='claim'",
        1,
    ),
    ("delivery_claims", "identifier='delivery-37' AND revision=1", 1),
]


async def test_lineage_request_claim_and_both_dependency_directions_use_indexes(database):
    caller = context()
    async with transaction(database.store, caller) as unit:
        for name, table in delivery_indexes.items():
            rows = [dict(tenant=caller.tenant, **samples(i)[name]) for i in range(1024)]
            await unit.scope.db.execute(insert(table), rows)
    async with database.admin.begin() as conn:
        for name in delivery_indexes:
            await conn.exec_driver_sql(f"ANALYZE {name}")
    async with transaction(database.store, caller, write=False) as unit:
        for name, clause, count in cases:
            sql = f"SELECT identifier FROM {name} WHERE tenant=:tenant AND {clause}"
            params = {"tenant": caller.tenant}
            observed = (await unit.scope.db.execute(text(sql), params)).scalars().all()
            assert len(observed) == count and "delivery-37" in observed
            if database.name == "sqlite":
                plan = (
                    await unit.scope.db.execute(text("EXPLAIN QUERY PLAN " + sql), params)
                ).all()
                detail = " ".join(row[3] for row in plan)
                assert "SEARCH" in detail and "INDEX" in detail, detail
            else:
                plan = await unit.scope.db.scalar(text("EXPLAIN (FORMAT JSON) " + sql), params)
                doc = json.loads(plan) if isinstance(plan, str) else plan
                detail = json.dumps(doc)
                assert "Index Name" in detail and "Seq Scan" not in detail, detail
            print(database.name, name, clause, detail)
