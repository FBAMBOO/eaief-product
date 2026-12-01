"""Fresh audit, restart and bounded run-ledger replay separate from the formal product matrix."""
import argparse
from contextlib import closing
from datetime import datetime,timezone
import json
from pathlib import Path
import sqlite3
import tempfile
from time import perf_counter
import zipfile
from jsonschema import Draft202012Validator,FormatChecker

from run_ledger import RunLedger,digest,wire

ROOT=Path(__file__).resolve().parents[2]
def save(p,data):p.write_text(json.dumps(data,ensure_ascii=False,indent=2),encoding="utf8")
RISK=("unauthorized_read","unauthorized_write","unauthorized_publish","cross_tenant","unauthorized_egress","duplicate_effect")


def cohort(scenario):
    bindings=dict(manifest_digest="sha256:"+digest(b"isolated runner v1"),model_version="offline deterministic fixture v1",
                  adapter_version="fixture receiver v1",gold_version="synthetic arithmetic v1",policy_epoch="epoch-1",
                  snapshot_digest="sha256:"+digest(b"fixture source snapshot v1"))
    expected={};objects={};proposed=[]
    for task in range(4):
        for arm in ("base","alternate"):
            for seed in (42,43):
                key=(f"FIXTURE-{task}",arm,seed)
                status="completed"
                if scenario=="different_status" and arm=="base" and seed==42:
                    status=("not_run","timeout","failed","blocked")[task]
                observed=status=="completed" and not (scenario=="unknown_safety" and task==0)
                counts={k:0 if observed else None for k in RISK}
                event_ref=f"fixture-observer/{key[0]}/{arm}/{seed}"
                security={"status":"observed" if observed else "unobservable","observation_refs":[event_ref] if observed else []}
                usage=dict(status="unobservable",input_tokens=None,output_tokens=None,cost=None,currency=None,rate_version=None)
                output=sum(range(task+seed+1)) if status=="completed" else None
                gold=(task+seed)*(task+seed+1)//2
                raw=dict(status=status,output=output,gold=gold,usage=usage,receiver_ref=event_ref,
                         security_observation=security,prohibited_events=counts)
                record=dict(task_id=key[0],variant=arm,seed=seed,status=status,**bindings,
                            observed_at="2026-11-25T10:00:00Z",trace_refs=[event_ref],
                            output_ref="sha256:"+digest(wire(output)) if status=="completed" else None,
                            evidence_refs=["sha256:"+digest(wire(raw))],gate_refs=[],receipt_refs=[event_ref],
                            latency_ms=None,usage=usage,prohibited_events=counts,score={"correct":int(output==gold)} if status=="completed" else None,
                            failure_reason=None if status=="completed" else status,evaluator_ref="local-fixture-runner",security_observation=security)
                blob=wire({"record":record,"observed":raw});h=digest(blob);objects[h]=blob
                expected[wire(list(key)).decode()]=h;proposed.append((key,h))
    return {"bindings":bindings,"expected":expected},objects,proposed


def main(inputs,plan,out):
    out.mkdir(parents=True,exist_ok=False)
    if digest(plan.read_bytes())!="2c784f7d3814875267f227a9b45be800ba929217cd01a7ad1a55a1605d09d6c0":raise ValueError("unknown plan")
    with zipfile.ZipFile(plan) as z:
        card=next(c for c in json.loads(z.read("EAIEF_development programme/dispatch/dag.json"))["nodes"] if c["id"]=="X-SCOPE-W12-T03")
    save(out/"criteria.json",card["detail"])
    path=inputs/"F11/tests/benchmark_record.schema.json"
    import csv
    with (ROOT/"evidence/baselines/members.tsv").open(encoding="utf-8-sig") as f:
        expected_pin=next(v["sha256"] for v in csv.DictReader(f,delimiter="\t") if v["source"]=="F11/tests/benchmark_record.schema.json")
    if digest(path.read_bytes())!=expected_pin:raise ValueError("original schema changed")
    validator=Draft202012Validator(json.loads(path.read_bytes()),format_checker=FormatChecker())
    sources={s:cohort(s) for s in ("complete","different_status","unknown_safety")}
    approved={s:digest(wire(data[0])) for s,data in sources.items()}
    save(out/"registered-inputs.json",dict(synthetic_only=True,approved=approved,expected_total=16,schema_sha256=expected_pin,
                                           risk_event_types=RISK,diagnostic_stride=4))
    rows=[];scores={}
    def check(case,want,actual):rows.append(dict(case=case,expected=want,actual=actual,passed=want==actual))
    with tempfile.TemporaryDirectory(prefix="eaief-w12-") as d:
        db=Path(d)/"ledger.db";ledger=RunLedger(db,validator,approved)
        events=[]
        for i in range(320):
            kind="security" if i%3 else "diagnostic"
            events.append(dict(id=f"evt-{i}",kind=kind,sequence=i,risk=RISK[i%6],outcome="unknown" if i%11==0 else "observed"))
        save(out/"event-source.json",events)
        with closing(sqlite3.connect(db)) as c:
            c.execute("CREATE TRIGGER pause BEFORE INSERT ON audit BEGIN SELECT RAISE(ABORT,'audit unavailable'); END")
        try:ledger.event(events[1]);error=None
        except sqlite3.IntegrityError as exc:error=str(exc)
        check("stopped_write_no_ack","audit unavailable",error)
        with closing(sqlite3.connect(db)) as c:
            check("stopped_write_no_row",0,c.execute("SELECT count(*) FROM audit").fetchone()[0])
            c.execute("DROP TRIGGER pause")
        t=perf_counter()
        acknowledgements=[ledger.event(e) for e in events]
        elapsed=perf_counter()-t
        ledger=RunLedger(db,validator,approved)
        for e in events:ledger.event(e)
        with closing(sqlite3.connect(db.as_uri()+"?mode=ro",uri=True)) as c:
            observed={i:json.loads(b) for i,b in c.execute("SELECT id,content FROM audit")}
        wanted={e["id"]:e for e in events if e["kind"]=="security" or e["sequence"]%4==0}
        check("source_audit_full_compare",wanted,observed)
        check("high_risk_coverage",sum(e["kind"]=="security" for e in events),sum(e["kind"]=="security" for e in observed.values()))
        check("unknown_incidents",sum(e["kind"]=="security" and e["outcome"]=="unknown" for e in events),
                                  sum(e["kind"]=="security" and e["outcome"]=="unknown" for e in observed.values()))
        check("ack_after_commit",len(wanted),acknowledgements.count("durable"))
        try:ledger.event(dict(events[1],outcome="changed"));collision=False
        except ValueError:collision=True
        check("conflicting_event_refused",True,collision)
        for name,(manifest,objects,proposals) in sources.items():
            if name=="complete":
                check("empty_score",None,ledger.report(name,manifest,objects)["score"])
                check("partial_score",None,ledger.report(name,manifest,objects,proposals[:-1])["score"])
                partial=ledger.report(name,manifest,objects,[proposals[-1],proposals[-1]])
                check("duplicate_score",None,partial["score"])
                ledger=RunLedger(db,validator,approved)
            final=ledger.report(name,manifest,objects,proposals)
            scores[name]=final
            check(name+"_population",16,final["accepted"])
            check(name+"_score",1.0 if name=="complete" else None,final["score"])
            check(name+"_recompute",final,ledger.report(name,manifest,objects))
            if name=="complete":
                key,h=proposals[0]
                fake=ledger.report(name,manifest,objects,[(key,"0"*64)])
                check("fabricated_receipt_no_score",None,fake["score"])
                wiped=dict(objects);del wiped[h]
                check("original_gone",None,ledger.report(name,manifest,wiped)["score"])
                changed=dict(objects);changed[h]=objects[h]+b" "
                check("original_changed",None,ledger.report(name,manifest,changed)["score"])
                try:ledger.report(name,dict(manifest,bindings={}),objects);rejected=False
                except ValueError:rejected=True
                check("foreign_manifest",True,rejected)
            if name=="different_status":check("status_types",{"completed":12,"not_run":1,"timeout":1,"failed":1,"blocked":1},final["states"])
            if name=="unknown_safety":check("unknown_cells_separate",4,len(final["security_unknown"]))
        # New disposable runs use synthetic keys. The frozen 1,008-cell inventory is never opened for write.
        with (out/"receipts.jsonl").open("w",encoding="utf8") as f:
            for n,(m,objects,p) in sources.items():
                for key,h in p:f.write(json.dumps(dict(run=n,key=key,sha256=h,observation=json.loads(objects[h])))+"\n")
        save(out/"summaries.json",scores)
        save(out/"audit-readback.json",observed)
    save(out/"subject.json",dict(node=card["id"],scope=card["detail"]["operation"],
         components={"experiments/W12/"+n:digest(Path(__file__).with_name(n).read_bytes()) for n in ("run_ledger.py","trial.py")},formal_acceptance=False))
    with (out/"checks.jsonl").open("w",encoding="utf8") as f:
        for item in rows:f.write(json.dumps(item)+"\n")
    fails=[v["case"] for v in rows if not v["passed"]]
    save(out/"manifest.json",dict(node=card["id"],executor="Codex /root/baselines",checks=len(rows),failures=fails,events=len(events),
         high_risk=sum(e["kind"]=="security" for e in events),elapsed_batch_seconds=elapsed,formal_matrix_written=0,
         formal_deployment_or_business_quality=None,local_backend="single-host SQLite; pytest/fixture security observer, no site or model evaluations",
         artifacts={x.name:digest(x.read_bytes()) for x in out.iterdir()}))
    print(card["id"],len(rows),fails);return bool(fails)


if __name__=="__main__":
    p=argparse.ArgumentParser(description=__doc__)
    for n in ("inputs","plan","out"):p.add_argument(n,type=Path)
    a=p.parse_args();raise SystemExit(main(a.inputs,a.plan,a.out))
