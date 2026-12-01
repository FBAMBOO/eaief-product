"""Run the approved short-marker workflow with real worker restarts and an independent SQLite sink."""
from contextlib import closing
from datetime import datetime, timezone
import hashlib
import json
import os
from pathlib import Path
import secrets
import sqlite3
import subprocess
import sys

from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
import psycopg
from psycopg import sql
from psycopg.types.json import Jsonb
import rfc8785

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0,str(ROOT/"src"))
from eaief.audit import AuditPort
from eaief.workflow import ShortWorkflow


class Sink:
    def __init__(self,path,key,fault=""):
        self.path,self.key,self.fault=path,key,fault
    def lookup(self,tenant,event):
        with closing(sqlite3.connect(self.path)) as db:
            row=db.execute("SELECT receipt FROM effects WHERE tenant=? AND event=?",(tenant,event)).fetchone()
        return row[0] if row else None
    def put(self,proof):
        with closing(sqlite3.connect(self.path)) as db,db:
            db.execute("INSERT OR IGNORE INTO effects VALUES(?,?,?,?)",
                       (proof["tenant"],proof["event_id"],proof["digest"],self.key.sign(rfc8785.dumps(proof))))
        if self.fault=="after-sink":
            os._exit(52)


def worker(req):
    key=Ed25519PrivateKey.from_private_bytes(bytes.fromhex(req["fixture_key"]))
    if req.get("delivery"):
        port=AuditPort(*req["connection"],receipt_key=key.public_key(),receiver=Sink(req["sink"],key,req.get("fault","")))
        result=port.deliver(req["delivery"])
    else:
        if req.get("fault")=="before":
            os._exit(50)
        flow=ShortWorkflow(AuditPort(*req["connection"]),"source",key.public_key())
        if req["command"]["action"]=="read_checkpoint":
            result=flow.resume(req["command"]["task_id"],req["command"]["gate_revision"])
        else:
            result=flow.apply(**req["command"])
        if req.get("fault")=="after":
            os._exit(51)
    print(json.dumps(result))


def run(inputs,pg,out):
    sys.path.insert(0,str(inputs/"E1/labs/service/code"))
    from pg_local import isolated_pg
    os.environ["PATH"]=str(pg)+os.pathsep+os.environ["PATH"]
    out.mkdir(parents=True,exist_ok=False)
    sink=out/"independent-effects.sqlite"
    with closing(sqlite3.connect(sink)) as db:
        db.execute("CREATE TABLE effects(tenant,event,digest,receipt,PRIMARY KEY(tenant,event))")
    key=Ed25519PrivateKey.generate()
    observations=[]
    def observe(name,actual,expected):
        observations.append(dict(case=name,expected=expected,actual=actual))
        if expected!=actual: raise AssertionError((name,actual,expected))
    with isolated_pg(pg) as connect,connect() as admin:
        for migration in ("storage/001_tenant_revision.sql","audit/001_transactional_events.sql","workflow/001_short_task.sql"):
            admin.execute((ROOT/"src/eaief"/migration).read_text(encoding="utf8"))
        roles={}
        for role,group in (("wf_a","eaief_store_client"),("wf_b","eaief_store_client"),("wf_dispatch","eaief_audit_dispatch")):
            secret=secrets.token_urlsafe(24)
            admin.execute(sql.SQL("CREATE ROLE {} LOGIN PASSWORD {} IN ROLE {}").format(sql.Identifier(role),sql.Literal(secret),sql.Identifier(group)))
            roles[role]=[admin.info.port,"postgres",role,secret]
        admin.execute("INSERT INTO eaief_store.tenant_source VALUES ('wf_a','source',true),('wf_b','source',true)")
        admin.execute("INSERT INTO eaief_audit.worker_tenant VALUES ('wf_dispatch','wf_a')")
        gate=dict(task_id="case",task_revision=7,step_id="one",plan_sha256="f"*64,budget=1,
                  permit=True,dependencies_valid=True,scope="local-short-marker")
        def grant(version,payload):
            admin.execute("INSERT INTO eaief_workflow.permit VALUES('wf_a','case','source',%s,%s)",(version,Jsonb(payload)))
        grant(1,gate)
        def child(role,payload):
            args=dict(payload,connection=roles[role],fixture_key=key.private_bytes_raw().hex(),sink=str(sink))
            proc=subprocess.run([sys.executable,"-B",str(Path(__file__).resolve()),"--worker"],input=json.dumps(args).encode(),
                                capture_output=True,timeout=25)
            return proc.returncode, json.loads(proc.stdout) if proc.returncode==0 else None
        def cmd(action,rev,fence,command=None,gate_rev=1):
            return dict(task_id="case",command_id=command or action,action=action,revision=rev,fence=fence,gate_revision=gate_rev)
        def invoke(request,role="wf_a",fault="",expected=0):
            code,state=child(role,dict(command=request,fault=fault))
            observe(request['command_id']+"/"+role+"/"+fault,code,expected)
            return state
        def counts():
            with connect() as witness:
                return list(witness.execute("SELECT (SELECT count(*) FROM eaief_workflow.checkpoint),"
                         "(SELECT count(*) FROM eaief_audit.marker),(SELECT count(*) FROM eaief_audit.outbox)").fetchone())
        first=cmd("create",0,0)
        invoke(first,fault="before",expected=50);observe("precommit death",counts(),[0,0,0])
        invoke(first,fault="after",expected=51);observe("postcommit death",counts(),[1,1,1])
        state=invoke(first);observe("same-command checkpoint",state["revision"],1)
        invoke(first,role="wf_b",expected=1)
        for action in ("scope","enrich","plan","ready"):
            state=invoke(cmd(action,state["revision"],1))
        state=invoke(cmd("acquire",state["revision"],1))
        invoke(cmd("submit",state["revision"],1),expected=1)
        grant(2,dict(gate,budget=0));invoke(cmd("submit",state["revision"],2),expected=1)
        invoke(cmd("submit",state["revision"],2,gate_rev=2),expected=1)
        grant(3,gate);sub=cmd("submit",state["revision"],2,gate_rev=3)
        state=invoke(sub);observe("durable budget debit",state["spent"],1)
        present=counts();again=invoke(sub);observe("same logical operation",again["operation_key"],state["operation_key"])
        observe("dedup checkpoint and audit",counts(),present)
        event=state["submitted_event"]
        grant(4,gate)
        invoke(sub,expected=1)
        observe("same command after gate renewal",invoke(dict(sub,gate_revision=4)),state)
        lookup=cmd("read_checkpoint",0,0,gate_rev=4)
        observe("new worker reopens current checkpoint",invoke(lookup),state)
        observe("renewed reads have no effects",counts(),present)
        grant(5,dict(gate,plan_sha256="e"*64));invoke(dict(sub,gate_revision=5),expected=1)
        invoke(dict(lookup,gate_revision=5),expected=1)
        grant(6,dict(gate,permit=False));invoke(dict(sub,gate_revision=6),expected=1)
        invoke(dict(lookup,gate_revision=6),expected=1)
        grant(7,gate)
        def send(fault="",expected=0):
            code,result=child("wf_dispatch",dict(delivery=event,fault=fault))
            observe("deliver "+fault,code,expected);return result
        send("after-sink",52)
        state=invoke(cmd("mark_unknown",state["revision"],2,gate_rev=7))
        invoke(cmd("observe",state["revision"],2,gate_rev=7),expected=1)
        state=invoke(cmd("reconcile",state["revision"],2,gate_rev=7))
        invoke(cmd("observe",state["revision"],2,gate_rev=7),expected=1)
        observe("witness after receiver exit",send(),"acknowledged");observe("duplicate receiver invocation",send(),"acknowledged")
        state=invoke(cmd("observe",state["revision"],2,gate_rev=7))
        state=invoke(cmd("complete",state["revision"],2,gate_rev=7))
        observe("three terminal projections",[state["task"],state["step"],state["operation"]],["completed","completed","verified"])
        invoke(cmd("acquire",state["revision"],2,command="post-terminal",gate_rev=7),expected=1)
        with connect() as witness:
            chain=witness.execute("""SELECT c.revision,c.event_id,c.state,m.body,o.state FROM eaief_workflow.checkpoint c
                JOIN eaief_audit.marker m USING(tenant,event_id) JOIN eaief_audit.outbox o USING(tenant,event_id)
                ORDER BY c.revision""").fetchall()
        observe("no missing audited revision",[r[0] for r in chain],list(range(1,state["revision"]+1)))
        observe("every audit matches committed state",all(r[2]==r[3]["checkpoint"] for r in chain),True)
        with closing(sqlite3.connect(sink)) as witness:
            receipt=witness.execute("SELECT tenant,event,digest,receipt FROM effects").fetchall()
        observe("one logical effect",len(receipt),1)
        t,event_id,dg,signature=receipt[0];key.public_key().verify(signature,rfc8785.dumps(dict(tenant=t,event_id=event_id,digest=dg)))
        (out/"checkpoint-chain.json").write_text(json.dumps(chain,indent=2))
    (out/"checks.json").write_text(json.dumps(observations,indent=2))
    files=[ROOT/"src/eaief/workflow/__init__.py",ROOT/"src/eaief/workflow/001_short_task.sql",Path(__file__).resolve()]
    sha=lambda p:hashlib.sha256(p.read_bytes()).hexdigest()
    manifest=dict(node_id="W03-T01",producer_id="Codex /root/core",at=datetime.now(timezone.utc).isoformat(),checks=len(observations),
                  scope="Single-step independently receipted local marker; PostgreSQL 16.16 tenant role and fixture gate.",
                  excluded="Enterprise effects, long workflows, external handoffs, independent source policy serving, site SLA.",
                  components={p.relative_to(ROOT).as_posix():sha(p) for p in files},
                  public_receipt_key=key.public_key().public_bytes_raw().hex(),files={p.name:sha(p) for p in sorted(out.iterdir())})
    (out/"manifest.json").write_text(json.dumps(manifest,indent=2))
    print(len(observations),"checks; targeted synthetic effect",event_id)


if __name__=="__main__":
    if sys.argv[1]=="--worker":
        worker(json.load(sys.stdin))
    else:
        run(*(Path(x).resolve() for x in sys.argv[1:]))
