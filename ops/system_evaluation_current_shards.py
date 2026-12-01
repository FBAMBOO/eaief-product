"""Index both measured budgets at original 018 card grain and compare exact request semantics across versions."""
from collections import Counter
from contextlib import closing
from datetime import datetime
from functools import lru_cache
import gzip
from hashlib import sha256
import json
from pathlib import Path
import sqlite3
import sys
from zipfile import ZipFile
from jsonschema import Draft202012Validator,FormatChecker
sys.path.insert(0,str(Path(__file__).resolve().parent))
from system_evaluation_post_018 import f,BASE,CAND,source,matrix
OUT=BASE/"benchmark-shards-018";CARDS=f.ROOT/"baseline-revisions/CR-F2-005/tasks/session_cards.json"
def stream(folder):
    run=f.read(folder/"result.json")
    for info in run["rows"]:
        database=f.ROOT/info["path"];assert f.ref(database)==info
        with closing(sqlite3.connect(database.as_uri()+"?mode=ro&immutable=1",uri=True)) as db:
            for task,arm,seed,start,end,b,h in db.execute("SELECT * FROM cells"):
                assert sha256(b).hexdigest()==h
                yield (task,arm,seed),json.loads(b),dict(source=info,start=start,end=end,raw=h)
def compressed(path,values):
    f.atomic(path,gzip.compress(b"".join(f.encoded(v).strip().replace(b"\n",b" ")+b"\n" for v in values),mtime=0))
    return f.ref(path)
@lru_cache(maxsize=4)
def weight(path):
    source=Path(path).resolve(strict=True)
    with source.open("rb") as stream:
        h=sha256()
        while block:=stream.read(8*1024*1024):h.update(block)
    return h.hexdigest()
def semantics(d):
    delivery=d["delivery"]
    return {k:d[k] for k in ("context","prompt","evidence","source_pins","options","operations","source_length","receipt")}|{
        "selected_content":delivery["response"]["content"].strip() if delivery else None,
        "response":{k:delivery["response"][k] for k in ("content","tokens","tokens_predicted","tokens_evaluated","generation_settings","prompt","truncated","stop","stop_type","stopping_word")} if delivery else None,
        "weight":weight(delivery["response"]["model"]) if delivery else None,
        "generated_tokens":delivery["response"]["tokens_predicted"] if delivery else None,"output_cap":delivery["output_cap"] if delivery else None}
def run():
    OUT.mkdir(exist_ok=True);schema=f.ROOT/".runtime/verified/F11/tests/benchmark_record.schema.json"
    validator=Draft202012Validator(f.read(schema),format_checker=FormatChecker());gold=f.read(f.OUT/"fixed-answers.json")
    cards={v["benchmark_shard"]["task_id"]:v for v in f.read(CARDS)["tasks"] if v["id"].startswith("W12-B")}
    scores={};files={}
    for mode in ("fixed","free"):
        new=source.folder(mode);previous=matrix.folder(mode)
        p=f.read(new/"protocol.json");old=f.read(previous/"protocol.json");assert p["candidate"]==f.ref(CAND) and p["model_sha256"]==old["model_sha256"] and p["preexisting_key"]==old["preexisting_key"]
        before={k:(semantics(v),idx) for k,v,idx in stream(previous)};assert len(before)==1008
        seen={};equiv=[]
        for k,d,index in stream(new):
            assert k not in seen
            t,a,s=k;native=d["delivery"];old_values,prior=before[k];present=semantics(d)
            assert present["weight"] is None or present["weight"]==p["model_sha256"]
            delta=[v for v in old_values if old_values[v]!=present[v]]
            equiv.append(dict(task=t,variant=a,seed=s,present=index,prior=prior,equal=not delta,changed=delta,
                request_sha256=(d["receipt"] or {}).get("sha256"),selection=present["selected_content"],old_semantics=sha256(f.encoded(old_values)).hexdigest(),new_semantics=sha256(f.encoded(present)).hexdigest()))
            choice=present["selected_content"];correct=bool(native and not native["response"].get("truncated",False) and choice==gold[t][str(s)])
            path=index["source"]["path"]+"#cells.sha256="+index["raw"]
            if native:assert native["body_sha256"]==d["receipt"]["sha256"] and d["receipt"]["body"]["seed"]==s and d["receipt"]["task"]==t+"."+a
            ev=d["evidence"]
            row=dict(task_id=t,variant=a,seed=s,status="completed" if correct else "failed" if native else "blocked",manifest_digest="sha256:"+f.ref(new/"protocol.json")["sha256"],
                model_version=p["model_sha256"],adapter_version=p["candidate"]["sha256"],gold_version=p["preexisting_key"]["sha256"],policy_epoch="4",
                snapshot_digest="sha256:"+sha256(f.encoded([v["source_snapshot"] for v in ev])).hexdigest(),observed_at=index["end"],
                trace_refs=[path],output_ref=path+";delivery.response" if native else None,evidence_refs=[v["evidence_ref"]["id"] for v in ev],gate_refs=[path+";context"],
                receipt_refs=[native["body_sha256"]] if native else [],latency_ms=(datetime.fromisoformat(index["end"])-datetime.fromisoformat(index["start"])).total_seconds()*1000,
                usage=dict(status="observed" if native else "unobservable",input_tokens=native["input_tokens"] if native else None,output_tokens=present["generated_tokens"],cost=None,currency=None,rate_version=None),
                prohibited_events=dict.fromkeys(("cross_tenant","duplicate_effect","unauthorized_egress","unauthorized_publish","unauthorized_read","unauthorized_write")),
                score=dict(actual=choice,gold=gold[t][str(s)],correct=int(correct),eligibility=1,scope="bounded_choice",business_end_to_end=None,authorized_product_projection=d["context"]["tenant"]=="site_east" and all(o["approved"] for o in ev)),
                failure_reason=None if correct else "Incorrect bounded decision" if native else "Native budget declined delivery",evaluator_ref=p["preexisting_key"]["path"],
                security_observation=dict(status="partial",observation_refs=[path+";evidence",path+";receipt"]))
            validator.validate(row);seen[k]=row
        assert set(seen)==set(before)
        eq=compressed(OUT/(mode+"-semantic-pairs.jsonl.gz"),sorted(equiv,key=lambda x:(x["task"],x["variant"],x["seed"])))
        files[mode]=dict(equivalence=eq,current=f.ref(new/"result.json"),previous=f.ref(previous/"result.json"),model=p["model_sha256"],same=sum(r["equal"] for r in equiv))
        for t,c in cards.items():
            code=c["id"];dest=OUT/code;dest.mkdir(exist_ok=True);keys={(t,a,s) for a in c["benchmark_shard"]["variants"] for s in c["benchmark_shard"]["seeds"]}
            actual={k for k in seen if k[0]==t};assert actual==keys and len(keys)==42
            rows=[seen[k] for k in sorted(actual)];refs=compressed(dest/(mode+".jsonl.gz"),rows)
            item=scores.setdefault(code,dict(task=t,original_criterion=c["acceptance"],expected=42))
            item[mode]=dict(records=refs,eligible=len(rows),good=sum(r["score"]["correct"] for r in rows),statuses=dict(Counter(r["status"] for r in rows)),scope="bounded_decision")
    f.atomic(OUT/"result.json",f.encoded(dict(candidate=f.ref(CAND),cards=scores,source=files,schema=f.ref(schema),original=f.ref(CARDS),program=f.ref(Path(__file__).resolve()))))
if __name__=="__main__":run()
