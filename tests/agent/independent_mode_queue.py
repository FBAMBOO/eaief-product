"""Check current work-queue disclosures against the live source, role generation and bounded proposal status."""
from contextlib import closing
import json
from pathlib import Path
import secrets
import sqlite3
import sys
from tempfile import TemporaryDirectory
from time import time

ROOT=Path(__file__).resolve().parents[2]
sys.path[:0]=[str(ROOT),str(ROOT/"src")]
from adapters.agent.modes import ModeRouter,initialize
from adapters.agent.modes.transports import WorkQueue
from adapters.agent.reference import credential_hash
from adapters.agent.reference.demo import demo
from adapters.agent.reference.http import serve


def run(inputs,pg,out):
    out.mkdir(parents=True,exist_ok=False)
    checks=[]
    def ck(name,seen,want):
        checks.append(dict(case=name,actual=seen,expected=want,passed=seen==want))
        (out/"checks.json").write_text(json.dumps(checks,indent=2),"utf8")
    with TemporaryDirectory(ignore_cleanup_errors=True) as t:
        directory=Path(t)
        with demo(inputs,pg,directory/"host") as env,serve(env["host"]) as server:
            a,b=env["tokens"]["agent-one"],env["tokens"]["agent-two"]
            tokens={credential_hash(i):i for i in (a,b)}
            policy=directory/"routes.sqlite";initialize(policy)
            cases=[]
            def local_model(revision):
                cases.append(revision)
                return dict(suggestion="Inspect assigned work",estimated_input=9)
            router=ModeRouter(policy,env["host"],server["port"],local_model,model_destination="nominated")
            queue=WorkQueue(directory/"jobs.sqlite",router,tokens.get)
            authority=("site_east","agent-one",credential_hash(a),1,"orchestration","eaief_controlled")
            checkpoint=env["state"]["revision"]
            with closing(sqlite3.connect(policy)) as db,db:
                db.execute("INSERT INTO routes VALUES(?,?,?,?,?,?,1,1,?)",(*authority,"nominated"))
                for v in ("propose","cancel_proposal"):
                    db.execute("INSERT INTO approvals VALUES(?,?,?,?,?,?,?,?,?,?,1)",(*authority,v,checkpoint,0,int(time())+900))
            def send(operation,id,**args):
                key=queue.enqueue(a,"eaief_controlled",operation,dict(trace=id,generation=1,**args))
                WorkQueue(directory/"jobs.sqlite",router,tokens.get).work(key)
                return key
            def read(token,id):
                try:return queue.result(token,id)
                except (ValueError,PermissionError):return {"state":"denied"}
            job=send("propose","held-review")
            ck("no invented provider token counts",read(a,job)["usage"],dict(classification="estimated",input_tokens=9,output_tokens=None))
            ck("another current actor cannot read receipt",read(b,job).get("state"),"denied")
            with closing(sqlite3.connect(policy)) as db,db:db.execute("UPDATE approvals SET enabled=0 WHERE op='propose'")
            ck("rereading saved governed proposal checks withdrawn release",read(a,job).get("state")!="proposed",True)
            with closing(sqlite3.connect(policy)) as db,db:db.execute("UPDATE approvals SET enabled=1 WHERE op='propose'")
            cancel=send("cancel_proposal","cancel-review",proposal="held-review")
            ck("original cancellation persisted",read(a,cancel).get("state"),"cancelled")
            ck("withdrawn proposal no longer reported available",read(a,job).get("state")!="proposed",True)
            projected=send("project","read-checkpoint")
            ck("native checkpoint read",read(a,projected)["projection"],{"checkpoint_revision":checkpoint})
            probe=send("probe","read-levels")
            before=read(a,probe)
            ck("first probe observed prior project",before["operation_levels"]["project"]!="C0",True)
            with closing(sqlite3.connect(policy)) as db,db:db.execute("UPDATE routes SET observe=0")
            after=read(a,probe)
            ck("previously probed weights re-evaluated",after.get("state")=="denied" or all(x=="C0" for x in after.get("operation_levels",{}).values()),True)
            ck("shut observation prevents reading cached projection",read(a,projected).get("state"),"denied")
            env["enroll"]("agent-one",secrets.token_urlsafe(30),2)
            ck("old session cannot read a prior ticket",read(a,probe).get("state"),"denied")
            ck("no repeated native evaluation on checks",len(cases),1)
            with closing(sqlite3.connect(env["sink"]["sink"])) as db:ck("checks sent no material to application receiver",db.execute("SELECT count(*) FROM receive").fetchone()[0],0)
    print(len(checks),[row["case"] for row in checks if not row["passed"]])
    if any(not row["passed"] for row in checks):raise SystemExit(1)

if __name__=="__main__":run(*(Path(p).resolve() for p in sys.argv[1:]))
