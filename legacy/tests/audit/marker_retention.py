"""Observe native expiry, source role, receipt and restore behavior on a disposable PG authority."""
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime,timezone
from hashlib import sha256
import json
import os
from pathlib import Path
import secrets
import subprocess
import sys
import time

ROOT=Path(__file__).resolve().parents[2]
sys.path[:0]=[str(ROOT/"src"),str(ROOT/".runtime/verified/E1/labs/service/code")]
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from eaief.audit import AuditPort
from eaief.audit.retention import AuditRetention,migrate
from pg_local import isolated_pg
from psycopg import sql
import rfc8785

def run(old_schema,pg,out):
    out.mkdir(parents=True);key=Ed25519PrivateKey.generate();receipts={};checks=[];samples={}
    os.environ["PATH"]=str(pg)+os.pathsep+os.environ["PATH"]
    class Sink:
        def lookup(self,t,e):return receipts.get((t,e))
        def put(self,row):
            k=(row["tenant"],row["event_id"]);s=key.sign(rfc8785.dumps(row))
            assert k not in receipts or receipts[k]==s
            receipts[k]=s
    def check(label,actual,expected):
        checks.append(dict(label=label,expected=expected,actual=actual,passed=expected==actual))
        assert actual==expected,(label,actual,expected)
    with isolated_pg(pg) as connect,connect() as db:
        def write_role(name,group):
            pw=secrets.token_urlsafe(32)
            db.execute(sql.SQL("CREATE ROLE {} LOGIN NOSUPERUSER NOBYPASSRLS PASSWORD {} IN ROLE {}").format(sql.Identifier(name),sql.Literal(pw),sql.Identifier(group)))
            return (db.info.port,"postgres",name,pw)
        db.execute((ROOT/"src/eaief/storage/001_tenant_revision.sql").read_text("utf8"))
        db.execute(old_schema.read_text("utf8"))
        roles={s:write_role(s,g) for s,g in (("sim_a","eaief_store_client"),("sim_b","eaief_store_client"),("local_dispatch","eaief_audit_dispatch"))}
        def port(role,db_name="postgres",**kwargs):
            network=roles[role];return AuditPort(network[0],db_name,*network[2:],**kwargs)
        def source(db_name="postgres"):return AuditRetention(port("sim_a",db_name))
        def ops(db_name="postgres"):return AuditRetention(port("retire_a",db_name))
        def deliver(event,db_name="postgres"):
            return port("local_dispatch",db_name,receiver=Sink(),receipt_key=key.public_key()).deliver(event)
        db.execute("INSERT INTO eaief_store.tenant_source VALUES ('sim_a','fast',true),('sim_a','slow',true),('sim_b','fast',true),('sim_a','unbound',true)")
        db.execute("INSERT INTO eaief_audit.worker_tenant VALUES ('local_dispatch','sim_a')")
        content={"value":"synthetic audit observation"}
        start=db.execute("SELECT clock_timestamp()").fetchone()[0]
        old_digest=port("sim_a").record("legacy","fast",content)
        check("legacy native receipt",deliver("legacy"),"acknowledged")
        check("legacy data migration",migrate(db),True)
        check("migration idempotent",migrate(db),False)
        roles["retire_a"]=write_role("retire_a","eaief_audit_retention")
        db.execute("INSERT INTO eaief_audit.retention_policy VALUES ('sim_a','slow',3600),('sim_a','fast',5),('sim_b','fast',5)")
        db.execute("INSERT INTO eaief_audit.retention_scope VALUES ('retire_a','sim_a','fast'),('retire_a','sim_a','slow')")
        check("pre-migration event has no assumed date",source().read("legacy")["state"],"restricted")
        check("unbound original held",ops().dispose("sim_a","fast","legacy",old_digest)["state"],"unbound")
        cutoff=ops().bind_legacy("sim_a","fast","legacy",old_digest,start)
        check("same origin and policy retry",ops().bind_legacy("sim_a","fast","legacy",old_digest,start),cutoff)
        with connect("sim_a",roles["sim_a"][-1]) as ordinary:
            privileges=ordinary.execute("SELECT has_column_privilege(current_user,'eaief_audit.marker','body','SELECT'),has_column_privilege(current_user,'eaief_audit.marker','digest','SELECT')").fetchone()
        check("source retains digest access only on physical marker",list(privileges),[False,True])
        digest=port("sim_a").record("new","fast",content);deferred=port("sim_a").record("pending","fast",content)
        long_digest=port("sim_a").record("current","slow",content)
        port("sim_a").record("unbound","unbound",content);port("sim_a").record("json-null","slow",None)
        check("positive unchanged live payload",source().read("current")["payload"],content)
        check("explicit JSON null remains a retained payload",source().read("json-null")["state"],"retained")
        check("unconfigured source cannot disclose",source().read("unbound")["state"],"restricted")
        check("unknown record remains unknown",source().read("absent")["state"],"unknown")
        check("other ordinary source does not see event",AuditRetention(port("sim_b")).read("new")["state"],"unknown")
        check("current fast event",source().read("new")["state"],"retained")
        expiry=source().read("new")["expires_at"];pending_expiry=source().read("pending")["expires_at"]
        check("before deadline retains",ops().dispose("sim_a","fast","new",digest)["state"],"retained")
        check("current signed ack",deliver("new"),"acknowledged")
        check("before deadline even acknowledged retains",ops().dispose("sim_a","fast","new",digest)["state"],"retained")
        try:AuditRetention(port("sim_a")).dispose("sim_a","fast","new",digest)
        except PermissionError:low="refused"
        else:low="allowed"
        check("ordinary source cannot dispose",low,"refused")
        try:ops().dispose("sim_b","fast","new",digest)
        except Exception as e:other=getattr(e,"sqlstate",type(e).__name__)
        else:other="allowed"
        check("retention operator restricted to nominated source/tenant",other,"42501")
        check("different digest cannot dispose",ops().dispose("sim_a","fast","new","0"*64)["state"],"unknown")
        db.execute("UPDATE eaief_store.tenant_source SET active=false WHERE tenant='sim_a' AND source_key='slow'")
        check("revoked source cannot reopen",source().read("current")["state"],"unknown")
        db.execute("UPDATE eaief_store.tenant_source SET active=true WHERE tenant='sim_a' AND source_key='slow'")
        def snap(observer):
            return observer.execute("SELECT m.event_id,m.digest,m.body IS NULL,m.payload_expires_at,m.payload_deleted_at,o.state,o.receipt_signature FROM eaief_audit.marker m JOIN eaief_audit.outbox o USING(tenant,event_id) ORDER BY m.event_id").fetchall()
        samples["before_dump"]=snap(db)
        backup=out/"before-deletion.synthetic.pgdump"
        auth={**os.environ,"PGPASSWORD":db.info.password}
        def native(cmd,args):
            p=subprocess.run([pg/(cmd+".exe"),"-h","127.0.0.1","-p",str(db.info.port),"-U",db.info.user,*args],env=auth,capture_output=True,timeout=120)
            if p.returncode:raise RuntimeError(p.stderr.decode("utf8","replace"))
        native("pg_dump",["-Fc","--no-owner","-f",str(backup),"-d","postgres"])
        time.sleep(max(0,(max(expiry,pending_expiry,cutoff)-datetime.now(timezone.utc)).total_seconds())+.05)
        check("strict deadline hides payload before purge",source().read("new")["state"],"restricted")
        check("expired pending intent cannot be cleared",ops().dispose("sim_a","fast","pending",deferred)["state"],"awaiting_receipt")
        with connect("retire_a",roles["retire_a"][-1]) as control:
            control.execute("BEGIN")
            row=control.execute("SELECT disposition FROM eaief_audit.dispose_marker(%s,%s,%s,%s)",("sim_a","fast","new",digest)).fetchone()
            control.execute("ROLLBACK")
        check("rolled-back disposal reported inside its transaction",row[0],"deleted")
        physical=db.execute("SELECT body IS NOT NULL,payload_deleted_at IS NULL FROM eaief_audit.marker WHERE tenant='sim_a' AND event_id='new'").fetchone()
        check("rollback restores both native body and tombstone state before a retry",list(physical),[True,True])
        check("rollback cannot reopen expired material for ordinary source",source().read("new")["state"],"restricted")
        before=source().read("current")
        def retire(_):return ops().dispose("sim_a","fast","new",digest)
        with ThreadPoolExecutor(4) as pool:disposals=list(pool.map(retire,range(4)))
        check("four competing disposals have one stable timestamp and digest",len({(r["deleted_at"],r["digest"],r["state"]) for r in disposals}),1)
        check("all submitters observed deleted",disposals[0]["state"],"deleted")
        check("ordinary read reports deletion",source().read("new")["state"],"deleted")
        check("same event retry never reconstitutes",port("sim_a").record("new","fast",content),digest)
        check("no body after idempotent retry",source().read("new")["payload"],None)
        check("ack readback remains valid",deliver("new"),"acknowledged")
        check("old acknowledged row disposed using registered date",ops().dispose("sim_a","fast","legacy",old_digest)["state"],"deleted")
        check("outstanding independent receiver recovered",deliver("pending"),"acknowledged")
        check("after signed acknowledgement disposal enabled",ops().dispose("sim_a","fast","pending",deferred)["state"],"deleted")
        check("other deadline and payload unaffected",source().read("current"),before)
        samples["after_disposal"]=snap(db)
        db.execute("CREATE DATABASE audit_restore")
        native("pg_restore",["--no-owner","--exit-on-error","-d","audit_restore",str(backup)])
        with connect(db="audit_restore") as restored:
            samples["restored_before_sweep"]=snap(restored)
            check("historical backup carried the actual pre-disposal body",next(r[2] for r in samples["restored_before_sweep"] if r[0]=="new"),False)
            check("already migrated backup",migrate(restored),False)
            check("past deadline backup cannot disclose before compaction",source("audit_restore").read("new")["payload"],None)
            check("restored future date remains accessible",source("audit_restore").read("current")["payload"],content)
            check("restored cutoff",source("audit_restore").read("new")["expires_at"],expiry)
            check("restored pre-disposal event can be compacted",ops("audit_restore").dispose("sim_a","fast","new",digest)["state"],"deleted")
            check("restored delivery verified against same recipient",deliver("new","audit_restore"),"acknowledged")
            samples["restored_after_sweep"]=snap(restored)
            check("restored native body physically cleared",next(r[2] for r in samples["restored_after_sweep"] if r[0]=="new"),True)
        check("one receiver row per event across restore",sorted(e for t,e in receipts),["legacy","new","pending"])
    write=lambda path,value:path.write_text(json.dumps(value,ensure_ascii=False,indent=2,default=lambda x:x.isoformat()),"utf8")
    write(out/"checks.json",checks);write(out/"native.json",dict(observations=samples,source_capture=start,positive_digest=long_digest,legacy_digest=old_digest,
        dump_sha256=sha256(backup.read_bytes()).hexdigest(),receiver_key=key.public_key().public_bytes_raw().hex(),
        receipts=[dict(tenant=t,event_id=e,sig=sig.hex()) for (t,e),sig in sorted(receipts.items())]))

if __name__=="__main__":run(*map(Path,sys.argv[1:]))

