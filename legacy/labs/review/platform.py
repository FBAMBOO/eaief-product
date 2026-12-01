"""Independent synthetic G2-G4 evidence review. No registration or product adoption."""
from collections import Counter,defaultdict
from contextlib import closing
import hashlib
import importlib.util
import itertools
import json
import math
from pathlib import Path
import sqlite3
import sys
import tempfile

repo=Path(__file__).resolve().parents[2]
candidate,inputs=(Path(x).resolve() for x in sys.argv[1:3])
adr=sys.argv[3];out=repo/("evidence/R-"+adr+"/001");src=candidate/("evidence/X-"+adr)
def digest(path):return hashlib.sha256(path.read_bytes()).hexdigest()
def encoded(value):return json.dumps(value,sort_keys=True,separators=(",",":")).encode()
def obj(path):return json.loads(path.read_bytes())
def rows(path):return [json.loads(x) for x in path.read_bytes().splitlines() if x]
checks=[]
def check(key,expected,actual,source):
    row={"check":key,"expected":expected,"actual":actual,"origin":source,"pass":expected==actual}
    checks.append(row)
    if not row["pass"]:raise AssertionError(str(row)[:900])
def module(key,path):
    spec=importlib.util.spec_from_file_location(key,path);m=importlib.util.module_from_spec(spec);spec.loader.exec_module(m);return m
subject=obj(src/"subject.json");token=digest(src/"subject.json")
check("subject",obj(src/"review-request.json")["subject_sha256"],token,"author's frozen subject bytes")
for base,pins in ((candidate,subject["local_files"]),(inputs,subject["baseline_sources"]),(src,subject["run_files"])):
    for path,want in pins.items():check("sha/"+path,want,digest(base/path),str(path))
def review_a06():
    if sys.implementation.cache_tag!="cpython-314":raise ValueError("Use exact isolated PSF runtime")
    def offline(event,args):
        if event.startswith(("socket.","subprocess.","os.system","os.spawn","os.startfile")):raise PermissionError(event)
    sys.addaudithook(offline)
    gold={r["key"]:r for r in obj(inputs/"E2/review/reasoning/gold.json")}
    for root in (src/"002",out/"replay"):
        data=rows(root/"adapter/rows.jsonl")
        check("row keys",1346,len({r["key"] for r in data}),str(root))
        for row in data:
            name=row["key"];prefix=name.split("/")[0]
            if prefix in gold:
                oracle={k:gold[prefix][k] for k in ("required","disposition","supporting_fact_ids")}
                check(name,oracle,row["actual"],"nested gold + observed output")
            else:check(name,row["expected"],row["actual"],"case record")
    profiles=obj(inputs/"F11/contracts/requirement_profiles.json")
    adapter=module("a06review",candidate/"labs/X-A06/adapter.py")
    sealed=module("sealed",inputs/"E2/reasoning/candidate.py")
    for p in (profiles[1],profiles[-2]):
        cid=p["profile_id"]
        atoms=[{"id":a["id"],"condition":a["condition"],"requires":[a["id"]],"depends":a["dependencies"]} for a in p["obligations"]]
        facts=[{"id":str(i),"predicate":a["id"],"verified":True,"status":"true"} for i,a in enumerate(atoms)]
        context={a["condition"]["path"]:a["condition"]["value"] for a in atoms if a["condition"]["op"]=="eq"}
        snapshot=dict(profile=cid,tenant="holdout",revision=13,active=True,atoms=atoms,facts=facts,context=context,**{"from":31,"until":93})
        for test,now,budget,rev,expected in [("exact-start",31,99,13,"established"),("exact-end",93,99,13,"expired"),("zero-rounds",31,0,13,"budget"),("withdrawn-revision",31,99,12,"revision")]:
            result=adapter.evaluate({"published":snapshot},"published","holdout",rev,p,now,100,budget,sealed.discover)
            check(cid+"/"+test,expected,result["decision"],"independent finite boundaries on exact adapter+frozen function")
def review_a08():
    for root in (src/"001",out/"replay"):
        pairs=rows(root/"scheduler/pairs.jsonl")
        check("8 x 30",240,len({(r["cut"],r["repeat"]) for r in pairs}),"distinct cut and repeat")
        histories={x["intent"]:x["events"] for x in rows(root/"scheduler/temporal-events.jsonl")}
        timing=defaultdict(list)
        for row in pairs:
            cut=row["cut"];idx=row["repeat"];tag=cut+"/"+str(idx)
            for engine,obs in row["engines"].items():
                a=obs["observations"]["cut"];b=obs["observations"]["resume"]
                finish=b["after"]
                actual=(a["marker"],a["exit"]!=0,b["stale_accepted"],finish["step"],finish["object"],finish["receipts"],finish["events"],finish["audit"])
                states=["running","validating","completed"]
                check(engine+"/"+tag,(cut,True,False,["completed",2,0],[3,2,2],[["i",3,2]],states,states),actual,"source, budget, audit, outbox and post-kill readback")
                ms=(b["completed_perf_ns"]-a["killed_perf_ns"])/1e6
                timing[engine].append(ms)
                if engine=="temporal":
                    events=histories["temporal-"+cut+"-"+str(idx)]
                    check("events/"+tag,("EVENT_TYPE_WORKFLOW_EXECUTION_STARTED","EVENT_TYPE_WORKFLOW_EXECUTION_COMPLETED"),(events[0]["eventType"],events[-1]["eventType"]),"underlying server history")
        for engine,x in timing.items():
            check(engine+"/kill_p95",sorted(x)[227],obj(root/"scheduler/metrics.json")["timings_p95_ms"][engine]["kill_to_verified_ms"],"recalculated nearest rank")
            check(engine+"/RTO",True,max(x)<300000,"all raw kill-to-verified samples")
        journal=obj(root/"process/pg.json")
        wire=rows(root/"process/wire.jsonl")
        sent=[a[1] for a in journal["audit"] if a[2]=="sent"]
        check("actual_disclosures",sent,[json.loads(bytes.fromhex(w["raw_hex"]))["trace"] for w in wire],"receiver bytes joined with PostgreSQL audit")
        check("durable_sends",sent,[i[0] for i in journal["intents"] if i[2]=="sent"],"persistent send intents")
        ends=rows(root/"process/processes.jsonl")
        by=defaultdict(list)
        for r in ends:by[r["op"]].append(r)
        for op,group in by.items():
            if len(group)==2:
                check("process-takeover",True,group[0]["returncode"]!=0 and group[1]["returncode"]==0 and group[0]["pid"]!=group[1]["pid"] and group[0]["package_sha256"]==group[1]["package_sha256"],"process exit and frozen package bytes")
        for r in rows(root/"p09/source-checks.jsonl"):check(r["name"],r["expected"],r["actual"],"SIM source in separate transaction")
    worker=module("crash",inputs/"E1/labs/service/code/crash_worker.py")
    with tempfile.TemporaryDirectory(prefix="eaief-review-state-") as d:
        d=Path(d);worker.setup(d)
        first=worker.resume(d,1,source_available=False)
        with closing(sqlite3.connect(d/"core.db")) as c:
            state=c.execute("select state,budget from step").fetchone()
        check("unavailable-before-write",("unknown_effect",("reconciling",0)),(first,state),"reviewer's fresh durable DB")
        second=worker.resume(d,1,source_available=True)
        with closing(sqlite3.connect(d/"source.db")) as c:
            n=c.execute("select count(*) from receipt").fetchone()[0]
        check("subsequent-recovery-reads-source",True,second!="completed" and n==0,"direct unconfirmed receipt count after recovery")
def review_a09():
    from openpyxl import load_workbook
    for root in (src/"001",out/"replay"):
        for stack in ("legacy","new"):
            chain=obj(root/stack/"activations.json")
            check("pointer-rollback",True,chain[-1][-1]=="rollback" and chain[-1][3]==chain[0][3] and chain[-1][2]==chain[-2][3],"ledger activation digests")
            for version,team in itertools.product(("v1","v2"),"AB"):
                path=root/stack/version;source=obj(path/"source.json")
                by=defaultdict(int)
                for fact_id,person,date,mode,units in source["work_fact"]:
                    if mode!="production" or date[:7] not in ("2026-10","2026-11") or int(date[-2:])>20:continue
                    assignment=[t for person_id,t,begin,end in source["employee_dim"] if person_id==person and begin<=date<end]
                    if assignment==[team]:by[date[:7]]+=units
                gold=[[f"Team {team} | Count {len(by)} | Total {sum(by.values())}"]]+[[m,u] for m,u in sorted(by.items())]
                xlsx=path/(team+".xlsx")
                workbook=load_workbook(xlsx,read_only=True,data_only=True)
                try:actual=[[v for v in row if v is not None] for row in workbook.active.values if any(v is not None for v in row)]
                finally:workbook.close()
                check(stack+"/"+version+"/"+team,gold,actual,"openpyxl cell reader and independent temporal team/source aggregation")
                binding=obj(path/(team+"-binding.json"))
                check("source-snapshot",hashlib.sha256(encoded(source)).hexdigest(),binding["source_snapshot"],"canonical authoritative snapshot")
                for k,f in (("manifest",path/"manifest.json"),("results",path/"run_results.json"),("rdl",root/stack/"team.rdl"),("artifact",xlsx),("dataset",path/(team+".tsv"))):
                    check(k,digest(f),binding[k],"bound materialized file")
                m=obj(path/"manifest.json");r=obj(path/"run_results.json")
                check("invocation",m["metadata"]["invocation_id"],r["metadata"]["invocation_id"],"dbt manifest and adapter result")
                results={v["unique_id"]:v["status"] for v in r["results"]}
                targets={k:"pass" if v["resource_type"]=="test" else "success" for k,v in m["nodes"].items() if v["resource_type"] in ("model","test") and v["package_name"]=="ei_sim"}
                check("nine-build-nodes",9,len(targets),"dbt graph");check("all-build-outcomes",targets,results,"generated vs observed node status")
            for r in rows(root/stack/"results.jsonl"):check(r["case"],r["expected"],r["actual"],"activation and scope control")
        schema=obj(root/"schema.json")
        for r in schema["checks"]:check(r["name"],r["expected"],r["actual"],"published schema and local digest constraints")
        check("vendor-appendix",True,bool(schema["unmodified_appendix_error"]),"unmodified raw schema produced a diagnostic")
    gen=module("renderer",inputs/"E2/reporting/bridge/generate.py")
    spec=obj(inputs/"E2/reporting/bridge/spec.json");wrong={**spec,"order":{"field":"Item","direction":"Undefined"}}
    try:gen.compile_spec(wrong)
    except ValueError:observed="rejected"
    else:observed="accepted"
    check("undeclared-sort-mode","rejected",observed,"fresh benign ReportSpec unsupported sort")
try:
    {"A06":review_a06,"A08":review_a08,"A09":review_a09}[adr]()
finally:
    (out/"observations.jsonl").write_bytes("".join(json.dumps(r,ensure_ascii=False)+"\n" for r in checks).encode())
failed=[r for r in checks if not r["pass"]]
(out/"decision.json").write_text(json.dumps(dict(scope=subject["operation"],node="R-"+adr,subject_sha256=token,decision="TECHNICAL_ACCEPT" if not failed else "REWORK",
    checks=len(checks),failed=failed,author_worktree="platform",independent_reviewer="core",baseline_commit="a325e39",observations_sha256=digest(out/"observations.jsonl"),
    use="Local bounded synthetic operation only; no business validation, support commitment or registry approval",limitations=subject["residual"]),indent=2,ensure_ascii=False),"utf8")
print(adr,len(checks),len(failed))
