"""Exercise the product pool against an isolated PG authority and a separate, restored receiver database."""
from concurrent.futures import ThreadPoolExecutor
from contextlib import ExitStack, closing
from datetime import datetime, timezone
from hashlib import sha256
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import os
from pathlib import Path
import secrets
import sqlite3
import sys
from threading import Event, Thread
from time import monotonic, sleep

import psycopg
from psycopg import sql

root=Path(__file__).resolve().parents[2]
sys.path.insert(0,str(root/"src"))
from eaief.security import BoundaryPool
from eaief.storage import LocalTenantStore


def run(inputs, pg, out):
    sys.path.insert(0,str(inputs/"E1/labs/service/code"))
    from pg_local import isolated_pg
    os.environ["PATH"]=str(pg)+os.pathsep+os.environ["PATH"]
    out.mkdir(parents=True,exist_ok=False)
    target=out/"receiver.sqlite"
    source_body="SYNTHETIC-PRIVATE-SOURCE-TEXT"
    with closing(sqlite3.connect(target)) as db:
        db.execute("CREATE TABLE delivery(trace PRIMARY KEY,payload)")
    stopped,release=Event(),Event()
    receiver_mode={"fault":""}
    class Receiver(BaseHTTPRequestHandler):
        def log_message(self,*args):
            pass
        def do_POST(self):
            data=self.rfile.read(int(self.headers["Content-Length"]))
            document=json.loads(data)
            if self.path!="/observation" or set(document)!={"trace","revision","public_id"}:
                self.send_error(400);return
            with closing(sqlite3.connect(target)) as dest,dest:
                dest.execute("INSERT INTO delivery VALUES(?,?)",(document["trace"],data.decode()))
            if receiver_mode["fault"]=="lost":
                self.close_connection=True;return
            if receiver_mode["fault"]=="hold":
                stopped.set()
                if not release.wait(10):return
            reply=sha256(data).hexdigest().encode()
            self.send_response(200);self.send_header("Content-Length",str(len(reply)));self.end_headers();self.wfile.write(reply)
    server=ThreadingHTTPServer(("127.0.0.1",0),Receiver)
    thread=Thread(target=server.serve_forever,daemon=True);thread.start()
    checks=[]
    def check(label,expected,actual):
        checks.append(dict(case=label,expected=expected,actual=actual))
        if expected!=actual:raise AssertionError((label,expected,actual))
    try:
        with isolated_pg(pg) as connect,connect() as admin,ExitStack() as owned:
            for migration in ("storage/001_tenant_revision.sql","security/001_boundary.sql"):
                admin.execute((root/"src/eaief"/migration).read_text(encoding="utf8"))
            pools,logins={},{}
            for tenant in ("tenant_a","tenant_b"):
                password=secrets.token_urlsafe(24);logins[tenant]=password
                admin.execute(sql.SQL("CREATE ROLE {} LOGIN PASSWORD {} IN ROLE eaief_store_client").format(sql.Identifier(tenant),sql.Literal(password)))
                admin.execute("INSERT INTO eaief_store.tenant_source VALUES(%s,'local',true)",(tenant,))
                credentials=dict(port=admin.info.port,database="postgres",login=tenant,password=password)
                with LocalTenantStore(**credentials) as store:
                    store.commit("same",2,"local",dict(public_id=tenant.upper(),body=source_body+"-"+tenant))
                for phase in ("source","egress"):
                    admin.execute("""INSERT INTO eaief_security.permit VALUES(%s,%s,'local','same',2,1,
                                   'review',ARRAY['public_id','revision'],true,clock_timestamp()+interval '1 hour')""",(tenant,phase))
                pools[tenant]=owned.enter_context(BoundaryPool(**credentials,receiver_port=server.server_port))
            def call(who,trace,**update):
                request=dict(tenant=who,source_key="local",item_id="same",revision=2,epoch=1,purpose="review",fields=["public_id","revision"])
                request.update(update)
                return pools[who].deliver(trace,**request)
            def outcomes():
                with closing(sqlite3.connect(target)) as witness:
                    return [json.loads(x[0]) for x in witness.execute("SELECT payload FROM delivery ORDER BY trace")]
            check("four boundary relations force RLS", [('decision',True,True),('intent',True,True),('permit',True,True),('replay',True,True)],
                  admin.execute("SELECT relname,relrowsecurity,relforcerowsecurity FROM pg_class WHERE relnamespace='eaief_security'::regnamespace AND relkind='r' ORDER BY relname").fetchall())
            for who in pools:
                with connect(who,logins[who]) as low:
                    check("source role "+who,(False,False,False),low.execute("SELECT rolsuper,rolbypassrls,rolcreaterole FROM pg_roles WHERE rolname=session_user").fetchone())
                    check("raw source public id "+who,[(who,who.upper())],low.execute("SELECT tenant,payload->>'public_id' FROM eaief_store.item_revision").fetchall())
                    check("read only own two permits "+who,[(who,2)],low.execute("SELECT tenant,count(*) FROM eaief_security.permit GROUP BY tenant").fetchall())
                    try:
                        with low.transaction():
                            low.execute("UPDATE eaief_security.permit SET enabled=false")
                    except psycopg.errors.InsufficientPrivilege:
                        check("ordinary session cannot issue permits "+who,True,True)
                    else:raise AssertionError("source principal modified its policy")
                check("source and egress allowed "+who,"sent",call(who,"same-trace"))
                check("deduplicates original request "+who,"sent",call(who,"same-trace"))
                check("rejects changed binding "+who,"conflict",call(who,"same-trace",purpose="different"))
                for name,change in (("other-tenant",{"tenant":"tenant_b" if who=="tenant_a" else "tenant_a"}),
                                    ("purpose",{"purpose":"analytics"}),("private-field",{"fields":["public_id","body"]}),
                                    ("old-revision",{"revision":1}),("unknown-resource",{"item_id":"factory"}),
                                    ("wrong-source",{"source_key":"other"}),("bool",{"epoch":True}),("float",{"epoch":1.0}),
                                    ("missing-field",{"fields":[]}),("sensitive-correlation",{"purpose":source_body})):
                    before=outcomes()
                    check(who+"/"+name,"deny",call(who,source_body if name=="sensitive-correlation" else name,**change))
                    check(who+"/"+name+"/independent-no-send",before,outcomes())
            check("two distinct tenants despite same trace",["TENANT_A","TENANT_B"],sorted(row["public_id"] for row in outcomes()))
            invalid_count=admin.execute("SELECT count(*) FROM eaief_security.intent").fetchone()[0]
            before=outcomes()
            for trace in ("",True,source_body*20):
                check("anonymous invalid correlation "+type(trace).__name__,"deny",call("tenant_a",trace))
            check("anonymous redacted denials have committed intents",invalid_count+3,
                  admin.execute("SELECT count(*) FROM eaief_security.intent").fetchone()[0])
            check("invalid identifiers never reach the receiver",before,outcomes())
            # One persistent connection for each identity. A DB error rolls back without changing its assigned actor.
            with pools["tenant_a"]._session() as db:
                original_pid=db.execute("SELECT pg_backend_pid()").fetchone()[0]
            try:
                with pools["tenant_a"]._session() as db:
                    db.execute("SELECT 1/0")
            except psycopg.errors.DivisionByZero:pass
            with pools["tenant_a"]._session() as db:
                check("pooled source role after rollback",("tenant_a",original_pid),db.execute("SELECT session_user,pg_backend_pid()").fetchone())
                check("no tenant_b audit in reused pool",0,db.execute("SELECT count(*) FROM eaief_security.intent WHERE tenant='tenant_b'").fetchone()[0])
            new_password=secrets.token_urlsafe(24)
            admin.execute(sql.SQL("ALTER ROLE tenant_a PASSWORD {}").format(sql.Literal(new_password)))
            try:
                pools["tenant_a"].rotate_password(logins["tenant_a"])
            except psycopg.OperationalError:
                check("old password cannot authenticate a fresh session",True,True)
            else:raise AssertionError("old password authenticated")
            check("failed renewal retired previous physical session","untrusted_role",call("tenant_a","not-renewed"))
            pools["tenant_a"].rotate_password(new_password)
            with pools["tenant_a"]._session() as db:
                current_login,new_pid=db.execute("SELECT session_user,pg_backend_pid()").fetchone()
            check("reauthenticated with same subject on a new backend",("tenant_a",True),(current_login,new_pid!=original_pid))
            # Keep the first admissible send in flight. The independent policy writer must wait for release of the shared row.
            receiver_mode["fault"]="hold"
            with ThreadPoolExecutor(max_workers=2) as jobs:
                sent=jobs.submit(call,"tenant_a","race")
                if not stopped.wait(4):raise AssertionError("sink did not receive the race request")
                def revoke():
                    with connect() as writer:
                        writer.execute("SET application_name='eaief-w02-source-rotation'")
                        writer.execute("UPDATE eaief_security.permit SET enabled=false,epoch=2 WHERE tenant='tenant_a' AND boundary='egress'")
                revoked=jobs.submit(revoke)
                deadline=monotonic()+2
                while not admin.execute("SELECT EXISTS(SELECT 1 FROM pg_stat_activity WHERE application_name='eaief-w02-source-rotation' AND wait_event_type='Lock')").fetchone()[0]:
                    if monotonic()>deadline:raise AssertionError("no wait on source permit row")
                    sleep(.01)
                release.set();check("inflight precedes revocation","sent",sent.result());revoked.result()
            receiver_mode["fault"]=""
            check("old epoch rejected after rotation","deny",call("tenant_a","old-epoch"))
            check("revoked egress rejects current number","deny",call("tenant_a","new-epoch",epoch=2))
            admin.execute("UPDATE eaief_security.permit SET epoch=2,enabled=true WHERE tenant='tenant_a'")
            check("renewed grants both required","sent",call("tenant_a","renewed",epoch=2))
            admin.execute("UPDATE eaief_security.permit SET expires_at=clock_timestamp() WHERE tenant='tenant_a' AND boundary='source'")
            check("expired source is denied","deny",call("tenant_a","expired",epoch=2))
            check("other identity unaffected","sent",call("tenant_b","unaffected"))
            receiver_mode["fault"]="lost"
            check("lost receipt remains unknown","unknown",call("tenant_b","lost"))
            first=len(outcomes())
            check("ambiguous outcome not automatically retried","unknown",call("tenant_b","lost"))
            check("one real send after ambiguous reply",first,len(outcomes()))
            receiver_mode["fault"]=""
            admin.execute("ALTER TABLE eaief_security.intent RENAME TO disconnected_intent")
            check("audit unavailable refuses delivery","audit_unavailable",call("tenant_b","outage"))
            check("outage independent effect count",first,len(outcomes()))
            admin.execute("ALTER TABLE eaief_security.disconnected_intent RENAME TO intent")
            with connect() as witness:
                def records(table):
                    cur=witness.execute("SELECT * FROM eaief_security."+table+" ORDER BY tenant,trace,recorded_at")
                    return [dict(zip([c.name for c in cur.description],row)) for row in cur]
                audit={table:records(table) for table in ("intent","decision","replay")}
                source=witness.execute("SELECT tenant,source_key,item_id,revision,payload->>'public_id' FROM eaief_store.item_revision ORDER BY tenant").fetchall()
            check("each durable intent has three boundary records",len(audit["intent"])*3,len(audit["decision"]))
            check("duplicate and conflict audit count",5,len(audit["replay"]))
            check("no raw sensitive source or requested purpose in any audit",False,source_body in json.dumps(audit,default=str))
            with closing(sqlite3.connect(target)) as orig,closing(sqlite3.connect(out/"restored.sqlite")) as restored:
                orig.backup(restored)
                restored_rows=[json.loads(r[0]) for r in restored.execute("SELECT payload FROM delivery ORDER BY trace")]
            check("restored receiver matches independent source projections",outcomes(),restored_rows)
            check("receiver includes only public fields",True,all(set(r)=={"trace","revision","public_id"} for r in restored_rows))
            check("no raw sensitive text in independent receiver",False,source_body in json.dumps(restored_rows))
            for name,data in (("audit.json",audit),("source.json",source),("checks.json",checks)):
                (out/name).write_text(json.dumps(data,indent=2,default=str),encoding="utf8")
    finally:
        release.set();server.shutdown();server.server_close();thread.join()
    def pin(path):return sha256(path.read_bytes()).hexdigest()
    files=[root/"src/eaief/security/__init__.py",root/"src/eaief/security/001_boundary.sql",Path(__file__).resolve()]
    manifest=dict(node_id="W02-T03",producer_id="Codex /root/core",reviewed_at=datetime.now(timezone.utc).isoformat(),
                  scope="Local PostgreSQL 16.16 two trusted fixture logins and a pinned loopback HTTP recipient; public_id and revision only.",
                  checks=len(checks),observed_deliveries=len(restored_rows),components={p.relative_to(root).as_posix():pin(p) for p in files},
                  evidence={p.name:pin(p) for p in sorted(out.iterdir())},limits="No enterprise identity provider, remote receiver, distributed restoration or site qualification.")
    (out/"manifest.json").write_text(json.dumps(manifest,indent=2)+"\n",encoding="utf8")
    print(len(checks),"assertions;",len(restored_rows),"independent deliveries")


if __name__=="__main__":
    run(*(Path(v).resolve() for v in sys.argv[1:]))
