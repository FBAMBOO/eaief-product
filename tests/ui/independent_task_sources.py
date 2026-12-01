"""Independent peer controls against a fresh native budget ledger or a separate PostgreSQL observer."""
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing,ExitStack
import json
from pathlib import Path
import sqlite3
import sys
from tempfile import TemporaryDirectory

ROOT=Path(__file__).resolve().parents[2]
sys.path[:0]=[str(ROOT),str(ROOT/"src"),str(ROOT/"tests/ui")]
from eaief.budget import BudgetLedger
from eaief.ui import Stale
from eaief.ui.view_1 import TaskView
from source_registry_fixture import register_sources


def run(view,inputs,pg,out):
    out.mkdir(parents=True,exist_ok=False)
    controls=[]
    def check(name,got,want):
        controls.append(dict(case=name,observed=got,expected=want,passed=got==want))
        if got!=want:raise AssertionError(controls[-1])
    def attempt(f):
        try:return f()
        except (ValueError,PermissionError) as e:return type(e).__name__
    with TemporaryDirectory(ignore_cleanup_errors=True) as tmp,ExitStack() as stack:
        directory=Path(tmp)
        if view=="U01":
            clock=[1900000000]
            ledger=BudgetLedger(directory/"work.sqlite",directory/"target.sqlite",clock=lambda:clock[0])
            ledger.initialize({"proposal_nodes":2})
            port=TaskView(ledger,"one")
            principal=lambda person:dict(tenant="one",actor=person,role="requester")
            def cmd(a,v,rev,args):
                return port.execute(principal(a),v,"same-id",rev,args)
            for who in ("a","b"):
                check(who+" separate same id",cmd(who,"create_task",0,dict(prompt="Private "+who,scope=who))["revision"],1)
            def race(n):return attempt(lambda:cmd("a","clarify_task",1,dict(question="question-"+str(n))))
            with ThreadPoolExecutor(max_workers=4) as pool:outcomes=list(pool.map(race,range(4)))
            check("concurrent claims produce one effect",sum(isinstance(v,dict) for v in outcomes),1)
            check("remaining contenders see stale",outcomes.count("Stale"),3)
            clock[0]+=86401
            check("expired clarification held",attempt(lambda:cmd("a","resume_task",2,dict(answer="obsolete"))),"Stale")
            check("same id distinct owners",[[r["prompt"],r["state"]] for r in port.list(principal("b"))],[["Private b","ready"]])
            check("other tenant blocked",attempt(lambda:port.events(dict(tenant="else",actor="b",role="requester"),0)),"PermissionError")
            cmd("b","cancel_task",1,{})
            check("terminal command prevented",attempt(lambda:cmd("b","propose_requirements",2,dict(proposal="late"))),"Stale")
            with closing(sqlite3.connect(ledger.path)) as witness:
                rows=witness.execute("SELECT owner,prompt,answer,s.state,s.revision FROM workspace_tasks w JOIN steps s ON s.id=w.id ORDER BY owner").fetchall()
            check("read outside product confirms unchanged answers",list(map(list,rows)),[["a","Private a",None,"blocked",2],["b","Private b",None,"cancelled",2]])
        else:
            port,ids,obs=register_sources(stack,inputs,pg,directory/"sources")
            actor,=ids
            p={"tenant":"site_east","actor":actor,"role":"source_admin"}
            row=next(r for r in port.list(p) if r["id"]=="file")
            def call(op,rev):return port.execute(p,op,"file",rev,{})
            with ThreadPoolExecutor(max_workers=4) as pool:
                outcomes=list(pool.map(lambda _:attempt(lambda:call("register",row["revision"])),range(4)))
            check("one simultaneous registration accepted",len([r for r in outcomes if isinstance(r,dict)]),1)
            check("remaining registration stale",outcomes.count("Stale"),3)
            a=next(r for r in port.list(p) if r["id"]=="file")
            check("native grant live after register",obs["observer"].execute("SELECT active FROM eaief_store.tenant_source WHERE tenant='site_east' AND source_key='file'").fetchone()[0],True)
            check("cross-tenant explicit principal rejected",attempt(lambda:port.list(p|{"tenant":"site_west"})),"PermissionError")
            call("refresh",a["revision"])
            live=next(r for r in port.list(p) if r["id"]=="file")
            check("native full sync/tombstone observed",[live["cursor"],live["deleted"]],[3,1])
            call("suspend",live["revision"])
            check("suspended refresh refused",attempt(lambda:call("refresh",live["revision"]+1)),"PermissionError")
            with closing(obs["ports"]["file"]()) as reader:check("unmediated source read observes suspension",attempt(lambda:reader._grant()) in {"ValueError","PermissionError"},True)
            check("other source registrations remained inactive",list(obs["observer"].execute("SELECT source_key,active FROM eaief_store.tenant_source WHERE tenant='site_east' AND source_key<>'file' ORDER BY source_key")),[("api",False),("sql",False)])
        (out/"checks.json").write_text(json.dumps(controls,ensure_ascii=False,indent=2,default=list),"utf8")
    print(view,len(controls),"independent controls matched")

if __name__=="__main__":run(sys.argv[1],*(Path(p).resolve() for p in sys.argv[2:]))
