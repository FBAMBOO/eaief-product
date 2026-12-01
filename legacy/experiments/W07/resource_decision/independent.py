"""Independent physical source and task holdouts for the isolated read-only CAP-04 candidate."""
from contextlib import closing
from datetime import datetime,timezone
from hashlib import sha256
import json
from pathlib import Path
import sqlite3
import sys
from tempfile import TemporaryDirectory

HERE=Path(__file__).resolve().parent
ROOT=HERE.parents[2]
sys.path[:0]=[str(ROOT/"src"),str(HERE)]
from candidate import ResourceDecisionView,compare
from eaief.budget import BudgetLedger
from eaief.ui.view_1 import TaskView


def run(out):
    pin=sha256((HERE/"candidate.py").read_bytes()).hexdigest()
    source=dict(tenant="site_east",unit="staff-hours",budget=14,baseline=dict(demand=83,capacity=72),
        options=[dict(id="onsite",units=3,unit_cost=4,unit_capacity=2),dict(id="remote",units=2,unit_cost=7,unit_capacity=9)],
        counterevidence=dict(demand=69,capacity=74),policy=dict(allowed="read-only comparison"))
    checks=[]
    def check(name,got,want):checks.append(dict(test=name,observed=got,expected=want,passed=got==want))
    def rejects(fn):
        try:fn()
        except (ValueError,PermissionError):return True
        return False
    with TemporaryDirectory() as directory:
        work=Path(directory)
        ledger=BudgetLedger(work/"tasks.db",work/"nominal.db")
        ledger.initialize({"proposal_nodes":3})
        tasks=TaskView(ledger,"site_east")
        origin=work/"witness.db"
        view=ResourceDecisionView(tasks,origin)
        actor=dict(actor="owner",tenant="site_east",role="requester")
        with closing(sqlite3.connect(origin,isolation_level=None)) as db:
            db.execute("CREATE TABLE current_sources(tenant,actor,task,enabled,body,PRIMARY KEY(tenant,actor,task))")
            def prepare(key,doc):
                raw=json.dumps(doc,separators=(",",":")).encode()
                db.execute("INSERT INTO current_sources VALUES('site_east','owner',?,1,?)",(key,raw))
                return tasks.execute(actor,"create_task",key,0,dict(prompt="Compare two proposals in this SIM.",scope="CAP-04/sha256:"+sha256(raw).hexdigest()))["revision"]
            r=prepare("staff1",source)
            def act(p=actor,key="staff1",rev=r):return view.execute(p,"impact",key,rev,{})["summary"]
            report=act()
            check("changed keyed native source + boundary budget",report["options"],dict(onsite=dict(cost=12,extra_capacity=6,remaining_unmet=5,feasible=True),remote=dict(cost=14,extra_capacity=18,remaining_unmet=0,feasible=True)))
            check("native conflicting demand",report["counterevidence_unmet"],0)
            check("opaque semantic state",report["state"],"pending_human_decision")
            check("another tenant",rejects(lambda:act(dict(actor,tenant="site_west"))),True)
            check("another subject",rejects(lambda:act(dict(actor,actor="colleague"))),True)
            check("stale revision",rejects(lambda:act(rev=2)),True)
            check("missing budget remains unknown",[x["feasible"] for x in compare(dict(source,budget=None))["options"].values()],[None,None])
            check("missing conflicting source",compare(dict(source,counterevidence=None))["gaps"],["counterevidence"])
            check("just below boundary",compare(dict(source,budget=13))["options"]["remote"]["feasible"],False)
            for value in (True,1.0,"14",-1,2**53):
                check("invalid budget "+repr(value),rejects(lambda:compare(dict(source,budget=value))),True)
            variants=[
                ("duplicate option",dict(source,options=[source["options"][0]]*2)),
                ("single option",dict(source,options=source["options"][:1])),
                ("malformed counterevidence",dict(source,counterevidence=dict(capacity=True,demand=10))),
                ("policy withdrawn inside source",dict(source,policy=dict(allowed="withdrawn"))),
                ("unknown reporting unit",dict(source,unit=None)),
                ("foreign source body",dict(source,tenant="site_west"))]
            for idx,(case,doc) in enumerate(variants):
                key="variant"+str(idx)
                v=prepare(key,doc)
                check(case,rejects(lambda:act(key=key,rev=v)),True)
            db.execute("UPDATE current_sources SET enabled=0 WHERE task='staff1'")
            check("real source withdrawal",rejects(act),True)
            db.execute("UPDATE current_sources SET enabled=1,body=? WHERE task='staff1'",(json.dumps(dict(source,budget=13)).encode(),))
            check("replaced real source bytes",rejects(act),True)
            check("unregistered apply operation",rejects(lambda:view.execute(actor,"apply_allocation","staff1",r,{})),True)
            with closing(sqlite3.connect(ledger.path.as_uri()+"?mode=ro",uri=True)) as read:
                check("comparisons caused no new workflow events",read.execute("SELECT COUNT(*) FROM events").fetchone()[0],1+len(variants))
    result=dict(candidate_sha256=pin,reviewer="Codex /root/platform",reviewed_at=datetime.now(timezone.utc).isoformat(),
        status="REWORK" if any(not c["passed"] for c in checks) else "BOUNDED_TECHNICAL_ACCEPT",checks=checks,
        scope="Experiment only. Real fixture reads and rejected operations; no change to the admitted project or system gate.")
    out.mkdir(parents=True,exist_ok=True)
    (out/"review.json").write_text(json.dumps(result,ensure_ascii=False,indent=2)+"\n","utf8")
    print(len(checks),[c["test"] for c in checks if not c["passed"]])


if __name__=="__main__":run(Path(sys.argv[1]).resolve())
