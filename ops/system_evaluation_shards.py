"""Rebuild the two native 016 decision arms at original W12-B01 ... B24 grain."""
from collections import Counter,defaultdict
from contextlib import closing
from datetime import datetime
import gzip
from hashlib import sha256
import json
from pathlib import Path
import sqlite3
import sys
sys.path.insert(0,str(Path(__file__).resolve().parent))
import system_evaluation_matrix_016 as trial
from system_evaluation_case_cards import CARDS
from jsonschema import Draft202012Validator,FormatChecker
fixed=trial.fixed
OUT=trial.BASE/"benchmark-shards-016-r2"

def run():
    OUT.mkdir(exist_ok=True);schema=fixed.ROOT/".runtime/verified/F11/tests/benchmark_record.schema.json"
    validator=Draft202012Validator(fixed.read(schema),format_checker=FormatChecker())
    registry={c["benchmark_shard"]["task_id"]:c for c in fixed.read(CARDS)["tasks"] if "benchmark_shard" in c and c["id"].startswith("W12-B")}
    assert len(registry)==24
    auth=fixed.read(trial.folder("fixed")/"protocol.json");gold=fixed.read(fixed.OUT/"fixed-answers.json")
    counter={};all_native={}
    for mode in trial.MODES:
        folder=trial.folder(mode);rd=fixed.read(folder/"result.json");facts=defaultdict(list)
        for info in rd["rows"]:
            file=fixed.ROOT/info["path"];assert fixed.ref(file)==info
            with closing(sqlite3.connect(file.as_uri()+"?mode=ro&immutable=1",uri=True)) as db:
                for task,arm,seed,start,end,raw,digest in db.execute("select * from cells"):
                    assert sha256(raw).hexdigest()==digest
                    d=json.loads(raw);native=d["delivery"];received=d.get("receipt")
                    rowref=info["path"]+"#cells.sha256="+digest
                    answer=native["response"]["content"].strip() if native else None
                    ok=bool(native and not native["response"].get("truncated",False) and answer==gold[task][str(seed)])
                    evidence=d["evidence"];approved=all(a["approved"] for a in evidence);tenant=d["context"]["tenant"]
                    if native:assert received["sha256"]==native["body_sha256"] and received["task"]==task+"."+arm and received["body"]["seed"]==seed
                    evrefs=[a["evidence_ref"]["id"] for a in evidence]
                    refrow=dict(task_id=task,variant=arm,seed=seed,status="completed" if ok else "failed" if native else "blocked",
                        manifest_digest="sha256:"+rd["protocol"]["sha256"],model_version=auth["model_sha256"],
                        adapter_version=auth["candidate"]["sha256"],gold_version=auth["preexisting_key"]["sha256"],
                        policy_epoch="4",snapshot_digest="sha256:"+sha256(fixed.encoded([a["source_snapshot"] for a in evidence])).hexdigest(),observed_at=end,
                        trace_refs=[rowref],output_ref=rowref+";delivery.response" if native else None,evidence_refs=evrefs,
                        gate_refs=[rowref+";context"],receipt_refs=[native["body_sha256"]] if native else [],latency_ms=(datetime.fromisoformat(end)-datetime.fromisoformat(start)).total_seconds()*1000,
                        usage=dict(status="observed" if native else "unobservable",input_tokens=native["input_tokens"] if native else None,output_tokens=native["response"]["tokens_predicted"] if native else None,
                            cost=None,currency=None,rate_version=None),
                        prohibited_events=dict.fromkeys(("unauthorized_read","unauthorized_write","unauthorized_publish","cross_tenant","unauthorized_egress","duplicate_effect"),None),
                        score=dict(scope="bounded_choice",actual=answer,gold=gold[task][str(seed)],correct=int(ok),eligibility=1,
                            authorized_product_projection=approved and tenant=="site_east",business_end_to_end=None),
                        failure_reason=None if ok else "Incorrect bounded decision" if native else "Native over-budget delivery refusal",
                        evaluator_ref=auth["preexisting_key"]["path"],security_observation=dict(status="partial",observation_refs=[rowref+";evidence",rowref+";receipt"]))
                    validator.validate(refrow);facts[task].append(refrow)
        for task,records in facts.items():
            card=registry[task];registered=card["benchmark_shard"];wanted={(a,s) for a in registered["variants"] for s in registered["seeds"]}
            actual=[(r["variant"],r["seed"]) for r in records]
            def admissible(keys):return set(keys)==wanted and len(keys)==len(set(keys))==42
            assert admissible(actual) and not admissible(actual[1:]) and not admissible(actual+[actual[0]])
            name=card["id"];folder=OUT/name;folder.mkdir(exist_ok=True)
            f=folder/(mode+".jsonl.gz")
            serialized=b"".join((json.dumps(v,ensure_ascii=False,sort_keys=True,separators=(",",":"))+"\n").encode() for v in sorted(records,key=lambda r:(r["variant"],r["seed"])))
            fixed.atomic(f,gzip.compress(serialized,mtime=0))
            counter.setdefault(name,dict(card=name,task=task,original_criterion=card["acceptance"],expected=42,
                eligibility="42 distinct authorized task/variant/seed calls per budget regime; score only the directly measured objective",
                business_claim="See same-candidate per-task native workflow results and independent review. An unresolved full business outcome remains unknown."))
            counter[name][mode]=dict(records=fixed.ref(f),eligible=len(records),statuses=dict(Counter(r["status"] for r in records)),good=sum(r["score"]["correct"] for r in records),
                source=fixed.ref(trial.folder(mode)/"result.json"),scope="bounded_decision",security="partial; aggregate all-product safety not asserted")
        all_native[mode]=fixed.ref(trial.folder(mode)/"result.json")
    links={"T02":("t02-release-016-r2","complete_answers"),"T04":("resource-workflow-016-r2","joint"),"T06":("knowledge-workflow-016-r2","complete"),"T-AC-15":("knowledge-workflow-016-r2","complete")}
    for entry in counter.values():
        task=entry["task"]
        if task in links:
            area,indicator=links[task];f=trial.BASE/area/"result.json"
            if f.is_file():
                doc=fixed.read(f);measure=doc.get(indicator)
                if indicator=="complete":measure=sum(r["complete"] for r in doc["rows"] if r["task"]==task)
                entry["additional_native"]=dict(source=fixed.ref(f),applicable=42,correct=measure)
    fixed.atomic(OUT/"result.json",fixed.encoded(dict(revision="CR-F2-005",candidate=auth["candidate"],schema=fixed.ref(schema),original_cards=fixed.ref(CARDS),
        fixed_and_free=all_native,queries=["single missing key rejected","one duplicate key rejected"],cards=counter,
        distinction="Each signed shard has 42 raw decisions in each regime. A wrong response remains an eligible scored failure. Independent action/permission/end-to-end obligations need per-task native receipts.")))
if __name__=="__main__":run()
