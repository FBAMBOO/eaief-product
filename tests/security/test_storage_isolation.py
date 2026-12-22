import inspect
import json
import os
from dataclasses import replace

import pytest
from sqlalchemy import delete, func, insert, select, text, update
from sqlalchemy.exc import DBAPIError

from eaief.adapters.storage import SQLStore
from eaief.adapters.storage.records import wire
from eaief.adapters.storage.schema import (
    action_indexes,
    budget_indexes,
    catalogue_indexes,
    context_indexes,
    delivery_indexes,
    knowledge_indexes,
    leases,
    metadata,
    retrieval_indexes,
    revisions,
    source_indexes,
)
from eaief.kernel.errors import (
    ConfigurationError,
    InvalidValue,
    MissingRecord,
    StorageConflict,
    StorageIntegrity,
)
from eaief.model import JsonObject, OriginalPrompt
from eaief.ports import Repository, transaction
from tests.storage.examples import Examples, bind_admin, changed, context, reference

pytestmark = [
    pytest.mark.anyio,
    pytest.mark.security,
    pytest.mark.ac("WP03-A2"),
    pytest.mark.case("tenant-boundaries"),
]
CASES = {"get", "list", "count", "history", "append"}


def check_cases(protocol):
    return {name for name, _ in inspect.getmembers(protocol, inspect.iscoroutinefunction)} == CASES


def test_repository_method_inventory_rejects_uncovered_method():
    class Added(Repository):
        async def remove(self, ref): ...

    assert check_cases(Repository)
    assert not check_cases(Added)


@pytest.mark.parametrize("method", sorted(CASES))
async def test_every_repository_method_is_tenant_filtered(database, method):
    assert check_cases(Repository)
    a, b = context(), context("studio")
    record = Examples(database.clock, a).prompt()
    own = changed(record, tenant=b.tenant, text="A different local answer")
    second = changed(record, revision=2)
    async with transaction(database.store, a) as unit:
        repo = await unit.repository(OriginalPrompt)
        await repo.append(record, 0)
        await repo.append(second, 1)
        await repo.append(Examples(database.clock, a).prompt(), 0)
    async with transaction(database.store, b) as unit:
        repo = await unit.repository(OriginalPrompt)
        assert await repo.count() == 0
        await repo.append(own, 0)
    if method == "append":
        with pytest.raises(InvalidValue):
            async with transaction(database.store, b) as unit:
                await (await unit.repository(OriginalPrompt)).append(second, 1)
        with pytest.raises(StorageConflict):
            async with transaction(database.store, b) as unit:
                await (await unit.repository(OriginalPrompt)).append(changed(own, revision=3), 2)
        async with transaction(database.store, b) as unit:
            await (await unit.repository(OriginalPrompt)).append(changed(own, revision=2), 1)
    else:
        async with transaction(database.store, b, write=False) as unit:
            repo = await unit.repository(OriginalPrompt)
            if method == "get":
                with pytest.raises(MissingRecord):
                    await repo.get(reference(record))
                with pytest.raises(MissingRecord):
                    await repo.get(replace(reference(second), tenant=b.tenant))
                assert await repo.get(reference(own)) == own
            elif method == "list":
                assert await repo.list() == (own,)
            elif method == "history":
                assert await repo.history(record.id) == (own,)
            else:
                assert method == "count" and await repo.count() == 1
    async with transaction(database.store, a, write=False) as unit:
        repo = await unit.repository(OriginalPrompt)
        assert await repo.history(record.id) == (record, second) and await repo.count() == 2


@pytest.mark.parametrize("table", ["revisions", "audit_entries"])
async def test_database_refuses_edits_and_deletion_of_immutable_rows(database, table):
    ctx = context()
    examples = Examples(database.clock, ctx)
    record = examples.prompt()
    async with transaction(database.store, ctx) as unit:
        await (await unit.repository(OriginalPrompt)).append(record, 0)
        await (await unit.audit()).append(examples.audit(None))
    target = metadata.tables[table]
    commands = [update(target).values(wire=b"changed"), delete(target)]
    if database.name == "sqlite":
        commands.append(text(f"INSERT OR REPLACE INTO {table} SELECT * FROM {table}"))
    for statement in commands:
        with pytest.raises(DBAPIError):
            async with database.admin.begin() as con:
                await bind_admin(con, ctx)
                await con.execute(statement)
    async with transaction(database.store, ctx, write=False) as unit:
        assert await (await unit.repository(OriginalPrompt)).get(reference(record)) == record
        assert await (await unit.audit()).verify() == 1


@pytest.mark.parametrize("damage", ["content", "metadata", "absent-digest", "authorship", "state"])
async def test_corrupt_raw_revision_is_withheld_and_intact_control_delivered(database, damage):
    ctx = context()
    ex = Examples(database.clock, ctx)
    good, bad = ex.prompt(), ex.prompt()
    async with transaction(database.store, ctx) as unit:
        await (await unit.repository(OriginalPrompt)).append(good, 0)
    # Simulate bad on-disk input at insertion, leaving append-only protections enabled.
    raw = json.loads(wire(bad))
    columns = dict(
        tenant=ctx.tenant, model="OriginalPrompt", identifier=bad.id, revision=1, digest=bad.digest
    )
    from eaief.kernel.canonical import canonical_json, digest

    columns["wire_digest"] = digest(raw)
    if damage == "content":
        raw["text"] = "Unverified content"
    elif damage == "metadata":
        columns["digest"] = "sha256:" + "0" * 64
    elif damage == "state":
        columns["state"] = "unexpected"
    elif damage == "absent-digest":
        del raw["digest"]
    else:
        raw["created_by"] = "different actor"
    async with database.admin.begin() as con:
        await bind_admin(con, ctx)
        await con.execute(insert(revisions).values(**columns, wire=canonical_json(raw)))
        observed = await con.scalar(
            select(revisions.c.wire).where(revisions.c.identifier == bad.id)
        )
    assert json.loads(observed) == raw
    async with transaction(database.store, ctx, write=False) as unit:
        repo = await unit.repository(OriginalPrompt)
        with pytest.raises(StorageIntegrity) as failure:
            await repo.get(reference(bad))
        assert failure.value.code == "storage-integrity"
        with pytest.raises(StorageIntegrity):
            await repo.list()
        assert await repo.get(reference(good)) == good


@pytest.mark.postgres
async def test_postgres_role_and_every_table_policy(pg_database):
    db = pg_database
    async with db.store.engine.begin() as con:
        major = int(await con.scalar(text("SHOW server_version_num"))) // 10000
        assert major >= 14
        if requested := os.environ.get("EAIEF_TEST_PG_MAJOR"):
            assert major == int(requested)
        roles = (
            await con.execute(
                text("SELECT rolsuper, rolbypassrls FROM pg_roles WHERE rolname=current_user")
            )
        ).one()
        assert roles == (False, False)
        policies = (
            await con.execute(
                text("""
            SELECT c.relname,c.relrowsecurity,c.relforcerowsecurity,pg_has_role(c.relowner,'MEMBER'),
                   p.polqual IS NOT NULL, p.polwithcheck IS NOT NULL
            FROM pg_class c JOIN pg_policy p ON c.oid=p.polrelid
            WHERE c.relnamespace=current_schema()::regnamespace
        """)
            )
        ).all()
        assert {p[0] for p in policies} == set(metadata.tables)
        assert all(tuple(p[1:]) == (True, True, False, True, True) for p in policies)
    with pytest.raises(ConfigurationError):
        await SQLStore(db.admin, db.clock).begin(context())
    async with transaction(db.store, context(), write=False) as unit:
        assert await (await unit.repository(OriginalPrompt)).count() == 0


@pytest.mark.postgres
async def test_tenant_function_catalogue_grants_only_explicit_execution(pg_database):
    async with pg_database.store.engine.begin() as con:
        rows = (
            await con.execute(
                text("""
            SELECT p.proname, p.prosecdef,
                   bool_or(a.grantee = 0 AND a.privilege_type = 'EXECUTE'),
                   bool_or(a.grantee = current_user::regrole::oid AND a.privilege_type = 'EXECUTE'),
                   has_function_privilege(current_user, p.oid, 'EXECUTE')
            FROM pg_proc p
            CROSS JOIN LATERAL aclexplode(COALESCE(p.proacl, acldefault('f', p.proowner))) a
            WHERE p.pronamespace = current_schema()::regnamespace
              AND p.oid IN ('eaief_bind_tenant(text)'::regprocedure, 'eaief_current_tenant()'::regprocedure)
            GROUP BY p.oid, p.proname, p.prosecdef ORDER BY p.proname
        """)
            )
        ).all()
    assert [tuple(row) for row in rows] == [
        ("eaief_bind_tenant", True, False, True, True),
        ("eaief_current_tenant", True, False, True, True),
    ]


@pytest.mark.postgres
@pytest.mark.parametrize("signature", ["eaief_bind_tenant(text)", "eaief_current_tenant()"])
async def test_tenant_function_requires_its_grant(pg_database, signature):
    db = pg_database
    async with db.store.engine.connect() as con:
        role = await con.scalar(text("SELECT quote_ident(current_user)"))
    async with db.admin.begin() as con:
        await con.exec_driver_sql(f"REVOKE EXECUTE ON FUNCTION {signature} FROM {role}")
    bind = text("SELECT eaief_bind_tenant(:tenant)")
    current = text("SELECT eaief_current_tenant()")
    tenant = {"tenant": "Library"}
    with pytest.raises(DBAPIError) as refused:
        async with db.store.engine.begin() as con:
            await con.execute(bind if signature.startswith("eaief_bind") else current, tenant)
    assert refused.value.orig.sqlstate == "42501"
    assert signature.split("(")[0] in str(refused.value.orig)
    async with db.admin.begin() as con:
        await con.exec_driver_sql(f"GRANT EXECUTE ON FUNCTION {signature} TO {role}")
    async with db.store.engine.begin() as con:
        await con.execute(bind, tenant)
        assert await con.scalar(current) == tenant["tenant"]


@pytest.mark.postgres
async def test_application_sql_fails_closed_on_foreign_or_changed_scope(pg_database):
    db = pg_database
    a, b = context(), context("studio")
    resource = reference(Examples(db.clock, a).prompt())
    async with transaction(db.store, a) as unit:
        await (await unit.leases()).acquire(resource, "owner", 10)
    app = db.store.engine
    select_all = select(leases.c.tenant)
    amount = select(func.count()).select_from(leases)
    for tenant in (None, "", b.tenant):
        async with app.begin() as con:
            if tenant == b.tenant:
                await con.execute(text("SELECT eaief_bind_tenant(:tenant)"), {"tenant": tenant})
            elif tenant == "":
                await con.execute(text("SELECT set_config('app.tenant', '', true)"))
            assert (await con.execute(select_all)).all() == [] and await con.scalar(amount) == 0
            assert (await con.execute(update(leases).values(holder="changed"))).rowcount == 0
            assert (await con.execute(delete(leases))).rowcount == 0
            with pytest.raises(DBAPIError) as denied:
                async with con.begin_nested():
                    await con.execute(
                        insert(leases).values(
                            tenant=a.tenant,
                            kind=resource.kind,
                            identifier=resource.id,
                            namespace="resource",
                            revision=2,
                            fence=1,
                            holder="invalid",
                            expires_at=db.clock.now().isoformat(),
                        )
                    )
            assert denied.value.orig.sqlstate == "42501"
    async with app.begin() as con:
        await con.execute(text("SELECT eaief_bind_tenant(:tenant)"), {"tenant": b.tenant})
        # A changed preference cannot replace the database's write-once transaction identity.
        await con.execute(
            text("SELECT set_config('app.tenant', :candidate, true)"), {"candidate": a.tenant}
        )
        assert await con.scalar(text("SELECT eaief_current_tenant()")) is None
        assert (await con.execute(select_all)).all() == []
        with pytest.raises(DBAPIError):
            async with con.begin_nested():
                await con.execute(text("SELECT eaief_bind_tenant(:tenant)"), {"tenant": a.tenant})
    async with app.begin() as con:
        await con.execute(text("SELECT eaief_bind_tenant(:tenant)"), {"tenant": a.tenant})
        assert (await con.execute(select_all)).scalars().all() == [a.tenant]
        assert (await con.execute(update(leases).values(holder="updated"))).rowcount == 1
        assert (await con.execute(delete(leases))).rowcount == 1


@pytest.mark.postgres
@pytest.mark.parametrize("table", sorted(metadata.tables))
async def test_unfiltered_application_sql_is_scoped_on_each_table(pg_database, table):
    db = pg_database
    tenants = (context(), context("studio"))
    for ctx in tenants:
        ex = Examples(db.clock, ctx)
        prompt = ex.prompt()
        async with transaction(db.store, ctx) as unit:
            await (await unit.repository(OriginalPrompt)).append(prompt, 0)
            await (await unit.outbox()).append(ex.event())
            await (await unit.leases()).acquire(reference(prompt), "holder", 60)
            await (await unit.audit()).append(ex.audit(None))
            security = await unit.security()
            await security.save_bundle(JsonObject({"rules": []}))
            await security.put("role", "reader", JsonObject({"enabled": True}))

            if table in budget_indexes:
                sample = (
                    dict(
                        task="",
                        stage="",
                        dimension="calls",
                        held="1",
                        spent="0",
                        overrun=False,
                        version=1,
                    )
                    if table == "budget_accounts"
                    else dict(
                        task=prompt.id,
                        stage="Read",
                        dimension="calls",
                        revision=1,
                        state="reserved",
                        expires_at=1,
                    )
                )
                await unit.scope.db.execute(
                    insert(budget_indexes[table]).values(
                        tenant=ctx.tenant, identifier=prompt.id, **sample
                    )
                )

            if table == "context_reference_links":
                await unit.scope.db.execute(
                    insert(metadata.tables[table]).values(
                        tenant=ctx.tenant,
                        relation="task-package",
                        parent_id=prompt.id,
                        parent_revision=1,
                        child_id="example-package",
                        child_revision=1,
                    )
                )
            if table in knowledge_indexes:
                target = knowledge_indexes[table]
                sample = {
                    column.name: column.type.python_type(1)
                    for column in target.c
                    if column.name != "tenant"
                }
                await unit.scope.db.execute(insert(target).values(tenant=ctx.tenant, **sample))
            if table == "workflow_work":
                await unit.scope.db.execute(
                    insert(metadata.tables[table]).values(
                        tenant=ctx.tenant, run="run", task=prompt.id, revision=1, due=1
                    )
                )
            if table == "workflow_steps":
                await unit.scope.db.execute(
                    insert(metadata.tables[table]).values(
                        tenant=ctx.tenant,
                        run="run",
                        sequence=1,
                        stage="intake",
                        iteration=0,
                        attempt=1,
                        checkpoint="checkpoint",
                    )
                )
            if table in action_indexes:
                from tests.storage.action_examples import action_fields

                await unit.scope.db.execute(
                    insert(action_indexes[table]).values(
                        tenant=ctx.tenant, **action_fields(table, 1)
                    )
                )
            if table in delivery_indexes:
                fields = {
                    "delivery_decisions": dict(
                        model="Delivery",
                        wire_digest="sample",
                        wire=b"{}",
                        task_id="task",
                        task_revision=1,
                        sequence=1,
                        request_id="request",
                        observation_id="observation",
                        observation_revision=2,
                    ),
                    "delivery_dependencies": dict(
                        role="package", parent_id="package", parent_revision=1, claim_id=""
                    ),
                    "delivery_claims": dict(
                        claim_id="claim",
                        claim_revision=1,
                        assessment_id="assessment",
                        assessment_revision=1,
                        outcome="unsupported",
                        material=True,
                        present=False,
                    ),
                }[table]
                await unit.scope.db.execute(
                    insert(delivery_indexes[table]).values(
                        tenant=ctx.tenant, identifier=prompt.id, revision=1, **fields
                    )
                )
            if table in context_indexes:
                sample = (
                    dict(
                        lineage="task-stage-adapter",
                        content_digest="input",
                        wire_digest="row",
                        manifest=b"{}",
                    )
                    if table == "context_packages"
                    else dict(
                        position=0,
                        source_object="source",
                        evidence="finding",
                        body=b"test",
                        erased=False,
                    )
                )
                await unit.scope.db.execute(
                    insert(context_indexes[table]).values(
                        tenant=ctx.tenant, identifier=prompt.id, revision=1, **sample
                    )
                )

            if table in source_indexes:
                await (await unit.source_data()).put(
                    table, "owner", "key", JsonObject({"present": True})
                )

            if table in retrieval_indexes:
                sample = (
                    {"sequence": 1}
                    if table == "index_positions"
                    else {"lexeme": "sample", "segment_id": 1}
                    if table == "index_postings"
                    else {
                        "object_id": prompt.id,
                        "revision": 1,
                        "locator_key": "address",
                        "locator": "line",
                        "source_id": "source",
                        "head_key": "address",
                        "body": "shared",
                        "lexemes": "shared",
                    }
                )
                await unit.scope.db.execute(
                    insert(retrieval_indexes[table]).values(tenant=ctx.tenant, **sample)
                )

            if table in catalogue_indexes:
                sample = {
                    "catalogue_clock": {"recorded_at": 1, "audit_sequence": 0},
                    "catalogue_records": {
                        "kind": "rule",
                        "key": "mapping",
                        "identifier": prompt.id,
                        "recorded_at": 1,
                        "document": b"{}",
                    },
                    "catalogue_bindings": {"binding": "mapping", "document": b"{}"},
                    "catalogue_positions": {
                        "binding": "mapping",
                        "subject": prompt.id,
                        "sequence": 1,
                        "withheld": False,
                    },
                    "catalogue_evidence": {
                        "binding": "mapping",
                        "identifier": prompt.id,
                        "object_id": prompt.id,
                        "claim": "claim",
                        "predicate": "reading",
                        "valid_from": 0,
                        "recorded_at": 1,
                    },
                }[table]
                await unit.scope.db.execute(
                    insert(catalogue_indexes[table]).values(tenant=ctx.tenant, **sample)
                )

            async def effect(record=prompt):
                return reference(record)

            await (await unit.idempotency("test")).execute(ex.command(), effect)
    target = metadata.tables[table]
    a, b = tenants
    async with db.admin.begin() as con:
        await bind_admin(con, a)
        if table != "transaction_scope":
            row = dict(
                (await con.execute(select(target).where(target.c.tenant == a.tenant)))
                .mappings()
                .one()
            )
    async with db.store.engine.begin() as con:
        await con.execute(text("SELECT eaief_bind_tenant(:tenant)"), {"tenant": b.tenant})
        if table == "transaction_scope":
            # Only the migration owner's fixed functions may read or write the binding.
            for statement in (
                select(target),
                select(func.count()).select_from(target),
                delete(target),
                update(target).values(tenant=b.tenant),
                insert(target).values(tenant=a.tenant, transaction_id="fixture"),
            ):
                with pytest.raises(DBAPIError) as denied:
                    async with con.begin_nested():
                        await con.execute(statement)
                assert denied.value.orig.sqlstate == "42501"
            assert await con.scalar(text("SELECT eaief_current_tenant()")) == b.tenant
            return
        assert (await con.execute(select(target.c.tenant))).scalars().all() == [b.tenant]
        assert await con.scalar(select(func.count()).select_from(target)) == 1
        for statement in (update(target).values(tenant=b.tenant), delete(target)):
            try:
                async with con.begin_nested():
                    result = await con.execute(statement.where(target.c.tenant == a.tenant))
                    assert result.rowcount == 0
            except DBAPIError as denied:
                assert denied.orig.sqlstate == "42501"
        with pytest.raises(DBAPIError) as denied:
            async with con.begin_nested():
                await con.execute(insert(target).values(**row))
        assert denied.value.orig.sqlstate == "42501"
    async with db.store.engine.begin() as con:
        await con.execute(text("SELECT eaief_bind_tenant(:tenant)"), {"tenant": a.tenant})
        assert dict((await con.execute(select(target))).mappings().one()) == row


@pytest.mark.postgres
async def test_application_role_rejects_direct_binding_table_grants(pg_database):
    db = pg_database
    async with db.store.engine.begin() as con:
        role = await con.scalar(text("SELECT quote_ident(current_user)"))
    async with db.admin.begin() as con:
        await con.exec_driver_sql(f"GRANT SELECT ON transaction_scope TO {role}")
    with pytest.raises(ConfigurationError):
        await db.store.begin(context())
    async with db.admin.begin() as con:
        await con.exec_driver_sql(f"REVOKE SELECT ON transaction_scope FROM {role}")
    async with transaction(db.store, context(), write=False) as unit:
        assert await (await unit.repository(OriginalPrompt)).count() == 0
