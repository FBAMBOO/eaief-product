"""Provision a disposable low-privilege source authority independently of the catalog client."""
from contextlib import closing, contextmanager, ExitStack
from hashlib import sha256
import json
import secrets
import sqlite3
import sys

from psycopg import sql
from psycopg.types.json import Jsonb


def pin(value):
    return sha256(json.dumps(value, ensure_ascii=False, sort_keys=True, allow_nan=False,
                             separators=(",",":")).encode()).hexdigest()


def claim(value, version, known, *, start=0, end=10, known_end=None, active=True, field="n"):
    return dict(field=field,value=value,version=version,valid_from=start,valid_until=end,known=known,
                known_until=known_end,active=active)


@contextmanager
def provision(root, inputs, pg, out, *, mappings=None):
    sys.path[:0]=[str(root/"src"),str(root/"tests/registry"),str(inputs/"E1/labs/service/code")]
    from eaief.registry import TypeRegistry
    from eaief.storage import LocalTenantStore
    from fixture import initialize, reference, session
    from pg_local import isolated_pg
    authority=out/"source_refs.sqlite"
    initialize(authority)
    with isolated_pg(pg) as connect, connect() as admin, connect() as observer, ExitStack() as stack:
        admin.execute((root/"src/eaief/storage/001_tenant_revision.sql").read_text("utf8"))
        admin.execute((root/"src/eaief/catalog/001_source_authority.sql").read_text("utf8"))
        clients={}
        for tenant in ("site_east","site_west"):
            password=secrets.token_urlsafe(24)
            token=secrets.token_urlsafe(24)
            admin.execute(sql.SQL("CREATE ROLE {} LOGIN PASSWORD {} IN ROLE eaief_store_client").format(
                          sql.Identifier(tenant),sql.Literal(password)))
            with closing(sqlite3.connect(authority)) as db, db:
                session(db,token,tenant,"analyst","analyst")
                refs={}
                for source in ("sql","file","api"):
                    refs[source]=reference(db,tenant,"source",source,1,["analyst"],mappings=mappings or {"n":"amount"})
                    admin.execute("INSERT INTO eaief_store.tenant_source VALUES(%s,%s,true)",(tenant,source))
            reg=TypeRegistry(inputs/"F11/contracts",authority,token)
            store=stack.enter_context(LocalTenantStore(port=admin.info.port,database=admin.info.dbname,login=tenant,password=password))
            clients[tenant]=(reg,store,refs)
        yield clients,admin,observer,authority


def publish(db,tenant,source,entity,row,*,attested=True,authorized=True):
    normalized=dict(row,tenant=tenant,source=source,id=entity)
    digest=pin(normalized)
    db.execute("""INSERT INTO eaief_catalog.source_evidence(tenant,source_key,entity_id,revision,source_digest,body,
                  attested,authorized,locator) VALUES(%s,%s,%s,%s,%s,%s,%s,%s,%s)""",
               (tenant,source,entity,row["version"],digest,Jsonb(normalized),attested,authorized,"local-evidence/"+digest))
    return digest
