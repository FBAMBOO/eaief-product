"""Restore an actual pre-migration PostgreSQL backup through a quarantined, upgraded database."""
from datetime import datetime,timezone
import os
from pathlib import Path
import secrets
import subprocess
import sys
from tempfile import TemporaryDirectory,gettempdir
import time
from zipfile import ZipFile
sys.path.insert(0,str(Path(__file__).resolve().parent))
from system_audit_retention import ROOT,NEW,PREV,PKG,SQL
from system_source_acceptance import ref,read,save,now
from system_trace_release import SERVICE
SELF=Path(__file__).resolve()

def worker(home,out):
    sys.path[:0]=[str(home/"src"),str(home/".runtime/verified/E1/labs/service/code")]
    from pg_local import isolated_pg
    from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
    from psycopg import sql
    import rfc8785
    from eaief.audit import AuditPort
    from eaief.audit.retention import AuditRetention,migrate
    pg=Path(gettempdir()).resolve()/"eaief-dev-51fad9a6/core-pg/pgsql/bin";os.environ["PATH"]=str(pg)+os.pathsep+os.environ["PATH"]
    signing=Ed25519PrivateKey.generate();receipts={};states={}
    class Receiver:
        def lookup(self,t,e):return receipts.get((t,e))
        def put(self,r):receipts[r["tenant"],r["event_id"]]=signing.sign(rfc8785.dumps(r))
    with isolated_pg(pg) as connect,connect() as db:
        db.execute((home/"src/eaief/storage/001_tenant_revision.sql").read_text("utf8"))
        with ZipFile(PREV) as z:db.execute(z.read(SQL).decode("utf8"))
        credentials={}
        def role(name,group):
            secret=secrets.token_urlsafe(30);credentials[name]=secret
            db.execute(sql.SQL("CREATE ROLE {} LOGIN NOSUPERUSER NOBYPASSRLS PASSWORD {} IN ROLE {}").format(sql.Identifier(name),sql.Literal(secret),sql.Identifier(group)))
        role("sim_a","eaief_store_client");role("dispatcher","eaief_audit_dispatch")
        db.execute("INSERT INTO eaief_store.tenant_source VALUES ('sim_a','prior',true)")
        db.execute("INSERT INTO eaief_audit.worker_tenant VALUES ('dispatcher','sim_a')")
        def port(actor,database="postgres",**opts):return AuditPort(db.info.port,database,actor,credentials[actor],**opts)
        def deliver(database):return port("dispatcher",database,receiver=Receiver(),receipt_key=signing.public_key()).deliver("earlier")
        created=db.execute("SELECT clock_timestamp()").fetchone()[0]
        digest=port("sim_a").record("earlier","prior",{"v":"synthetic historical record"})
        assert deliver("postgres")=="acknowledged"
        policy={"tenant":"sim_a","source":"prior","retain_seconds":2,"event":"earlier","digest":digest,"captured_creation":created.isoformat()}
        save(out/"policy-input.json",policy)
        target=out/"unmigrated.synthetic.pgdump"
        def pgcmd(command,args):
            p=subprocess.run([pg/(command+".exe"),"-h","127.0.0.1","-p",str(db.info.port),"-U",db.info.user,*args],env={**os.environ,"PGPASSWORD":db.info.password},capture_output=True,timeout=90)
            if p.returncode:raise RuntimeError(p.stderr.decode("utf8","replace"))
        pgcmd("pg_dump",["-Fc","--no-owner","-f",str(target),"-d","postgres"])
        def setup(database):
            database.execute("INSERT INTO eaief_audit.retention_policy VALUES (%s,%s,%s)",(policy["tenant"],policy["source"],policy["retain_seconds"]))
            database.execute("INSERT INTO eaief_audit.retention_scope VALUES ('retire_a','sim_a','prior')")
        args=("sim_a","prior","earlier",digest);assert migrate(db)
        role("retire_a","eaief_audit_retention");setup(db)
        op=AuditRetention(port("retire_a"));cutoff=op.bind_legacy(*args,created)
        time.sleep(max(0,(cutoff-datetime.now(timezone.utc)).total_seconds())+.05)
        prior=op.dispose(*args);assert prior["state"]=="deleted"
        db.execute("CREATE DATABASE pre021_restore WITH ALLOW_CONNECTIONS false")
        db.execute("REVOKE CONNECT ON DATABASE pre021_restore FROM PUBLIC")
        db.execute("ALTER DATABASE pre021_restore WITH ALLOW_CONNECTIONS true")
        states["ordinary_connect_before_upgrade"]=db.execute("SELECT has_database_privilege('sim_a','pre021_restore','CONNECT')").fetchone()[0]
        assert not states["ordinary_connect_before_upgrade"]
        pgcmd("pg_restore",["--no-owner","--exit-on-error","-d","pre021_restore",str(target)])
        with connect(db="pre021_restore") as restored:
            row=restored.execute("SELECT m.body,m.digest,o.state,o.receipt_signature FROM eaief_audit.marker m JOIN eaief_audit.outbox o USING(tenant,event_id)").fetchone()
            states["native_restored_on_quarantine"]=[row[0] is not None,*row[1:]]
            assert migrate(restored);setup(restored)
            states["native_deadline_initially_unbound"]=restored.execute("SELECT payload_expires_at IS NULL,body IS NOT NULL FROM eaief_audit.marker").fetchone()
            assert states["native_deadline_initially_unbound"]==(True,True)
            restored.execute("GRANT CONNECT ON DATABASE pre021_restore TO retire_a")
            target_op=AuditRetention(port("retire_a","pre021_restore"))
            assert target_op.bind_legacy(*args,created)==cutoff
            assert target_op.dispose(*args)["state"]=="deleted"
            restored.execute("GRANT CONNECT ON DATABASE pre021_restore TO sim_a,dispatcher")
            state=AuditRetention(port("sim_a","pre021_restore")).read("earlier")
            states["reopened_public_source"]={k:(v.isoformat() if isinstance(v,datetime) else v) for k,v in state.items()}
            assert state["state"]=="deleted" and state["payload"] is None and state["digest"]==digest
            assert deliver("pre021_restore")=="acknowledged" and len(receipts)==1
            row=restored.execute("SELECT m.body IS NULL,m.digest,o.state,o.receipt_signature FROM eaief_audit.marker m JOIN eaief_audit.outbox o USING(tenant,event_id)").fetchone()
            assert row[0] and row[1]==digest and row[2]=="acknowledged" and row[3]==receipts["sim_a","earlier"].hex()
            states["final_native"]=row
        save(out/"native.json",dict(policy=ref(out/"policy-input.json"),states=states,backup=ref(target),public_key=signing.public_key().public_bytes_raw().hex(),receiver_rows=len(receipts)))
def run():
    out=NEW/"legacy-audit-restore/run-001";out.mkdir(parents=True)
    save(out/"protocol.json",dict(revision="CR-F2-005",registered_at=now(),source_archive=ref(PREV),candidate=ref(PKG),driver=ref(SELF),node="W12-F32",
        expected="Real dump of an unmodified 020 audit schema. In a clean database revoke ordinary connect before restoring. Apply 021 migration, replay same source policy and original capture time, dispose, then reopen ordinary actors and independently compare signatures."))
    start=now();sys.path.insert(0,str(ROOT/"tests/reference_revision/f4"));import candidate_env
    with TemporaryDirectory() as tmp:
        home=Path(tmp).resolve();candidate_env.CANDIDATE=PKG;candidate_env.stage(home,"trial");tt=str(Path(gettempdir()).resolve())
        p=subprocess.run([SERVICE,"-I","-B","-X","utf8",SELF,"worker",home,out],env={**os.environ,"TEMP":tt,"TMP":tt},cwd=ROOT,capture_output=True,timeout=240)
        (out/"run.log").write_bytes(p.stdout+p.stderr)
    save(out/"execution.json",dict(candidate=ref(PKG),registration=ref(out/"protocol.json"),started_at=start,ended_at=now(),exit=p.returncode,raw=[ref(f) for f in sorted(out.iterdir()) if f.is_file()]))
    assert not p.returncode
if __name__=="__main__":
    if sys.argv[1:]:worker(*map(Path,sys.argv[2:]))
    else:run()

