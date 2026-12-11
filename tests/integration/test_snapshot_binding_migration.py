"""Compare an already provisioned 0005 installation to a freshly provisioned store."""

from uuid import uuid4

import pytest
from alembic import command
from alembic.config import Config
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError
from sqlalchemy.ext.asyncio import create_async_engine

from eaief.adapters.storage.operations import migrate
from eaief.kernel.errors import StorageError
from eaief.model import OriginalPrompt
from eaief.ports import transaction
from eaief.ports.index_storage import retrieval_snapshot
from tests.storage.examples import Examples, context

pytestmark = [
    pytest.mark.anyio,
    pytest.mark.integration,
    pytest.mark.postgres,
    pytest.mark.ac("Issue35"),
    pytest.mark.case("snapshot-grants"),
]


async def local_functions(engine):
    async with engine.begin() as con:
        schema = await con.scalar(text("SELECT current_schema()"))
        signatures = await con.execute(
            text("""
            SELECT p.proname, pg_get_functiondef(p.oid), pg_get_userbyid(p.proowner),
                   p.prosecdef, p.proconfig,
                   ARRAY(SELECT format('%s:%s:%s:%s', a.grantor, a.grantee,
                                       a.privilege_type, a.is_grantable)
                         FROM aclexplode(COALESCE(p.proacl, acldefault('f', p.proowner))) a
                         ORDER BY a.grantee, a.grantor, a.privilege_type, a.is_grantable)
            FROM pg_proc p WHERE p.pronamespace = current_schema()::regnamespace ORDER BY p.proname
        """)
        )
        return {
            name: (
                definition.replace(schema, "fixture_schema"),
                owner,
                definer,
                [item.replace(schema, "fixture_schema") for item in settings or []],
                grants,
            )
            for name, definition, owner, definer, settings, grants in signatures
        }


async def test_migrated_snapshot_functions_and_grants_match_fresh(pg_database):
    db = pg_database
    namespace = "prior_" + uuid4().hex
    async with db.store.engine.connect() as app:
        role = await app.scalar(text("SELECT quote_ident(current_user)"))
    async with db.admin.begin() as owner:
        await owner.exec_driver_sql(f"CREATE SCHEMA {namespace}")
    prior = create_async_engine(
        db.admin.url, connect_args={"server_settings": {"search_path": namespace}}
    )
    try:

        def revision_five(connection):
            config = Config()
            config.set_main_option("script_location", "eaief.adapters.storage:migrations")
            config.attributes["connection"] = connection
            command.upgrade(config, "0005")

        async with prior.begin() as con:
            await con.run_sync(revision_five)
            await con.exec_driver_sql(
                f"GRANT EXECUTE ON FUNCTION eaief_bind_tenant(text), eaief_current_tenant() TO {role}"
            )
            # Current defaults grant more than this already-provisioned application received.
            await con.exec_driver_sql(
                f"ALTER DEFAULT PRIVILEGES IN SCHEMA {namespace} "
                f"GRANT EXECUTE ON FUNCTIONS TO {role} WITH GRANT OPTION"
            )
        before = await local_functions(prior)
        assert "eaief_bind_tenant_snapshot" not in before
        assert "0010" in await migrate(prior, "upgrade")
        upgraded = await local_functions(prior)
        assert {name: upgraded[name] for name in before} == before
        assert upgraded.keys() - before.keys() == {"eaief_bind_tenant_snapshot"}
        assert upgraded == await local_functions(db.admin)
        _, owner, definer, path, grants = upgraded["eaief_bind_tenant_snapshot"]
        assert definer and path == ["search_path=pg_catalog, fixture_schema, pg_temp"]
        assert (owner, definer, path, grants) == upgraded["eaief_bind_tenant"][1:]
    finally:
        await prior.dispose()
        async with db.admin.begin() as con:
            await con.exec_driver_sql(f"DROP SCHEMA {namespace} CASCADE")


async def test_snapshot_binding_requires_its_own_grant(pg_database):
    db, ctx = pg_database, context()
    signature = "eaief_bind_tenant_snapshot(text)"
    async with db.store.engine.begin() as con:
        role = await con.scalar(text("SELECT quote_ident(current_user)"))
        public, explicit = (
            await con.execute(
                text("""
            SELECT bool_or(a.grantee = 0), bool_or(a.grantee = current_user::regrole::oid)
            FROM pg_proc p CROSS JOIN LATERAL aclexplode(p.proacl) a
            WHERE p.oid = 'eaief_bind_tenant_snapshot(text)'::regprocedure AND a.privilege_type = 'EXECUTE'
        """)
            )
        ).one()
        assert (public, explicit) == (False, True)
    async with db.admin.begin() as con:
        await con.exec_driver_sql(f"REVOKE EXECUTE ON FUNCTION {signature} FROM {role}")
    with pytest.raises(StorageError) as denied:
        async with retrieval_snapshot(db.store, ctx):
            pytest.fail("Snapshot opened without its execute grant")
    assert isinstance(denied.value.__cause__, DBAPIError)
    assert denied.value.__cause__.orig.sqlstate == "42501"
    async with transaction(db.store, ctx) as unit:
        await (await unit.repository(OriginalPrompt)).append(Examples(db.clock, ctx).prompt(), 0)
    async with db.admin.begin() as con:
        await con.exec_driver_sql(f"GRANT EXECUTE ON FUNCTION {signature} TO {role}")
    async with retrieval_snapshot(db.store, ctx) as unit:
        assert await (await unit.repository(OriginalPrompt)).count() == 1
    async with retrieval_snapshot(db.store, context("second-workshop")) as unit:
        assert await (await unit.repository(OriginalPrompt)).count() == 0
