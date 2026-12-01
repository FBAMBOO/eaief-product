"""Exercise native local release, backup, restoration, knowledge withdrawal, and approved order paths."""
from contextlib import closing
from datetime import datetime, timezone
from hashlib import sha256
from http.server import BaseHTTPRequestHandler, HTTPServer
import json
import os
from pathlib import Path
import runpy
import secrets
import sqlite3
import sys
from tempfile import TemporaryDirectory
from threading import Thread
from time import monotonic_ns,time

ROOT=Path(__file__).resolve().parents[3]
sys.path[:0]=[str(ROOT/"ops/deploy"),str(ROOT/"tests/knowledge"),str(ROOT/"src"),str(ROOT)]


def deployment(work,inputs,pg,expect):
    from manager import Deployments,PROFILES,ROLES,digest,encode,initialize
    store=work/"m16.sqlite"
    initialize(store)
    tenant="synthetic-site"
    roles={r:secrets.token_urlsafe(24) for r in set(ROLES.values())}
    with closing(sqlite3.connect(store)) as db,db:
        for profile in PROFILES:
            db.execute("INSERT INTO live(tenant,profile) VALUES(?,?)",(tenant,profile))
            db.executemany("INSERT INTO authority VALUES(?,?,?,?,?,?,1)",
                           [(digest(t.encode()),tenant,profile,r,"sim-"+r,int(time())+1200) for r,t in roles.items()])
    received=[]
    class Receiver(BaseHTTPRequestHandler):
        def do_POST(self):
            if self.path!="/fixture":
                self.send_error(404); return
            received.append(json.loads(self.rfile.read(int(self.headers['Content-Length']))))
            self.send_response(204);self.end_headers()
        def log_message(self,*args):
            pass
    result={}
    with HTTPServer(("127.0.0.1",0),Receiver) as server:
        thread=Thread(target=server.serve_forever,daemon=True);thread.start()
        key=secrets.token_bytes(32)
        controller=Deployments(store,tenant,key,server.server_port)
        try:
            for profile,base in PROFILES.items():
                def call(verb,rev,payload=None,uid=None):
                    return controller.command(roles[ROLES[verb]],profile,verb,rev,uid or secrets.token_hex(8),payload)
                def promote(candidate,rev):
                    pin=digest(encode(candidate))
                    for verb in ("config_propose","config_validate","config_activate"):
                        r=call(verb,rev,candidate)
                        expect(profile+" "+verb+" candidate at "+str(rev),r["candidate_sha256"],pin)
                    return pin
                first=promote(dict(base),0)
                send=dict(label="canary",key_epoch=1,destination="sim-local")
                expect(profile+" signed local canary",call("fixture_send",1,send,"canary")["status"],"sent")
                expect(profile+" exact retry",call("fixture_send",1,send,"canary")["status"],"sent")
                snap=call("backup",1)["encrypted_snapshot_ref"]
                with closing(sqlite3.connect(store.as_uri()+"?mode=ro",uri=True)) as db:
                    blob=db.execute("SELECT blob FROM backups WHERE pin=?",(snap,)).fetchone()[0]
                expect(profile+" encrypted snapshot matches",digest(blob),snap)
                second=promote(dict(base,application_version="2",schema_version=2,key_epoch=2),1)
                last=promote(dict(base,key_epoch=2,rolls_back_revision=1),2)
                started=monotonic_ns()
                isolated=call("restore_isolated",3,snap)["isolation_ref"]
                expect(profile+" replays three revisions",call("verify_restore",3,isolated)["revision"],3)
                expect(profile+" verified copy activated",call("restore_enable_traffic",3,isolated)["activation_ref"],isolated)
                elapsed=(monotonic_ns()-started)/1e6
                after=Deployments(store,tenant,key,server.server_port).command(roles["auditor"],profile,"health",3,secrets.token_hex(8))
                expect(profile+" refreshed controller health",after["candidate_sha256"],last)
                seen=[r for r in received if r["profile"]==profile]
                expect(profile+" one observed recipient effect after recovery",[(r["revision"],r["label"]) for r in seen],[(1,"canary")])
                result[profile]=dict(revision_pins=[first,second,last],backup=snap,restore_ms=elapsed,receiver=seen)
        finally:
            server.shutdown();thread.join()
    return result


def knowledge(work,inputs,pg,expect):
    from authority_fixture import NativeKnowledge,SCOPE
    from eaief.knowledge.invalidation import KnowledgeConsumers,initialize_projection
    import rfc8785
    origin=NativeKnowledge(work)
    consumers={name:work/(name+".sqlite") for name in ["search","report","context","workbench","cache","agent","workflow","historian"]}
    for name,path in consumers.items():initialize_projection(name,path)
    tenant="tenant-A";key="published-hours"
    def service(role):return origin.service(inputs,role,tenant)
    with closing(sqlite3.connect(origin.auth)) as db,db:
        db.executescript((ROOT/"src/eaief/knowledge/invalidation/retention.sql").read_text("utf8"))
        for op in ("hold","inspect","release"):
            db.execute("INSERT INTO retention_order VALUES(?,?,?,?,?,?,?,?,?,1)",
                       (tenant,key,1,rfc8785.dumps(SCOPE),"custodian",op,"SIM/"+op,1,25))
    desc,raw,verified,approved=origin.content(tenant,key,1,epoch=1)
    service("author").feedback(desc,raw)
    for i,(actor,phase,proof) in enumerate((("verifier","verified",verified),("business_approver","accepted",approved),("publisher","active",None)),2):
        service(actor).transition(key,1,i,phase,proof_ref=proof)
    reader=KnowledgeConsumers(service("reader"),consumers)
    security=KnowledgeConsumers(service("security"),consumers)
    custody=KnowledgeConsumers(service("custodian"),consumers)
    for name in consumers:
        reader.cache(name,key,1,SCOPE)
        expect(name+" approved content hash",sha256(reader.read(name,key,1,SCOPE)).hexdigest(),sha256(raw).hexdigest())
    custody.hold(key,1,SCOPE,order_ref="SIM/hold",reason="synthetic retention")
    started=monotonic_ns()
    service("security").transition(key,1,5,"revoked",reason="synthetic source correction")
    rows=security.invalidate(key,1)
    timings={n:(int(r["observed_monotonic_ns"])-started)/1e6 for n,r in rows.items()}
    for name,path in consumers.items():
        expect(name+" original clear receipt",rows[name]["status"],"cleared")
        with closing(sqlite3.connect(path.as_uri()+"?mode=ro",uri=True)) as db:
            count=db.execute("SELECT count(*) FROM projection WHERE tenant=? AND knowledge_id=?",(tenant,key)).fetchone()[0]
        expect(name+" independent projection after withdrawal",count,0)
    retained=custody.inspect_hold(key,1,SCOPE,order_ref="SIM/inspect")
    expect("legal hold independently returns the retained original",sha256(retained).hexdigest(),sha256(raw).hexdigest())
    custody.release_hold(key,1,SCOPE,order_ref="SIM/release",reason="synthetic retention period ended")
    with closing(sqlite3.connect(origin.state.as_uri()+"?mode=ro",uri=True)) as db:
        purged=db.execute("SELECT body IS NULL FROM documents WHERE tenant=? AND knowledge_id=? AND revision=1",(tenant,key)).fetchone()[0]
    expect("native retired body is purged",purged,1)
    return dict(receipts=rows,clear_ms=timings,publication_sha256=sha256(raw).hexdigest(),scope=list(SCOPE))


def host(work,inputs,pg,expect):
    from adapters.agent.reference.demo import demo
    from adapters.agent.reference.http import serve
    from adapters.agent.reference.sdk import HostClient
    with demo(inputs,pg,work) as env,serve(env["host"]) as transport:
        clients={a:HostClient(transport["port"],t) for a,t in env["tokens"].items()}
        read=clients["agent-two"].request("resume_task",dict(generation=1,fields=["checkpoint_revision"]))
        expect("receiver reads current checkpoint",read["body"]["projection"],{"checkpoint_revision":env["state"]["revision"]})
        args=dict(generation=1,fields=["checkpoint_revision"],recipient="agent-two",key="normal-cooperation")
        sent=clients["agent-one"].request("handoff_task",args)
        expect("normal handoff",sent["body"]["status"],"sent")
        repeated=clients["agent-one"].request("handoff_task",args)
        with closing(sqlite3.connect(env["sink"]["sink"].resolve().as_uri()+"?mode=ro",uri=True)) as db:
            records=[dict(body=json.loads(b),peer_sha256=k) for b,k in db.execute("SELECT bytes,peer FROM receive ORDER BY id")]
        expect("original receiver has one physical delivery after repeat",len(records),1)
        expect("recipient sees only authorized handoff fields",sorted(records[0]["body"]),["approved_value","delivery_id"])
        expect("receiver records authenticated peer",len(records[0]["peer_sha256"]),64)
        return dict(receiver=records,repeat_status=repeated["body"].get("status"),checkpoint=read["body"]["projection"])


def action(work,inputs,pg,expect):
    integration=ROOT/"integrations/20261126/W12-T09"
    sys.path[:0]=[str(integration),str(ROOT/"tests/system")]
    from runtime import load_product
    with load_product(integration/"build-003/manifest.json") as tree:
        path=tree/"tests/system/acceptance/action_cases.py"
        path.parent.mkdir(parents=True,exist_ok=True)
        path.write_bytes((ROOT/"integrations/20261126/W12-A12/action_support.py").read_bytes())
        support=runpy.run_path(str(path))
        audit=support["Observations"]("LOCAL-SIM",work/"logs",{})
        with audit.fixture(inputs,pg,"authorized-order") as f:
            q,v,proof=support["provision_order"](f,"local-rehearsal-order","local-rehearsal-intent")
            def witness():
                with f["witness"]() as db:
                    observer=db.execute("SELECT current_user,current_setting('transaction_read_only')").fetchone()
                    status=db.execute("SELECT value,revision FROM eaief_exec.targets WHERE tenant=%s AND id=%s",(q["tenant"],q["target"])).fetchone()
                    effects=db.execute("SELECT operation,before_value,after_value,revision FROM eaief_exec.receipts WHERE tenant=%s AND id=%s",(q["tenant"],q["target"])).fetchall()
                return dict(observer=list(observer),state=list(status),effects=[list(e) for e in effects])
            before=witness();client=f["client"]()
            expect("actual approved source initially unchanged",before["state"],[0,7])
            expect("accepted ordinary request",client.submit(q,v,proof),"accepted")
            expect("independent source has one effect",witness()["effects"],[["set_quantity",0,7,8]])
            expect("new client readback",f["client"]().readback(q["tenant"],q["intent"])["state"],"verified")
            expect("exact replay returns recorded effect",client.submit(q,v,proof),"verified")
            after=witness()
            expect("repeat preserves one actual effect",after["effects"],[["set_quantity",0,7,8]])
            expect("fresh observer is read-only",after["observer"],["m11_observe","on"])
            return dict(before=before,after=after,cluster=audit.isolation["authorized-order"]["source_system_id"])


def run(name,inputs,pg,out):
    out.mkdir(exist_ok=False,parents=True)
    checks=[]
    def expect(label,actual,expected):
        row=dict(check=label,actual=actual,expected=expected,passed=actual==expected);checks.append(row)
        if not row["passed"]:raise AssertionError(row)
    with TemporaryDirectory(prefix="eaief-integrated-sim-",ignore_cleanup_errors=True) as tmp:
        detail={"deploy":deployment,"knowledge":knowledge,"action":action,"host":host}[name](Path(tmp),inputs,pg,expect)
    for filename,value in (("observations.json",detail),("checks.json",checks)):
        (out/filename).write_text(json.dumps(value,ensure_ascii=False,indent=2),"utf8")
    print(name,len(checks))


if __name__=="__main__":
    run(sys.argv[1],*(Path(v).resolve() for v in sys.argv[2:]))
