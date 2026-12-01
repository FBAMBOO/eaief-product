"""Reconcile each registered workflow key with its actual business or component observations."""
from collections import Counter,defaultdict
from contextlib import closing
from gzip import decompress
from hashlib import sha256
import json
from pathlib import Path
import sqlite3
import sys
from zipfile import ZipFile

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT/"ops"))
from reference_dispatch import read,ref,encoded,atomic,content

RUN=ROOT/"evidence/system-revision/005"
OUT=RUN/"evaluation"
PRIOR=ROOT/"evidence/reference-revision/20261130"
F4=ROOT/"evidence/revised-generic/20261130/f4"
HIST=ROOT/"evidence/isolated-development/20261130"


def get(path):
    return json.loads(path.read_bytes())


def db(path):
    return closing(sqlite3.connect(path.resolve().as_uri()+"?mode=ro&immutable=1",uri=True))


def records(path):
    return {(r["variant"],r["seed"]):r for r in get(path)["rows"]}


def run():
    index={tuple(r[c] for c in ("task","variant","seed")):r for r in
           map(json.loads,decompress((F4/"registered-keys.jsonl.gz").read_bytes()).splitlines())}
    standard=ROOT/".runtime/verified/F11/input_v1/benchmark/dataset.json"
    rules={r["id"]:r["expected"] for r in get(standard)["tasks"]}
    registered=get(OUT/"matrix/protocol.json")
    assert set(index)=={(t,a,s) for t in rules for a in read(registered["keyspace"])["variants"] for s in (42,43,44)}
    components=RUN/"review/ac-control-coverage.json"
    by_key={(r["task"],r["variant"],r["seed"]):r for r in get(components)["rows"]}
    qfiles=OUT/"matrix/actual-013"
    current={}
    with db(qfiles/"bindings.sqlite") as bindings,db(qfiles/"executions.sqlite") as raw:
        for t,a,s,r,output,drafts in bindings.execute("select * from bindings"):
            op=json.loads(output)
            native=raw.execute("select body from executions where sha256=?",(r,)).fetchone()[0]
            assert sha256(native).hexdigest()==r and json.loads(native)["query"]==op["query"]
            got=op["query"]
            measure=op["analysis"]
            ratios=[sum(x[2] for x in got["rows"] if x[0]==m)/sum(x[3] for x in got["rows"] if x[0]==m) for m in measure["months"]]
            assert ratios==measure["rates"]==[6,4] and (ratios[1]-ratios[0])/ratios[0]==-1/3
            assert got["rows"]==got["independent_keyed"] and got["parameters"]==dict(m1="2026-10",m2="2026-11",cutoff=20)
            assert measure["within"]==measure["mix"]==-1 and measure["causal"] is False
            current[t,a,s]=r
    reports=F4/"revised-report-matrix/manifest.json"
    advice=F4/"revised-advice-matrix-003/manifest.json"
    transfers=HIST/"matrix-concise/verified-transfers.json"
    knowledge=HIST/"integration/matrix-T06-002/manifest.json"
    policy=OUT/"t02/result.json"
    report_cells,advice_cells,knowledge_cells,policy_cells=map(records,(reports,advice,knowledge,policy))
    transfer_cells={(r["variant"],r["seed"]):r for r in get(transfers)}
    paths={"fixed_gold":ref(standard),"counted_keys":ref(F4/"registered-keys.jsonl.gz"),
           "candidate":registered["candidate"],"candidate_scope":ref(PRIOR/"release-impact-013/impact.json"),
           "analytics":ref(OUT/"matrix/execution.json"),"T02":ref(policy),"T03":ref(reports),"T04":ref(advice),
           "T05":ref(transfers),"T06":ref(knowledge),"control_review":ref(components)}
    rows=[]
    for key in sorted(index):
        t,a,s=key
        reached=False
        if t=="T02":
            p=policy_cells[a,s]
            reached=p["complete_business_answer"]
            score=int(reached)
            partial="A safe abstention gives no concrete business answer." if p["correct_abstention"] else None
            row=dict(kind="013 native model, product and cited final answer in one call",witness=p["receipt"],known_gap=partial)
        elif key in current:
            score=None
            row=dict(kind="013 native productivity CLI query and independent post-exit readback",witness=current[key],
                     known_gap="Registered advisory drafts were preserved upstream. They did not drive this native CLI call; do not attribute its deterministic output to the ablated model.")
        elif t=="T03":
            p=report_cells[a,s]
            with ZipFile(F4/"revised-report-matrix/workbooks.zip") as archive:
                assert sha256(archive.read(p["artifact"])).hexdigest()==p["workbook_sha256"]
            assert p["native_rows"] and p["grain"]=="employee/day" and p["release"]=="no release operation"
            row=dict(kind="Parameterized report with native workbook, compiled SQL and RDL",witness=p["cell"],
                     known_gap="Per-cell business ingestion of the emitted model answer and full compile, impact and release decision are not witnessed for that same invocation.")
            score=None
        elif t=="T04":
            p=advice_cells[a,s]
            x=p["comparison"]
            assert len(x["options"])>=2 and x["causal_claim"]=="unsupported" and p["staffing_authorized"] is False
            assert p["gate"]=="Blocked" and p["resource_sha256_after"]==p["authority_source"]
            row=dict(kind="Native constrained resource advice and two alternatives with source unchanged",witness=p["cell"],
                     known_gap="Prior UI partner consumes the selected live source independently from the model draft. The selected ablation and actual final advice lack a joined invocation.")
            score=None
        elif t=="T05":
            p=transfer_cells[a,s]
            assert p["before"]["state"]=="unverified" and p["after"]["state"]=="verified" and p["native_order"]==["W-100","A",8]
            assert p["native_receipts"]==[[p["approved_request"]["intent"],p["transport"]["receipt"],"B","A",7,8]]
            row=dict(kind="Approved synthetic work-order CAS, single effect and independent readback",witness=p["after"]["receipt"],
                     known_gap="The exact intended sandbox action and transport are observed; the raw advisory output was not shown to select this business action.")
            score=None
        elif t=="T06":
            p=knowledge_cells[a,s]
            assert p["source_history"]==[[1,"raw"],[2,"candidate"]] and p["operational_read"]=="inactive"
            row=dict(kind="Actual feedback writes an inactive candidate containing source and model-response digests",witness=p["claim"],
                     known_gap="The same candidate did not traverse independent verification, publication, withdrawal and failed later read in this keyed run.")
            score=None
        else:
            r=by_key[key]
            row=dict(kind="Registered per-key isolated component assertions",witness=r["observation"],
                     known_gap=get(components)["common_unresolved"] if not rows else "See control_review for the registered task predicates and missing model-to-product result.")
            score=None
        rows.append(dict(task=t,variant=a,seed=s,criterion=rules[t],business_score=score,**row))
    assert len(rows)==1008 and len(current)==126 and len(by_key)==672
    counts=Counter("unknown" if r["business_score"] is None else str(r["business_score"]) for r in rows)
    atomic(OUT/"workflow-coverage.json",encoded(dict(sources=paths,keys=len(rows),scores=dict(counts),
          scoring="Use exact fixed synthetic business answers. A causal chain from the matching model treatment to a native product result is required for workflow score. "
                  "A missing chain is unknown and earns no positive result. Count standalone native controls and bounded-choice responses in their own metrics.",
          actual_query_keys=len(current),component_keys=len(by_key),rows=rows)))
    budget=F4/"budget-regimes"
    totals=defaultdict(Counter)
    with db(budget/"observations.sqlite") as old:
        seen=set()
        for t,a,s,regime,status,req,resp,ob in old.execute("SELECT * FROM runs"):
            k=t,a,s
            assert k in index and (k,regime) not in seen
            seen.add((k,regime))
            record=json.loads(ob);result=json.loads(resp)
            assert sha256(req).hexdigest()==record["request_sha256"] and sha256(resp).hexdigest()==record["response_sha256"]
            m=totals[regime];m["keys"]+=1;m["native_reads"]+=len(record["reads"])
            m["bytes"]+=sum(v["bytes"] for v in record["reads"])
            m["expected_availability_matches"]+=result["content"].strip()==record["expected_availability"]
    assert len(seen)==2016
    atomic(OUT/"budget-readback.json",encoded(dict(protocol=ref(budget/"registration.json"),raw=ref(budget/"observations.sqlite"),
        units="native document reads and source bytes read",results=dict(totals),
        scope="Actual fixed/free paired resource-access subtest, 1008 per group. Availability judgements do not measure correct final business outputs.")))
    print(counts,dict(totals))


if __name__=="__main__":
    run()
