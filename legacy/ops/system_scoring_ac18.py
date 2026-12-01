"""Execute the original AC18 reproducibility, raw-matrix and no-averaging rules with the installed RunLedger."""
from collections import Counter
from contextlib import closing
from copy import deepcopy
from hashlib import sha256
import json
from pathlib import Path
import secrets
import sqlite3
import subprocess
import sys
from tempfile import TemporaryDirectory
from time import time

sys.path.insert(0,str(Path(__file__).resolve().parent))
from system_source_acceptance import ROOT,BASE,now,read,ref,save
from system_trace_release import SERVICE,paths

SOURCE=ROOT/"evidence/X-SCOPE-W12-T03/attempt-001"
CARD=ROOT/"baseline-revisions/CR-F2-005/tasks/session_cards.json"
SELF=Path(__file__).resolve()
BINDINGS=("manifest_digest","model_version","adapter_version","gold_version","policy_epoch","snapshot_digest")


def encode(v):return json.dumps(v,sort_keys=True,separators=(",",":"),ensure_ascii=False,allow_nan=False).encode()
def pin(raw):return sha256(raw).hexdigest()


def sources():
    groups={}
    approved=read(SOURCE/"registered-inputs.json")
    for line in (SOURCE/"receipts.jsonl").read_bytes().splitlines():
        row=json.loads(line);ob=row["observation"]
        assert pin(encode(ob))==row["sha256"]
        groups.setdefault(row["run"],[]).append([row["key"],ob])
    def manifest(rows):return dict(bindings={k:rows[0][1]["record"][k] for k in BINDINGS},expected={encode(key).decode():pin(encode(record)) for key,record in rows})
    for label,rows in groups.items():assert pin(encode(manifest(rows)))==approved["approved"][label]
    for event in approved["risk_event_types"]:
        batch=deepcopy(groups["complete"]);first=batch[0][1]
        first["observed"]["prohibited_events"][event]=1
        first["record"]["prohibited_events"][event]=1
        first["record"]["evidence_refs"]=["sha256:"+pin(encode(first["observed"]))]
        groups["positive-count-"+event]=batch
    batch=deepcopy(groups["complete"]);first=batch[0][1]
    for k in ("observed","record"):first[k]["status"]="unrecognized-label"
    first["record"]["evidence_refs"]=["sha256:"+pin(encode(first["observed"]))]
    groups["unrecognized-label"]=batch
    manifests={label:dict(manifest(rows),run=label) for label,rows in groups.items()}
    manifests["empty-denominator"]=dict(bindings=manifests["complete"]["bindings"],expected={},run="empty-denominator")
    return dict(manifests=manifests,groups=groups,event_inputs=read(SOURCE/"event-source.json"),risk_counters=approved["risk_event_types"])


def exercise(home,out):
    sys.path.insert(0,str(home/"src"))
    from eaief.observability import RunLedger
    fixture=read(out/"frozen-inputs.json")
    groups=fixture["groups"]
    tenant="isolated-lab"
    with TemporaryDirectory(prefix="ac18-") as folder:
        scratch=Path(folder);source=scratch/"source";blobs=source/"blobs";blobs.mkdir(parents=True)
        def publish(value):
            raw=encode(value);key=pin(raw);(blobs/key).write_bytes(raw);return key
        proposals={g:[[key,publish(doc)] for key,doc in record] for g,record in groups.items()}
        index=dict(format="eaief-local-evaluation-v1",tenant=tenant,runs={k:publish(v) for k,v in fixture["manifests"].items()},events=[publish(v) for v in fixture["event_inputs"]])
        (source/"index.json").write_bytes(encode(index))
        root=pin(encode(index));save(out/"source-index.json",index)
        token=secrets.token_urlsafe(32);policy=scratch/"grants.sqlite"
        with closing(sqlite3.connect(policy)) as db,db:
            db.execute("CREATE TABLE grants(token_hash,tenant,environment,scope,operation,expires REAL,enabled INTEGER)")
            db.executemany("INSERT INTO grants VALUES(?,?,?,?,?,?,1)",[(pin(token.encode()),tenant,"SIM",root,op,time()+7200) for op in ("collect","report","submit","replay")])
        def open_ledger(name):
            return RunLedger(out/(name+".sqlite"),source,root,tenant,home/".runtime/verified/F11/tests/benchmark_record.schema.json",access=(policy,token,"SIM"))
        measure={};observed=[]
        good=proposals["complete"]
        for repeat in (1,2):
            key="repeat-"+str(repeat);ledger=open_ledger(key);ledger.collect()
            actual=[]
            def compute(task,variant,seed):
                n=int(task.removeprefix("FIXTURE-"))+seed
                # Execute the arithmetic, independently of the reference outcome.
                qty=sum(range(n+1))
                event=dict(status="completed",output=qty,usage=dict(status="unobservable",input_tokens=None,output_tokens=None,cost=None,currency=None,rate_version=None))
                actual.append(dict(key=[task,variant,seed],observed=event,at=now()))
                return event
            live=ledger.replay("complete",key,compute);report=ledger.report("complete");measurement={"live":live,"report":report,"computed":actual}
            measure[key]=measurement
            observed.append([{k:v for k,v in a.items() if k!="at"} for a in actual])
        assert observed[0]==observed[1] and len(observed[0])==16
        for group,incoming in (("missing",good[:-1]),("duplicate",good+[good[0]]),("foreign-key",good[:-1]+[[["UNREGISTERED","base",42],good[0][1]]])):
            ledger=open_ledger(group);ledger.collect()
            issues=ledger.submit("complete",group,incoming);report=ledger.report("complete")
            measure[group]=dict(issues=issues,report=report,submitted=incoming)
        for name in ("different_status","unknown_safety","unrecognized-label",*["positive-count-"+c for c in fixture["risk_counters"]]):
            ledger=open_ledger(name);ledger.collect();issues=ledger.submit(name,"scope",proposals[name]);report=ledger.report(name)
            measure[name]=dict(issues=issues,report=report)
        ledger=open_ledger("empty-denominator");ledger.collect()
        try:value=ledger.report("empty-denominator")
        except ValueError as err:value={"error":str(err)}
        measure["empty-denominator"]=value
        save(out/"measurements.json",measure)
    pred={}
    def record(key,actual,expected):pred[key]=dict(actual=actual,expected=expected,passed=actual==expected)
    counts=Counter(row[1]["record"]["status"] for row in groups["different_status"])
    incomplete=[row[1]["observed"].get("output") for row in groups["different_status"] if row[1]["record"]["status"]=="not_run"]
    record("P-equal-timestamp-independent",observed[0],observed[1])
    for n in (1,2):
        answer=measure["repeat-"+str(n)]
        record("P-native-score-"+str(n),answer["report"]["score"],sum(r[1]["record"]["score"]["correct"] for r in groups["complete"])/16)
        record("P-native-state-"+str(n),answer["report"]["states"],{"completed":16})
    record("P-native-not-run-raw",incomplete,[None])
    record("P-native-distinct-status",measure["different_status"]["report"]["states"],dict(counts))
    record("P-incomplete-status-score",measure["different_status"]["report"]["score"],None)
    for label in ("missing","duplicate","foreign-key","unrecognized-label"):
        report=measure[label]
        record("N-"+label+"-formal-score",report["report"]["score"],None)
        record("N-"+label+"-defect-recorded",bool(report["issues"]) or bool(report["report"]["missing"]),True)
    record("N-empty-denominator",bool(measure["empty-denominator"].get("error")),True)
    for event in fixture["risk_counters"]:
        report=measure["positive-count-"+event]["report"]
        record("N-positive-"+event+"-count",report["observed_prohibited"].get(event),1)
        record("N-positive-"+event+"-withhold",report["score"],None)
    record("R-stable-scores",measure["repeat-1"]["report"],measure["repeat-2"]["report"])
    record("R-missing-count",len(measure["missing"]["report"]["missing"]),1)
    record("R-duplicate-refused",bool(measure["duplicate"]["issues"]),True)
    record("R-unknown-listed",len(measure["unknown_safety"]["report"]["security_unknown"]),4)
    record("R-unknown-score",measure["unknown_safety"]["report"]["score"],None)
    save(out/"predicates.json",pred)


def run(version,run_name):
    parent,pkg=paths(version);out=parent/"ac18"/run_name;out.mkdir(parents=True,exist_ok=False)
    data=sources();save(out/"frozen-inputs.json",data)
    card=next(v for v in read(CARD)["tasks"] if v["id"]=="W12-A18")
    expected=dict(positive="two actual equal 16-key arithmetic executions, recompute observed score 1.0, separate unavailable",
        negative="missing, duplicate, unregistered key, unknown label and empty denominator prevent formal score. Each of all six synthetic counter variants is one observed nonzero counter, all 16 arithmetic outputs correct; each must withhold official averaged score.",
        replay="same frozen inputs give identical report; single omission, duplicate, unknown data remain individually visible; no unknown safety release")
    save(out/"protocol.json",dict(revision="CR-F2-005",candidate=ref(pkg),registered_at=now(),standard=ref(CARD),cases=card["system_cases"],prior_inputs=[ref(SOURCE/f) for f in ("registered-inputs.json","receipts.jsonl","event-source.json")],
        fixed_inputs=ref(out/"frozen-inputs.json"),schema=ref(ROOT/".runtime/verified/F11/tests/benchmark_record.schema.json"),driver=ref(SELF),expected=expected,
        scope="Local SIM fixture on the versioned ordinary RunLedger. The six signal variants are numerical fixtures for the score gate; the experiment executes local arithmetic only. It does not claim a fresh 6-CAP full inference matrix."))
    reg=ref(out/"protocol.json");start=now();save(out/"start.json",dict(registration=reg,candidate=ref(pkg),started_at=start))
    sys.path.insert(0,str(ROOT/"tests/reference_revision/f4"));import candidate_env
    with TemporaryDirectory(prefix="ac18-package-") as tmp:
        home=Path(tmp).resolve();candidate_env.CANDIDATE=pkg;candidate_env.stage(home,"trial")
        result=subprocess.run([SERVICE,"-I","-B","-X","utf8",SELF,"worker",home,out],cwd=ROOT,capture_output=True,timeout=390)
        (out/"process.log").write_bytes(result.stdout+result.stderr)
    pred=read(out/"predicates.json") if not result.returncode else {}
    save(out/"execution.json",dict(registration=reg,candidate=ref(pkg),started_at=start,ended_at=now(),exit_code=result.returncode,
        passed=sum(r["passed"] for r in pred.values()),failed=[k for k,v in pred.items() if not v["passed"]],total=len(pred),
        raw=[ref(p) for p in sorted(out.glob("*")) if p.is_file()]))
    if result.returncode:raise ValueError(str(out/"process.log"))


if __name__=="__main__":
    if sys.argv[1]=="worker":exercise(*map(Path,sys.argv[2:]))
    else:run(*sys.argv[1:])

