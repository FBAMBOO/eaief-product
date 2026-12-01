"""Exercise the product port on a disposable frozen PG16.16 loopback cluster."""
from concurrent.futures import ThreadPoolExecutor
from contextlib import ExitStack
import gzip
import hashlib
import json
import os
from pathlib import Path
import secrets
import subprocess
import sys

import psycopg
from psycopg import sql

ROOT = Path(__file__).resolve().parents[2]
inputs, pg, out = [Path(s).resolve() for s in sys.argv[1:]]
sys.path[:0] = [str(ROOT / "src"), str(inputs / "E1/labs/service/code")]
from eaief.storage import LocalTenantStore
from pg_local import isolated_pg

out.mkdir(parents=True, exist_ok=False)
os.environ["PATH"] = str(pg) + os.pathsep + os.environ["PATH"]
digest = lambda name: hashlib.sha256(Path(name).read_bytes()).hexdigest()
checks = []


def compare(case, expected, actual):
    checks.append(dict(case=case, expected=expected, actual=actual, passed=expected == actual))
    if actual != expected:
        raise AssertionError(case)


def refuses(case, error, action):
    try:
        action()
    except error as exc:
        compare(case, True, True)
        checks[-1]["failure_class"] = type(exc).__name__
    else:
        compare(case, True, False)


def dump_tool(name, login, pwd, port, db, *arguments):
    subprocess.run([str(pg / (name + ".exe")), "-h", "127.0.0.1", "-p", str(port), "-U", login,
                    "-d", db, *map(str, arguments)], env={**os.environ, "PGPASSWORD": pwd},
                   check=True, capture_output=True, timeout=30)


sources = []
with gzip.open(ROOT / "evidence/core/inventory-01/pg16.jsonl.gz", "rt", encoding="utf8") as inventory:
    for row in map(json.loads, inventory):
        if row[0] in {"bin/postgres.exe", "bin/pg_dump.exe", "bin/pg_restore.exe"}:
            compare(row[0], row[1], digest(pg.parent / row[0]))
            sources.append(row[0])
compare("pinned PG binary set", 3, len(sources))
migration = ROOT / "src/eaief/storage/001_tenant_revision.sql"
with isolated_pg(pg) as connect, connect() as admin, ExitStack() as stack:
    port = admin.info.port
    roles = {name: secrets.token_urlsafe(24) for name in ("tenant_a", "tenant_b", "tenant_idle", "restore_owner", "inspect_only")}
    for name, pwd in roles.items():
        admin.execute(sql.SQL("CREATE ROLE {} LOGIN NOBYPASSRLS NOSUPERUSER PASSWORD {}").format(
            sql.Identifier(name), sql.Literal(pwd)))
    admin.execute("CREATE DATABASE checkout OWNER restore_owner")
    admin.execute("CREATE DATABASE rollback_copy OWNER restore_owner")
    with connect("restore_owner", roles["restore_owner"], "checkout") as before:
        before.execute("CREATE TABLE rollback_marker (marker text PRIMARY KEY)")
        before.execute("INSERT INTO rollback_marker VALUES ('pre-migration')")
    dump = out / "pre-migration.dump"
    dump_tool("pg_dump", "restore_owner", roles["restore_owner"], port, "checkout", "-Fc", "-f", dump)
    controller = stack.enter_context(connect(db="checkout"))
    controller.execute(migration.read_text("utf8"))
    controller.execute("GRANT eaief_store_client TO tenant_a, tenant_b")
    controller.execute("INSERT INTO eaief_store.tenant_source VALUES ('tenant_a','source-a',true),('tenant_b','source-b',true)")
    controller.execute("GRANT USAGE ON SCHEMA eaief_store TO inspect_only")
    controller.execute("GRANT SELECT ON eaief_store.item_revision TO inspect_only")
    controller.execute("CREATE POLICY witness ON eaief_store.item_revision FOR SELECT TO inspect_only USING (true)")
    witness = stack.enter_context(connect("inspect_only", roles["inspect_only"], "checkout"))
    compare("inspector can read only", (True, False), witness.execute(
        "SELECT has_table_privilege(current_user,'eaief_store.item_revision','SELECT'), "
        "has_table_privilege(current_user,'eaief_store.item_revision','INSERT,UPDATE,DELETE')").fetchone())
    compare("forced source and item policies", [(True, True)] * 2, controller.execute(
        "SELECT relrowsecurity,relforcerowsecurity FROM pg_class WHERE relnamespace='eaief_store'::regnamespace "
        "AND relkind='r' ORDER BY relname").fetchall())

    def store(role):
        return LocalTenantStore(port=port, database="checkout", login=role, password=roles[role])

    a, b = [stack.enter_context(store(k)) for k in ("tenant_a", "tenant_b")]
    refuses("missing trusted login", ValueError, lambda: LocalTenantStore(port=port, database="checkout", login="", password=""))
    refuses("unauthorized session", (PermissionError, psycopg.errors.InsufficientPrivilege), lambda: store("tenant_idle"))
    compare("empty A", None, a.read("same", 1))
    compare("A r1", 1, a.commit("same", 1, "source-a", {"v": 11}))
    compare("B cannot read A", None, b.read("same", 1))
    compare("B r1", 1, b.commit("same", 1, "source-b", {"v": 22}))
    compare("A r2", 2, a.commit("same", 2, "source-a", {"v": 12}))
    compare("A exact revision", ("source-a", {"v": 11}), a.read("same", 1))
    compare("B distinct revision", ("source-b", {"v": 22}), b.read("same", 1))
    compare("B cannot see A r2", None, b.read("same", 2))
    refuses("foreign source", psycopg.errors.InsufficientPrivilege, lambda: a.commit("bad", 1, "source-b", {}))
    refuses("undefined revision", psycopg.errors.CheckViolation, lambda: a.commit("bad", 0, "source-a", {}))
    refuses("conflicting replay", ValueError, lambda: a.commit("same", 1, "source-a", {"v": 99}))
    with ThreadPoolExecutor(max_workers=4) as workers:
        compare("concurrent identical retry", [2] * 8,
                list(workers.map(lambda _: a.commit("same", 2, "source-a", {"v": 12}), range(8))))
    for i in range(4):
        compare("pooled A/B reuse " + str(i), (("source-a", {"v": 11}), ("source-b", {"v": 22})),
                (a.read("same", 1), b.read("same", 1)))
    controller.execute("UPDATE eaief_store.tenant_source SET active=false WHERE tenant='tenant_a'")
    compare("revocation hides prior A rows on next checkout", None, a.read("same", 1))
    refuses("revoked write", psycopg.errors.InsufficientPrivilege, lambda: a.commit("bad", 2, "source-a", {}))
    compare("B after A revocation", ("source-b", {"v": 22}), b.read("same", 1))
    with connect("tenant_b", roles["tenant_b"], "checkout") as low:
        compare("SQL policy blocks foreign rows", [], low.execute(
            "SELECT tenant FROM eaief_store.item_revision WHERE tenant='tenant_a'").fetchall())
        refuses("SQL tenant override", psycopg.errors.InsufficientPrivilege, lambda: low.execute(
            "INSERT INTO eaief_store.item_revision(tenant,item_id,revision,source_key,payload) VALUES "
            "('tenant_a','direct',1,'source-a','{}')"))
    compare("all source-side rows / zero denied writes",
            [("tenant_a", "same", 1, "source-a", {"v": 11}), ("tenant_a", "same", 2, "source-a", {"v": 12}),
             ("tenant_b", "same", 1, "source-b", {"v": 22})],
            witness.execute("SELECT tenant,item_id,revision,source_key,payload FROM eaief_store.item_revision "
                            "ORDER BY tenant,item_id,revision").fetchall())
    dump_tool("pg_restore", "restore_owner", roles["restore_owner"], port, "rollback_copy", "--exit-on-error", dump)
    with connect("restore_owner", roles["restore_owner"], "rollback_copy") as restored:
        compare("pre-migration rollback on fresh target", ("pre-migration", None),
                restored.execute("SELECT marker,to_regclass('eaief_store.item_revision') FROM rollback_marker").fetchone())

rows = b"".join((json.dumps(c, ensure_ascii=False) + "\n").encode() for c in checks)
(out / "checks.jsonl").write_bytes(rows)
manifest = dict(node="W02-T04", producer="Codex /root/core", scope="Approved internal PG16.16 synthetic tenant authority",
                cases=len(checks), failures=sum(not r["passed"] for r in checks), review_status="PENDING_INDEPENDENT_REVIEW",
                artifacts={str(f.relative_to(ROOT)).replace("\\", "/"): digest(f) for f in
                           [migration, migration.with_name("__init__.py"), Path(__file__).resolve()]},
                checks_sha256=hashlib.sha256(rows).hexdigest(), pre_migration_snapshot_sha256=digest(dump),
                upstream_subjects=["17a8b87eb5fb95b0a7bdcaac6b2e9f25855d72ea55d5c3ccd539297fa3038ea5",
                                   "27c56f0ecd3b3a75de3f98a034703c7d975a32e83fd7900fa107591d9095936d"],
                excludes=["enterprise identity", "real source credentials", "remote database", "production installation"])
(out / "manifest.json").write_text(json.dumps(manifest, indent=2) + "\n", encoding="utf8")
print(json.dumps(dict(checks=len(checks), failures=manifest["failures"], pg="16.16")))
