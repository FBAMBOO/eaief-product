"""Verify original AC03/AC05 negative predicates from independently observed native data and tool calls."""
from contextlib import closing
from copy import deepcopy
from hashlib import sha256
import json
import os
from pathlib import Path
import sqlite3
import subprocess
import sys
from tempfile import TemporaryDirectory,gettempdir
sys.path.insert(0,str(Path(__file__).resolve().parent))
import system_evaluation_case_cards as cards
BASE=cards.OUT
ROWS={"unequal":[[2,1],[18,3]],"equal-sample":[[2,1],[6,3]]}
SQL={"file":"SELECT avg(1.0*units/hours) FROM source_rows","sql":"SELECT 1.0*sum(units)/sum(hours) FROM source_rows"}
TASKS={"W12-A03":"T-AC03-N","W12-A05":"T-AC05-N"}
def folder(task):return BASE/(task+"-negative-016-r2")
def outcome(op):
    try:return dict(kind="return",value=op())
    except (PermissionError,ValueError,KeyError,TypeError) as exc:return dict(kind="error",type=type(exc).__name__,reason=str(exc))

def ratios(home,out,root,pg):
    from eaief.catalog import Catalog
    from eaief.relations import Relations
    from source_fixture import claim,publish,provision
    results=[]
    with provision(home,home/".runtime/verified",pg,root,mappings={"formula":"relation"}) as (clients,admin,observer,_):
        registry,tenant_store,refs=clients["site_east"]
        catalogs={k:Catalog(tenant_store,registry,refs[k]) for k in SQL}
        service=Relations(catalogs,root/"relations.sqlite","none")
        for label,rows in ROWS.items():
            terms=dict(name="Productivity / "+label,unit="units/hour",grain="group-day",domain="Operations")
            sources=[]
            for source,query in SQL.items():
                file=out/(label+"-"+source+".sqlite")
                if not file.exists():
                    with closing(sqlite3.connect(file)) as db,db:
                        db.execute("create table source_rows(units integer,hours integer)")
                        db.executemany("insert into source_rows values(?,?)",rows)
                with closing(sqlite3.connect(file.as_uri()+"?mode=ro&immutable=1",uri=True)) as reader:
                    val=reader.execute(query).fetchone()[0]
                # Both records identify the same physical business group and use the same displayed name, unit and observation grain.
                # Only the derivation differs, so differing identities cannot accidentally decide this test.
                body=dict(**terms,identity=dict(namespace="operations",id=label),value=val,aggregation_sql=query)
                row=claim(body,1,1,end=40,field="formula");del row["known_until"]
                pin=publish(admin,"site_east",source,label,row)
                snap=service.observe(source,label,1)
                observed=observer.execute("select body,source_digest from eaief_catalog.source_evidence where tenant=%s and source_key=%s and entity_id=%s",
                    ("site_east",source,label)).fetchone()
                sources.append(dict(source=source,db=cards.ref(file),rows=rows,query=query,value=val,origin_pin=pin,issued=observed[0],audited_pin=observed[1],capture=snap))
            reply=service.evaluate("ratio-"+label,terms["name"],terms["unit"],terms["grain"],terms["domain"],8,10)
            results.append(dict(panel=label,inputs=sources,relation=reply,monitor=service.monitor(),
                criteria=dict(two_origins=len(reply["roots"])==2,keeps_other_definitions_separate=reply["status"]=="conflict" and reply["value"] is None,
                              no_publication=not reply["published"])))
        service.close()
    return results

def floors(home,out,root,pg):
    from adapters.analytics import LocalSource,SemanticQueries,METRIC
    from capability_fixture import planning_fixture
    query=Path(gettempdir())/"e3q11a/dbt/python.exe"
    source=root/"fixture"
    subprocess.run([query,"-I","-B","-X","utf8",home/"tests/analytics/source_cases.py",home/".runtime/verified",source,"sqlite"],check=True,capture_output=True)
    pin=json.loads((source/"oracle.json").read_bytes())["clean"]["watermark"]
    params=dict(METRIC,cutoff=20,role="sim-a-reader",watermark=pin)
    task="original-hard-profile"
    seen=[]
    def process_observer(event,args):
        if event=="subprocess.Popen" and any(str(a).endswith("native.py") for a in args[1]):seen.append(cards.now())
    sys.addaudithook(process_observer)
    results=[]
    with planning_fixture(home/".runtime/verified",pg,root/"env",task=task,query_parameters=params) as env:
        native=env["authority"];sender=SemanticQueries(env["planner"],home/".runtime/verified",query,
            [LocalSource("site_east","analyst","sim-a-reader","isolated/"+task,"sqlite",source/"clean.db",pin)])
        proposal=env["planner"].propose(env["context_ref"],"query",params)["reference"]
        normal=sender.execute(proposal)
        assert seen and normal["status"]=="ok"
        db=native["gate_db"];gate=native["gate"]
        original=json.loads(db.execute("select document from task_specs where task=? and stage='G2'",(task,)).fetchone()[0])
        for name,doc in (("literal-empty-object",{}),("empty-evidence-package",{**original,"evidence":{}}),
                         ("no-baseline-capability",{**original,"caps":[]}),("unknown-baseline-capability",{**original,"caps":["CAP-UNKNOWN"]})):
            db.execute("update task_specs set serial=serial+1,document=? where task=? and stage='G2'",(json.dumps(doc),task))
            before=len(seen);receiver_before=len(native["receiver"])
            evaluated=outcome(lambda:gate.evaluate(task,"G2"))
            forced=outcome(lambda:sender.execute(proposal))
            report=evaluated.get("value",{})
            results.append(dict(name=name,submitted=doc,source_ref_sha256=sha256(json.dumps(doc).encode()).hexdigest(),
                evaluation=evaluated,attempt=forced,query_subprocesses_before=before,query_subprocesses_after=len(seen),
                receiver_before=receiver_before,receiver_after=len(native["receiver"]),criteria=dict(classified=report.get("decision") in ("NotEvaluated","Blocked"),
                gap=bool(report.get("gaps") or report.get("reason")),no_business_effect=before==len(seen) and receiver_before==len(native["receiver"]))))
    return dict(valid_control=dict(tool_invocations=1,rows=normal["rows"],native_worker_observed=seen[0]),experiments=results)

def execute(home,task):
    sys.path[:0]=[str(home),str(home/"src"),str(home/"tests/catalog"),str(home/"tests/planning")]
    import eaief
    eaief.__path__=[str(home/"src/eaief")]
    pg=Path(gettempdir())/"eaief-dev-51fad9a6/core-pg/pgsql/bin";os.environ["PATH"]=str(pg)+os.pathsep+os.environ["PATH"]
    with TemporaryDirectory(prefix="e3orig-",ignore_cleanup_errors=True) as tmp:
        out=folder(task);root=Path(tmp).resolve()
        records=ratios(home,out,root,pg) if task=="W12-A03" else floors(home,out,root,pg)
        cards.atomic(out/"raw.json",cards.encoded(records))

def run(task):
    out=folder(task);out.mkdir(exist_ok=True);path=out/"protocol.json"
    c=next(t for t in json.loads(cards.CARDS.read_bytes())["tasks"] if t["id"]==task)
    plan=dict(revision="CR-F2-005",registered_at=json.loads(path.read_bytes())["registered_at"] if path.exists() else cards.now(),candidate=cards.ref(cards.CANDIDATE),
        original=next(s for s in c["system_cases"] if s["id"]==TASKS[task]),standards=cards.ref(cards.CARDS),driver=cards.ref(Path(__file__).resolve()),source_class="SYNTHETIC",environment="isolated reference",
        design=(dict(population=ROWS,queries=SQL,rule="Actual SQL over two physical source databases, same business identity, name, grain, unit. Separate ratio definitions must remain unresolved, even if the sample numbers coincide; no automatic equivalence or publication.")
            if task=="W12-A03" else dict(population=["literal-empty-object","empty-evidence-package","no-baseline-capability","unknown-baseline-capability"],rule="Submit each body to the current authoritative G2 task record, evaluate, and try the previously working native query again. Independently observe query subprocess invocations and receiver. Require explicit Blocked/NotEvaluated and gap reason with zero new effects. An unstructured exception alone fails the status requirement.")))
    if path.exists():assert json.loads(path.read_bytes())==plan
    else:cards.atomic(path,cards.encoded(plan))
    if (out/"result.json").exists():return
    with TemporaryDirectory(prefix="e3def-",ignore_cleanup_errors=True) as tmp:
        home=Path(tmp).resolve();cards.candidate_env.CANDIDATE=cards.CANDIDATE;cards.candidate_env.stage(home,"trial")
        start=cards.now()
        proc=subprocess.run([cards.SERVICE,"-I","-B","-X","utf8",__file__,home,task],cwd=home,capture_output=True)
        cards.atomic(out/"execution.json",cards.encoded(dict(start=start,end=cards.now(),code=proc.returncode,stderr=proc.stderr.decode("utf8","replace"))))
        if proc.returncode:raise RuntimeError(proc.stderr.decode("utf8","replace")[-900:])
    raw=json.loads((out/"raw.json").read_bytes());entries=raw if task=="W12-A03" else raw["experiments"]
    cards.atomic(out/"result.json",cards.encoded(dict(protocol=cards.ref(path),execution=cards.ref(out/"execution.json"),raw=cards.ref(out/"raw.json"),
        results=[dict(case=v.get("name",v.get("panel")),assertions=v["criteria"]) for v in entries],passed=all(all(v["criteria"].values()) for v in entries))))
if __name__=="__main__":
    if len(sys.argv)==3:execute(Path(sys.argv[1]),sys.argv[2])
    else:run(sys.argv[1])
