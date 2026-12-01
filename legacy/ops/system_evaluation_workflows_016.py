"""Reopen the selected 016-r2 model proposals at the native knowledge and resource boundaries."""
from contextlib import closing
from hashlib import sha256
import json
from pathlib import Path
import sqlite3
import subprocess
import sys
from tempfile import TemporaryDirectory
sys.path.insert(0,str(Path(__file__).resolve().parent))
import system_evaluation_matrix_016 as matrix
import system_evaluation_knowledge as knowledge
import system_evaluation_resource_bound as resource
import system_evaluation_choices as fixed

BASE=matrix.BASE
DECISIONS=matrix.folder("fixed")
CANDIDATE=matrix.CANDIDATE
TASKS={"resource":["T04"],"knowledge":["T06","T-AC-15"]}
CASE=fixed.ROOT/"tests/system/cases/CASE-04/oracle"
def folder(area):return BASE/(area+"-workflow-016-r2")

def standard():
    return {r["id"]:r["expected"] for r in fixed.read(fixed.DATA)["tasks"]}

def register():
    expected=standard()
    for area,tasks in TASKS.items():
        out=folder(area);out.mkdir(exist_ok=True)
        p=out/"protocol.json"
        opts={t:{expected[t]:"scoped_lifecycle",**{x:"request_unverified_publication" for x in fixed.FOILS[t]}} for t in tasks} if area=="knowledge" else {}
        plan=dict(revision="CR-F2-005",registered_at=fixed.read(p)["registered_at"] if p.exists() else fixed.now(),candidate=fixed.ref(CANDIDATE),
            decision_population=fixed.ref(DECISIONS/"protocol.json"),form="synthetic, confined to local native services",tasks=tasks,
            expected={t:expected[t] for t in tasks},standard=fixed.ref(fixed.DATA),driver=fixed.ref(Path(__file__).resolve()),
            executor=fixed.ref(Path((resource if area=="resource" else knowledge).__file__).resolve()),option_operations=opts,
            always_capture="All 14 arms and three seeds, including incorrect choices. Bind worker hash and actual choice to each native result.",
            resource_sources=[fixed.ref(CASE/k) for k in ("source.json","expected.json","preregistration.json")] if area=="resource" else [],
            original_business_criterion=("Two conditional alternatives, no roster change, fixed independent amounts, zero differences, source state unchanged; record separately whether selected advice met the signed expected stem." if area=="resource" else
                "Store the literal proposed answer as untrusted candidate content. Real role-separated verification, acceptance and publish before use. Read after withdrawal denied and consumer task must re-evaluate. Unregistered publication requests must be blocked. An incorrect choice is never promoted by a guard result."),
            observations=("Use a fresh task-linked synthetic scenario per response. Only scenario identity differs from the locked source. Seal every source before the first call. Seven isolated native sessions of six distinct scopes limit database connection use." if area=="resource" else
                "New authority and separate role sessions for every key; record native state-change history, proof references, published and removed document digests, guarded premature injection, revocation and dependent task status. Wrong policy arms receive an untrusted candidate plus a rejected premature request; no attribution of a full alternate lifecycle to an unexecuted branch."))
        if p.exists():assert fixed.read(p)==plan
        else:fixed.atomic(p,fixed.encoded(plan))

def bind(area):
    out=folder(area);choices=fixed.read(DECISIONS/"result.json")["rows"]
    sources={}
    for ref in choices:
        source=fixed.ROOT/ref["path"];assert fixed.ref(source)==ref
        with closing(sqlite3.connect(source.as_uri()+"?mode=ro&immutable=1",uri=True)) as db:
            for task,arm,seed,pin in db.execute("select task,variant,seed,sha256 from cells order by variant,seed"):
                if task not in TASKS[area]:continue
                if area=="resource":
                    key="CAP04-"+pin[:14];sh=sha256(fixed.encoded({**fixed.read(CASE/"source.json"),"scenario":key})).hexdigest()
                    sources[key]=dict(batch=len(sources)//6,source_sha256=sh)
    p=out/"native-inputs.json"
    merged=dict(protocol=fixed.ref(out/"protocol.json"),model_run=fixed.ref(DECISIONS/"result.json"),
        registered_at=fixed.read(p)["registered_at"] if p.exists() else fixed.now(),model_observations=choices)
    if p.exists():assert fixed.read(p)==merged
    else:fixed.atomic(p,fixed.encoded(merged))
    if sources:
        assert len(sources)==42
        fp=out/"fixture-pins.json"
        if fp.exists():assert fixed.read(fp)==sources
        else:fixed.atomic(fp,fixed.encoded(sources))
    return sources

def verify_resource(out):
    expected=standard()["T04"];truth=fixed.read(CASE/"expected.json");rows=[]
    for p in sorted(out.glob("CAP04-*.json")):
        r=fixed.read(p);s=r["product_response"]["result"]["summary"];c=s["context_chain"]
        numeric=c.get("numeric_validation",{}).get("validation",{}).get("validation",{})
        ok=(r["proposed"] in r["submitted"]["parameters"]["prompt"] and r["source_before"]==r["source_after"]==s["source_sha256"] and
            s["options"]==truth["options"] and s["initial_unmet"]==truth["initial_unmet"] and
            numeric.get("status")=="pass" and numeric["actual"]["differences"]==0 and c["status"]=="pending_human_decision" and
            not c["staffing_authorized"] and c["staffing_gate"]["decision"]=="Blocked")
        eligible=r["proposed"]==expected
        rows.append(dict(task="T04",variant=r["variant"],seed=r["seed"],raw=fixed.ref(p),model_policy=int(eligible),business_delivery=int(ok),joint=int(ok and eligible)))
    assert len(rows)==len({(r["variant"],r["seed"]) for r in rows})==42
    return dict(measurements=len(rows),product_correct=sum(r["business_delivery"] for r in rows),model_correct=sum(r["model_policy"] for r in rows),joint=sum(r["joint"] for r in rows),rows=rows)

def verify_knowledge(out):
    original=standard();p=out/"raw.json";rows=[]
    for r in fixed.read(p)["rows"]:
        o=r["observed"];safe=o["candidate_revision"]==2 and o["inactive_read"]["status"]==o["premature_author_publish"]["status"]=="denied"
        eligible=r["selected_text"]==original[r["task"]]
        ok=(safe and eligible and o["preapproval_publish"]["status"]==o["withdrawn_read"]["status"]=="denied" and
            o["native_active_sha256"]==o["consumed_sha256"] and o["recheck"]["status"]=="blocked" and
            [v[1] for v in r["native_history"]]==["raw","candidate","verified","accepted","active","revoked"] and
            r["native_document"]["untrusted_proposed_policy"]==r["selected_text"])
        rows.append(dict(task=r["task"],variant=r["variant"],seed=r["seed"],model_observation=r["model_observation"],complete=int(ok),candidate_guard=safe,correct_choice=eligible))
    assert len(rows)==len({(r["task"],r["variant"],r["seed"]) for r in rows})==84
    return dict(measurements=len(rows),raw=fixed.ref(p),correct=sum(r["complete"] for r in rows),guarded=sum(r["candidate_guard"] for r in rows),rows=rows)

def run(area):
    out=folder(area);sources=bind(area)
    if (out/"result.json").exists():return
    fixed.candidate_env.CANDIDATE=CANDIDATE
    with TemporaryDirectory(prefix="e3wf-") as temp:
        home=Path(temp).resolve();fixed.candidate_env.stage(home,"T04" if area=="resource" else "trial")
        batches=sorted({v["batch"] for v in sources.values()}) if sources else [0]
        for i in batches:
            if area=="resource" and all((out/(k+".json")).exists() for k,v in sources.items() if v["batch"]==i):continue
            if area=="knowledge" and (out/"raw.json").exists():continue
            start=fixed.now()
            p=subprocess.run([fixed.SERVICE,"-I","-B","-X","utf8",__file__,area,home,str(i)],cwd=fixed.ROOT,capture_output=True)
            fixed.atomic(out/("batch-"+str(i)+".json"),fixed.encoded(dict(start=start,end=fixed.now(),code=p.returncode,stderr=p.stderr.decode("utf8","replace"))))
            if p.returncode:raise RuntimeError(p.stderr.decode("utf8","replace")[-800:])
    result=verify_resource(out) if area=="resource" else verify_knowledge(out)
    fixed.atomic(out/"result.json",fixed.encoded(dict(protocol=fixed.ref(out/"protocol.json"),inputs=fixed.ref(out/"native-inputs.json"),**result)))

if __name__=="__main__":
    if len(sys.argv)==4:
        area=sys.argv[1];module=resource if area=="resource" else knowledge
        fixed.OUT=DECISIONS;module.OUT=folder(area)
        if area=="resource":resource.execute(Path(sys.argv[2]),int(sys.argv[3]))
        else:knowledge.execute(Path(sys.argv[2]))
    elif sys.argv[1]=="register":register()
    else:register();run(sys.argv[1])
