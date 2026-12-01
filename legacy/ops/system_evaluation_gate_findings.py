"""Exercise original findings 03, 04 and 14 on the exact admitted 018 archive."""
from contextlib import closing
from copy import deepcopy
from dataclasses import asdict
from hashlib import sha256
from itertools import product
import json
from pathlib import Path
from random import Random
import sqlite3
import subprocess
import sys
from tempfile import TemporaryDirectory,gettempdir
from time import perf_counter
sys.path.insert(0,str(Path(__file__).resolve().parent))
import system_evaluation_matrix_016 as study
f=study.fixed
OUT=study.BASE.parent/"findings/gate-findings-018/run-001"
CAND=study.BASE.parent/"release-018/candidate/EAIEF-REF.zip"
OLD=study.BASE/"W12-A05-remediation-018"
SAMPLES=f.ROOT/"evidence/W06-T03/independent-core-blind-001/released-inputs.json"
KEYS=("W12-F03","W12-F04","W12-F14")
CARDS=f.ROOT/"baseline-revisions/CR-F2-005/tasks/session_cards.json"

def expectations():
    tv=[False,None,True];cases=[]
    term=lambda v:dict(op="const",value=v)
    for a,b in product(range(3),repeat=2):
        for op,pos in (("and",min(a,b)),("or",max(a,b))):
            cases.append(dict(label=f"{op}-{a}-{b}",expression=dict(op=op,args=[term(tv[a]),term(tv[b])]),answer=tv[pos]))
    for i in range(3):cases.append(dict(label=f"not-{i}",expression=dict(op="not",arg=term(tv[i])),answer=tv[2-i]))
    nested=term(True)
    for _ in range(18):nested=dict(op="not",arg=nested)
    for label,expr in (("unknown_path",dict(op="exists",path="local.unregistered")),("depth",nested),("node_limit",dict(op="and",args=[term(True)]*256))):
        cases.append(dict(label=label,expression=expr,answer=None))
    rng=Random(731608)
    graphs=[]
    for size in (4,8,12,20):
        for trial in range(3):
            nodes=[f"requirement-{i:02}" for i in range(size)]
            edges={n:[v for v in nodes[:i] if rng.random()<.32] for i,n in enumerate(nodes)}
            missing=nodes[rng.randrange(max(1,size//2))]
            expected={}
            for n in nodes:expected[n]=n!=missing and all(expected[p] for p in edges[n])
            graphs.append(dict(seed=731608,edges=edges,missing=missing,expected=expected))
    return dict(truth=cases,graphs=graphs,timing_bound_seconds_per_business_decision=15,
        F03=dict(missing="NotEvaluated",valid_abstention="NotApplicable",no_authority="Blocked",high_without_approval="Blocked",low_no_change="Ready"),
        F14=dict(stages={"G0":"intake","G1":"discovery","G2":"draft","G3":"probe","G4":"execute","G6":"publish"},metadata_only_stage="G1",
            limited_source="catalog-A",permit="permit",metadata_fields=["metadata","version"],model_request_count=1,limit_output=2))

def evaluate(home):
    inputs=home/".runtime/verified";sys.path[:0]=[str(home/"src"),str(home/"tests/context"),str(inputs/"F11/f1/p04")]
    import eaief
    eaief.__path__=[str(home/"src/eaief")]
    from eaief.gates.profiles import ProfileGate,encoded,sha
    import gate,run as fixture
    panel=f.read(OUT/"oracle.json");checks={n:[] for n in KEYS}
    def check(node,label,seen,expected,receipt=None):
        checks[node].append(dict(label=label,observed=seen,expected=expected,ok=seen==expected,receipt=receipt))
    token="isolated-source-reader-018"
    auth=OUT/"policy-authority.sqlite";ledger=OUT/"service-observations.sqlite"
    svc=ProfileGate(inputs,auth,ledger,token=token,clock=lambda:100)
    with closing(sqlite3.connect(auth,isolation_level=None)) as db:
        db.executescript((home/"src/eaief/gates/profiles/authority.sql").read_text())
        def doc(task,stage="G1",cap="CAP-02",risk=3):
            b=gate.Binding(task=task,stage=stage)
            template=fixture.fixture([cap],stage,dict.fromkeys(gate.DIMENSIONS,risk),b)
            return {k:v for k,v in template.items() if k not in ("registry","binding")}|{"binding":asdict(b)}
        def put(d):
            b=d["binding"];k=b["tenant"],b["subject"],b["task"],b["stage"]
            db.execute("INSERT INTO task_specs VALUES(?,?,?,?,1,?) ON CONFLICT DO UPDATE SET document=excluded.document,serial=serial+1",(*k,encoded(d)))
            db.execute("INSERT OR IGNORE INTO grants VALUES(?,?,?,?,?,1,90000)",(sha(token),*k))
        def event(d):
            put(d);start=perf_counter();r=svc.evaluate(d["binding"]["task"],d["binding"]["stage"])
            return r,perf_counter()-start
        def add(d,n,condition=None,dependencies=()):
            b=d["binding"];base=deepcopy(next(iter(gate.select(svc.registry,d["caps"],b["stage"]).values())))
            base.update(id=n,origin="dynamic",level="hard",dependencies=list(dependencies),alternatives=[],condition=condition or dict(op="const",value=True))
            base["source_constraints"]["field"]=n
            d.setdefault("obligations",{})[n]=dict(binding=b,author="SIM-policy-author",validator="SIM-independent-policy-service",verified=True,rule=base)
            d["evidence"][n]=[fixture.proof(base,gate.Binding(**b),i) for i in range(base["evidence_rule"]["min_independent_roots"])]
        def state(node,label,d,expected):
            r,_=event(d);check(node,label,r["decision"],expected,r["receipt_id"])
        F3,F4,F14=KEYS
        d=doc("missing-profile");d["caps"]=["CAP-99"];state(F3,"unloaded capability profile",d,"NotEvaluated")
        d=doc("business-learning","G7");d["facts"]["learning_requested"]=False
        state(F3,"no-learning without authorized reason",d,"Blocked")
        d["na_grant"]=dict(binding=deepcopy(d["binding"]),issuer="M10",reason="isolated contract has no learning action",expires=101)
        state(F3,"scoped recorded non-applicable profile",d,"NotApplicable")
        d=doc("risky-action","G4","CAP-05");d["facts"].update(needs_approval=False);d["facts"].pop("issued_approval")
        state(F3,"higher risk state change always requires independently signed approval",d,"Blocked")
        d=doc("low-read","G4","CAP-02",risk=0);d["facts"].update(state_change=False,needs_approval=False);d["facts"].pop("issued_approval")
        state(F3,"low-risk no-change branch",d,"Ready")
        profile_records=[json.loads(x) for x in (OLD/"legacy/checks.jsonl").read_bytes().splitlines()]
        for row in profile_records:
            if any(text in row["case"] for text in ("/expected floor","/cannot remove/","/empty floor","/durable addition","/new evidence","typed proposed floor")):
                check(F3,row["case"],row["actual"],row["expected"],"same_candidate_legacy/declared-floor")
        for case in panel["truth"]:
            d=doc("organization-policy-"+case["label"]);add(d,"synthetic-hours-policy",case["expression"])
            r,lag=event(d);truth=case["answer"];want=({True:"satisfied",False:"not_applicable",None:"unknown"})[truth]
            actual=r["results"].get("synthetic-hours-policy",{}).get("status")
            check(F4,case["label"]+" ternary decision",actual,want,r["receipt_id"])
            check(F4,case["label"]+" host decision",r["decision"],"Blocked" if truth is None else "Ready",r["receipt_id"])
            check(F4,case["label"]+" local execution seconds below fixed limit",lag<panel["timing_bound_seconds_per_business_decision"],True,dict(elapsed=lag,receipt=r["receipt_id"]))
        for i,g in enumerate(panel["graphs"]):
            d=doc("organization-graph-"+str(i))
            for rid,dependencies in g["edges"].items():add(d,rid,dependencies=dependencies)
            removed=d["evidence"].pop(g["missing"])
            r,t=event(d)
            observed={rid:r["results"][rid]["status"]=="satisfied" for rid in g["edges"]}
            check(F4,f"graph-{i}/blocked closure",observed,g["expected"],dict(seconds=t,receipt=r["receipt_id"]))
            d["evidence"][g["missing"]]=removed;state(F4,f"graph-{i}/monotone restoration",d,"Ready")
            nodes=list(g["edges"]);rule=d["obligations"][nodes[0]]["rule"];rule["dependencies"]=[nodes[-1]]
            d["obligations"][nodes[-1]]["rule"]["dependencies"]=[nodes[0]]
            r,t=event(d);check(F4,f"graph-{i}/isolate unsupported mutual dependency",r["reason"],"dependency_cycle",r["receipt_id"])
            state(F4,f"graph-{i}/unaffected tenant task still usable",doc("neighbor-"+str(i)),"Ready")
        for label,overrides in (("empty alternative",dict(alternatives=[[]])),("outside closure",dict(dependencies=["missing"]))):
            d=doc("nonclosed-"+label);add(d,"outside");d["obligations"]["outside"]["rule"].update(overrides)
            r,t=event(d);check(F4,label,r["reason"],"unresolved_dependency",r["receipt_id"])
        for stage,name in panel["F14"]["stages"].items():
            d=doc("stage-operation-"+stage,stage)
            r,_=event(d);req=next(k for k,v in r["results"].items() if v["status"]=="satisfied" and v["level"]=="hard")
            d["evidence"].pop(req)
            b=d["binding"];bounds=dict(calls=1,cost=1,tokens=1,bytes=1,duration=1)
            proposal=dict(source="catalog-A",tenant=b["tenant"],scope=b["scope"],permit="permit",op="discover",query="registered hours evidence",fields=["metadata"],
                targets=[req],bounds=bounds,risk_reduction=1)
            d["probe"]=dict(candidates=[proposal],budget=bounds,max_rounds=2,no_progress=1,deadline=2)
            db.execute("INSERT INTO probe_observations VALUES(?,?,?,?,?,?,?,?,?)",(b["tenant"],b["subject"],b["task"],b["scope"],b["epoch"],b["snapshot"],"catalog-A",proposal["query"],req))
            put(d);native=svc.enrich(b["task"],stage);check(F14,name+" metadata access",len(native["reads"]),int(stage=="G1"),native)
            if stage=="G1":
                check(F14,"source feedback identified exact requirement",[native["reads"][0]["count"],native["unresolved"]],[1,[]],native)
                check(F14,"metadata cannot mark underlying content verified",svc.evaluate(b["task"],stage)["decision"],"Blocked",native["receipt"])
                retry=ProfileGate(inputs,auth,ledger,token=token,clock=lambda:100).enrich(b["task"],stage)
                check(F14,"same task query after restart charges no additional units",[retry["reads"],retry["used"]],[[],native["used"]],retry)
                for facet,override in (("source",dict(source="SIM-not-authorized")),("field",dict(fields=["unregistered_field"])),("operation",dict(op="publish")),("scope",dict(scope="other-sim")),("permit",dict(permit="deny"))):
                    d["probe"]["candidates"]=[proposal|override];put(d)
                    e=svc.enrich(b["task"],stage);check(F14,"separate low-risk policy "+facet,[e["reason"],e["reads"]],["denied",[]],e)
    model_recovery(home,checks)
    f.atomic(OUT/"checks.json",f.encoded(checks))

def model_recovery(home,checks):
    from eaief.context import ContextService
    from eaief.budget import BudgetLedger
    from context_fixture import authority
    from native_model import LocalModel
    inputs=home/".runtime/verified";tmp=Path(gettempdir()).resolve()
    sample=next(v for v in f.read(SAMPLES) if v["case"]=="2812b1e774dc20")
    model=LocalModel(inputs,tmp/"e3q11-llama",tmp/"eaief_f2_public_assets_v1/qwen2.5-0.5b-instruct-q4_k_m.gguf")
    dbfile=OUT/"native-model-receipts.sqlite";wallet=OUT/"model-budget.sqlite";tick=[100]
    def book():return BudgetLedger(wallet,dbfile,clock=lambda:tick[0])
    with closing(sqlite3.connect(dbfile)) as r,r:
        r.execute("CREATE TABLE effects(intent TEXT PRIMARY KEY,step TEXT,fence INTEGER,wire BLOB,output BLOB)")
    with TemporaryDirectory(prefix="e3finding-model-") as tmpdir,model.server() as infer,authority(inputs,tmp/"eaief-dev-51fad9a6/core-pg/pgsql/bin",Path(tmpdir),[sample]) as env:
        svc=ContextService(env["catalog"],env["gate"],Path(tmpdir)/"contexts.sqlite",model.tokenize,env["resolve_credential"])
        ref=svc.prepare(sample["case"],sample["question"],"reference");context=svc.reopen(ref);tokens=model.tokenize(context["prompt"]);cap=len(tokens)+2
        step="retrieve-synthetic-hours";intent="reading-1"
        q=book();q.initialize(dict(tokens=cap,external=1));prompt_ref=q.add(step,context["prompt"],dict(tokens=cap,external=1))
        q.add("retry",context["prompt"],dict(tokens=cap,external=1));fence=q.claim(step,1,"SIM-local-worker",10)
        assert q.start_effect(step,"SIM-local-worker",fence,intent)
        pending=book().reconcile(step)
        def receive(task,arm,raw):
            body=json.loads(raw);assert body["prompt"]==tokens and body["n_predict"]==2
            output=infer(raw)
            with closing(sqlite3.connect(dbfile)) as db,db:db.execute("INSERT INTO effects VALUES(?,?,?,?,?)",(intent,step,fence,raw,f.encoded(output)))
            return output
        env["handler"][0]=receive
        result=svc.deliver(ref)
        before=book().inspect()
        q.cancel_or_expire(step,cancel=True)
        after=book().reconcile(step);repeat=book().reconcile(step);next_claim=book().claim("retry",1,"other",5)
        with closing(sqlite3.connect(dbfile.as_uri()+"?mode=ro",uri=True)) as db:
            raw,out=db.execute("SELECT wire,output FROM effects").fetchone()
        native=json.loads(out);inferred=native["tokens_predicted"];posted=json.loads(raw)
        observation=dict(ref=ref,prompt_ref=prompt_ref,limit=cap,input=len(posted["prompt"]),native_output=inferred,wire_sha=sha256(raw).hexdigest(),response_sha=sha256(out).hexdigest(),
            model_returned=result,receiver_count=len(env["receiver"]),pending=pending,after=after,repeat=repeat,next_claim=next_claim,before=before,final=book().inspect())
        f.atomic(OUT/"model-recovery.json",f.encoded(observation))
        for name,seen,want in (("unobserved effect must await receipt",pending,"reconciling"),("real native inference within frozen budget",len(posted["prompt"])+inferred<=cap,True),
            ("exactly one receiver",len(env["receiver"]),1),("new handle readback completes and repeat does not charge again",[after,repeat],["completed","completed"]),
            ("second claim exceeding fixed authorization",next_claim,None)):
            checks["W12-F14"].append(dict(label=name,observed=seen,expected=want,ok=seen==want,receipt="model-recovery.json"))

def run():
    OUT.mkdir(parents=True,exist_ok=True)
    path=OUT/"registration.json"
    if (OUT/"end.json").exists():raise ValueError("Existing finding result")
    plan=expectations();oracle=OUT/"oracle.json";f.atomic(oracle,f.encoded(plan))
    pointer=f.read(study.BASE.parent/"dispatch/current.json")["ledger"];ledger=f.read(f.ROOT/pointer["path"]);assert ledger["reference_candidate"]==f.ref(CAND)
    cards={c["id"]:c for c in f.read(CARDS)["tasks"] if c["id"] in KEYS}
    for node in KEYS:assert not ledger["nodes"][node]["waiting_on"] and ledger["nodes"]["S-SCOPE-"+node]["state"]=="AUTO_ADMITTED"
    frozen=dict(registered_at=f.now(),candidate=f.ref(CAND),source_class="SYNTHETIC",cards=f.ref(CARDS),ledger=pointer,
        scope={n:ledger["nodes"]["S-SCOPE-"+n]["receipt"] for n in KEYS},criteria={n:cards[n]["finding"] for n in KEYS},oracle=f.ref(oracle),runner=f.ref(Path(__file__).resolve()),
        reused=[f.ref(p) for p in (OLD/"legacy/checks.jsonl",OLD/"legacy/reports.sqlite",OLD/"query-recovery/result.json",
            OLD/"original-cases/native/checks.json",OLD/"original-cases/native/native.json",study.BASE/"q06-release-018/result.json",SAMPLES)],
        separation="Independent policy authority, separate durable service reports and scoped GGUF receiver; synthetic reference installation.")
    f.atomic(path,f.encoded(frozen));start=f.now()
    with TemporaryDirectory(prefix="e3finding-dist-") as tmp:
        home=Path(tmp).resolve();f.candidate_env.CANDIDATE=CAND;f.candidate_env.stage(home,"trial")
        proc=subprocess.run([f.SERVICE,"-I","-B","-X","utf8",__file__,home],cwd=home,capture_output=True)
    f.atomic(OUT/"worker.log",proc.stdout+proc.stderr)
    if proc.returncode:raise RuntimeError(proc.stderr.decode("utf8","replace")[-800:])
    checks=f.read(OUT/"checks.json")
    end=dict(registration=f.ref(path),started=start,finished=f.now(),actual=[f.ref(p) for p in sorted(OUT.iterdir()) if p.is_file() and p!=path],
        counts={n:dict(total=len(checks[n]),passed=sum(v["ok"] for v in checks[n])) for n in KEYS})
    f.atomic(OUT/"end.json",f.encoded(end))
if __name__=="__main__":
    if len(sys.argv)>1:evaluate(Path(sys.argv[1]))
    else:run()
