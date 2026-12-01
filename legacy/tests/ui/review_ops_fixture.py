"""Install synthetic, individually delegated bindings for the isolated U05/U09 demonstration."""
from contextlib import closing
from hashlib import sha256
import json
from pathlib import Path
from runpy import run_path
import secrets
import sqlite3
import subprocess
import sys
from time import time

ROOT=Path(__file__).resolve().parents[2]
sys.path[:0]=[str(ROOT),str(ROOT/"src"),str(ROOT/"tests/validation"),str(ROOT/"tests/planning")]
from adapters.analytics import LocalSource,METRIC,SemanticQueries
from adapters.engineering import EngineeringReports
from capability_fixture import planning_fixture
from eaief.observability import RunLedger,digest,wire
from eaief.ui.view_5 import PlanReview
from eaief.ui.view_9 import EvaluationOps
from ops.deploy.manager import Deployments,PROFILES,ROLES,initialize
from validation_fixture import validation_fixture

TENANT="site_east"


def register_review(stack,inputs,pg,directory,*,query_python,dbt_python,validator_python,packages,schemas):
    directory.mkdir(parents=True,exist_ok=False)
    original=ROOT/"evidence/W08-T02/attempt-003"
    bundle=original/"source-base.bundle"
    if sha256(bundle.read_bytes()).hexdigest()!=json.loads((original/"manifest.json").read_bytes())["evidence"]["source-base.bundle"]:
        raise ValueError("Registered engineering source mismatch")
    repo=directory/"checkout"
    subprocess.run(["git","init","--quiet",str(repo)],check=True)
    subprocess.run(["git","-C",str(repo),"fetch","--quiet",str(bundle),"HEAD"],check=True)
    subprocess.run(["git","-C",str(repo),"checkout","--quiet","FETCH_HEAD"],check=True)
    base=subprocess.check_output(["git","-C",str(repo),"rev-parse","HEAD"],text=True).strip()
    sources=directory/"source"
    subprocess.run([query_python,"-I","-B",str(ROOT/"tests/analytics/source_cases.py"),str(inputs),str(sources),"sqlite"],check=True)
    task="review-plans"
    oracle=json.loads((sources/"oracle.json").read_bytes())["clean"]
    params=dict(METRIC,cutoff=20,role="sim-a-reader",watermark=oracle["watermark"])
    env=stack.enter_context(planning_fixture(inputs,pg,directory/"planning",task=task,query_parameters=params,profile_change={"base_commit":base}))
    planner=env["planner"]
    packet=planner.propose(env["context_ref"],"query",params)
    val=stack.enter_context(validation_fixture(inputs,pg,directory/"validation",planning=(env,packet)))
    def binding(db,watermark):
        return LocalSource(TENANT,"analyst","sim-a-reader","isolated/"+task,"sqlite",db,watermark)
    query=SemanticQueries(planner,inputs,query_python,[binding(sources/"clean.db",oracle["watermark"])])
    emitted=query.execute(packet["reference"])
    if emitted["status"]!="ok": raise ValueError("Bound query failed " + str(emitted))
    artifact,*_=val["register"]("proposed-result",gold=oracle["rows"],artifact_rows=emitted["rows"],readback_rows=oracle["rows"])
    versions={}
    tables=run_path(str(ROOT/"tests/engineering/reports.py"))["DATA"]
    for v in ("v1","v2"):
        rows=json.loads((inputs/"E3/integration/evidence-report-q11"/v/"source.json").read_bytes())
        dbfile=directory/(v+".sqlite")
        with closing(sqlite3.connect(dbfile)) as db,db:
            for table,fields in tables.items():
                db.execute("CREATE TABLE "+table+"("+fields+")")
                db.executemany("INSERT INTO "+table+" VALUES("+",".join("?" for _ in fields.split(","))+")",rows[table])
        versions[v]=binding(dbfile,digest(wire(rows)))
    auth=directory/"build-authority.sqlite"
    with closing(sqlite3.connect(auth)) as db,db:
        db.executescript((ROOT/"adapters/engineering/policy.sql").read_text("utf8"))
        for team in ("A","B"): db.execute("INSERT INTO team_access VALUES(?,?,?,?)",(TENANT,"analyst",team,"build"))
    reports=EngineeringReports(planner,inputs,dbt_python,validator_python,packages,schemas,directory/"ci",auth,
        repository=env["profile"]["repo_ref"],repository_path=repo,base_commit=base,sources=versions)
    ids={"plan-analyst":"analyst","plan-engineer":"engineer","plan-reviewer":"reviewer"}
    roles={"analyst":(("query","action"),("propose_query","propose_action","preview_sql","impact")),
           "engineer":(("engineering",),("propose_engineering","ci_report","impact")),
           "reviewer":(("query","engineering","action"),("validate","impact"))}
    def resolve(p):
        if p["tenant"]!=TENANT or ids.get(p["actor"])!=p["role"]: raise PermissionError("No delegated planning identity")
        kinds,operations=roles[p["role"]]
        return dict(env,kinds=kinds,operations=operations,template=inputs/"F11/input_v1/pilot/query_sqlite.sql",queries=query,
                    engineering=reports,validator=val["validator"],subject=artifact,subject_plan=packet["digest"])
    view=PlanReview(resolve,directory/"view.sqlite")
    return view,ids,dict(env=env,port=reports,validator=val,query=query)


def register_ops(inputs,directory):
    directory.mkdir(parents=True,exist_ok=False)
    blobs=directory/"blobs"
    blobs.mkdir()
    def put(value):
        raw=wire(value)
        pin=digest(raw)
        (blobs/pin).write_bytes(raw)
        return pin
    original=ROOT/"evidence/X-SCOPE-W12-T03/attempt-001"
    approved=json.loads((original/"registered-inputs.json").read_bytes())["approved"]
    all_runs={}
    for line in (original/"receipts.jsonl").read_bytes().splitlines():
        item=json.loads(line)
        env=item["observation"]
        pin=put(env)
        if pin!=item["sha256"]: raise ValueError("Independent receipt mismatch")
        names=("manifest_digest","model_version","adapter_version","gold_version","policy_epoch","snapshot_digest")
        manifest=all_runs.setdefault(item["run"],{"bindings":{k:env["record"][k] for k in names},"expected":{}})
        manifest["expected"][wire(item["key"]).decode()]=pin
    if {name:digest(wire(m)) for name,m in all_runs.items()}!=approved: raise ValueError("Run preregistration changed")
    index=dict(tenant=TENANT,format="eaief-local-evaluation-v1",runs={k:put(dict(m,run=k)) for k,m in all_runs.items()},
        events=[put(x) for x in json.loads((original/"event-source.json").read_bytes())])
    raw=wire(index)
    (directory/"index.json").write_bytes(raw)
    idx=digest(raw)
    policy=directory/"grants.sqlite"
    operations={"ops-evaluator":("evaluator",("report","replay","submit")),"ops-auditor":("auditor",("report",)),
                "ops-importer":("import",("collect","submit","report"))}
    tokens={a:secrets.token_urlsafe(32) for a in operations}
    with closing(sqlite3.connect(policy)) as db,db:
        db.execute("CREATE TABLE grants(token_hash,tenant,environment,scope,operation,expires REAL,enabled INTEGER)")
        for a,(_,ops) in operations.items():
            db.executemany("INSERT INTO grants VALUES(?,?,?,?,?,?,1)",[(digest(tokens[a].encode()),TENANT,"SIM",idx,k,time()+3600) for k in ops])
    run_db=directory/"runs.sqlite"
    def ledger(a):
        return RunLedger(run_db,directory,idx,TENANT,inputs/"F11/tests/benchmark_record.schema.json",access=(policy,tokens[a],"SIM"))
    import_book=ledger("ops-importer")
    import_book.collect()
    for name,m in all_runs.items():
        import_book.submit(name,"isolated-intake",[[json.loads(k),v] for k,v in m["expected"].items()])
    deploy_db=directory/"deployment.sqlite"
    initialize(deploy_db)
    port=Deployments(deploy_db,TENANT,secrets.token_bytes(32))
    identities={"ops-evaluator":"evaluator","ops-auditor":"auditor","ops-admin":"admin","ops-check":"SRE","ops-release":"admin",
                "ops-backup":"SRE","ops-restore":"SRE"}
    duties={"ops-auditor":("health",),"ops-admin":("health","config_propose"),"ops-check":("health","config_validate","verify_restore"),
            "ops-release":("health","config_activate","restore_enable_traffic"),"ops-backup":("health","backup"),"ops-restore":("health","restore_isolated")}
    access={}
    with closing(sqlite3.connect(deploy_db)) as db,db:
        db.execute("INSERT INTO live(tenant,profile) VALUES(?,?)",(TENANT,"local"))
        for actor,commands in duties.items():
            per_role={role:secrets.token_urlsafe(32) for role in {ROLES[v] for v in commands}}
            for role,key in per_role.items():
                db.execute("INSERT INTO authority VALUES(?,?,?,?,?,?,1)",(digest(key.encode()),TENANT,"local",role,actor,time()+3600))
            access[actor]={verb:per_role[ROLES[verb]] for verb in commands}
    def resolve(p):
        actor=p["actor"]
        if p["tenant"]!=TENANT or identities.get(actor)!=p["role"]: raise PermissionError("No delegated operations identity")
        return dict(runs={k:ledger(actor) for k in all_runs} if actor in operations else {},
                    profiles={"local":(port,access[actor])} if actor in duties else {},runner=execute)
    def execute(task,variant,seed):
        n=int(task.removeprefix("FIXTURE-"))+seed
        return dict(status="completed",output=sum(range(n+1)),usage=dict(status="unobservable",input_tokens=None,
            output_tokens=None,cost=None,currency=None,rate_version=None))
    return EvaluationOps(resolve),identities,dict(deploy_db=deploy_db,policy=policy,run_db=run_db,index=idx)
