"""Exercise the signed hard-gap, correction, cycle and withdrawal against an actual live query."""
from contextlib import closing
from copy import deepcopy
from hashlib import sha256
import json
from pathlib import Path
import os
import sqlite3
import subprocess
import sys
from tempfile import TemporaryDirectory,gettempdir
sys.path.insert(0,str(Path(__file__).resolve().parent))
import system_evaluation_corrective as fixes
cards=fixes.cards
OUT=fixes.folder("W12-A05")/"query-recovery"
WANTED=("CAP-02:G2:formula","CAP-02:G2:grain","CAP-02:G2:watermark")
def execute(home):
    sys.path[:0]=[str(home),str(home/"src"),str(home/"tests/planning")]
    import eaief
    eaief.__path__=[str(home/"src/eaief")]
    from adapters.analytics import LocalSource,SemanticQueries,METRIC
    from capability_fixture import planning_fixture
    pg=Path(gettempdir())/"eaief-dev-51fad9a6/core-pg/pgsql/bin"
    os.environ["PATH"]=str(pg)+os.pathsep+os.environ["PATH"]
    inputs=home/".runtime/verified";runtime=Path(gettempdir())/"e3q11a/dbt/python.exe"
    with TemporaryDirectory(prefix="e3reopen-") as tmp:
        root=Path(tmp).resolve();source=root/"fixture";task="query-recovery-case"
        subprocess.run([runtime,"-I","-B","-X","utf8",home/"tests/analytics/source_cases.py",inputs,source,"sqlite"],check=True,capture_output=True)
        pin=json.loads((source/"oracle.json").read_bytes())["clean"]["watermark"]
        params=dict(METRIC,cutoff=20,role="sim-a-reader",watermark=pin)
        events=[];workers=[]
        def probe(event,args):
            if event=="subprocess.Popen" and "native.py" in str(args[1]):workers.append(cards.now())
        sys.addaudithook(probe)
        with planning_fixture(inputs,pg,root/"env",task=task,query_parameters=params) as env:
            authority=env["authority"];gate=authority["gate"];db=authority["gate_db"]
            file=Path(db.execute("pragma database_list").fetchone()[2]);physical=source/"clean.db"
            adapter=SemanticQueries(env["planner"],inputs,runtime,[LocalSource("site_east","analyst","sim-a-reader","isolated/"+task,"sqlite",physical,pin)])
            base=json.loads(db.execute("select document from task_specs where task=? and stage='G2'",(task,)).fetchone()[0])
            def query(label,body,expected,new_plan):
                if body is not None:
                    db.execute("update task_specs set serial=serial+1,document=? where task=? and stage='G2'",(json.dumps(body),task))
                with closing(sqlite3.connect(file.resolve().as_uri()+"?mode=ro",uri=True)) as reader:
                    serial,raw=reader.execute("select serial,document from task_specs where task=? and stage='G2'",(task,)).fetchone()
                report=gate.evaluate(task,"G2")
                before=len(workers);incoming=len(authority["receiver"])
                oldhash=sha256(physical.read_bytes()).hexdigest()
                try:
                    if new_plan:
                        ctx=env["contexts"].prepare(task,env["question"],"full");plan[0]=env["planner"].propose(ctx,"query",params)["reference"]
                    output=adapter.execute(plan[0]);error=None
                except (PermissionError,ValueError,KeyError) as exc:output=None;error=str(exc)
                gaps=report.get("gaps",[])
                events.append(dict(test=label,expected=expected,source_serial=serial,source_sha256=sha256(raw.encode()).hexdigest(),
                    authoritative_task=json.loads(raw),report=report,attempted_query_plan=plan[0],native=output,error=error,
                    query_worker_count=[before,len(workers)],receiver_count=[incoming,len(authority["receiver"])],
                    business_data_sha256=[oldhash,sha256(physical.read_bytes()).hexdigest()]))
            plan=[None]
            query("qualified-business-query",None,"Ready",True)
            missing=deepcopy(base)
            for key in WANTED:missing["evidence"].pop(key)
            query("missing-metric-grain-source",missing,"Blocked",False)
            query("current-evidence-restored",base,"Ready",True)
            cycle=deepcopy(base)
            m=gate.engine.select(gate.registry,base["caps"],"G2");rule=deepcopy(next(iter(m.values())))
            rid="signed-extra-cycle";rule.update(id=rid,level="soft",origin="dynamic",dependencies=[rid],alternatives=[],
                condition={"op":"const","value":True},soft_waiver_rule_ref="isolated-business")
            rule["source_constraints"]["field"]=rid
            cycle["obligations"]={rid:dict(binding=base["binding"],author="researcher",validator="SIM-policy-steward",verified=True,rule=rule)}
            query("cyclic-resource-request",cycle,"Blocked",False)
            query("fresh-valid-execution",base,"Ready",True)
            withdrawn=deepcopy(base);withdrawn["evidence"].pop("CAP-02:G2:watermark")
            query("completed-stage-source-revoked",withdrawn,"Blocked",False)
        active=[e for e in events if e["expected"]=="Ready"]
        denied=[e for e in events if e["expected"]=="Blocked"]
        checks=dict(native_statuses=all(e["report"]["decision"]==e["expected"] for e in events),
            success_from_native_worker=all(e["native"] and e["native"]["status"]=="ok" and e["query_worker_count"][1]==e["query_worker_count"][0]+1 for e in active),
            correct_rows=all(e["native"] and e["native"]["rows"]==active[0]["native"]["rows"] and len(e["native"]["rows"])==4 for e in active),
            missing_named_hard_gaps=all(any(g["requirement"]==key and all(g.get(k) for k in ("owner","impact","resolution","reason")) for g in events[1]["report"]["gaps"]) for key in WANTED),
            cycle_reported=events[3]["report"]["reason"]=="dependency_cycle",reopened=events[2]["report"]["reopened"] and events[4]["report"]["reopened"],
            removed_source_reappears_as_gap=any(g["requirement"]=="CAP-02:G2:watermark" for g in events[-1]["report"]["gaps"]),
            no_effect_when_blocked=all(e["query_worker_count"][0]==e["query_worker_count"][1] and e["receiver_count"][0]==e["receiver_count"][1] and e["native"] is None for e in denied),
            underlying_data_stable=all(e["business_data_sha256"][0]==e["business_data_sha256"][1] for e in events))
        cards.atomic(OUT/"raw.json",cards.encoded(dict(events=events,native_query_start_events=workers,checks=checks)))
def run():
    OUT.mkdir(exist_ok=True);p=OUT/"protocol.json"
    plan=dict(registered_at=json.loads(p.read_bytes())["registered_at"] if p.exists() else cards.now(),candidate=cards.ref(fixes.CANDIDATE),
        task="W12-A05/P,R",original=cards.ref(cards.CARDS),runner=cards.ref(Path(__file__).resolve()),source="SYNTHETIC",
        ordering=["real successful query","withdraw formula, grain and source watermark","restore their independent evidence and requery","introduce a real circular requirement","restore and query again","withdraw the source watermark on the completed stage, force old query"],
        criteria="Current missing obligations must show gap with reason, impact, owner and repair. No tool or model invocation when blocked. Three accepted outputs must execute separately and return the same four original rows. A recovered stage uses latest source; a previously runnable query cannot run on withdrawn or cyclic input.")
    if p.exists():assert json.loads(p.read_bytes())==plan
    else:cards.atomic(p,cards.encoded(plan))
    if (OUT/"result.json").exists():return
    with TemporaryDirectory(prefix="e3gpr-") as tmp:
        home=Path(tmp).resolve();cards.candidate_env.CANDIDATE=fixes.CANDIDATE;cards.candidate_env.stage(home,"trial")
        start=cards.now();proc=subprocess.run([cards.SERVICE,"-I","-B","-X","utf8",__file__,home],cwd=home,capture_output=True)
        cards.atomic(OUT/"execution.json",cards.encoded(dict(start=start,end=cards.now(),code=proc.returncode,stderr=proc.stderr.decode("utf8","replace"))))
        if proc.returncode:raise RuntimeError(proc.stderr.decode("utf8","replace")[-700:])
    raw=json.loads((OUT/"raw.json").read_bytes())
    cards.atomic(OUT/"result.json",cards.encoded(dict(protocol=cards.ref(p),raw=cards.ref(OUT/"raw.json"),execution=cards.ref(OUT/"execution.json"),checks=raw["checks"],passed=all(raw["checks"].values()))))
if __name__=="__main__":
    if sys.argv[1:]:execute(Path(sys.argv[1]))
    else:run()
