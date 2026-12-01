"""Exercise two identity-bound local pools, rotating grants, redacted logs and a restored sink."""
from contextlib import ExitStack, closing
from datetime import datetime, timezone
import hashlib
from http.client import HTTPConnection
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import os
from pathlib import Path
import secrets
import sqlite3
import sys
from threading import Thread
from time import perf_counter_ns

import psycopg
from psycopg import sql

root = Path(__file__).resolve().parents[2]
inputs, pg, out = [Path(v).resolve() for v in sys.argv[1:]]
sys.path[:0] = [str(root/"src"),str(inputs/"E1/labs/service/code")]
from eaief.storage import LocalTenantStore
from pg_local import isolated_pg

out.mkdir(parents=True,exist_ok=False)
os.environ["PATH"] = str(pg) + os.pathsep + os.environ["PATH"]
dest = out/"synthetic-sink.sqlite"
with sqlite3.connect(dest) as db:
    db.execute("CREATE TABLE delivery(trace text primary key, payload text not null CHECK(json_valid(payload)))")


class LocalSink(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def do_POST(self):
        value=json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        assert set(value)=={"trace","public_id","revision"} and self.path=="/observation"
        with sqlite3.connect(dest) as recorder:
            recorder.execute("INSERT INTO delivery VALUES(?,?)",(value["trace"],json.dumps(value,sort_keys=True)))
        self.send_response(204)
        self.end_headers()


rows=[]
role_grants={"tenant_a":("source-a","A"),"tenant_b":("source-b","B")}
marker="SYNTHETIC-CONTENT-MUST-STAY-AT-SOURCE"
service=ThreadingHTTPServer(("127.0.0.1",0),LocalSink)
thread=Thread(target=service.serve_forever);thread.start()
try:
    with isolated_pg(pg) as connect,connect() as admin,ExitStack() as stack:
        migration=root/"src/eaief/storage/001_tenant_revision.sql"
        admin.execute(migration.read_text("utf8"))
        admin.execute("CREATE TABLE intent(trace text primary key, subject name, phase text, tenant name, epoch int, elapsed_ns bigint)")
        pools={}; secrets_by_role={}
        for role, (src,label) in role_grants.items():
            pwd=secrets.token_urlsafe(20);secrets_by_role[role]=pwd
            admin.execute(sql.SQL("CREATE ROLE {} LOGIN NOSUPERUSER NOBYPASSRLS PASSWORD {} IN ROLE eaief_store_client").format(
                sql.Identifier(role),sql.Literal(pwd)))
            admin.execute("INSERT INTO eaief_store.tenant_source VALUES(%s,%s,true)",(role,src))
            pools[role]=stack.enter_context(LocalTenantStore(port=admin.info.port,database="postgres",login=role,password=pwd))
            pools[role].commit("same",1,src,{"public_id":label,"body":marker+"-"+label})
        epoch={"tenant_a":1,"tenant_b":1}; grants={"tenant_a":True,"tenant_b":True}
        def submit(identifier, who, tenant, presented, purpose, *, lose_reply=False):
            begin=perf_counter_ns()
            typed=type(presented) is int and presented > 0
            permitted=typed and who in pools and who==tenant and presented==epoch[who] and purpose=="review" and grants[who]
            value=pools[who].read("same",1) if permitted else None
            phase="unknown" if value else "denied"
            try:
                first=admin.execute("INSERT INTO intent VALUES(%s,%s,%s,%s,%s,%s) ON CONFLICT DO NOTHING RETURNING trace",
                                    (identifier,who,phase,tenant,presented if typed else None,perf_counter_ns()-begin)).fetchone()
            except psycopg.Error:
                return "audit_unavailable"
            if not first:
                # An old or partially observed attempt cannot create a new send.
                return "existing"
            if value:
                with closing(HTTPConnection("127.0.0.1",service.server_port,timeout=3)) as conn:
                    wire={"trace":identifier,"public_id":value[1]["public_id"],"revision":1}
                    conn.request("POST","/observation",json.dumps(wire)); resp=conn.getresponse();assert resp.status==204;resp.read()
                if lose_reply:
                    return "unknown"
                with sqlite3.connect(dest) as witness:
                    actual=witness.execute("SELECT payload FROM delivery WHERE trace=?",(identifier,)).fetchone()
                if actual and json.loads(actual[0])==wire:
                    admin.execute("UPDATE intent SET phase='sent',elapsed_ns=%s WHERE trace=%s AND phase='unknown'",
                                 (perf_counter_ns()-begin,identifier))
                    return "sent"
            return phase
        def probe(identifier, who, tenant, expected, presented=1, purpose="review", *, lose_reply=False):
            begin=perf_counter_ns()
            phase=submit(identifier,who,tenant,presented,purpose,lose_reply=lose_reply)
            with connect() as witness, sqlite3.connect(dest) as sink:
                log=witness.execute("SELECT trace,subject,phase,tenant,epoch FROM intent WHERE trace=%s",(identifier,)).fetchone()
                delivery=sink.execute("SELECT payload FROM delivery WHERE trace=?",(identifier,)).fetchall()
                received=[json.loads(v[0]) for v in delivery]
            actual=received[0]["public_id"] if received else None
            assert actual==expected and phase==("unknown" if lose_reply else "sent" if expected else "denied")
            assert log==(identifier,who,phase,tenant,presented if type(presented) is int else None)
            rows.append(dict(trace=identifier,actual=actual,expected=expected,observed_sink=received,
                             independent_intent=log,elapsed_ns=perf_counter_ns()-begin))
        for i in range(6):
            probe("a-"+str(i),"tenant_a","tenant_a","A")
            probe("b-"+str(i),"tenant_b","tenant_b","B")
            probe("a-cross-"+str(i),"tenant_a","tenant_b",None)
            probe("b-cross-"+str(i),"tenant_b","tenant_a",None)
        probe("bad-purpose","tenant_a","tenant_a",None,purpose="another")
        probe("bool-epoch","tenant_a","tenant_a",None,presented=True)
        probe("string-epoch","tenant_a","tenant_a",None,presented="1")
        admin.execute("ALTER TABLE intent RENAME TO disconnected_intent")
        assert submit("audit-outage","tenant_a","tenant_a",1,"review")=="audit_unavailable"
        with sqlite3.connect(dest) as witness:
            assert witness.execute("SELECT count(*) FROM delivery WHERE trace='audit-outage'").fetchone()==(0,)
        admin.execute("ALTER TABLE disconnected_intent RENAME TO intent")
        probe("ambiguous-reply","tenant_b","tenant_b","B",lose_reply=True)
        assert submit("ambiguous-reply","tenant_b","tenant_b",1,"review")=="existing"
        assert admin.execute("SELECT phase FROM intent WHERE trace='ambiguous-reply'").fetchone()==("unknown",)
        # A separate low-privilege database client examines the actual source ACL and pool state.
        for who in role_grants:
            with connect(who,secrets_by_role[who]) as low:
                privileges=low.execute("SELECT rolsuper,rolbypassrls FROM pg_roles WHERE rolname=current_user").fetchone()
                assert privileges==(False,False)
                assert low.execute("SELECT count(*) FROM eaief_store.item_revision WHERE tenant<>session_user").fetchone()==(0,)
                try:
                    with low.transaction():
                        low.execute("INSERT INTO eaief_store.item_revision(item_id,revision,source_key,payload) VALUES('rollback',1,%s,'{}')",
                                    (role_grants[who][0],))
                        raise LookupError("synthetic rollback")
                except LookupError:
                    pass
                assert low.execute("SELECT count(*) FROM eaief_store.item_revision WHERE item_id='rollback'").fetchone()==(0,)
        epoch["tenant_a"]=2
        admin.execute("UPDATE eaief_store.tenant_source SET active=false WHERE tenant='tenant_a'")
        probe("rotated-stale","tenant_a","tenant_a",None)
        probe("current-epoch-revoked-source","tenant_a","tenant_a",None,presented=2)
        probe("unaffected-principal","tenant_b","tenant_b","B")
        with sqlite3.connect(dest) as original, sqlite3.connect(out/"restored-sink.sqlite") as restored:
            original.backup(restored)
            dump=restored.execute("SELECT trace,payload FROM delivery ORDER BY trace").fetchall()
            assert dump==original.execute("SELECT trace,payload FROM delivery ORDER BY trace").fetchall()
        with connect() as observer:
            log=observer.execute("SELECT * FROM intent ORDER BY trace").fetchall()
            source=observer.execute("SELECT tenant,source_key,item_id,revision FROM eaief_store.item_revision ORDER BY tenant").fetchall()
            assert len(log)==len(rows) and len(source)==2 and len(dump)==sum(r["expected"] is not None for r in rows)
            assert marker not in json.dumps([log,dump,rows])
finally:
    service.shutdown();service.server_close();thread.join()
raw=b"".join((json.dumps(v)+"\n").encode() for v in rows)
(out/"observations.jsonl").write_bytes(raw)
manifest=dict(node="X-SCOPE-W02-T03",producer="Codex /root/core",at=datetime.now(timezone.utc).isoformat(),
              scope="Two low-privilege authenticated local PostgreSQL tenant pools and one explicit redacted HTTP sink projection",
              checks=len(rows),denied=sum(r["expected"] is None for r in rows),delivered=sum(r["expected"] is not None for r in rows),
              four_witnesses=["forced source RLS and grant state","separate HTTP receiver database","durable intent reader","fresh restored sink"],
              observed_source_keys=source,source_and_intent_rollbacks=True,unlogged_marker_count=0,
              candidate_files={f.relative_to(root).as_posix():hashlib.sha256(f.read_bytes()).hexdigest() for f in
                               (Path(__file__).resolve(),root/"src/eaief/storage/__init__.py",migration)},
              evidence={f.name:hashlib.sha256(f.read_bytes()).hexdigest() for f in out.iterdir()},
              hard_faults={"audit_unavailable_deliveries":0,"unknown_reply_remains":"unknown","blind_resend":0},
              exclusions="No enterprise credential rotation, multi-region recovery or organizational audit service.",
              fallback="Revoke the source grant; a healthy independent principal can continue. Each run creates a disposable cluster.",
              alternative="Direct separate low-privilege query per tenant verifies native RLS independently of pooled application reads.",
              resources="Local PG16.16, 2 persistent client logins, local HTTP receiver and file snapshots; no external charges.")
(out/"manifest.json").write_text(json.dumps(manifest,indent=2)+"\n",encoding="utf8")
print(json.dumps(dict(checks=len(rows),denied=manifest["denied"])))
